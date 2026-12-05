"""文件职责：有界 Deep Research LangGraph 状态图（研究规划 + 可选人工确认 → Send 并行安全抓取 → 证据与缺口评估 → 观点级引用报告）。"""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor
import json
import operator
import re
from typing import Annotated, Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send, interrupt

from backend.config import settings
from backend.llm import ChatResult, LLMClient, LLMError
from backend.validation import ValidationFailure, validate_public_url
from backend.web_search import SearchProvider, default_search_provider, is_low_value_search_url


class DeepResearchState(TypedDict, total=False):
    research_goal: str
    seed_urls: list[str]
    confirm_plan: bool
    max_hops: int
    max_sources: int
    sub_questions: list[str]
    search_queries: list[str]
    focus_terms: list[str]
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
    focus_terms: list[str]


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


def _unwrap_markdown_fence(text: str) -> str:
    """剥离模型误包在整篇深度研究报告外层的 ```markdown ... ``` 围栏，避免前端整篇按代码块渲染。"""
    s = (text or "").strip()
    if not s:
        return ""
    m_open = re.match(r"^```(?:markdown|md)?[ \t]*\r?\n", s, re.I)
    if m_open:
        inner = s[m_open.end():]
        m_close = re.search(r"\r?\n```[ \t]*$", inner)
        if m_close:
            candidate = inner[:m_close.start()].strip()
            if re.search(r"(?m)^#{1,3}\s+", candidate) or len(candidate) >= 120:
                return candidate
        elif re.match(r"^```(?:markdown|md)[ \t]*\r?\n", s, re.I):
            return inner.strip()
    return s


_BLOCKED_TITLE_MARKERS: tuple[str, ...] = (
    "安全验证",
    "请进行安全验证",
    "人机验证",
    "安全检查",
    "验证后继续",
    "访问受限",
    "登录 - 知乎",
    "知乎 - 有问题",
    "just a moment",
    "attention required",
    "access denied",
    "verify you are human",
    "checking your browser",
    "403 forbidden",
    "404 not found",
    "robot check",
)

_BLOCKED_BODY_MARKERS: tuple[str, ...] = (
    "系统监测到您的网络环境存在异常",
    "请完成安全验证",
    "请点击下方按钮进行验证",
    "扫码登录",
    "登录后查看全文",
    "请先登录后再",
    "checking if the site connection is secure",
    "enable javascript and cookies to continue",
    "please verify you are a human",
    "cf-browser-verification",
)


_TEMPLATE_PREFIX_RE = re.compile(
    r"^(?:深度研究|深研|核心概念与背景|关键事实、数据或方案对比|主要局限、争议或待核实缺口|研究目标)\s*[:：]\s*",
    re.I,
)
_EN_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "what", "how", "why",
    "when", "where", "which", "are", "was", "were", "can", "will", "should",
    "into", "about", "using", "use", "based", "best", "guide", "tutorial", "vs",
})
_ZH_SPLIT_RE = re.compile(
    r"(?:怎么做|怎么|如何|是什么|有哪些|为什么|什么|深度研究|深研|请问|帮我|一下|以及|或者|进行|通过|用于|关于|可以|需要|是否|问题|方法|方案|的|了|和|与|在|中|对|把|做|是|有)"
)


def _extract_topic_terms(text: str, *, limit: int = 12) -> list[str]:
    """从研究目标/子问题中提炼高信噪比中英文核心检索词（去模板前缀与口语停用词）。"""
    cleaned = _TEMPLATE_PREFIX_RE.sub("", (text or "").strip())
    if not cleaned:
        return []
    terms: list[str] = []
    seen: set[str] = set()

    def _push(tok: str) -> None:
        t = tok.strip()
        low = t.lower()
        if not t or low in seen or low in _EN_STOPWORDS:
            return
        if re.fullmatch(r"[a-z0-9_.\-]+", low) and len(low) < 2:
            return
        if len(t) < 2:
            return
        seen.add(low)
        terms.append(t)

    # 1) 保留英文/数字技术词（如 LLM, RAG, PyTorch, Transformer）
    for m in re.findall(r"[A-Za-z][A-Za-z0-9_+.\-]{1,24}", cleaned):
        _push(m)

    # 2) 提取中文核心词组：先按标点与口语虚词切分，过长片段按 2-4 字拆词以兼容中英文网页匹配
    for seg in re.split(r"[\s,，。、；;:：!?！？()（）【】\[\]\"'`+/\-—]+", cleaned):
        if not seg or not re.search(r"[\u4e00-\u9fff]", seg):
            continue
        for chunk in _ZH_SPLIT_RE.split(seg):
            zh = re.sub(r"[^\u4e00-\u9fff]", "", chunk)
            if len(zh) < 2:
                continue
            if len(zh) <= 5:
                _push(zh)
            else:
                _push(zh[:4])
                _push(zh[-4:])
                if len(zh) >= 6:
                    mid = len(zh) // 2
                    _push(zh[mid - 2 : mid + 2])
    return terms[:limit]


