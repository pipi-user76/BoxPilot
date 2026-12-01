"""文件职责：6 步轻量 DeepWiki LangGraph 状态图（静态骨架 → 有界 ReAct 源码追踪 → 5 问架构导读 → 确定性引用校验）。"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.config import settings
from backend.llm import ChatResult, LLMClient, LLMError
from backend.repo_mapper import verify_wiki_citations

TRACE_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_repo_file",
            "description": "按行号范围读取仓库内指定源码文件（单次最多 120 行），用于核实启动入口、路由、核心服务与数据持久化实现。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "repo-map.json 中的相对文件路径，如 backend/main.py"},
                    "start_line": {"type": "integer", "default": 1},
                    "end_line": {"type": "integer", "default": 100},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_repo",
            "description": "在仓库源码中按关键词搜索函数、路由、模型或类定义位置。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词"},
                },
                "required": ["query"],
            },
        },
    },
]


class RepoWikiState(TypedDict, total=False):
    repo_url: str
    project_name: str
    test_status: str
    test_message: str
    repo_map: dict[str, Any]
    trace_messages: list[dict[str, Any]]
    trace_steps: int
    seen_sigs: dict[str, int]
    trace_notes: list[dict[str, Any]]
    pending_calls: list[dict[str, Any]]
    wiki_markdown: str
    citation_report: dict[str, Any]
    verify_retries: int
    wiki_status: str
    wiki_error: str
    token_usage: dict[str, int]


def _merge_usage(acc: dict[str, int], delta: dict[str, int]) -> dict[str, int]:
    out = dict(acc)
    for k in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens"):
        v = delta.get(k)
        if isinstance(v, int):
            out[k] = out.get(k, 0) + v
    return out


def _compact_repo_map_prompt(repo_map: dict[str, Any]) -> str:
    compact = {
        "total_files": repo_map.get("total_files", 0),
        "languages": repo_map.get("languages", {}),
        "top_directories": repo_map.get("top_directories", {}),
        "entrypoints": (repo_map.get("entrypoints") or [])[:12],
        "route_files": (repo_map.get("route_files") or [])[:15],
        "core_files": (repo_map.get("core_files") or [])[:20],
        "dependency_source": repo_map.get("dependency_source", ""),
        "dependencies": (repo_map.get("dependencies") or [])[:20],
        "readmes": (repo_map.get("readmes") or [])[:2],
        "directory_tree": (repo_map.get("directory_tree") or [])[:65],
    }
    return json.dumps(compact, ensure_ascii=False, indent=2)[:5500]


def _deterministic_fallback_wiki(
    repo_url: str,
    project_name: str,
    test_status: str,
    test_message: str,
    repo_map: dict[str, Any],
    reason: str,
) -> str:
    langs = "、".join(f"{k}({v})" for k, v in list((repo_map.get("languages") or {}).items())[:6]) or "未识别"
    entries = "\n".join(f"- `{p}`" for p in (repo_map.get("entrypoints") or [])[:8]) or "- 未自动识别明确入口文件"
    routes = "\n".join(f"- `{p}`" for p in (repo_map.get("route_files") or [])[:10]) or "- 未检测到独立路由文件"
    cores = "\n".join(f"- `{p}`" for p in (repo_map.get("core_files") or [])[:12]) or "- 详见目录树"
    deps = "、".join((repo_map.get("dependencies") or [])[:15]) or "未读取到"
    tree = "\n".join((repo_map.get("directory_tree") or [])[:40]) or "（目录为空）"
    return "\n".join(
        [
            f"# {project_name or '代码仓库'} 架构导读（静态骨架版）",
            "",
            f"> 说明：{reason}。以下内容基于确定性静态扫描（`repo-map.json`）生成，未臆测源码细节。",
            "",
            "## 一、项目定位与骨架总览",
            f"- 仓库地址：{repo_url}",
            f"- 文件总数：{repo_map.get('total_files', 0)} 个",
            f"- 主要语言：{langs}",
            f"- 依赖清单（{repo_map.get('dependency_source') or '未识别'}）：{deps}",
            "",
            "```text",
            tree,
            "```",
            "",
            "## 二、识别到的启动入口与路由",
            "### 入口文件",
            entries,
            "",
            "### 路由 / 接口 / 页面文件",
            routes,
            "",
            "## 三、核心模块候选文件",
            cores,
            "",
            "## 四、本次体检联动（确定性结论）",
            f"- 体检状态：`{test_status}` — {test_message}",
            "",
        ]
    )


def run_repo_wiki_graph(
    *,
    repo_url: str,
    project_name: str,
    test_status: str,
    test_message: str,
    repo_map: dict[str, Any],
    read_file_fn: Callable[[str, int, int], str],
    search_repo_fn: Callable[[str], list[dict[str, Any]]],
    strong_llm: LLMClient | None = None,
    fast_llm: LLMClient | None = None,
    max_trace_steps: int | None = None,
    checkpointer=None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """运行 6 步轻量 DeepWiki 状态图，返回 repo_wiki.md、引用校验报告与状态元数据。"""
    trace_limit = max(1, min(8, int(max_trace_steps or settings.REPO_WIKI_MAX_TRACE_STEPS)))
    llm_strong = strong_llm
    llm_fast = fast_llm or strong_llm
    llm_ready = bool(llm_strong is not None and getattr(llm_strong, "available", lambda: False)())

    if not llm_ready:
        md = _deterministic_fallback_wiki(
            repo_url, project_name, test_status, test_message, repo_map, "未配置大模型密钥，已降级输出静态骨架导读"
        )
        cite = verify_wiki_citations(md, repo_map)
        return {
            "wiki_markdown": md,
            "citation_report": cite,
            "wiki_status": "degraded",
            "wiki_error": "LLM_NOT_CONFIGURED",
            "trace_steps": 0,
            "token_usage": {},
        }

    assert llm_strong is not None
    assert llm_fast is not None

    def _call_tools_llm(client: LLMClient, msgs: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> ChatResult:
        if hasattr(client, "chat_with_tools"):
            return client.chat_with_tools(msgs, tools=tools, max_tokens=2000, timeout=90)
        return client.chat(msgs, max_tokens=2000, timeout=90)

    def init_trace_node(state: RepoWikiState) -> RepoWikiState:
        map_text = _compact_repo_map_prompt(state["repo_map"])
        sys_prompt = (
            "你是资深架构师，正在为 BoxPilot 代码仓库体检执行「有界 ReAct 源码追踪」（最多 "
            f"{trace_limit} 步工具调用）。\n"
            "请以 repo-map.json 为地图，重点追踪并核实以下 5 个问题的真实实现：\n"
            "1) 项目整体如何启动与运行（入口/配置/主流程）；\n"
            "2) 前后端或模块间如何通信（API 路由/接口契约）；\n"
            "3) 核心能力在哪些模块注册与实现；\n"
            "4) 数据如何流转与持久化（模型/存储）；\n"
            "5) 新增功能时应该修改哪些文件。\n"
            "约束：禁止凭文件名猜测；只读最关键的 3-6 个核心文件切片；收集足够证据后立刻输出简明追踪笔记（不再调工具）。"
        )
        user_prompt = (
            f"仓库：{state['repo_url']}（项目名：{state.get('project_name') or '未识别'}）\n"
            f"确定性体检结论：{state.get('test_status')} - {state.get('test_message')}\n\n"
            f"确定性静态骨架 repo-map.json：\n{map_text}"
        )
        return {
            "trace_messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "trace_steps": 0,
            "seen_sigs": {},
            "trace_notes": [],
            "pending_calls": [],
            "verify_retries": 0,
            "token_usage": {},
        }

    def trace_agent_node(state: RepoWikiState) -> RepoWikiState:
        steps = int(state.get("trace_steps") or 0)
        if steps >= trace_limit:
            return {"pending_calls": []}
        msgs = list(state.get("trace_messages") or [])
        try:
            res = _call_tools_llm(llm_fast, msgs, TRACE_TOOL_SCHEMAS)
        except (LLMError, Exception) as exc:  # noqa: BLE001
            return {"pending_calls": [], "wiki_error": str(exc)[:200]}

        usage = _merge_usage(state.get("token_usage") or {}, res.usage)
        if not res.tool_calls:
            notes = list(state.get("trace_notes") or [])
            if (res.text or "").strip():
                notes.append({"type": "trace_summary", "content": res.text.strip()[:4000]})
            return {"token_usage": usage, "trace_notes": notes, "pending_calls": []}

        calls = [
            {
                "id": tc.id,
                "name": tc.name,
                "arguments": tc.arguments,
                "raw_arguments": tc.raw_arguments or json.dumps(tc.arguments, ensure_ascii=False),
            }
            for tc in res.tool_calls[:2]
        ]
        assistant_msg = {
            "role": "assistant",
            "content": res.text or "",
            "tool_calls": [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["raw_arguments"]}}
                for c in calls
            ],
        }
        return {"trace_messages": msgs + [assistant_msg], "token_usage": usage, "pending_calls": calls}

    def trace_tools_node(state: RepoWikiState) -> RepoWikiState:
        msgs = list(state.get("trace_messages") or [])
        notes = list(state.get("trace_notes") or [])
        seen = dict(state.get("seen_sigs") or {})
        steps = int(state.get("trace_steps") or 0)

        for tc in state.get("pending_calls") or []:
            steps += 1
            tname = str(tc["name"])
            targs = tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
            sig = hashlib.sha256(f"{tname}:{json.dumps(targs, sort_keys=True, ensure_ascii=False)}".encode()).hexdigest()[:16]
            seen[sig] = seen.get(sig, 0) + 1
            if seen[sig] >= 2:
                out_obj: dict[str, Any] = {"ok": False, "error": "重复调用已拦截，请阅读其他核心文件或直接总结。"}
            elif tname == "read_repo_file":
                rel = str(targs.get("path") or "").strip()
                s_ln = max(1, int(targs.get("start_line") or 1))
                e_ln = min(s_ln + 119, max(s_ln, int(targs.get("end_line") or (s_ln + 99))))
                content = read_file_fn(rel, s_ln, e_ln)[:4500]
                out_obj = {"ok": bool(content), "path": rel, "start_line": s_ln, "end_line": e_ln, "content": content or "文件为空或不存在"}
                if content:
                    notes.append({"type": "file_slice", "path": rel, "range": f"L{s_ln}-L{e_ln}", "snippet": content[:1800]})
            elif tname == "search_repo":
                q = str(targs.get("query") or "").strip()
                hits = search_repo_fn(q)[:12]
                out_obj = {"ok": True, "query": q, "hits": hits}
                if hits:
                    notes.append({"type": "search", "query": q, "hits": hits[:8]})
            else:
                out_obj = {"ok": False, "error": f"未知追踪工具：{tname}"}

            msgs.append({"role": "tool", "tool_call_id": str(tc["id"]), "name": tname, "content": json.dumps(out_obj, ensure_ascii=False)})
            if steps >= trace_limit:
                break

        return {"trace_messages": msgs, "trace_notes": notes, "seen_sigs": seen, "trace_steps": steps, "pending_calls": []}

    def write_wiki_node(state: RepoWikiState) -> RepoWikiState:
        map_text = _compact_repo_map_prompt(state["repo_map"])
        notes_text = json.dumps(state.get("trace_notes") or [], ensure_ascii=False, indent=2)[:7000]
        retry_note = ""
        prev_cite = state.get("citation_report") or {}
        if prev_cite.get("invalid"):
            bad_list = json.dumps(prev_cite["invalid"], ensure_ascii=False)
            retry_note = (
                f"\n\n【重要修正要求】上一稿存在以下不存在或越界的文件/行号引用，必须删除或修正为 repo-map.json 中的真实路径与有效行号：\n{bad_list}"
            )

        prompt = (
            "请基于以下「确定性静态骨架 repo-map.json」和「有界 ReAct 真实源码追踪笔记」，"
            "撰写一份通俗易懂、结构清晰的中文项目架构导读（DeepWiki 风格，Markdown 格式）。\n"
            "必须严格包含以下 5 个章节：\n"
            "## 一、项目一图看懂与核心定位（含 1 张简洁 ```mermaid flowchart TD``` 架构图）\n"
            "## 二、整体如何启动与运行（从入口到核心流程）\n"
            "## 三、核心模块职责、通信与数据流转（表格化说明）\n"
            "## 四、二次开发与新增功能修改指南（明确列出应修改哪些真实文件）\n"
            "## 五、本次体检联动与风险提示（严格引用原始体检结论，绝不篡改）\n\n"
            "强约束：所有代码文件路径与行号必须用反引号包裹（例如 `backend/main.py:L1-L40`），且必须真实存在于 repo-map.json 中；未核实细节请明示“待核查”。"
            f"{retry_note}\n\n"
            f"### 确定性体检结论\n- 仓库：{state['repo_url']}\n- 状态：{state['test_status']}（{state['test_message']}）\n\n"
            f"### repo-map.json\n{map_text}\n\n"
            f"### 真实源码追踪笔记\n{notes_text}"
        )
        try:
            res = _call_tools_llm(
                llm_strong,
                [
                    {"role": "system", "content": "你是严谨的中文技术文档与代码架构导读专家，严格基于真实源码证据写作，零编造。"},
                    {"role": "user", "content": prompt},
                ],
                None,
            )
            usage = _merge_usage(state.get("token_usage") or {}, res.usage)
            md = (res.text or "").strip()
            if not md:
                raise LLMError("EMPTY_WIKI", "模型返回空导读")
            return {"wiki_markdown": md, "token_usage": usage, "wiki_status": "ready", "wiki_error": ""}
        except (LLMError, Exception) as exc:  # noqa: BLE001
            fallback = _deterministic_fallback_wiki(
                state["repo_url"],
                state.get("project_name") or "",
                state.get("test_status") or "",
                state.get("test_message") or "",
                state["repo_map"],
                f"模型导读生成失败（{type(exc).__name__}），已降级为静态骨架导读",
            )
            return {"wiki_markdown": fallback, "wiki_status": "degraded", "wiki_error": str(exc)[:200]}

    def citation_verify_node(state: RepoWikiState) -> RepoWikiState:
        md = state.get("wiki_markdown") or ""
        report = verify_wiki_citations(md, state["repo_map"])
        retries = int(state.get("verify_retries") or 0)
        if not report["passed"] and retries >= 1:
            # 超过重试上限时，在文末透明披露未核实引用，绝不隐瞒
            bad_lines = "\n".join(
                f"- {item['citation']}：{item['reason']}（待人工核查）"
                for item in report["invalid"][:10]
            )
            md = md.rstrip() + "\n\n---\n### 引用自动核验说明\n以下路径未能与静态骨架精确匹配，请以仓库实际文件为准：\n" + bad_lines + "\n"
        return {"wiki_markdown": md, "citation_report": report, "verify_retries": retries + (0 if report["passed"] else 1)}

    def route_after_trace_agent(state: RepoWikiState) -> str:
        if state.get("pending_calls") and int(state.get("trace_steps") or 0) < trace_limit:
            return "trace_tools_node"
        return "write_wiki_node"

    def route_after_trace_tools(state: RepoWikiState) -> str:
        if int(state.get("trace_steps") or 0) >= trace_limit:
            return "write_wiki_node"
        return "trace_agent_node"

    def route_after_verify(state: RepoWikiState) -> str:
        report = state.get("citation_report") or {}
        if not report.get("passed") and int(state.get("verify_retries") or 0) <= 1 and state.get("wiki_status") == "ready":
            return "write_wiki_node"
        return END

    builder = StateGraph(RepoWikiState)
    builder.add_node("init_trace_node", init_trace_node)
    builder.add_node("trace_agent_node", trace_agent_node)
    builder.add_node("trace_tools_node", trace_tools_node)
    builder.add_node("write_wiki_node", write_wiki_node)
    builder.add_node("citation_verify_node", citation_verify_node)

    builder.add_edge(START, "init_trace_node")
    builder.add_edge("init_trace_node", "trace_agent_node")
    builder.add_conditional_edges(
        "trace_agent_node",
        route_after_trace_agent,
        {"trace_tools_node": "trace_tools_node", "write_wiki_node": "write_wiki_node"},
    )
    builder.add_conditional_edges(
        "trace_tools_node",
        route_after_trace_tools,
        {"trace_agent_node": "trace_agent_node", "write_wiki_node": "write_wiki_node"},
    )
    builder.add_edge("write_wiki_node", "citation_verify_node")
    builder.add_conditional_edges(
        "citation_verify_node",
        route_after_verify,
        {"write_wiki_node": "write_wiki_node", END: END},
    )

    graph = builder.compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": thread_id or f"wiki-{hashlib.sha256(repo_url.encode()).hexdigest()[:10]}"}}
    final_state = graph.invoke(
        {
            "repo_url": repo_url,
            "project_name": project_name,
            "test_status": test_status,
            "test_message": test_message,
            "repo_map": repo_map,
        },
        config=config,
    )
    return {
        "wiki_markdown": final_state.get("wiki_markdown") or "",
        "citation_report": final_state.get("citation_report") or {},
        "wiki_status": final_state.get("wiki_status") or "ready",
        "wiki_error": final_state.get("wiki_error") or "",
        "trace_steps": int(final_state.get("trace_steps") or 0),
        "token_usage": final_state.get("token_usage") or {},
    }
