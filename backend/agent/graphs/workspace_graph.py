"""文件职责：云端工作空间 LangGraph StateGraph 实现，将 V2.1 六项 Harness 防线全部下沉进状态图节点与条件边。"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.agent.tools import AGENT_TOOL_SCHEMAS, ToolGateway, ToolRunContext
from backend.config import settings
from backend.llm import ChatResult, LLMClient, LLMError


class WorkspaceGraphState(TypedDict, total=False):
    messages: list[dict[str, Any]]
    steps_used: int
    soft_budget_triggered: bool
    seen_signatures: dict[str, int]
    pending_tool_calls: list[dict[str, Any]]
    usage_total: dict[str, int]
    model_used: str
    final_answer: str
    status: str
    error_code: str | None
    error_message: str | None


def _args_signature(name: str, args: dict[str, Any]) -> str:
    canonical = json.dumps(args or {}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(f"{name}:{canonical}".encode("utf-8")).hexdigest()[:16]


def _merge_usage(acc: dict[str, int], delta: dict[str, int]) -> dict[str, int]:
    out = dict(acc)
    for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens"):
        val = delta.get(key)
        if isinstance(val, int):
            out[key] = out.get(key, 0) + val
    if "total_tokens" not in delta and ("prompt_tokens" in delta or "completion_tokens" in delta):
        out["total_tokens"] = out.get("prompt_tokens", 0) + out.get("completion_tokens", 0)
    return out


def build_workspace_graph(
    *,
    llm: LLMClient,
    tool_gateway: ToolGateway,
    ctx: ToolRunContext,
    compact_fn: Callable[[list[dict[str, Any]]], list[dict[str, Any]]],
    call_llm_fn: Callable[[LLMClient, list[dict[str, Any]], list[dict[str, Any]] | None], ChatResult],
    is_cancelled_fn: Callable[[], bool],
    emit_fn: Callable[[str, dict[str, Any]], None],
    fallback_summary_fn: Callable[[ToolRunContext], str],
    soft_steps: int,
    hard_steps: int,
    token_budget: int,
    started_at: float,
    checkpointer=None,
):
    """构建带 6 项 V2.1 Harness 硬防线的云端工作空间 LangGraph StateGraph。"""

    def _hit_soft_budget(state: WorkspaceGraphState) -> bool:
        steps = int(state.get("steps_used") or 0)
        usage = state.get("usage_total") or {}
        elapsed = time.monotonic() - started_at
        token_ratio = (usage.get("total_tokens", 0) / token_budget) if token_budget > 0 else 0.0
        return (
            steps >= soft_steps
            or token_ratio >= 0.70
            or elapsed >= settings.AGENT_RUN_TIMEOUT_SECONDS * 0.75
        )

    def agent_node(state: WorkspaceGraphState) -> WorkspaceGraphState:
        emit_fn("graph_node", {"node": "agent_node", "steps_used": int(state.get("steps_used") or 0)})
        if is_cancelled_fn():
            emit_fn("cancelled", {"run_id": ctx.run_id, "steps_used": int(state.get("steps_used") or 0)})
            return {"status": "cancelled", "final_answer": "本次分析已按用户请求停止。", "pending_tool_calls": []}

        # 防线 2：进入模型调用前先判定软预算，命中则直接交给 wrapup_node（不浪费一轮带 tools 调用）
        if _hit_soft_budget(state):
            return {"soft_budget_triggered": True, "pending_tool_calls": []}

        messages = list(state.get("messages") or [])
        # 防线 3 + 5：滑动压缩历史 tool_result，同时完整原文留在 state / checkpoint 中
        llm_messages = compact_fn(messages)
        try:
            res = call_llm_fn(llm, llm_messages, AGENT_TOOL_SCHEMAS)
        except LLMError as exc:
            emit_fn("error", {"code": exc.code, "message": exc.message, "run_id": ctx.run_id})
            return {"status": "failed", "error_code": exc.code, "error_message": exc.message, "pending_tool_calls": []}
        except Exception as exc:  # noqa: BLE001
            msg = f"执行异常：{type(exc).__name__}: {str(exc)[:300]}"
            emit_fn("error", {"code": "AGENT_INTERNAL_ERROR", "message": msg, "run_id": ctx.run_id})
            return {"status": "failed", "error_code": "AGENT_INTERNAL_ERROR", "error_message": msg, "pending_tool_calls": []}

        usage_total = _merge_usage(state.get("usage_total") or {}, res.usage)
        model_used = res.model or state.get("model_used") or getattr(llm, "model", "")

        if not res.tool_calls:
            final_answer = (res.text or "").strip() or fallback_summary_fn(ctx)
            return {
                "usage_total": usage_total,
                "model_used": model_used,
                "final_answer": final_answer,
                "pending_tool_calls": [],
                "status": "succeeded",
            }

        serialized_calls = [
            {
                "id": tc.id,
                "name": tc.name,
                "arguments": tc.arguments,
                "raw_arguments": tc.raw_arguments or json.dumps(tc.arguments, ensure_ascii=False),
                "parse_error": tc.parse_error,
            }
            for tc in res.tool_calls
        ]
        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": res.text or "",
            "tool_calls": [
                {
                    "id": item["id"],
                    "type": "function",
                    "function": {"name": item["name"], "arguments": item["raw_arguments"]},
                }
                for item in serialized_calls
            ],
        }
        return {
            "messages": messages + [assistant_msg],
            "usage_total": usage_total,
            "model_used": model_used,
            "pending_tool_calls": serialized_calls,
        }

    def tools_node(state: WorkspaceGraphState) -> WorkspaceGraphState:
        emit_fn("graph_node", {"node": "tools_node", "steps_used": int(state.get("steps_used") or 0)})
        messages = list(state.get("messages") or [])
        seen = dict(state.get("seen_signatures") or {})
        steps_used = int(state.get("steps_used") or 0)
        pending = list(state.get("pending_tool_calls") or [])

        for tc in pending:
            if is_cancelled_fn():
                emit_fn("cancelled", {"run_id": ctx.run_id, "steps_used": steps_used})
                return {
                    "messages": messages,
                    "seen_signatures": seen,
                    "steps_used": steps_used,
                    "pending_tool_calls": [],
                    "status": "cancelled",
                    "final_answer": "本次分析已按用户请求停止。",
                }

            steps_used += 1
            tname = str(tc["name"])
            targs = tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
            tid = str(tc["id"])
            parse_error = tc.get("parse_error")

            emit_fn(
                "tool_call",
                {"step": steps_used, "tool_call_id": tid, "name": tname, "arguments": targs},
            )

            if parse_error:
                tool_output: dict[str, Any] = {
                    "ok": False,
                    "args_truncated": True,
                    "error": (
                        f"[TOOL_ARGS_TRUNCATED] {parse_error}"
                        "请将单次脚本/参数大幅精简（如 <=60 行）或拆分为多步执行，不要一次性输出过长内容。"
                    ),
                    "duration_ms": 0,
                }
            else:
                sig = _args_signature(tname, targs)
                seen[sig] = seen.get(sig, 0) + 1
                # 防线 4：重复调用哈希拦截
                if seen[sig] >= 2:
                    tool_output = {
                        "ok": False,
                        "duplicate_blocked": True,
                        "error": f"工具 {tname} 使用相同参数已执行过，已自动拦截以避免重复消耗 Token；请更换检索策略或直接基于已有结果作答。",
                        "duration_ms": 0,
                    }
                else:
                    # 防线 1 在 ToolGateway 内部硬编码强制执行（截断 + 大文件大纲防护）
                    tool_output = tool_gateway.execute(tname, targs, ctx)
                    if tname == "read_skill" and tool_output.get("ok"):
                        emit_fn("skill_activated", {"skill": targs.get("skill_name"), "via": "tool"})

            serialized = json.dumps(tool_output, ensure_ascii=False)
            preview = serialized[:600] + ("..." if len(serialized) > 600 else "")
            emit_fn(
                "tool_result",
                {
                    "step": steps_used,
                    "tool_call_id": tid,
                    "name": tname,
                    "ok": bool(tool_output.get("ok")),
                    "duration_ms": tool_output.get("duration_ms", 0),
                    "preview": preview,
                },
            )
            messages.append({"role": "tool", "tool_call_id": tid, "name": tname, "content": serialized})
            if steps_used >= hard_steps:
                break

        return {
            "messages": messages,
            "seen_signatures": seen,
            "steps_used": steps_used,
            "pending_tool_calls": [],
        }

    def wrapup_node(state: WorkspaceGraphState) -> WorkspaceGraphState:
        """防线 2：独立软预算优雅收尾节点，移除全部 tools 强制产出清晰结论，100% 消灭硬报错。"""
        steps_used = int(state.get("steps_used") or 0)
        usage_total = dict(state.get("usage_total") or {})
        emit_fn("graph_node", {"node": "wrapup_node", "steps_used": steps_used})
        emit_fn(
            "budget_wrapup",
            {
                "reason": "soft_budget_reached",
                "steps_used": steps_used,
                "total_tokens": usage_total.get("total_tokens", 0),
                "message": "已达检索软预算，正在基于已收集证据生成最终结论…",
            },
        )
        llm_messages = compact_fn(list(state.get("messages") or []))
        wrap_messages = llm_messages + [
            {
                "role": "user",
                "content": (
                    "系统提示：已达到工具调用软预算，本轮不再调用工具。"
                    "请立即基于已获得的全部观测与目录信息，直接输出清晰、准确的最终中文回答；"
                    "若仍有未核实项，请明确列出已核查范围与未覆盖部分。"
                ),
            }
        ]
        try:
            wrap_res = call_llm_fn(llm, wrap_messages, None)
            usage_total = _merge_usage(usage_total, wrap_res.usage)
            model_used = wrap_res.model or state.get("model_used") or getattr(llm, "model", "")
            final_answer = (wrap_res.text or "").strip() or fallback_summary_fn(ctx)
            return {
                "usage_total": usage_total,
                "model_used": model_used,
                "final_answer": final_answer,
                "soft_budget_triggered": True,
                "status": "succeeded",
            }
        except LLMError as exc:
            emit_fn("error", {"code": exc.code, "message": exc.message, "run_id": ctx.run_id})
            return {"status": "failed", "error_code": exc.code, "error_message": exc.message, "soft_budget_triggered": True}

    def route_after_agent(state: WorkspaceGraphState) -> str:
        if state.get("status") in {"cancelled", "failed", "succeeded"}:
            return END
        if state.get("soft_budget_triggered"):
            return "wrapup_node"
        if state.get("pending_tool_calls"):
            return "tools_node"
        return END

    def route_after_tools(state: WorkspaceGraphState) -> str:
        if state.get("status") in {"cancelled", "failed"}:
            return END
        steps_used = int(state.get("steps_used") or 0)
        if steps_used >= hard_steps or _hit_soft_budget(state):
            return "wrapup_node"
        return "agent_node"

    builder = StateGraph(WorkspaceGraphState)
    builder.add_node("agent_node", agent_node)
    builder.add_node("tools_node", tools_node)
    builder.add_node("wrapup_node", wrapup_node)

    builder.add_edge(START, "agent_node")
    builder.add_conditional_edges(
        "agent_node",
        route_after_agent,
        {"tools_node": "tools_node", "wrapup_node": "wrapup_node", END: END},
    )
    builder.add_conditional_edges(
        "tools_node",
        route_after_tools,
        {"agent_node": "agent_node", "wrapup_node": "wrapup_node", END: END},
    )
    builder.add_edge("wrapup_node", END)

    return builder.compile(checkpointer=checkpointer)
