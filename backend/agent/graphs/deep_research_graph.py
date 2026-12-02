"""文件职责：有界 Deep Research LangGraph 状态图（研究规划 + 可选人工确认 → Send 并行安全抓取 → 证据与缺口评估 → 观点级引用报告）。"""

from __future__ import annotations

import hashlib
import json
import operator
import re
from typing import Annotated, Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from backend.config import settings
from backend.llm import ChatResult, LLMClient, LLMError
from backend.validation import ValidationFailure, validate_public_url
from backend.web_search import SearchProvider, default_search_provider


class DeepResearchState(TypedDict, total=False):
    research_goal: str
    seed_urls: list[str]
    confirm_plan: bool
    max_hops: int
    max_sources: int
    sub_questions: list[str]
    round_no: int
    pending_urls: list[dict[str, Any]]
    visited_urls: list[str]
    fetched_sources: Annotated[list[dict[str, Any]], operator.add]
    evidence_summary: str
    gaps: list[str]
    report_markdown: str
    citation_audit: dict[str, Any]
    degraded: bool
    error: str
    token_usage: dict[str, int]


class FetchTaskState(TypedDict):
    url: str
    hop: int
    research_goal: str
    sub_questions: list[str]


def _merge_usage(acc: dict[str, int], delta: dict[str, int]) -> dict[str, int]:
    out = dict(acc)
    for k in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens"):
        v = delta.get(k)
        if isinstance(v, int):
            out[k] = out.get(k, 0) + v
    return out


def _safe_public_urls(urls: list[str], *, limit: int) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for raw in urls:
        u = str(raw or "").strip()
        if not u:
            continue
        try:
            safe = validate_public_url(u)
        except ValidationFailure:
            continue
        if safe not in seen:
            seen.add(safe)
            out.append(safe)
        if len(out) >= limit:
            break
    return out


def _audit_report_citations(report_markdown: str, source_count: int) -> dict[str, Any]:
    refs = sorted({int(m) for m in re.findall(r"\[(\d{1,2})\]", report_markdown or "")})
    valid = [r for r in refs if 1 <= r <= source_count]
    invalid = [r for r in refs if r < 1 or r > source_count]
    return {
        "source_count": source_count,
        "cited_indices": valid,
        "invalid_indices": invalid,
        "passed": len(invalid) == 0,
    }


