"""网页对比模板：抓取多篇网页，按维度生成对比表并标记冲突。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import logging
import re
import pathlib
import tempfile
from typing import Any

from backend.llm import llm_client
from backend.config import settings
from backend.extract import extract_article
from backend.sandbox_client import SandboxAdapter
from backend.templates.base import StepDefinition, StepExecutionError, StepOutcome, TaskContext
from backend.templates.web_collect import _ITEM_SCRIPT, _absolutize_links, _count_words, _tidy_markdown

logger = logging.getLogger("boxpilot.compare")

PRESET_DIMENSIONS = ("适用场景", "优缺点", "性能", "限制", "版本")
MAX_SOURCES = 10
MAX_CHARS_PER_PAGE = 4000

COMPARE_SYSTEM = """你是严谨的对比分析助手，只依据已提供的来源证据比较。
第一行必须是：标题：<简洁的对比主题>
然后按 ## 结论、## 横向对比表、## 关键差异与分歧、## 场景建议、## 风险与限制 输出。
横向表格的行是维度，列是来源，每个重要单元格附 [n] 引用。
明确区分来源未提及、不可访问和明确不支持，不因缺失资料断言对象不支持。
资料版本、时间或单位不一致时说明不可比，不强行排名。不编造事实或引用，不以固定字数牺牲论据。"""



class WebCompareTemplate:
    name = "网页对比"

    def __init__(self, sandbox: SandboxAdapter, llm=None, timeout_s: int | None = None, *, fast_llm=None) -> None:
        self.sandbox = sandbox
        self.llm = llm if llm is not None else llm_client
        self.fast_llm = fast_llm if fast_llm is not None else self.llm
        self.timeout_s = timeout_s
        self.steps = (
            StepDefinition("校验对比链接", self._validate),
            StepDefinition("抓取网页正文", self._collect),
            StepDefinition("生成对比表", self._compare, timeout_seconds=480),
            StepDefinition("写入对比报告", self._write),
        )

    # ------------------------------------------------------------------ steps
    def _validate(self, context: TaskContext) -> StepOutcome:
        raw = context.params.get("urls") or []
        if isinstance(raw, str):
            raw = [line for line in re.split(r"[\r\n,，]+", raw) if line.strip()]
        urls: list[str] = []
        for item in raw:
            url = str(item).strip()
            if not url:
                continue
            if not re.match(r"^https?://", url, re.I):
                raise StepExecutionError("INVALID_URL", f"链接格式不正确：{url}")
            if url not in urls:
                urls.append(url)
        if len(urls) < 2:
            raise StepExecutionError("INVALID_URL", "至少需要两个不同的网页链接。")
        if len(urls) > MAX_SOURCES:
            raise StepExecutionError("TOO_MANY_SOURCES", f"一次最多对比 {MAX_SOURCES} 个链接。")

        dims = [str(d).strip() for d in (context.params.get("dimensions") or []) if str(d).strip()]
        dims = list(dict.fromkeys(dims))
        if not dims:
            dims = list(PRESET_DIMENSIONS[:4])
        context.state["urls"] = urls
        context.state["dimensions"] = dims
        return StepOutcome(output=f"已校验 {len(urls)} 个链接，对比维度：{'、'.join(dims)}")

    def _collect(self, context: TaskContext) -> StepOutcome:
        pages: list[dict[str, Any]] = []
        sandbox_lock = context.state.get("_sandbox_lock")
        urls = list(context.state["urls"])
        use_lightweight = bool(settings.WEB_LIGHTWEIGHT_FETCH and isinstance(self.sandbox, SandboxAdapter))

        # 轻量直连抓取无浏览器状态冲突，并发拉取全部来源，把多页抓取耗时从 N*T 降至 ~1*T
        light_results: dict[int, dict[str, Any]] = {}
        if use_lightweight and urls:
            from backend.web_fetch import fetch_public_html

            def _fetch_one(item: tuple[int, str]) -> tuple[int, dict[str, Any]]:
                idx, u = item
                return idx, fetch_public_html(u, timeout_s=min(10, settings.WEB_LIGHTWEIGHT_TIMEOUT_SECONDS))

            workers = min(4, len(urls))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for idx, res in pool.map(_fetch_one, enumerate(urls, start=1)):
                    light_results[idx] = res

        nav_timeout = min(25, int(self.timeout_s or 25))
        for index, url in enumerate(urls, start=1):
            if use_lightweight:
                light = light_results.get(index) or {}
                if light.get("ok"):
                    body_md = _tidy_markdown(
                        _absolutize_links(str(light.get("markdown") or ""), str(light.get("url") or url))
                    )
                    if len(body_md) >= 20:
                        pages.append(
                            {
                                "url": url,
                                "index": index,
                                "title": str(light.get("title") or url).strip() or url,
                                "text": body_md[:MAX_CHARS_PER_PAGE],
                                "markdown": body_md,
                                "visible_text": str(light.get("visible_text") or ""),
                                "words": _count_words(body_md),
                                "items": [],
                                "selector": "",
                                "screenshot": b"",
                                "extract_mode": str(light.get("extract_mode") or "trafilatura"),
                            }
                        )
                        continue
                elif light.get("ssrf_blocked"):
                    pages.append(
                        {
                            "url": url,
                            "index": index,
                            "title": url,
                            "text": "",
                            "markdown": "",
                            "words": 0,
                            "items": [],
                            "selector": "",
                            "screenshot": b"",
                            "extract_mode": "none",
                            "unavailable": True,
                        }
                    )
                    continue

            if sandbox_lock is not None:
                sandbox_lock.acquire()
            try:
                opened = self.sandbox.navigate(url, timeout_s=nav_timeout)
                if not opened["success"]:
                    err_code = str((opened.get("error") or {}).get("code") or "")
                    if err_code not in {"VALIDATION_ERROR", "INVALID_URL"}:
                        opened = self.sandbox.navigate(url, timeout_s=nav_timeout)
                if not opened["success"]:
                    from backend.web_fetch import fetch_github_repo_fallback, parse_github_repo_url

                    if parse_github_repo_url(url):
                        gh = fetch_github_repo_fallback(url, timeout_s=settings.WEB_LIGHTWEIGHT_TIMEOUT_SECONDS)
                        if gh.get("ok"):
                            gh_md = _tidy_markdown(str(gh.get("markdown") or ""))
                            if len(gh_md) >= 20:
                                pages.append(
                                    {
                                        "url": url,
                                        "index": index,
                                        "title": str(gh.get("title") or url).strip() or url,
                                        "text": gh_md[:MAX_CHARS_PER_PAGE],
                                        "markdown": gh_md,
                                        "visible_text": str(gh.get("visible_text") or ""),
                                        "words": _count_words(gh_md),
                                        "items": [],
                                        "selector": "",
                                        "screenshot": b"",
                                        "extract_mode": "github_api_fallback",
                                    }
                                )
                                continue
                    pages.append(
                        {
                            "url": url,
                            "index": index,
                            "title": url,
                            "text": "",
                            "markdown": "",
                            "words": 0,
                            "items": [],
                            "selector": "",
                            "screenshot": b"",
                            "extract_mode": "none",
                            "unavailable": True,
                        }
                    )
                    continue
                text = self.sandbox.get_page_text()
                body = ((text.get("data") or {}).get("text") or "") if text["success"] else ""
                body = re.sub(r"\n{3,}", "\n\n", body).strip()
                if len(body) < 20:
                    pages.append(
                        {
                            "url": url,
                            "index": index,
                            "title": url,
                            "text": "",
                            "markdown": "",
                            "words": 0,
                            "items": [],
                            "selector": "",
                            "screenshot": b"",
                            "extract_mode": "none",
                            "unavailable": True,
                        }
                    )
                    continue
                title = str((opened.get("data") or {}).get("title") or "").strip() or url
                markdown = ""
                extract_mode = "none"
                html_result = (
                    self.sandbox.get_page_html(settings.EXTRACT_MAX_HTML)
                    if hasattr(self.sandbox, "get_page_html")
                    else {"success": False, "data": {}, "error": None}
                )
                html = str((html_result.get("data") or {}).get("html") or "") if html_result["success"] else ""
                if html:
                    extracted = extract_article(html, url)
                    markdown = extracted["markdown"]
                    extract_mode = extracted["mode"]
                if not markdown:
                    extracted_page = self.sandbox.get_page_markdown()
                    if extracted_page["success"]:
                        markdown = str((extracted_page.get("data") or {}).get("markdown") or "").strip()
                        extract_mode = "readability" if markdown else "none"
                if markdown:
                    markdown = _tidy_markdown(_absolutize_links(markdown, url))
                else:
                    markdown = body
                    extract_mode = "text"
                items: list[dict[str, str]] = []
                selector = ""
                found = self.sandbox.evaluate(_ITEM_SCRIPT)
                if found["success"] and isinstance(found.get("data"), dict):
                    raw_items = [
                        item
                        for item in found["data"].get("items", [])
                        if isinstance(item, dict) and (item.get("title") or item.get("link"))
                    ]
                    if len(raw_items) >= 3:
                        items = raw_items
                        selector = str(found["data"].get("selector") or "")
                screenshot = b""
                shot_dir = pathlib.Path(tempfile.gettempdir()) / "boxpilot-compare"
                shot = self.sandbox.take_screenshot(shot_dir / f"{context.task_id}-{index}.png")
                if shot["success"]:
                    shot_path = pathlib.Path(shot["data"]["path"])
                    screenshot = shot_path.read_bytes()
                    shot_path.unlink(missing_ok=True)
                pages.append(
                    {
                        "url": url,
                        "index": index,
                        "title": title,
                        "text": body[:MAX_CHARS_PER_PAGE],
                        "markdown": markdown,
                        "visible_text": body,
                        "words": _count_words(markdown),
                        "items": items,
                        "selector": selector,
                        "screenshot": screenshot,
                        "extract_mode": extract_mode,
                    }
                )
            finally:
                if sandbox_lock is not None:
                    sandbox_lock.release()
        usable = [page for page in pages if not page.get("unavailable")]
        if len(usable) < 2:
            raise StepExecutionError(
                "PAGE_OPEN_FAILED",
                "至少要有两个网页能正常打开才能做对比，请检查链接后重试。",
            )
        context.state["pages"] = pages
        item_total = sum(len(page["items"]) for page in pages)
        return StepOutcome(output=f"已抓取 {len(usable)}/{len(pages)} 个网页的正文，识别 {item_total} 个条目")

    def _compare(self, context: TaskContext) -> StepOutcome:
        pages = [page for page in context.state["pages"] if not page.get("unavailable")]
        dims = context.state["dimensions"]
        if not self.llm.available():
            raise StepExecutionError(
                "LLM_NOT_CONFIGURED",
                "多页对比需要调用大模型做归纳分析，请先在 .env 配置 LLM_API_KEY 再重试。",
            )

        fast_model = self.fast_llm if (self.fast_llm is not None and hasattr(self.fast_llm, "chat")) else self.llm
        # 未填对比维度时自动基于来源主题与用户关注点建议 4-5 个核心维度（优先快模型）
        user_dims = context.params.get("dimensions")
        user_focus = str(context.params.get("focus") or context.params.get("goal") or "").strip()
        if not user_dims and pages:
            try:
                titles_preview = "\n".join(f"[{p['index']}] {p['title']}" for p in pages[:8])
                if user_focus:
                    titles_preview += f"\n\n用户重点要求：{user_focus[:300]}"
                sug = fast_model.chat(
                    [
                        {"role": "system", "content": "请根据待对比页面主题和用户重点要求提炼 4-5 个最关键的横向对比维度，用中文顿号分隔输出一行，不要解释。"},
                        {"role": "user", "content": titles_preview},
                    ],
                    max_tokens=80,
                    timeout=15,
                    retries=0,
                )
                auto_dims = [d.strip() for d in re.split(r"[、,，\n]+", (sug.text or "").strip()) if d.strip()][:6]
                if len(auto_dims) >= 2:
                    dims = auto_dims
                    context.state["dimensions"] = dims
            except Exception:  # noqa: BLE001
                pass

        # 按维度选取有界片段，同时完整保留顺序正文直至上限（不再丢弃中间段落）。
        excerpts: list[str] = []
        for page in pages:
            raw_source_text = page.get("visible_text") or page["markdown"]
            full_text = page["markdown"] if len(page["markdown"]) >= len(raw_source_text) * 0.75 else raw_source_text
            paragraphs = [p for p in re.split(r"\n\s*\n", full_text) if p.strip()]
            selected = [p for p in paragraphs if any(dim in p for dim in dims)]
            ordered_parts = list(dict.fromkeys([*selected, *paragraphs]))
            joined = "\n\n".join(ordered_parts)
            if len(joined) > 12_000:
                cut = joined[:12_000].rfind("\n")
                joined = joined[:cut].rstrip() if cut > 8000 else joined[:12_000]
            excerpts.append(joined)

        total_excerpt_chars = sum(len(ex) for ex in excerpts)
        # 短文快路径：页面数 ≤ 4 且总正文 ≤ 10000 字时跳过逐页 LLM 抽卡，直接进入综合对比（省掉 N 次模型往返）
        skip_per_page_cards = len(pages) <= 4 and total_excerpt_chars <= 10_000

        def _extract_card(idx_page_excerpt: tuple[int, dict, str]) -> tuple[int, dict]:
            idx, page, excerpt = idx_page_excerpt
            context.check_cancelled()
            dimensions: dict = {}
            if not skip_per_page_cards and hasattr(fast_model, "chat"):
                try:
                    response = fast_model.chat([
                        {'role': 'system', 'content': '按给定维度从原文抽取事实，只输出 JSON 对象，每个维度为 {"summary":"简洁事实","quote":"原文连续摘录"}。未覆盖不填。不得推测。'},
                        {'role': 'user', 'content': '维度：' + '、'.join(dims) + '\n原文：' + excerpt},
                    ], max_tokens=1200, timeout=20, retries=0)
                    raw = (response.text or '').strip().removeprefix('```json').removeprefix('```').removesuffix('```').strip()
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        for dim in dims:
                            fact = parsed.get(dim)
                            if isinstance(fact, dict) and isinstance(fact.get('quote'), str) and fact['quote'].strip() and fact['quote'] in excerpt and isinstance(fact.get('summary'), str):
                                dimensions[dim] = {'summary': fact['summary'][:500], 'quote': fact['quote'], 'verification': 'quote_located'}
                except Exception:
                    logger.info('compare_source_card_unavailable', extra={'task_id': context.task_id, 'source': page['index']})
            return idx, dimensions

        card_by_idx: dict[int, dict] = {}
        if skip_per_page_cards or len(pages) <= 1:
            for idx, (page, excerpt) in enumerate(zip(pages, excerpts)):
                _, dims_map = _extract_card((idx, page, excerpt))
                card_by_idx[idx] = dims_map
        else:
            workers = max(1, min(4, len(pages)))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for idx, dims_map in pool.map(_extract_card, [(i, p, ex) for i, (p, ex) in enumerate(zip(pages, excerpts))]):
                    card_by_idx[idx] = dims_map

        blocks = []
        matrix = []
        for idx, (page, excerpt) in enumerate(zip(pages, excerpts)):
            dimensions = card_by_idx.get(idx, {})
            matrix.append({'source_index': page['index'], 'dimensions': dimensions})
            evidence = json.dumps(dimensions, ensure_ascii=False) if dimensions else excerpt
            blocks.append(f"[{page['index']}] {page['title']}（{page['url']}）\n{evidence}")
        context.state['source_cards'] = matrix
        messages = [
            {"role": "system", "content": COMPARE_SYSTEM},
            {
                "role": "user",
                "content": f"关注维度：{'、'.join(dims)}\n\n资料：\n" + "\n\n".join(blocks),
            },
        ]

        label, report, last_error = "", "", ""
        for budget in (2400, 1600, 1000):
            streamed = ""
            if hasattr(self.llm, "chat_stream"):
                try:
                    streamed = "".join(self.llm.chat_stream(messages, max_tokens=budget))
                except Exception as exc:  # pragma: no cover - 依赖外部服务
                    last_error = str(exc)
                    logger.warning("compare_synthesis_stream_failed", extra={"task_id": context.task_id, "budget": budget, "error": last_error[:200]})
            if not streamed.strip() and hasattr(self.llm, "chat"):
                try:
                    _chat_fn = getattr(self.llm, "chat_complete", None) or self.llm.chat
                    res = _chat_fn(messages, max_tokens=budget)
                    streamed = str(getattr(res, "text", "") or "")
                except Exception as exc:  # pragma: no cover - 依赖外部服务
                    last_error = str(exc)
                    logger.warning("compare_synthesis_chat_failed", extra={"task_id": context.task_id, "budget": budget, "error": last_error[:200]})
                    continue
            if not streamed.strip():
                continue
            candidate = self._split_label(streamed)
            if candidate[1].strip():
                label, report = candidate
                break

        if not report.strip():
            # 模型连续失败时退化为“来源摘要”，并在报告与界面上明确标注，不静默冒充分析。
            report = self._fallback_report(pages, dims)
            context.state["compare"] = {"report": report, "label": "", "degraded": True, "detail": last_error[:300]}
            return StepOutcome(output="模型分析不可用，已生成来源摘要")

        if not label:
            first = self._short_title(pages[0]["title"])
            label = f"{first} 等 {len(pages)} 站对比" if len(pages) > 1 else first
        context.state["compare"] = {"report": report, "label": label, "degraded": False}
        return StepOutcome(output=f"已生成对比分析，{len(report)} 字")

    def _fallback_report(self, pages: list[dict[str, Any]], dims: list[str]) -> str:
        lines = [
            "# 网页对比分析（自动摘要）",
            "",
            "> 模型分析暂不可用，以下为各来源的标题与首段摘要，仅供快速浏览。",
            "",
            "## 来源速览",
        ]
        for page in pages:
            snippet = re.sub(r"\s+", " ", page["markdown"]).strip()[:160]
            lines.append(f"[{page['index']}] {page['title']}：{snippet}…")
        lines += [
            "",
            "## 对比维度",
            "、".join(dims) if dims else "未指定",
            "",
            "## 结论",
            f"本次收录 {len(pages)} 个来源，模型分析未完成，请逐条阅读摘要后自行判断。",
        ]
        return "\n".join(lines)

    def _write(self, context: TaskContext) -> StepOutcome:
        payload = dict(context.state["compare"])
        pages = context.state["pages"]
        payload["sources"] = [
            {
                "index": p["index"],
                "url": p["url"],
                "title": p["title"],
                "words": p.get("words", 0),
                "items": len(p.get("items") or []),
                "extract_mode": p.get("extract_mode", "none"),
                "unavailable": bool(p.get("unavailable")),
            }
            for p in pages
        ]
        payload["dimensions"] = context.state["dimensions"]
        payload["source_cards"] = context.state.get("source_cards", [])
        cited = sorted({int(m) for m in re.findall(r"\[(\d{1,2})\]", payload.get("report") or "")})
        valid_cites = [idx for idx in cited if 1 <= idx <= len(pages)]
        invalid_cites = [idx for idx in cited if idx < 1 or idx > len(pages)]
        payload["citation_audit"] = {
            "source_count": len(pages),
            "cited_indices": valid_cites,
            "invalid_indices": invalid_cites,
            "passed": len(invalid_cites) == 0,
        }

        store = context.artifact_store
        extra_specs = []
        for page in pages:
            if page.get("unavailable"):
                continue
            header = "\n".join(
                [
                    f"> 来源：{page['url']}",
                    f"> 标题：{page['title']}",
                    f"> 抓取方式：正文提取（{page.get('extract_mode', 'none')}）",
                    f"> 正文字数：{page.get('words', 0)}",
                    f"> 条目数：{len(page.get('items') or [])}",
                    "",
                    "---",
                    "",
                ]
            )
            extra_specs.append(store.write_bytes(
                context.task_id,
                f"source-{page['index']}.md",
                (header + (page.get("markdown") or page.get("text") or "")).encode("utf-8"),
                "text/markdown; charset=utf-8",
            ))
            visible_raw = str(page.get("visible_text") or "").strip()
            if visible_raw:
                extra_specs.append(store.write_bytes(
                    context.task_id,
                    f"source-{page['index']}.raw.txt",
                    (f"URL: {page['url']}\nTITLE: {page['title']}\n\n{visible_raw}\n").encode("utf-8"),
                    "text/plain; charset=utf-8",
                ))
            if page.get("items"):
                extra_specs.append(store.write_bytes(
                    context.task_id,
                    f"source-{page['index']}.items.json",
                    json.dumps(
                        {
                            "url": page["url"],
                            "title": page["title"],
                            "selector": page.get("selector") or "",
                            "items": page["items"],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ).encode("utf-8"),
                    "application/json; charset=utf-8",
                ))
            if page.get("screenshot"):
                extra_specs.append(store.write_bytes(
                    context.task_id,
                    f"source-{page['index']}.png",
                    page["screenshot"],
                    "image/png",
                ))
        md = self._markdown(payload)
        md_spec = store.write_bytes(
            context.task_id, "compare.md", md.encode("utf-8"), "text/markdown; charset=utf-8"
        )
        json_spec = store.write_bytes(
            context.task_id,
            "compare.json",
            json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"),
            "application/json; charset=utf-8",
        )
        conclusion = self._conclusion(payload.get("report", ""))
        short = [name for name in (self._short_title(page["title"]) for page in pages) if name]
        if not short:
            fallback = f"网页对比 · {len(pages)} 站"
        elif len(short) == 1:
            fallback = f"{short[0]} 等 {len(pages)} 站"
        elif len(short) == 2:
            fallback = f"{short[0]} vs {short[1]}"
        else:
            fallback = f"{short[0]} / {short[1]} 等 {len(pages)} 站"
        summary = {
            "kind": "web_compare",
            "label": context.state.get("compare", {}).get("label") or fallback,
            "degraded": bool(context.state.get("compare", {}).get("degraded")),
            "source_count": len(pages),
            "dimensions": context.state["dimensions"],
            "conclusion": conclusion,
            "sources": [
                {"index": p["index"], "url": p["url"], "title": p["title"]} for p in pages
            ],
            "briefs": self._briefs(payload.get("report", ""), pages),
        }
        return StepOutcome(
            output="对比分析已生成",
            artifacts=[*extra_specs, md_spec, json_spec],
            result=summary,
        )

    @staticmethod
    def _short_title(title: str) -> str:
        text = str(title or "").strip()
        lowered = text.lower()
        if any(mark in lowered for mark in ("未找到", "404", "not found", "page not found")):
            return ""
        for sep in (" | ", " — ", " - ", "：", ":"):
            if sep in text:
                head = text.split(sep)[0].strip()
                if head:
                    return head[:18]
        return text[:18] or "网页对比"

    @staticmethod
    def _split_label(raw: str) -> tuple[str, str]:
        text = str(raw or "").strip()
        lines = text.splitlines()
        if not lines:
            return "", ""
        first = lines[0].strip()
        for prefix in ("标题：", "标题:"):
            if first.startswith(prefix):
                label = first[len(prefix):].strip()[:24]
                body = "\n".join(lines[1:]).strip()
                return label, body or text
        return "", text

    # ------------------------------------------------------------------ helpers

    @staticmethod
    @staticmethod
    def _briefs(report: str, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        briefs: dict[int, str] = {}
        marker = re.search(r"^#{1,6}\s*来源速览\s*$", report, re.M)
        if marker:
            tail = report[marker.end():]
            end = re.search(r"^#{1,6}\s*", tail, re.M)
            block = tail[: end.start()] if end else tail
            for line in block.splitlines():
                found = re.match(r"\s*(?:[-*]\s*)?\[(\d{1,2})\]\s*(.+)", line)
                if found:
                    briefs[int(found.group(1))] = found.group(2).strip()[:60]
        return [
            {
                "index": page["index"],
                "brief": briefs.get(page["index"]) or page["title"][:40],
            }
            for page in pages
        ]

    @staticmethod
    def _conclusion(report: str) -> str:
        """取“结论”小节或靠后正文段落，作为列表和对话开场的一句话概括。"""
        text = report.strip()
        if not text:
            return ""
        parts = re.split(r"^#{1,6}\s*(.+?)\s*$", text, flags=re.M)
        sections = {
            parts[i].strip(): parts[i + 1].strip()
            for i in range(1, len(parts) - 1, 2)
        }
        for title in ("结论", "风险与限制", "各自更适合的场景", "关键差异", "总体判断"):
            body = sections.get(title)
            if not body:
                continue
            for paragraph in re.split(r"\n\s*\n", body):
                cleaned = paragraph.replace("**", "").strip()
                if len(cleaned) >= 10:
                    return " ".join(cleaned.split())[:200]
        for line in text.splitlines():
            cleaned = line.replace("**", "").strip()
            if not cleaned or cleaned.startswith("#") or cleaned.startswith("标题："):
                continue
            if len(cleaned) >= 10:
                return " ".join(cleaned.split())[:200]
        return ""

    @staticmethod
    def _markdown(payload: dict[str, Any]) -> str:
        lines = ["# 网页对比分析", "", payload.get("report", "").strip(), "", "## 来源"]
        for source in payload.get("sources") or []:
            lines.append(f"{source['index']}. {source.get('title') or source['url']} — {source['url']}")
        return "\n".join(lines)