def _build_clean_search_queries(goal: str, sub_questions: list[str]) -> list[str]:
    """将自然语言长问句转化为 2–3 条紧凑、互补的搜索引擎查询词。"""
    goal_terms = _extract_topic_terms(goal, limit=8)
    queries: list[str] = []
    if goal_terms:
        queries.append(" ".join(goal_terms[:6]))
    elif goal.strip():
        queries.append(goal.strip()[:80])

    anchor = goal_terms[:2]
    for sq in (sub_questions or [])[:3]:
        sq_terms = [t for t in _extract_topic_terms(sq, limit=6) if t.lower() not in {a.lower() for a in anchor}]
        if sq_terms:
            q = " ".join([*anchor, *sq_terms[:3]])
            if q and q not in queries:
                queries.append(q)
        if len(queries) >= 3:
            break
    return queries or ([goal.strip()[:80]] if goal.strip() else [])


_BROAD_UMBRELLA_TERMS: set[str] = {
    "llm", "ai", "rag", "agent", "gpt", "nlp", "ml", "python", "github", "web",
    "大模型", "大语言模型", "人工智能", "深度学习", "机器学习", "深度研究",
}

_INTRO_TUTORIAL_TITLE_RE = re.compile(
    r"(?:什么是|一文搞清楚|一文看懂|基础知识|入门教程|入门指南|全栈学习路线|学习路线|概念简介|"
    r"what\s+is\s+|introduction\s+to\s+|beginner'?s?\s+guide|tutorial\s+for\s+beginners)",
    re.I,
)


def _is_beginner_definition_goal(goal: str) -> bool:
    return bool(re.search(r"(?:什么是|是什么|入门|科普|基础概念|what\s+is\b)", goal or "", re.I))


def _score_relevance(
    text: str,
    terms: list[str],
    *,
    title: str = "",
    url: str = "",
    goal: str = "",
) -> tuple[float, int]:
    """计算候选/正文与研究主题词的确定性相关性得分，返回 (加权分, 独立命中具体意图词数)。

    关键防线：
    - 宽泛伞词（如 LLM、大模型、AI）按 0.3x 降权，避免仅凭“LLM”就让入门科普文高分混入；
    - 当研究目标非入门定义类问题时，对「什么是 XXX / 入门教程 / 学习路线」类泛科普标题施加惩罚。
    """
    if not terms:
        return 1.0, 0
    low_title = (title or "").lower()
    low_url = (url or "").lower()
    low_body = (text or "").lower()
    score = 0.0
    matched_specific = 0
    matched_any = 0
    has_specific_terms = any(t.lower() not in _BROAD_UMBRELLA_TERMS for t in terms)

    for term in terms:
        t = term.lower()
        is_broad = t in _BROAD_UMBRELLA_TERMS
        weight = 0.3 if (is_broad and has_specific_terms) else 1.0
        is_ascii_short = bool(re.fullmatch(r"[a-z0-9]{2}", t))
        if is_ascii_short:
            pat = re.compile(rf"\b{re.escape(t)}\b")
            in_title = bool(pat.search(low_title))
            in_url = bool(pat.search(low_url))
            in_body = bool(pat.search(low_body))
        else:
            in_title = t in low_title
            in_url = t in low_url
            in_body = t in low_body
        if in_title or in_url or in_body:
            matched_any += 1
            if not is_broad:
                matched_specific += 1
        if in_title:
            score += 3.0 * weight
        if in_url:
            score += 1.5 * weight
        if in_body:
            score += 1.0 * weight

    # 存在具体意图词但一篇候选连 1 个具体意图词都没命中（仅命中 LLM/大模型 等泛词），直接判 0 分过滤
    if has_specific_terms and matched_specific == 0:
        return 0.0, 0

    # 对非入门类研究中的泛科普/学习路线标题进行明显降权
    if not _is_beginner_definition_goal(goal) and _INTRO_TUTORIAL_TITLE_RE.search(title or ""):
        if matched_specific < 2:
            return 0.0, matched_specific
        score = max(0.0, score - 4.0)

    return round(score, 2), (matched_specific if has_specific_terms else matched_any)


