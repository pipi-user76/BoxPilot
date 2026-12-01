"""文件职责：云端 Agent ReAct 编排器，内置 V2.1 六项 Harness 防线（截断、软预算优雅收尾、滑动压缩、去重早停、稳定前缀缓存与大小模型路由）。"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from typing import Any, Iterator

from backend.agent.graphs.checkpointer import SharedSqliteCheckpointer
from backend.agent.graphs.workspace_graph import build_workspace_graph
from backend.agent.tools import AGENT_TOOL_SCHEMAS, ToolGateway, ToolRunContext
from backend.config import settings
from backend.llm import ChatResult, LLMClient, LLMError, ToolCall
from backend.skills.registry import SkillRegistry
from backend.workspace.models import AgentRunRecord
from backend.workspace.store import WorkspaceError, WorkspaceService

logger = logging.getLogger("boxpilot.agent")

# 稳定不变的核心系统前缀（置于 messages[0] 最前端，最大化命中 Prefix Cache）
AGENT_CORE_SYSTEM_PROMPT = """你是 BoxPilot 云端工作空间智能体（Cloud Agent）。你拥有只读的授权资料目录、受控 Python 沙箱和按需加载的 Skill 规范。

## 必须严格遵守的工作准则
1. **先看目录再动手**：上下文中已附带增强型 `catalog.jsonl`（含资源摘要、文件名、体量与大文件提示）和 `memory.md`。若从目录和已启用 Skill 清单即可明确回答，直接作答，不要浪费工具调用。
2. **禁止整读大文件**：遇到 >20KB 的 JSON/CSV（如 summary.json、repo-knowledge.json），优先用 `inspect_outline` 看结构或用 `exec_python` 精确筛选计算；读取文本请用 `search_files` 定位后再分页 `read_file`。
3. **禁止口算与编造**：所有数值统计、过滤、汇总必须用 `exec_python` 在沙箱算真实结果；资料未包含的内容如实说明“当前资料未覆盖”并列出已核查范围，绝不把 `CSV_ANALYSIS` 任务产物冒充为“某个代码仓库的技能”。
4. **无命中立刻早停**：若已核查完所有目标资源的 README/文档仍无相关记录，立刻停止检索并给出明确结论，绝不无意义重复搜索。
5. **证据与产物交付**：涉及事实与计算结论时，引用对应的文件与定位（如 `README.md:L10-L40`）；若生成了图表（`.echarts.json` / `.png`）或汇总文档，务必调用 `publish_artifact` 正式发布。
6. **简洁专业中文输出**：结论先行，结构清晰，不暴露内部隐藏推理。"""


def _args_signature(name: str, args: dict[str, Any]) -> str:
    canonical = json.dumps(args or {}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(f"{name}:{canonical}".encode("utf-8")).hexdigest()[:16]


def _summarize_tool_result(tool_name: str, result_str: str) -> str:
    """将 2 轮之前的旧 tool_result 折叠为紧凑占位摘要，打破 O(N^2) Token 膨胀。"""
    try:
        parsed = json.loads(result_str)
        if not parsed.get("ok"):
            return f"[历史观测已压缩：tool={tool_name}, 失败={str(parsed.get('error') or '')[:120]}]"
        data = parsed.get("data") or {}
        if isinstance(data, dict):
            ev = data.get("evidence_id")
            fn = data.get("filename") or data.get("written") or data.get("name") or ""
            loc = f"L{data['start_line']}-L{data['end_line']}" if "start_line" in data and "end_line" in data else ""
            if ev or fn:
                return f"[历史观测已压缩：tool={tool_name}, 目标={fn} {loc}, 证据={ev or '无'}；关键信息已保留于上下文，如需复核可重读]"
            if "matched" in data:
                return f"[历史观测已压缩：tool=search_files, matched={data['matched']}, hits={data.get('hit_count', 0)}]"
            if "exit_code" in data:
                return f"[历史观测已压缩：tool=exec_python, exit_code={data['exit_code']}, files={data.get('generated_work_files', [])}]"
    except Exception:  # noqa: BLE001
        pass
    return f"[历史观测已压缩：tool={tool_name}, 原长={len(result_str)}字符]"


def _compact_messages_for_llm(messages: list[dict[str, Any]], *, keep_recent_tool_turns: int = 2) -> list[dict[str, Any]]:
    """防线 3：历史工具输出滑动窗口压缩，仅保留最近 N 轮完整 tool_result。"""
    tool_indices = [idx for idx, m in enumerate(messages) if m.get("role") == "tool"]
    if len(tool_indices) <= keep_recent_tool_turns:
        return messages
    cutoff = tool_indices[-keep_recent_tool_turns]
    compacted: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        if idx < cutoff and msg.get("role") == "tool":
            content = str(msg.get("content") or "")
            if len(content) > 600:
                compacted.append(
                    {
                        **msg,
                        "content": _summarize_tool_result(str(msg.get("name") or "tool"), content),
                    }
                )
                continue
        compacted.append(msg)
    return compacted


def _merge_usage(acc: dict[str, int], delta: dict[str, int]) -> None:
    for key in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens"):
        val = delta.get(key)
        if isinstance(val, int):
            acc[key] = acc.get(key, 0) + val
    if "total_tokens" not in delta and ("prompt_tokens" in delta or "completion_tokens" in delta):
        acc["total_tokens"] = acc.get("prompt_tokens", 0) + acc.get("completion_tokens", 0)


class AgentService:
    """云端工作空间 ReAct 编排服务（支持同步运行与 SSE 流式事件推送）。"""

    def __init__(
        self,
        workspace_service: WorkspaceService,
        skill_registry: SkillRegistry,
        tool_gateway: ToolGateway,
        *,
        strong_llm: LLMClient | None = None,
        fast_llm: LLMClient | None = None,
        checkpointer: SharedSqliteCheckpointer | None = None,
    ) -> None:
        self.workspace = workspace_service
        self.skills = skill_registry
        self.tools = tool_gateway
        self.strong_llm = strong_llm
        self.fast_llm = fast_llm
        self.checkpointer = checkpointer

    def _select_llm(self, model_tier: str, matched_skill_name: str | None, question: str) -> LLMClient:
        """防线 6：大小模型分级路由（导航/轻量问答优先快模型，深度计算/排错用强模型）。"""
        strong = self.strong_llm
        fast = self.fast_llm or strong
        if strong is None and fast is None:
            raise WorkspaceError("LLM_NOT_CONFIGURED", "未配置对话模型（LLM_API_KEY / AGENT_LLM_API_KEY）", 503)
        chosen = strong or fast
        assert chosen is not None
        if model_tier == "fast" and fast is not None:
            chosen = fast
        elif model_tier == "strong" and strong is not None:
            chosen = strong
        elif model_tier == "auto" and fast is not None:
            # 简单导航、能力询问优先用快模型省成本
            if matched_skill_name == "repository-capability-research" or len(question) <= 36:
                chosen = fast
        checker = getattr(chosen, "available", None)
        if checker is not None and not (checker() if callable(checker) else checker):
            raise WorkspaceError("LLM_NOT_CONFIGURED", "未配置可用的对话模型密钥，请检查 .env 配置", 503)
        return chosen

    def _build_initial_messages(
        self,
        workspace_id: str,
        owner_id: str,
        conversation_id: str,
        question: str,
        resource_ids: list[str] | None,
        matched_skill_name: str | None,
    ) -> list[dict[str, Any]]:
        """防线 5：稳定前缀置顶（System Prompt + L0 Skill 清单），动态上下文置后。"""
        stable_system = AGENT_CORE_SYSTEM_PROMPT + "\n\n" + self.skills.render_l0_index()
        messages: list[dict[str, Any]] = [{"role": "system", "content": stable_system}]

        catalog_text = self.workspace.render_catalog_prompt(workspace_id, resource_ids=resource_ids)
        memory_record = self.workspace.get_memory(workspace_id, owner_id)
        wiki_text = self.workspace.render_wiki_prompt(workspace_id)
        dynamic_parts = [
            "## L1 当前工作空间已授权资料目录（增强型 catalog.jsonl）\n" + catalog_text,
        ]
        if memory_record.content and "（暂无记录）" not in memory_record.content:
            dynamic_parts.insert(0, "## L0 工作空间跨会话记忆（memory.md）\n" + memory_record.content[:2500])
        if wiki_text:
            dynamic_parts.append("## L2 工作空间专题 Wiki 概览（wiki/*.md，回答综合问题优先参考）\n" + wiki_text)

        if matched_skill_name:
            body = self.skills.read_skill_body(matched_skill_name)
            if body:
                dynamic_parts.append(f"## 已自动激活 Skill 规范：{matched_skill_name}（L1）\n{body}")

        messages.append({"role": "system", "content": "\n\n".join(dynamic_parts)})

        # 追加同会话近期 4 轮精简历史
        recent_runs = self.workspace.store.list_runs(workspace_id, conversation_id=conversation_id, limit=20)
        finished = [r for r in recent_runs if r.status == "succeeded" and r.answer][-4:]
        for prev in finished:
            messages.append({"role": "user", "content": prev.question[:500]})
            messages.append({"role": "assistant", "content": prev.answer[:700]})

        messages.append({"role": "user", "content": question})
        return messages

    def run_stream(
        self,
        workspace_id: str,
        owner_id: str,
        question: str,
        *,
        conversation_id: str = "default",
        resource_ids: list[str] | None = None,
        preferred_skill: str | None = None,
        model_tier: str = "auto",
    ) -> Iterator[dict[str, Any]]:
        """执行一次完整的 ReAct 循环并逐步产出 SSE 事件；保证软预算优雅收尾。"""
        self.workspace.require_workspace(workspace_id, owner_id)
        run = self.workspace.store.create_run(workspace_id, owner_id, question, conversation_id=conversation_id)
        seq = 0

        def emit(event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
            nonlocal seq
            seq += 1
            self.workspace.store.add_event(run.id, seq, event_type, payload)
            return {"event": event_type, "data": payload}

        matched = self.skills.match_skill(question, preferred_skill=preferred_skill)
        matched_name = matched.name if matched else None

        ctx = ToolRunContext(
            workspace_id=workspace_id,
            run_id=run.id,
            owner_id=owner_id,
            allowed_resource_ids=set(resource_ids) if resource_ids else None,
            activated_skills=[matched_name] if matched_name else [],
        )
        yield emit("run_started", {"run_id": run.id, "workspace_id": workspace_id, "conversation_id": conversation_id})
        if matched_name:
            yield emit(
                "skill_activated",
                {"skill": matched_name, "version": matched.version if matched else "v1"},
            )

        try:
            llm = self._select_llm(model_tier, matched_name, question)
        except WorkspaceError as exc:
            self.workspace.store.finish_run(
                run.id,
                status="failed",
                answer="",
                activated_skills=ctx.activated_skills,
                steps_used=0,
                soft_budget_triggered=False,
                model_used="",
                token_usage={},
                evidences=[],
                error_code=exc.code,
                error_message=exc.message,
            )
            yield emit("error", {"code": exc.code, "message": exc.message, "run_id": run.id})
            return

        messages = self._build_initial_messages(
            workspace_id, owner_id, conversation_id, question, resource_ids, matched_name
        )
        soft_steps = min(
            settings.AGENT_SOFT_STEPS,
            matched.recommended_max_steps if matched else settings.AGENT_SOFT_STEPS,
        )
        hard_steps = max(soft_steps + 1, settings.AGENT_HARD_STEPS)
        token_budget = settings.AGENT_MAX_TOKEN_BUDGET
        started_at = time.monotonic()

        usage_total: dict[str, int] = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cached_tokens": 0}
        seen_signatures: dict[str, int] = {}
        steps_used = 0
        soft_triggered = False
        final_answer = ""
        model_used = getattr(llm, "model", "")
        status = "succeeded"
        error_code: str | None = None
        error_message: str | None = None

        if settings.AGENT_USE_LANGGRAPH:
            emitted_buf: list[dict[str, Any]] = []

            def _buf_emit(ev_type: str, payload: dict[str, Any]) -> None:
                emitted_buf.append(emit(ev_type, payload))

            saver = self.checkpointer.get_saver() if self.checkpointer is not None else None
            graph = build_workspace_graph(
                llm=llm,
                tool_gateway=self.tools,
                ctx=ctx,
                compact_fn=_compact_messages_for_llm,
                call_llm_fn=lambda c, m, t: self._call_llm(c, m, tools=t),
                is_cancelled_fn=lambda: self.workspace.store.is_cancel_requested(run.id),
                emit_fn=_buf_emit,
                fallback_summary_fn=self._fallback_summary,
                soft_steps=soft_steps,
                hard_steps=hard_steps,
                token_budget=token_budget,
                started_at=started_at,
                checkpointer=saver,
            )
            init_state = {
                "messages": messages,
                "steps_used": 0,
                "soft_budget_triggered": False,
                "seen_signatures": {},
                "pending_tool_calls": [],
                "usage_total": usage_total,
                "model_used": model_used,
                "final_answer": "",
                "status": "running",
                "error_code": None,
                "error_message": None,
            }
            config = {"configurable": {"thread_id": run.id}}
            try:
                final_state = dict(init_state)
                for chunk in graph.stream(init_state, config=config, stream_mode="updates"):
                    for _node_name, delta in chunk.items():
                        if isinstance(delta, dict):
                            final_state.update(delta)
                    while emitted_buf:
                        yield emitted_buf.pop(0)
                while emitted_buf:
                    yield emitted_buf.pop(0)
                steps_used = int(final_state.get("steps_used") or 0)
                soft_triggered = bool(final_state.get("soft_budget_triggered"))
                usage_total = dict(final_state.get("usage_total") or usage_total)
                model_used = str(final_state.get("model_used") or model_used)
                final_answer = str(final_state.get("final_answer") or "") or self._fallback_summary(ctx)
                st = str(final_state.get("status") or "succeeded")
                status = st if st in {"succeeded", "cancelled", "failed"} else "succeeded"
                error_code = final_state.get("error_code")
                error_message = final_state.get("error_message")
            except Exception as exc:  # noqa: BLE001
                status = "failed"
                error_code = "AGENT_INTERNAL_ERROR"
                error_message = f"状态图执行异常：{type(exc).__name__}: {str(exc)[:300]}"
                yield emit("error", {"code": error_code, "message": error_message, "run_id": run.id})
        else:
            try:
                for round_idx in range(1, hard_steps + 2):
                    if self.workspace.store.is_cancel_requested(run.id):
                        status = "cancelled"
                        final_answer = "本次分析已按用户请求停止。"
                        yield emit("cancelled", {"run_id": run.id, "steps_used": steps_used})
                        break

                    elapsed = time.monotonic() - started_at
                    token_ratio = (usage_total.get("total_tokens", 0) / token_budget) if token_budget > 0 else 0.0
                    hit_soft = (
                        steps_used >= soft_steps
                        or token_ratio >= 0.70
                        or elapsed >= settings.AGENT_RUN_TIMEOUT_SECONDS * 0.75
                    )

                    llm_messages = _compact_messages_for_llm(messages)

                    if hit_soft:
                        soft_triggered = True
                        yield emit(
                            "budget_wrapup",
                            {
                                "reason": "soft_budget_reached",
                                "steps_used": steps_used,
                                "total_tokens": usage_total.get("total_tokens", 0),
                                "message": "已达检索软预算，正在基于已收集证据生成最终结论…",
                            },
                        )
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
                        wrap_res = self._call_llm(llm, wrap_messages, tools=None)
                        _merge_usage(usage_total, wrap_res.usage)
                        model_used = wrap_res.model or model_used
                        final_answer = (wrap_res.text or "").strip() or self._fallback_summary(ctx)
                        break

                    res = self._call_llm(llm, llm_messages, tools=AGENT_TOOL_SCHEMAS)
                    _merge_usage(usage_total, res.usage)
                    model_used = res.model or model_used

                    if not res.tool_calls:
                        final_answer = (res.text or "").strip() or self._fallback_summary(ctx)
                        break

                    assistant_msg: dict[str, Any] = {
                        "role": "assistant",
                        "content": res.text or "",
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": tc.raw_arguments or json.dumps(tc.arguments, ensure_ascii=False),
                                },
                            }
                            for tc in res.tool_calls
                        ],
                    }
                    messages.append(assistant_msg)

                    for tc in res.tool_calls:
                        if self.workspace.store.is_cancel_requested(run.id):
                            break
                        steps_used += 1
                        sig = _args_signature(tc.name, tc.arguments)
                        seen_signatures[sig] = seen_signatures.get(sig, 0) + 1

                        yield emit(
                            "tool_call",
                            {
                                "step": steps_used,
                                "tool_call_id": tc.id,
                                "name": tc.name,
                                "arguments": tc.arguments,
                            },
                        )

                        if seen_signatures[sig] >= 2:
                            tool_output: dict[str, Any] = {
                                "ok": False,
                                "duplicate_blocked": True,
                                "error": f"工具 {tc.name} 使用相同参数已执行过，已自动拦截以避免重复消耗 Token；请更换检索策略或直接基于已有结果作答。",
                                "duration_ms": 0,
                            }
                        else:
                            tool_output = self.tools.execute(tc.name, tc.arguments, ctx)
                            if tc.name == "read_skill" and tool_output.get("ok"):
                                yield emit("skill_activated", {"skill": tc.arguments.get("skill_name"), "via": "tool"})

                        serialized = json.dumps(tool_output, ensure_ascii=False)
                        preview = serialized[:600] + ("..." if len(serialized) > 600 else "")
                        yield emit(
                            "tool_result",
                            {
                                "step": steps_used,
                                "tool_call_id": tc.id,
                                "name": tc.name,
                                "ok": bool(tool_output.get("ok")),
                                "duration_ms": tool_output.get("duration_ms", 0),
                                "preview": preview,
                            },
                        )
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "name": tc.name,
                                "content": serialized,
                            }
                        )
                        if steps_used >= hard_steps:
                            break
                else:
                    final_answer = final_answer or self._fallback_summary(ctx)

            except LLMError as exc:
                status = "failed"
                error_code = exc.code
                error_message = exc.message
                yield emit("error", {"code": exc.code, "message": exc.message, "run_id": run.id})
            except Exception as exc:  # noqa: BLE001
                status = "failed"
                error_code = "AGENT_INTERNAL_ERROR"
                error_message = f"执行异常：{type(exc).__name__}: {str(exc)[:300]}"
                yield emit("error", {"code": error_code, "message": error_message, "run_id": run.id})

        self.workspace.store.finish_run(
            run.id,
            status=status,
            answer=final_answer,
            activated_skills=ctx.activated_skills,
            steps_used=steps_used,
            soft_budget_triggered=soft_triggered,
            model_used=model_used,
            token_usage=usage_total,
            evidences=ctx.evidences,
            error_code=error_code,
            error_message=error_message,
        )

        if status == "succeeded":
            yield emit(
                "answer",
                {
                    "run_id": run.id,
                    "answer": final_answer,
                    "activated_skills": ctx.activated_skills,
                    "steps_used": steps_used,
                    "soft_budget_triggered": soft_triggered,
                    "model_used": model_used,
                    "token_usage": usage_total,
                    "evidences": ctx.evidences,
                    "artifacts": [a.model_dump(mode="json") for a in ctx.artifacts],
                },
            )
        yield emit("done", {"run_id": run.id, "status": status})

    def run_sync(
        self,
        workspace_id: str,
        owner_id: str,
        question: str,
        *,
        conversation_id: str = "default",
        resource_ids: list[str] | None = None,
        preferred_skill: str | None = None,
        model_tier: str = "auto",
    ) -> AgentRunRecord:
        run_id = ""
        for ev in self.run_stream(
            workspace_id,
            owner_id,
            question,
            conversation_id=conversation_id,
            resource_ids=resource_ids,
            preferred_skill=preferred_skill,
            model_tier=model_tier,
        ):
            if ev["event"] == "run_started":
                run_id = ev["data"]["run_id"]
        record = self.workspace.store.get_run(workspace_id, run_id, include_events=True)
        if record is None:
            raise WorkspaceError("RUN_NOT_FOUND", "运行记录未找到", 500)
        return record

    def _call_llm(
        self, llm: LLMClient, messages: list[dict[str, Any]], *, tools: list[dict[str, Any]] | None
    ) -> ChatResult:
        if hasattr(llm, "chat_with_tools"):
            return llm.chat_with_tools(messages, tools=tools, max_tokens=2000)
        # 兼容极简测试替身
        return llm.chat(messages, max_tokens=2000)

    def _fallback_summary(self, ctx: ToolRunContext) -> str:
        if ctx.evidences:
            locs = "、".join(f"{e['filename']}({e['locator']})" for e in ctx.evidences[:5])
            return f"已检索并核查了以下资料证据：{locs}，但未能从模型获得完整文本总结，建议缩小问题范围或重试。"
        return "已完成工作空间资料核查，但当前资料中没有足够信息直接回答该问题。"