def build_deep_research_graph(
    *,
    fetch_url_fn: Callable[[str], dict[str, Any]],
    strong_llm: LLMClient | None = None,
    fast_llm: LLMClient | None = None,
    search_provider: SearchProvider | None = None,
    checkpointer=None,
):
    """构建支持可选 interrupt() 计划确认与 Send API 并行安全抓取的有界 Deep Research 状态图。"""
    llm_strong = strong_llm
    llm_fast = fast_llm or strong_llm
    llm_ready = bool(llm_strong is not None and getattr(llm_strong, "available", lambda: False)())
    search_cli = search_provider or default_search_provider

    def _call_llm(client: LLMClient, msgs: list[dict[str, Any]], max_tokens: int = 1600) -> ChatResult:
        if hasattr(client, "chat_with_tools"):
            return client.chat_with_tools(msgs, tools=None, max_tokens=max_tokens, timeout=90)
        return client.chat(msgs, max_tokens=max_tokens, timeout=90)

    def plan_research_node(state: DeepResearchState) -> DeepResearchState:
        goal = str(state.get("research_goal") or "").strip()
        sub_qs: list[str] = []
        usage = dict(state.get("token_usage") or {})

        if llm_ready and llm_fast is not None:
            try:
                res = _call_llm(
                    llm_fast,
                    [
                        {
                            "role": "system",
                            "content": "请将研究主题拆解为 3-4 个具体、可查证的中文子问题，返回 JSON：{\"sub_questions\": [\"...\", ...]}。",
                        },
                        {"role": "user", "content": f"研究目标：{goal}"},
                    ],
                    max_tokens=400,
                )
                usage = _merge_usage(usage, res.usage)
                m = re.search(r"\{.*\}", res.text or "", re.S)
                if m:
                    parsed = json.loads(m.group(0))
                    raw_qs = parsed.get("sub_questions")
                    if isinstance(raw_qs, list):
                        sub_qs = [str(x).strip() for x in raw_qs if str(x).strip()][:4]
            except Exception:  # noqa: BLE001
                sub_qs = []

        if not sub_qs:
            sub_qs = [
                f"核心概念与背景：{goal}",
                f"关键事实、数据或方案对比：{goal}",
                f"主要局限、争议或待核实缺口：{goal}",
            ]

        return {"sub_questions": sub_qs, "round_no": 1, "visited_urls": [], "token_usage": usage}

    def confirm_plan_node(state: DeepResearchState) -> DeepResearchState:
        """独立的人机协同确认节点：恢复执行时绝不重复调用规划 LLM 浪费 Token。"""
        if not state.get("confirm_plan"):
            return {}
        sub_qs = list(state.get("sub_questions") or [])
        decision = interrupt(
            {
                "type": "confirm_research_plan",
                "research_goal": str(state.get("research_goal") or ""),
                "sub_questions": sub_qs,
                "message": "请确认或调整本次深度研究的子问题提纲后继续执行。",
            }
        )
        if isinstance(decision, dict) and isinstance(decision.get("sub_questions"), list):
            edited = [str(x).strip() for x in decision["sub_questions"] if str(x).strip()][:5]
            if edited:
                return {"sub_questions": edited}
        return {}

    def discover_sources_node(state: DeepResearchState) -> DeepResearchState:
        max_sources = max(1, min(settings.DEEP_RESEARCH_MAX_SOURCES, int(state.get("max_sources") or settings.DEEP_RESEARCH_MAX_SOURCES)))
        visited = set(state.get("visited_urls") or [])
        round_no = int(state.get("round_no") or 1)
        candidates: list[dict[str, Any]] = []

        if round_no == 1:
            safe_seeds = _safe_public_urls(list(state.get("seed_urls") or []), limit=max_sources)
            for u in safe_seeds:
                if u not in visited:
                    candidates.append({"url": u, "hop": 0})
                    visited.add(u)

            # 若配置了可插拔搜索源且仍有配额，自动补充候选来源（全量过 url_guard）
            if search_cli.available() and len(candidates) < max_sources:
                queries = [str(state.get("research_goal") or "")] + list(state.get("sub_questions") or [])[:2]
                for q in queries:
                    if len(candidates) >= max_sources:
                        break
                    for item in search_cli.search(q, max_results=4):
                        if item.url not in visited and len(candidates) < max_sources:
                            candidates.append({"url": item.url, "hop": 1})
                            visited.add(item.url)
        else:
            # 第 2 轮（受控有界拓展，严格 ≤ max_hops 且总来源 ≤ max_sources）
            max_hops = max(0, min(settings.DEEP_RESEARCH_MAX_HOPS, int(state.get("max_hops") or settings.DEEP_RESEARCH_MAX_HOPS)))
            remaining = max(0, max_sources - len(state.get("fetched_sources") or []))
            if remaining > 0 and max_hops >= 1:
                next_urls: list[str] = []
                for src in state.get("fetched_sources") or []:
                    if int(src.get("hop") or 0) < max_hops:
                        next_urls.extend(src.get("candidate_links") or [])
                for u in _safe_public_urls(next_urls, limit=remaining + 4):
                    if u not in visited and len(candidates) < remaining:
                        candidates.append({"url": u, "hop": round_no - 1})
                        visited.add(u)

        return {"pending_urls": candidates, "visited_urls": sorted(visited)}

    def fanout_fetch_edges(state: DeepResearchState):
        pending = list(state.get("pending_urls") or [])
        if not pending:
            return "evaluate_gaps_node"
        return [
            Send(
                "fetch_single_source_node",
                {
                    "url": item["url"],
                    "hop": int(item.get("hop") or 0),
                    "research_goal": str(state.get("research_goal") or ""),
                    "sub_questions": list(state.get("sub_questions") or []),
                },
            )
            for item in pending
        ]

    def fetch_single_source_node(task: FetchTaskState) -> dict[str, Any]:
        url = task["url"]
        try:
            safe_url = validate_public_url(url)
        except ValidationFailure as exc:
            return {
                "fetched_sources": [
                    {"url": url, "hop": task["hop"], "ok": False, "error": f"SSRF_BLOCKED: {exc}", "title": url, "markdown": "", "excerpt": "", "candidate_links": []}
                ]
            }
        try:
            fetched = fetch_url_fn(safe_url) or {}
            title = str(fetched.get("title") or safe_url)[:160]
            md = str(fetched.get("markdown") or "")[: settings.DEEP_RESEARCH_SOURCE_MAX_CHARS]
            cand_links = _safe_public_urls(list(fetched.get("links") or []), limit=8)
            excerpt = re.sub(r"\s+", " ", md).strip()[:500]
            body_check = re.sub(r"(?i)\b(?:title|content|url\s*source)\s*[:：]", "", excerpt).strip()
            has_body = len(re.sub(r"\s+", "", body_check)) >= 12
            err_msg = str(fetched.get("error") or "")
            if not has_body and not err_msg:
                err_msg = "页面未提取到有效正文（可能存在登录墙、反爬或脚本未渲染）"
            return {
                "fetched_sources": [
                    {
                        "url": safe_url,
                        "hop": task["hop"],
                        "ok": has_body,
                        "error": err_msg if not has_body else "",
                        "title": title,
                        "markdown": md if has_body else "",
                        "excerpt": excerpt if has_body else "",
                        "candidate_links": cand_links,
                    }
                ]
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "fetched_sources": [
                    {"url": safe_url, "hop": task["hop"], "ok": False, "error": str(exc)[:200], "title": safe_url, "markdown": "", "excerpt": "", "candidate_links": []}
                ]
            }

    def evaluate_gaps_node(state: DeepResearchState) -> DeepResearchState:
        sources = [s for s in (state.get("fetched_sources") or []) if s.get("ok")]
        max_sources = max(1, min(settings.DEEP_RESEARCH_MAX_SOURCES, int(state.get("max_sources") or settings.DEEP_RESEARCH_MAX_SOURCES)))
        round_no = int(state.get("round_no") or 1)
        gaps: list[str] = []
        if not sources:
            gaps.append("未成功获取到任何可解析的公网来源正文")
        elif len(sources) < 2 and round_no == 1 and len(sources) < max_sources:
            gaps.append("有效来源数量偏少（<2 篇），建议沿候选链接开展 1 轮有界拓展交叉验证")
        return {"gaps": gaps, "round_no": round_no + 1, "pending_urls": []}

    def route_after_gaps(state: DeepResearchState) -> str:
        round_no = int(state.get("round_no") or 2)
        max_hops = max(0, min(settings.DEEP_RESEARCH_MAX_HOPS, int(state.get("max_hops") or settings.DEEP_RESEARCH_MAX_HOPS)))
        max_sources = max(1, min(settings.DEEP_RESEARCH_MAX_SOURCES, int(state.get("max_sources") or settings.DEEP_RESEARCH_MAX_SOURCES)))
        sources = [s for s in (state.get("fetched_sources") or []) if s.get("ok")]
        has_links = any(s.get("candidate_links") for s in sources)
        # 严格软预算：最多 2 轮采集，且不能超过 max_sources 和 max_hops
        if round_no <= 2 and max_hops >= 1 and len(sources) < max_sources and has_links and state.get("gaps"):
            return "discover_sources_node"
        return "synthesize_report_node"

    def synthesize_report_node(state: DeepResearchState) -> DeepResearchState:
        goal = str(state.get("research_goal") or "")
        sub_qs = list(state.get("sub_questions") or [])
        all_sources = list(state.get("fetched_sources") or [])
        valid_sources = [s for s in all_sources if s.get("ok")]
        failed_sources = [s for s in all_sources if not s.get("ok")]
        usage = dict(state.get("token_usage") or {})

        def _failed_section() -> list[str]:
            if not failed_sources:
                return []
            rows = [
                "",
                "## 采集失败或被拦截来源明细",
                "",
                "| 来源地址 | 失败原因 |",
                "| --- | --- |",
            ]
            for fs in failed_sources[:8]:
                reason = str(fs.get("error") or "正文为空或无法访问").replace("|", " ").replace("\n", " ")[:140]
                rows.append(f"| {fs.get('url', '')} | {reason} |")
            return rows

        if not valid_sources:
            lines = [
                f"# 深度研究报告：{goal}",
                "",
                "> 诊断提示：本次研究未能成功提取到任何有效公网来源正文，请检查下方逐条失败原因。",
                "",
                "## 核心结论摘要",
                "本次研究未能成功采集到有效公网来源正文，无法给出已核实结论。",
                *_failed_section(),
                "",
                "## 信息缺口与排查建议",
                "- 若目标站点存在登录墙或强反爬（如部分博客/社区需登录），建议更换可公开访问的技术文档或官方页面链接；",
                "- 若希望不填网址直接按研究目标自动搜索公网网页，请在 `.env` 中配置 `SEARCH_PROVIDER`（`tavily` / `serper` / `brave`）及 `SEARCH_API_KEY`。",
                "",
            ]
            err_detail = "; ".join(
                f"{fs.get('url')}: {fs.get('error') or '正文为空'}" for fs in failed_sources[:3]
            ) or "NO_VALID_SOURCES"
            return {"report_markdown": "\n".join(lines), "degraded": True, "error": err_detail[:240]}

        if not llm_ready or llm_strong is None:
            lines = [
                f"# 深度研究报告（自动汇总版）：{goal}",
                "",
                "> 说明：当前未配置大模型密钥（`LLM_API_KEY` / `AGENT_LLM_API_KEY`），已按确定性来源摘要输出研究底稿。",
                "",
                "## 一、研究子问题",
                *[f"- {q}" for q in sub_qs],
                "",
                "## 二、已采集来源摘要",
                *[f"- [{idx}] **{s['title']}**（{s['url']}）：{s['excerpt'][:240]}" for idx, s in enumerate(valid_sources, start=1)],
                *_failed_section(),
                "",
                "## 三、信息缺口与说明",
                "- 未配置大模型综合分析，请查阅上方各来源原文后自行归纳。",
                "",
            ]
            return {"report_markdown": "\n".join(lines), "degraded": True, "error": "LLM_NOT_CONFIGURED"}

        source_blocks = []
        for idx, s in enumerate(valid_sources, start=1):
            source_blocks.append(f"[{idx}] 标题：{s['title']}\nURL：{s['url']}\n正文节选：\n{s['markdown'][:2200]}")

        prompt = (
            "请基于以下经过安全校验的多源证据，撰写一份专业、易懂、可溯源的中文深度研究报告（Markdown）。\n"
            "必须严格包含以下结构：\n"
            "## 一、核心结论摘要（3-5 句结论先行）\n"
            "## 二、分主题研究分析（围绕研究子问题分节展开，关键观点后必须标注来源编号如 [1] 或 [1][2]）\n"
            "## 三、多源观点对比与分歧点\n"
            "## 四、信息缺口与未核实项（如实披露当前资料未能回答的部分，严禁编造）\n"
            "## 五、参考文献清单（列出 [1]..[N] 标题与 URL）\n\n"
            f"研究目标：{goal}\n"
            f"研究子问题：\n" + "\n".join(f"- {q}" for q in sub_qs) + "\n\n"
            "已采集来源：\n" + "\n\n---\n\n".join(source_blocks)
        )
        try:
            res = _call_llm(
                llm_strong,
                [
                    {"role": "system", "content": "你是严谨的行业与技术研究分析师，严格基于给定来源写作，每条事实结论必须带 [编号] 观点级引用。"},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=2200,
            )
            usage = _merge_usage(usage, res.usage)
            md = (res.text or "").strip()
            if not md:
                raise LLMError("EMPTY_REPORT", "研究报告为空")
            if failed_sources:
                md = md.rstrip() + "\n" + "\n".join(_failed_section()) + "\n"
            return {"report_markdown": md, "degraded": False, "error": "", "token_usage": usage}
        except Exception as exc:  # noqa: BLE001
            err_code = getattr(exc, "code", None) or type(exc).__name__
            err_msg = str(getattr(exc, "message", None) or exc).strip()[:240]
            lines = [
                f"# 深度研究报告（降级摘要）：{goal}",
                "",
                f"> 模型综合失败（`{err_code}`）：{err_msg}。以下为已采集来源摘要。",
                "",
                "## 已采集有效来源",
                *[f"- [{idx}] **{s['title']}**（{s['url']}）：{s['excerpt'][:240]}" for idx, s in enumerate(valid_sources, start=1)],
                *_failed_section(),
            ]
            return {
                "report_markdown": "\n".join(lines),
                "degraded": True,
                "error": f"{err_code}: {err_msg}"[:240],
                "token_usage": usage,
            }

    def cite_verify_node(state: DeepResearchState) -> DeepResearchState:
        valid_sources = [s for s in (state.get("fetched_sources") or []) if s.get("ok")]
        md = state.get("report_markdown") or ""
        audit = _audit_report_citations(md, len(valid_sources))
        if not audit["passed"]:
            md = md.rstrip() + f"\n\n> 引用核验提示：文中出现超出当前来源范围（1–{len(valid_sources)}）的编号 {audit['invalid_indices']}，请以参考文献清单为准。\n"
        return {"report_markdown": md, "citation_audit": audit}

    builder = StateGraph(DeepResearchState)
    builder.add_node("plan_research_node", plan_research_node)
    builder.add_node("confirm_plan_node", confirm_plan_node)
    builder.add_node("discover_sources_node", discover_sources_node)
    builder.add_node("fetch_single_source_node", fetch_single_source_node)
    builder.add_node("evaluate_gaps_node", evaluate_gaps_node)
    builder.add_node("synthesize_report_node", synthesize_report_node)
    builder.add_node("cite_verify_node", cite_verify_node)

    builder.add_edge(START, "plan_research_node")
    builder.add_edge("plan_research_node", "confirm_plan_node")
    builder.add_edge("confirm_plan_node", "discover_sources_node")
    builder.add_conditional_edges("discover_sources_node", fanout_fetch_edges, ["fetch_single_source_node", "evaluate_gaps_node"])
    builder.add_edge("fetch_single_source_node", "evaluate_gaps_node")
    builder.add_conditional_edges(
        "evaluate_gaps_node",
        route_after_gaps,
        {"discover_sources_node": "discover_sources_node", "synthesize_report_node": "synthesize_report_node"},
    )
    builder.add_edge("synthesize_report_node", "cite_verify_node")
    builder.add_edge("cite_verify_node", END)

    return builder.compile(checkpointer=checkpointer)


def run_deep_research_graph(
    *,
    research_goal: str,
    seed_urls: list[str],
    fetch_url_fn: Callable[[str], dict[str, Any]],
    strong_llm: LLMClient | None = None,
    fast_llm: LLMClient | None = None,
    search_provider: SearchProvider | None = None,
    max_hops: int | None = None,
    max_sources: int | None = None,
    confirm_plan: bool = False,
    checkpointer=None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """一键运行有界 Deep Research 状态图，返回报告、来源清单、引用核验与子问题结果。"""
    graph = build_deep_research_graph(
        fetch_url_fn=fetch_url_fn,
        strong_llm=strong_llm,
        fast_llm=fast_llm,
        search_provider=search_provider,
        checkpointer=checkpointer,
    )
    tid = thread_id or f"research-{hashlib.sha256(research_goal.encode('utf-8')).hexdigest()[:10]}"
    final_state = graph.invoke(
        {
            "research_goal": research_goal,
            "seed_urls": seed_urls,
            "confirm_plan": confirm_plan,
            "max_hops": max_hops if max_hops is not None else settings.DEEP_RESEARCH_MAX_HOPS,
            "max_sources": max_sources if max_sources is not None else settings.DEEP_RESEARCH_MAX_SOURCES,
            "fetched_sources": [],
        },
        config={"configurable": {"thread_id": tid}},
    )
    sources = [s for s in (final_state.get("fetched_sources") or []) if s.get("ok")]
    return {
        "thread_id": tid,
        "sub_questions": final_state.get("sub_questions") or [],
        "sources": sources,
        "all_attempted_sources": final_state.get("fetched_sources") or [],
        "report_markdown": final_state.get("report_markdown") or "",
        "citation_audit": final_state.get("citation_audit") or {},
        "gaps": final_state.get("gaps") or [],
        "degraded": bool(final_state.get("degraded")),
        "error": str(final_state.get("error") or ""),
        "token_usage": final_state.get("token_usage") or {},
    }