def _detect_blocked_or_shell_page(title: str, markdown: str) -> str:
    """识别安全验证页、登录墙或空壳正文，返回拦截原因（空字符串表示正文有效）。"""
    low_title = (title or "").strip().lower()
    raw_text = re.sub(r"\s+", " ", markdown or "").strip()
    low_body = raw_text.lower()
    body_check = re.sub(r"(?i)\b(?:title|content|url\s*source)\s*[:：]", "", raw_text).strip()
    compact_len = len(re.sub(r"\s+", "", body_check))
    if compact_len < 12:
        return "页面未提取到有效正文（可能存在登录墙、反爬或脚本未渲染）"
    if any(marker in low_title for marker in _BLOCKED_TITLE_MARKERS) and compact_len < 1500:
        return f"页面触发站点安全验证或登录墙（标题：{title[:40]}），已自动过滤"
    if compact_len < 1200 and any(marker in low_body for marker in _BLOCKED_BODY_MARKERS):
        return f"页面为登录墙或反爬验证壳页（标题：{title[:40]}），已自动过滤"
    return ""


def _describe_empty_llm_reason(res: ChatResult | None) -> str:
    if res is None:
        return "模型未返回响应"
    finish = str(getattr(res, "finish_reason", "") or "").strip().lower()
    raw = getattr(res, "raw", None)
    has_reasoning = False
    if isinstance(raw, dict):
        choices = raw.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            if isinstance(msg, dict):
                has_reasoning = bool(str(msg.get("reasoning_content") or msg.get("reasoning") or "").strip())
            if not finish:
                finish = str(choices[0].get("finish_reason") or "").strip().lower()
    if finish == "length" and has_reasoning:
        return "推理模型思考链耗尽输出预算（finish_reason=length）"
    if finish == "length":
        return "模型输出触及长度上限被截断（finish_reason=length）"
    if finish in {"content_filter", "safety", "recitation"}:
        return f"模型响应被安全策略拦截（finish_reason={finish}）"
    if finish:
        return f"研究报告为空（finish_reason={finish}）"
    return "研究报告为空（模型返回空正文）"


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

    def _call_llm(client: LLMClient, msgs: list[dict[str, Any]], max_tokens: int | None = None) -> ChatResult:
        out_tokens = max_tokens if max_tokens is not None else max(4096, int(getattr(settings, "AGENT_MAX_OUTPUT_TOKENS", 8192)))
        req_timeout = max(120, int(getattr(settings, "LLM_TIMEOUT_SECONDS", 240)))
        # 最终长报告生成（max_tokens 未显式限制）优先走带截断自愈续写的 chat_complete，避免报告中途腰斩
        if max_tokens is None and hasattr(client, "chat_complete"):
            try:
                return client.chat_complete(
                    msgs,
                    max_tokens=out_tokens,
                    timeout=req_timeout,
                    max_continuations=2,
                    continuation_tokens=1500,
                )
            except TypeError:
                return client.chat_complete(msgs, max_tokens=out_tokens)
        if hasattr(client, "chat_with_tools"):
            return client.chat_with_tools(msgs, tools=None, max_tokens=out_tokens, timeout=req_timeout)
        return client.chat(msgs, max_tokens=out_tokens, timeout=req_timeout)

    def plan_research_node(state: DeepResearchState) -> DeepResearchState:
        goal = str(state.get("research_goal") or "").strip()
        sub_qs: list[str] = []
        search_queries: list[str] = []
        focus_terms: list[str] = []
        usage = dict(state.get("token_usage") or {})

        if llm_ready and llm_fast is not None:
            try:
                res = _call_llm(
                    llm_fast,
                    [
                        {
                            "role": "system",
                            "content": (
                                "你是资深技术研究规划专家。请针对研究目标返回严格 JSON：\n"
                                "{\n"
                                '  "sub_questions": ["3-4 个具体、可查证的中文子问题"],\n'
                                '  "search_queries": ["4 条高信噪比搜索引擎查询词：2 条英文专业检索词 + 2 条中文精准检索词；每条 3-6 个核心词，必须包含具体机制/方法论，严禁只搜 LLM/大模型 等宽泛概念"],\n'
                                '  "focus_terms": ["6-10 个用于判断文章是否切题的具体中英文关键术语（不要填 LLM/AI/大模型 这类泛词）"]\n'
                                "}"
                            ),
                        },
                        {"role": "user", "content": f"研究目标：{goal}"},
                    ],
                    max_tokens=600,
                )
                usage = _merge_usage(usage, res.usage)
                m = re.search(r"\{.*\}", res.text or "", re.S)
                if m:
                    parsed = json.loads(m.group(0))
                    raw_qs = parsed.get("sub_questions")
                    if isinstance(raw_qs, list):
                        sub_qs = [str(x).strip() for x in raw_qs if str(x).strip()][:4]
                    raw_sq = parsed.get("search_queries")
                    if isinstance(raw_sq, list):
                        search_queries = [str(x).strip()[:90] for x in raw_sq if str(x).strip()][:4]
                    raw_ft = parsed.get("focus_terms")
                    if isinstance(raw_ft, list):
                        focus_terms = [
                            str(x).strip()
                            for x in raw_ft
                            if str(x).strip() and len(str(x).strip()) >= 2
                        ][:10]
            except Exception:  # noqa: BLE001
                sub_qs = []

        if not sub_qs:
            sub_qs = [
                f"核心概念与背景：{goal}",
                f"关键事实、数据或方案对比：{goal}",
                f"主要局限、争议或待核实缺口：{goal}",
            ]

        return {
            "sub_questions": sub_qs,
            "search_queries": search_queries,
            "focus_terms": focus_terms,
            "round_no": 1,
            "visited_urls": [],
            "token_usage": usage,
        }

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

        goal_text = str(state.get("research_goal") or "")
        sub_qs = list(state.get("sub_questions") or [])
        planned_queries = [str(q).strip() for q in (state.get("search_queries") or []) if str(q).strip()]
        planned_focus = [str(t).strip() for t in (state.get("focus_terms") or []) if str(t).strip()]
        topic_terms = list(dict.fromkeys([*planned_focus, *_extract_topic_terms(goal_text, limit=10)]))[:16]

        if round_no == 1:
            safe_seeds = _safe_public_urls(list(state.get("seed_urls") or []), limit=max_sources)
            for u in safe_seeds:
                if u not in visited:
                    candidates.append({"url": u, "hop": 0})
                    visited.add(u)

            # 只要已有种子未填满 max_sources 且允许外扩（无种子或 max_hops >= 1），
            # 无论是否配置商业搜索 API，都自动联网检索补充高相关来源（全量过 url_guard）
            max_hops = max(0, min(settings.DEEP_RESEARCH_MAX_HOPS, int(state.get("max_hops") if state.get("max_hops") is not None else settings.DEEP_RESEARCH_MAX_HOPS)))
            allow_expand = (not candidates) or (max_hops >= 1)
            use_api_search = allow_expand and search_cli.available() and len(candidates) < max_sources
            use_public_search = (
                allow_expand
                and (len(candidates) < max_sources)
                and (not use_api_search)
                and callable(getattr(search_cli, "search_public", None))
            )
            if use_api_search or use_public_search:
                queries = planned_queries[:4] if planned_queries else _build_clean_search_queries(goal_text, sub_qs)
                scored_pool: list[tuple[float, int, str]] = []
                pool_seen: set[str] = set(visited)

                def _run_search(q_str: str):
                    return (
                        search_cli.search(q_str, max_results=6)
                        if use_api_search
                        else search_cli.search_public(q_str, max_results=6)
                    )

                if len(queries) > 1:
                    with ThreadPoolExecutor(max_workers=min(4, len(queries))) as pool:
                        all_found = list(pool.map(_run_search, queries))
                else:
                    all_found = [_run_search(q) for q in queries]

                for found_items in all_found:
                    for item in found_items:
                        if not item.url or item.url in pool_seen or is_low_value_search_url(item.url):
                            continue
                        pool_seen.add(item.url)
                        score, matched = _score_relevance(
                            item.snippet,
                            topic_terms,
                            title=item.title,
                            url=item.url,
                            goal=goal_text,
                        )
                        # 有主题词时直接过滤完全无关或仅命中宽泛泛词（如 LLM 入门教程）的搜索结果
                        if topic_terms and score <= 0.0:
                            continue
                        scored_pool.append((score, matched, item.url))

                scored_pool.sort(key=lambda row: (row[0], row[1]), reverse=True)
                for _score, _matched, url in scored_pool:
                    if len(candidates) >= max_sources:
                        break
                    candidates.append({"url": url, "hop": 1})
                    visited.add(url)
        else:
            # 第 2 轮（受控有界拓展：站内高相关扩链 + 缺口定向补搜双轨，严格 ≤ max_hops 且有效来源 ≤ max_sources）
            max_hops = max(0, min(settings.DEEP_RESEARCH_MAX_HOPS, int(state.get("max_hops") if state.get("max_hops") is not None else settings.DEEP_RESEARCH_MAX_HOPS)))
            ok_count = sum(1 for s in (state.get("fetched_sources") or []) if s.get("ok"))
            remaining = max(0, max_sources - ok_count)
            if remaining > 0 and max_hops >= 1:
                next_urls: list[str] = []
                for src in state.get("fetched_sources") or []:
                    if src.get("ok") and int(src.get("hop") or 0) < max_hops:
                        next_urls.extend(src.get("candidate_links") or [])
                scored_links: list[tuple[float, str]] = []
                for u in _safe_public_urls(next_urls, limit=remaining * 4 + 8):
                    if u in visited or is_low_value_search_url(u):
                        continue
                    score, _ = _score_relevance("", topic_terms, url=u)
                    scored_links.append((score, u))
                scored_links.sort(key=lambda row: row[0], reverse=True)
                for _score, u in scored_links[:remaining]:
                    candidates.append({"url": u, "hop": round_no - 1})
                    visited.add(u)

                # 若站内扩链仍未补足缺口，使用子问题关键词开展 1 轮定向补搜
                if len(candidates) < remaining:
                    use_api_r2 = search_cli.available()
                    use_pub_r2 = (not use_api_r2) and callable(getattr(search_cli, "search_public", None))
                    if use_api_r2 or use_pub_r2:
                        r2_queries = _build_clean_search_queries(goal_text, sub_qs[1:] or sub_qs)[:2]
                        r2_pool: list[tuple[float, int, str]] = []
                        r2_seen: set[str] = set(visited)
                        for q_str in r2_queries:
                            items = (
                                search_cli.search(q_str, max_results=6)
                                if use_api_r2
                                else search_cli.search_public(q_str, max_results=6)
                            )
                            for item in items:
                                if not item.url or item.url in r2_seen or is_low_value_search_url(item.url):
                                    continue
                                r2_seen.add(item.url)
                                sc, mc = _score_relevance(
                                    item.snippet,
                                    topic_terms,
                                    title=item.title,
                                    url=item.url,
                                    goal=goal_text,
                                )
                                if topic_terms and sc <= 0.0:
                                    continue
                                r2_pool.append((sc, mc, item.url))
                        r2_pool.sort(key=lambda row: (row[0], row[1]), reverse=True)
                        for _sc, _mc, url in r2_pool:
                            if len(candidates) >= remaining:
                                break
                            candidates.append({"url": url, "hop": round_no - 1})
                            visited.add(url)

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
                    "focus_terms": list(state.get("focus_terms") or []),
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
            blocked_reason = _detect_blocked_or_shell_page(title, md)
            goal_str = str(task.get("research_goal") or "")
            topic_text = " ".join([goal_str, *(str(q) for q in (task.get("sub_questions") or []))])
            planned_focus = [str(t).strip() for t in (task.get("focus_terms") or []) if str(t).strip()]
            topic_terms = list(dict.fromkeys([*planned_focus, *_extract_topic_terms(topic_text, limit=14)]))[:18]
            rel_score, rel_matched = _score_relevance(md[:4000], topic_terms, title=title, url="", goal=goal_str)
            # 对非用户手动指定的自动发现来源（hop > 0）执行跑题拦截：标题与正文必须真正命中主题词，不能仅靠 URL 擦边
            off_topic_reason = ""
            if not blocked_reason and int(task.get("hop") or 0) > 0 and topic_terms:
                if rel_matched < 1 or rel_score < 1.0:
                    off_topic_reason = f"OFF_TOPIC: 页面内容与研究目标相关性不足（命中 {rel_matched}/{len(topic_terms)} 词），已自动过滤"
            has_body = not blocked_reason and not off_topic_reason
            err_msg = str(fetched.get("error") or "")
            if not has_body:
                err_msg = err_msg or blocked_reason or off_topic_reason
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
                        "candidate_links": cand_links if has_body else [],
                        "relevance_score": round(rel_score, 2),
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
        target_min = min(4, max_sources)
        if not sources:
            gaps.append("未成功获取到任何可解析的公网来源正文")
        elif len(sources) < target_min and round_no == 1:
            gaps.append(f"有效来源数量偏少（{len(sources)}/{target_min} 篇），将开展第 2 轮有界拓展与定向补搜")
        return {"gaps": gaps, "round_no": round_no + 1, "pending_urls": []}

    def route_after_gaps(state: DeepResearchState) -> str:
        round_no = int(state.get("round_no") or 2)
        max_hops = max(0, min(settings.DEEP_RESEARCH_MAX_HOPS, int(state.get("max_hops") if state.get("max_hops") is not None else settings.DEEP_RESEARCH_MAX_HOPS)))
        max_sources = max(1, min(settings.DEEP_RESEARCH_MAX_SOURCES, int(state.get("max_sources") or settings.DEEP_RESEARCH_MAX_SOURCES)))
        sources = [s for s in (state.get("fetched_sources") or []) if s.get("ok")]
        has_links = any(s.get("candidate_links") for s in sources)
        can_search = search_cli.available() or callable(getattr(search_cli, "search_public", None))
        # 严格软预算：最多 2 轮采集，且不能超过 max_sources 和 max_hops
        if round_no <= 2 and max_hops >= 1 and len(sources) < max_sources and (has_links or can_search) and state.get("gaps"):
            return "discover_sources_node"
        return "synthesize_report_node"

    def synthesize_report_node(state: DeepResearchState) -> DeepResearchState:
        goal = str(state.get("research_goal") or "")
        sub_qs = list(state.get("sub_questions") or [])
        all_sources = list(state.get("fetched_sources") or [])
        valid_sources = [s for s in all_sources if s.get("ok")]
        valid_sources.sort(
            key=lambda s: (int(s.get("hop") or 0) == 0, float(s.get("relevance_score") or 0.0)),
            reverse=True,
        )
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
            err_detail = "; ".join(
                f"{fs.get('url')}: {fs.get('error') or '正文为空'}" for fs in failed_sources[:3]
            ) or "NO_VALID_SOURCES"
            if llm_ready and llm_strong is not None:
                fallback_prompt = (
                    "本次深度研究未能从外部公网抓取到有效网页正文（可能是无种子网址且当前网络受限，或目标站点存在登录墙/反爬）。\n"
                    "请基于通用专业知识，围绕以下研究目标与子问题，撰写一份结构清晰、严谨务实的中文 Markdown 研究报告：\n"
                    "- 严禁虚构具体网页 URL 或编造 [1][2] 网页引用编号；\n"
                    "- 按以下结构输出：\n"
                    "  ## 一、核心结论摘要\n"
                    "  ## 二、分主题深度分析（逐条覆盖研究子问题，给出可落地的工程方法与判断依据）\n"
                    "  ## 三、方案权衡与实践建议\n"
                    "  ## 四、需结合一手来源复核的关键点\n\n"
                    f"研究目标：{goal}\n"
                    "研究子问题：\n" + "\n".join(f"- {q}" for q in sub_qs)
                )
                fallback_msgs = [
                    {"role": "system", "content": "你是严谨的中文技术研究顾问，诚实区分模型通用知识与实时一手证据，绝不编造外部链接或引用。直接输出纯 Markdown 正文，不要包在 ```markdown 代码块中。"},
                    {"role": "user", "content": fallback_prompt},
                ]
                body = ""
                for candidate_client in (llm_strong, *( [llm_fast] if (llm_fast is not None and llm_fast is not llm_strong) else [] )):
                    try:
                        res = _call_llm(candidate_client, fallback_msgs)
                        usage = _merge_usage(usage, res.usage)
                        body = _unwrap_markdown_fence(res.text or "")
                        if body:
                            break
                    except Exception:  # noqa: BLE001
                        continue
                if body:
                    banner = (
                        f"# 深度研究报告：{goal}\n\n"
                        "> [!WARNING]\n"
                        "> **联网降级说明**：本次未能提取到可访问的公网来源正文（未提供种子链接且公网检索受限，或目标站点被拦截），"
                        "以下报告基于大模型通用知识整理；如需严格一手来源溯源，请补充公开可访问的种子 URL 或配置 `SEARCH_PROVIDER`（Tavily/Serper/Brave）。\n\n"
                    )
                    if body.lstrip().startswith("# "):
                        body = "\n".join(body.splitlines()[1:]).lstrip()
                    tail = "\n".join(_failed_section())
                    full_md = banner + body + ("\n" + tail if tail else "") + "\n"
                    return {
                        "report_markdown": full_md,
                        "citation_audit": {"source_count": 0, "cited_indices": [], "invalid_indices": [], "passed": True},
                        "degraded": True,
                        "error": f"未获取到可访问公网来源（已基于模型知识生成降级报告）：{err_detail[:180]}",
                        "token_usage": usage,
                    }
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
                "- 若希望提升免种子检索质量，可在 `.env` 中配置 `SEARCH_PROVIDER`（`tavily` / `serper` / `brave`）及 `SEARCH_API_KEY`。",
                "",
            ]
            return {"report_markdown": "\n".join(lines), "degraded": True, "error": err_detail[:240], "token_usage": usage}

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
        concise_blocks = []
        for idx, s in enumerate(valid_sources, start=1):
            source_blocks.append(f"[{idx}] 标题：{s['title']}\nURL：{s['url']}\n正文节选：\n{s['markdown'][:1500]}")
            concise_blocks.append(f"[{idx}] {s['title']} ({s['url']})\n{s['markdown'][:900]}")

        src_count = len(valid_sources)
        prompt = (
            "请基于以下多源证据，撰写一份**精炼、好读、结构清晰、可直接扫读**的中文深度研究报告（纯 Markdown 正文）。\n"
            "排版与篇幅硬性规范：\n"
            "1) **拒绝大段文字堆砌**：全文控制在 **900–1600 字**；任意自然段不得超过 2–3 句话（≤110 字），优先使用「`- **加粗关键词**：一句话结论 [编号]`」短要点列表和精炼表格；\n"
            "2) **直接输出纯 Markdown 正文**：严禁把整篇报告包裹在 ```markdown ... ``` 代码块中；\n"
            f"3) **严格引用边界**：当前共有 {src_count} 篇有效来源，合法编号仅限 [1]–[{src_count}]，严禁出现大于 {src_count} 的编号或编造来源；\n"
            "4) **必须严格按以下 5 节精简排布**：\n"
            "   - 开头用引用块 `> **核心结论**：...` 一句话给出总判断；\n"
            "   - `## 一、核心要点`：仅 3–4 条短要点（每条 1 句话，结论先行）；\n"
            "   - `## 二、分主题精析`：按子问题分 `###` 小节，每节仅写 1 句导语 + 2–3 条短要点（严禁长篇背景铺陈）；\n"
            "   - `## 三、方案对比与关键分歧`：用 **1 张精炼 Markdown 表格（≤4 列、≤5 行）**汇总核心对比或分歧点，表格下方最多补 1–2 条短评；\n"
            "   - `## 四、信息缺口与建议`：仅列 3–4 条最关键的缺口或落地建议（每条 1 句话，不凑数）；\n"
            f"   - `## 五、参考文献`：紧凑列出 `- [1] [标题](URL)` 至 `[{src_count}]`，严禁把裸 URL 单独换行堆砌。\n\n"
            f"研究目标：{goal}\n"
            f"研究子问题：\n" + "\n".join(f"- {q}" for q in sub_qs) + "\n\n"
            "已采集来源：\n" + "\n\n---\n\n".join(source_blocks)
        )
        concise_prompt = (
            f"请直接输出精炼的中文 Markdown 深度研究报告（900–1400 字，严禁大段堆砌与 ```markdown 外层围栏；引用编号仅限 [1]–[{src_count}]），包含：\n"
            "> **核心结论**：一句话总览\n"
            "## 一、核心要点（3–4 条短要点）\n"
            "## 二、分主题精析（每节 2–3 条短要点）\n"
            "## 三、方案对比与分歧（1 张 ≤4 列对比表）\n"
            "## 四、信息缺口与建议（3 条短要点）\n"
            f"## 五、参考文献（`- [1] [标题](URL)` 到 `[{src_count}]`）\n\n"
            f"研究目标：{goal}\n"
            "子问题：" + "；".join(sub_qs) + "\n\n"
            "来源资料：\n" + "\n\n".join(concise_blocks)
        )
        sys_msg = {
            "role": "system",
            "content": (
                f"你是擅长高信息密度、精炼排版的中文技术研究编辑。严格基于给定的 {src_count} 篇来源写作，"
                f"使用短要点与表格呈现，拒绝冗长段落堆砌，关键事实带 [1]–[{src_count}] 引用，直接输出纯 Markdown。"
            ),
        }
        md = ""
        first_err: Exception | None = None
        last_res: ChatResult | None = None
        try:
            res = _call_llm(llm_strong, [sys_msg, {"role": "user", "content": prompt}])
            last_res = res
            usage = _merge_usage(usage, res.usage)
            md = _unwrap_markdown_fence(res.text or "")
        except Exception as exc:  # noqa: BLE001
            first_err = exc

        if not md and getattr(first_err, "code", None) != "LLM_NOT_CONFIGURED":
            recovery_client = (
                llm_fast
                if (llm_fast is not None and llm_fast is not llm_strong and getattr(llm_fast, "available", lambda: True)())
                else llm_strong
            )
            err_lower = str(first_err or "").lower()
            is_content_filter = any(
                k in err_lower
                for k in ("inappropriate", "data_inspection_failed", "content_filter", "content_policy", "sensitive")
            )
            if is_content_filter:
                # 第三方公网正文触发模型服务商内容安全过滤时，剔除外部网页原文，仅基于研究目标与来源元数据合规合成
                meta_only_lines = [f"- [{idx}] {s['title']} ({s['url']})" for idx, s in enumerate(valid_sources, start=1)]
                safe_prompt = (
                    f"请基于研究目标与以下已采集来源清单，撰写一份精炼的中文 Markdown 研究报告（900–1400 字，直接输出纯 Markdown）。\n"
                    f"注意：部分第三方公网网页原文触发了内容安全过滤，未传入模型正文；请基于通用专业知识回答研究目标，"
                    f"并在报告末尾的参考文献中保留以下来源供用户核对（不要编造未提供的具体网页引用数据）。\n\n"
                    f"研究目标：{goal}\n"
                    f"子问题：{'；'.join(sub_qs)}\n\n"
                    f"已采集来源清单：\n" + "\n".join(meta_only_lines)
                )
                try:
                    res2 = _call_llm(recovery_client, [sys_msg, {"role": "user", "content": safe_prompt}])
                    last_res = res2
                    usage = _merge_usage(usage, res2.usage)
                    raw_md = _unwrap_markdown_fence(res2.text or "")
                    if raw_md:
                        md = (
                            "> **安全过滤提示**：部分第三方公网网页原文触发了模型服务商内容安全审核，已自动剔除原始网页正文并基于研究目标与来源清单完成报告合成。\n\n"
                            + raw_md
                        )
                except Exception as exc2:  # noqa: BLE001
                    if first_err is None:
                        first_err = exc2
            else:
                try:
                    res2 = _call_llm(recovery_client, [sys_msg, {"role": "user", "content": concise_prompt}])
                    last_res = res2
                    usage = _merge_usage(usage, res2.usage)
                    md = _unwrap_markdown_fence(res2.text or "")
                except Exception as exc2:  # noqa: BLE001
                    if first_err is None:
                        first_err = exc2

        try:
            if not md:
                if first_err is not None:
                    raise first_err
                raise LLMError("EMPTY_REPORT", _describe_empty_llm_reason(last_res))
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
        md = _unwrap_markdown_fence(state.get("report_markdown") or "")
        if valid_sources and not state.get("degraded") and not re.search(r"参考文献|来源清单", md):
            ref_lines = [
                "",
                "## 五、参考文献清单",
                "",
                *[f"- [{idx}] [{s['title']}]({s['url']})" for idx, s in enumerate(valid_sources, start=1)],
                "",
            ]
            md = md.rstrip() + "\n" + "\n".join(ref_lines)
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
