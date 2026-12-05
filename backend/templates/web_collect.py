"""文件职责：网页资料整理模板，提取去噪正文、整页截图和内容统计。

固定步骤为 URL 校验、打开页面、正文提取（trafilatura 优先，失败时退回 Readability/可见文本）、
整页截图和写入元数据报告。只保留 article.md 一份正文，避免同时输出 Markdown 与纯文本。
正文为空会使任务失败，避免生成没有有效内容的伪成功产物。
"""

from __future__ import annotations

from contextlib import contextmanager
import csv
import io
import json
import re
from datetime import datetime, timezone
import threading
import time
from urllib.parse import urljoin

from backend.agent.graphs.deep_research_graph import run_deep_research_graph
from backend.config import settings
from backend.extract import extract_article
from backend.llm import LLMError, llm_client
from backend.sandbox_client import SandboxAdapter
from backend.storage import ArtifactSpec
from backend.templates.base import StepDefinition, StepExecutionError, StepOutcome, TaskContext
from backend.templates.url_guard import validate_public_url_step
from backend.validation import ValidationFailure, validate_public_url
from backend.web_search import SearchProvider, default_search_provider

_CJK = re.compile(r"[\u4e00-\u9fff]")
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'-]*")
_HEADING = re.compile(r"(?m)^#{1,6}\s")
_LINK = re.compile(r"\[[^\]]+\]\([^)]+\)")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]+\)")
_MD_LINK = re.compile(r"(!?\[[^\]]*\]\()([^)\s]+)(\))")
_URL_IN_LINK = re.compile(r"\((?:https?://)[^)]+\)")
_ABSOLUTE_PREFIXES = ("http://", "https://", "mailto:", "tel:", "#", "data:")

# 在页面里寻找“重复出现、每条带链接”的容器，抽出标题、价格、库存、评分和图片。
# 纯浏览器端逻辑，不依赖站点专用选择器，列表页和商品页都能用。
_ITEM_SCRIPT = r"""
(() => {
  const norm = (value) => String(value || '').replace(/\s+/g, ' ').trim();
  const abs = (value) => { try { return new URL(value, location.href).href; } catch (e) { return value || ''; } };
  const priceRe = /(?:[$£€¥]|USD|CNY|EUR|RMB)\s?\d[\d,.]*/;
  const clsOf = (node) => String(node.className || '').trim().split(/\s+/).slice(0, 2).join('.');
  const sigOf = (el) => {
    const parent = el.parentElement;
    const prefix = parent ? parent.tagName + (clsOf(parent) ? '.' + clsOf(parent) : '') : '';
    return prefix + '>' + el.tagName + (clsOf(el) ? '.' + clsOf(el) : '');
  };
  const groups = new Map();
  const nodes = Array.from(document.querySelectorAll('article, li, [class*="product"], [class*="item"], [class*="card"]'));
  for (const el of nodes) {
    const sig = sigOf(el);
    if (!groups.has(sig)) groups.set(sig, []);
    groups.get(sig).push(el);
  }
  // 同时看“重复次数”和“是否像商品/条目”：带价格且有一定文字的块优先，
  // 这样导航菜单（同样是重复 li、也带链接）不会盖过真正的商品网格。
  let best = null;
  for (const [sig, els] of groups) {
    if (els.length < 3) continue;
    const linked = els.filter((item) => item.querySelector('a[href]')).length;
    if (linked < els.length * 0.8) continue;
    let rich = 0;
    for (const el of els) {
      const text = norm(el.innerText);
      if (priceRe.test(text) && text.length > 20) rich += 1;
    }
    const score = rich * 10 + els.length;
    if (!best || score > best.score) best = { sig: sig, els: els, rich: rich, score: score };
  }
  if (!best) return JSON.stringify({ detected: false, selector: '', items: [] });
  const items = best.els.map((el) => {
    // 列表页常把标题截断成“A Light in the ...”，完整标题放在 a[title]。
    const link = el.querySelector('a[href][title]') || el.querySelector('h1 a[href], h2 a[href], h3 a[href], h4 a[href]') || el.querySelector('a[href]');
    const img = el.querySelector('img');
    const heading = el.querySelector('h1,h2,h3,h4,h5');
    const text = norm(el.innerText);
    const title = norm(link && link.getAttribute('title')) || norm(heading && heading.textContent) || norm(link && link.textContent);
    const price = (text.match(priceRe) || [''])[0];
    const stockMatch = text.match(/in stock|out of stock|有货|缺货|库存紧张/i);
    const ratingMatch = String((el.querySelector('[class*="star-rating"]') || {}).className || '').match(/star-rating\s+(\w+)/i);
    return {
      title: title,
      price: norm(price),
      stock: stockMatch ? norm(stockMatch[0]) : '',
      rating: ratingMatch ? ratingMatch[1] : '',
      link: link ? abs(link.getAttribute('href')) : '',
      image: img ? abs(img.getAttribute('src') || '') : '',
      text: text.slice(0, 200)
    };
  }).filter((item) => item.title || item.link);
  return JSON.stringify({ detected: items.length >= 3, selector: best.sig, items: items });
})()
"""


def _absolutize_links(markdown: str, base_url: str) -> str:
    """把 Readability 产出的相对链接补成绝对地址，方便直接点开和二次使用。"""

    def replace(match: re.Match[str]) -> str:
        target = match.group(2)
        if target.startswith(_ABSOLUTE_PREFIXES):
            return match.group(0)
        return f"{match.group(1)}{urljoin(base_url, target)}{match.group(3)}"

    return _MD_LINK.sub(replace, markdown)


def _tidy_markdown(markdown: str) -> str:
    """压缩多余空行，去掉行尾空白，保持正文紧凑可读。"""
    lines = [line.rstrip() for line in markdown.splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


@contextmanager
def _acquire_sandbox_lock_optional(context: TaskContext, *, max_wait_s: float | None = None):
    """按需可取消地获取共享沙箱浏览器锁；未传锁时直接放行，超过 max_wait_s 时产出 False 供调用方优雅降级。"""
    lock = context.state.get("_sandbox_lock")
    if lock is None:
        yield True
        return
    deadline = (time.monotonic() + max_wait_s) if max_wait_s is not None else None
    acquired = False
    while True:
        context.check_cancelled()
        if lock.acquire(timeout=0.1):
            acquired = True
            break
        if deadline is not None and time.monotonic() >= deadline:
            break
    try:
        yield acquired
    finally:
        if acquired:
            lock.release()


def _count_words(markdown: str) -> int:
    """统计中英文词数；链接地址不算正文，避免绝对化后字数虚高。"""
    plain = _URL_IN_LINK.sub("()", markdown)
    return len(_CJK.findall(plain)) + len(_WORD.findall(plain))


def _slice_markdown_for_llm(text: str, limit: int = 32_000) -> str:
    """按段落/换行边界为模型准备正文：未超限直接全文送入；超限时保留前 75% + 后 25%，绝不在单词中间腰斩。"""
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    head_budget = int(limit * 0.75)
    tail_budget = max(500, limit - head_budget - 80)

    head_raw = cleaned[:head_budget]
    cut_head = max(head_raw.rfind("\n\n"), head_raw.rfind("\n"))
    head = head_raw[:cut_head].rstrip() if cut_head > int(head_budget * 0.6) else head_raw.rstrip()

    tail_raw = cleaned[-tail_budget:]
    cut_tail = tail_raw.find("\n\n")
    if cut_tail == -1 or cut_tail > int(tail_budget * 0.4):
        cut_tail = tail_raw.find("\n")
    tail = tail_raw[cut_tail:].lstrip() if 0 <= cut_tail <= int(tail_budget * 0.4) else tail_raw.lstrip()

    omitted = max(0, len(cleaned) - len(head) - len(tail))
    return f"{head}\n\n[...原文较长，中段省略约 {omitted} 字符，以下保留文末内容...]\n\n{tail}"


def _brief_text(markdown: str, limit: int = 180) -> str:
    """从正文抽取前两句话，作为模型导读失败时的可读摘要。"""
    plain = re.sub(r"```.*?```", " ", markdown, flags=re.S)
    plain = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", plain)
    plain = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", plain)
    plain = re.sub(r"^\s{0,3}#{1,6}\s*", "", plain, flags=re.M)
    plain = re.sub(r"[*_`>#]", "", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    if not plain:
        return ""
    sentences = [part.strip() for part in re.split(r"(?<=[。！？.!?])\s*", plain) if part.strip()]
    picked = ""
    for sentence in sentences:
        if picked and len(picked) + len(sentence) > limit:
            break
        picked += sentence
        if len(picked) >= limit:
            break
    return picked[:limit].strip()


GOAL_PRESETS = {
    "notes": "整理成学习笔记：提炼概念、关键结论和可执行要点，按主题分节。",
    "steps": "整理成步骤教程：按操作顺序列出前置条件、每一步做什么、如何验证。",
    "compare": "整理成优缺点对比：分别列出优点、缺点、适用场景。",
    "specs": "整理成参数清单：用表格列出名称、数值、单位、说明。",
    "risks": "整理风险与局限：列出限制、坑点、前置条件和使用注意。",
}

GOAL_LABELS = {
    "notes": "学习笔记",
    "steps": "步骤教程",
    "compare": "优缺点对比",
    "specs": "参数清单",
    "risks": "风险局限整理",
}

READING_SYSTEM = """你是严谨的阅读助手。只依据给定正文完成用户指定的阅读目标，不要补充正文没有的信息。
用 Markdown 输出，包含三级标题分节；关键结论后用 (原文：第N段) 标注依据。
正文超过 10000 字时只使用前 10000 字，并在开头说明这一点。"""

FIELDS_SYSTEM = """你是结构化抽取器。按用户给出的字段，从正文中抽取数据。
只输出 JSON：{"rows":[{"字段名":"值"}]}。找不到的字段填 "无数据"，不要编造。
一页有多条记录时输出多行；只有一条时输出一行。"""

DIGEST_SYSTEM = """你是网页内容导读助手。只依据给定正文介绍这个页面，不要做多来源对比，不要补充正文没有的信息。
第一行必须是：标题：<不超过 18 个字的页面主题>
第二行空行，按以下结构输出：## 核心结论、## 重要信息、## 适用条件与局限。
围绕用户目标提取原文事实，可用表格或要点；重要事实给出原文片段依据。不要固定凑字数，不要写空泛开头。
如果正文不足以判断，直接说明“正文信息不足”，不要猜测。"""


class WebDigestTemplate:
    """提取网页正文和整页截图，并生成一份可审查的元数据报告。"""

    name = "WEB_DIGEST"

    def __init__(
        self,
        sandbox: SandboxAdapter,
        timeout_s: int | None = None,
        llm=None,
        fast_llm=None,
        search_provider: SearchProvider | None = None,
    ) -> None:
        self.sandbox = sandbox
        self.timeout_s = timeout_s or settings.WEB_ACCEPTANCE_TIMEOUT_SECONDS
        self.llm = llm if llm is not None else llm_client
        self.fast_llm = fast_llm if fast_llm is not None else self.llm
        self.search_provider = search_provider or default_search_provider
        self.steps = (
            StepDefinition("校验网页地址", self._validate_step),
            StepDefinition("打开网页", self._open_page),
            StepDefinition("提取正文与条目", self._extract_article),
            StepDefinition("截取整页截图", self._capture_screenshot),
            StepDefinition("生成整理报告", self._write_report),
        )

    @staticmethod
    def _is_deep_research(context: TaskContext) -> bool:
        return str(context.params.get("mode") or "").strip().lower() == "deep_research"

    def _validate_step(self, context: TaskContext) -> StepOutcome:
        if not self._is_deep_research(context):
            return validate_public_url_step(context)

        goal = str(context.params.get("research_goal") or context.params.get("goal_custom") or "").strip()
        if not goal:
            raise StepExecutionError("VALIDATION_ERROR", "深度研究模式必须填写研究目标（research_goal）")

        raw_urls: list[str] = []
        if isinstance(context.params.get("urls"), list):
            raw_urls.extend(str(u).strip() for u in context.params["urls"] if str(u).strip())
        single = str(context.params.get("url") or "").strip()
        if single and single not in raw_urls:
            raw_urls.insert(0, single)

        safe_urls: list[str] = []
        for raw in raw_urls[: settings.DEEP_RESEARCH_MAX_SOURCES]:
            try:
                safe_urls.append(validate_public_url(raw))
            except ValidationFailure as exc:
                raise StepExecutionError("VALIDATION_ERROR", f"种子网页地址不可用：{exc}") from exc

        context.state["research_goal"] = goal
        context.state["seed_urls"] = safe_urls
        context.state["url"] = safe_urls[0] if safe_urls else ""
        if safe_urls:
            msg = f"深度研究参数校验通过：目标已确认，种子来源 {len(safe_urls)} 个"
        elif self.search_provider.available() or callable(getattr(self.search_provider, "search_public", None)):
            msg = "深度研究参数校验通过：未填种子链接，将自动通过公网检索发现候选来源"
        else:
            msg = "深度研究参数校验通过：未填种子链接且检索不可用，将降级输出研究框架报告"
        return StepOutcome(output=msg)

    def _validate_url(self, context: TaskContext) -> StepOutcome:
        """保留旧方法名，实际委托给共用的公网地址校验。"""
        return validate_public_url_step(context)

    def _open_page(self, context: TaskContext) -> StepOutcome:
        """打开页面并记录标题、HTTP 状态和加载耗时；分层策略：轻量直连(含重试) -> 沙箱浏览器(失败重试 1 次) -> GitHub 仓库 API/README 换策略兜底。"""
        if self._is_deep_research(context):
            return StepOutcome(output="有界深度研究模式：将由状态图执行多源安全抓取与交叉核验")

        target_url = context.state["url"]
        if settings.WEB_LIGHTWEIGHT_FETCH and isinstance(self.sandbox, SandboxAdapter):
            from backend.web_fetch import fetch_public_html

            light = fetch_public_html(target_url, timeout_s=min(10, settings.WEB_LIGHTWEIGHT_TIMEOUT_SECONDS))
            if light.get("ssrf_blocked"):
                raise StepExecutionError("VALIDATION_ERROR", str(light.get("reason") or "URL 被安全策略拦截"))
            if light.get("ok"):
                context.state.update(
                    title=str(light.get("title") or "").strip(),
                    http_status=light.get("status"),
                    load_time_ms=light.get("load_time_ms"),
                    lightweight_fetched=True,
                    light_html=str(light.get("html") or ""),
                    light_markdown=str(light.get("markdown") or ""),
                    light_visible_text=str(light.get("visible_text") or ""),
                    light_extract_mode=str(light.get("extract_mode") or "trafilatura"),
                )
                return StepOutcome(
                    output=f"页面直连获取成功，标题：{context.state['title'] or '未获取到标题'}"
                )

        # 沙箱浏览器打开页面：仅在真正访问浏览器期间按需持有沙箱锁，不阻塞其他会话的轻量抓取或 LLM 阶段。
        nav_timeout = min(30, int(self.timeout_s or 30))
        with _acquire_sandbox_lock_optional(context):
            result = self.sandbox.navigate(target_url, timeout_s=nav_timeout)
        retried_browser = False
        if not result["success"]:
            from backend.web_fetch import fetch_github_repo_fallback, parse_github_repo_url

            err_code = str((result.get("error") or {}).get("code") or "")
            if parse_github_repo_url(target_url):
                gh = fetch_github_repo_fallback(target_url, timeout_s=min(8, settings.WEB_LIGHTWEIGHT_TIMEOUT_SECONDS))
                if gh.get("ok"):
                    context.state.update(
                        title=str(gh.get("title") or "").strip(),
                        http_status=gh.get("status"),
                        load_time_ms=gh.get("load_time_ms"),
                        lightweight_fetched=True,
                        skip_screenshot=True,
                        fallback_strategy="github_api_fallback",
                        light_html="",
                        light_markdown=str(gh.get("markdown") or ""),
                        light_visible_text=str(gh.get("visible_text") or ""),
                        light_extract_mode="github_api_fallback",
                    )
                    return StepOutcome(
                        output=f"浏览器打开受阻，已自动切换 GitHub 元信息/README 通道获取内容，标题：{context.state['title'] or '未获取到标题'}"
                    )
            if err_code not in {"VALIDATION_ERROR", "INVALID_URL"}:
                retried_browser = True
                with _acquire_sandbox_lock_optional(context):
                    result = self.sandbox.navigate(target_url, timeout_s=nav_timeout)

        if not result["success"]:
            error = result["error"]
            # 已穷尽轻量直连 + 浏览器重试/备用通道，使用 PAGE_OPEN_EXHAUSTED 避免调度器再次整任务重复白跑
            final_code = "PAGE_OPEN_EXHAUSTED" if retried_browser else error["code"]
            raise StepExecutionError(final_code, error["message"])
        data = result["data"] or {}
        load_time = data.get("load_time_ms")
        context.state.update(
            title=str(data.get("title") or "").strip(),
            http_status=data.get("status"),
            load_time_ms=round(load_time, 1) if isinstance(load_time, (int, float)) else None,
            lightweight_fetched=False,
        )
        suffix = "（第 2 次重试成功）" if retried_browser else ""
        return StepOutcome(output=f"页面已打开{suffix}，标题：{context.state['title'] or '未获取到标题'}")

    def _extract_article(self, context: TaskContext) -> StepOutcome:
        """先尝试结构化抽取；列表页产出条目表，普通页面退回正文整理；深度研究模式运行有界深研状态图。"""
        if self._is_deep_research(context):
            return self._run_deep_research(context)

        extra_raw_specs: list[ArtifactSpec] = []
        if context.state.get("lightweight_fetched"):
            mode = str(context.state.get("light_extract_mode") or "trafilatura")
            markdown = str(context.state.get("light_markdown") or "").strip()
            visible_text = str(context.state.get("light_visible_text") or "").strip()
            if visible_text:
                extra_raw_specs.append(
                    context.artifact_store.write_text(context.task_id, "page-raw.txt", visible_text + "\n")
                )
        else:
            items, selector = self._extract_items()
            if items:
                # 通用 li 组也会命中教程页的侧栏/标题链接；只有过半条目带商品信号时
                # 才按列表页处理，否则继续走正文提取，避免把文章变成标题表。
                commerce = sum(
                    1
                    for item in items
                    if any(str(item.get(key) or "").strip() for key in ("price", "stock", "rating"))
                )
                if len(items) >= 4 and commerce >= max(2, (len(items) + 1) // 2):
                    return self._write_structured(context, items, selector)

            mode = "readability"
            markdown = ""
            html_result = (
                self.sandbox.get_page_html(settings.EXTRACT_MAX_HTML)
                if hasattr(self.sandbox, "get_page_html")
                else {"success": False, "data": {}, "error": None}
            )
            html = ""
            if html_result["success"]:
                html = str((html_result.get("data") or {}).get("html") or "")
            if html:
                extracted = extract_article(html, str(context.state.get("url") or ""))
                markdown = extracted["markdown"]
                mode = extracted["mode"]
                from backend.web_fetch import extract_visible_text

                vis = extract_visible_text(html)
                if vis:
                    extra_raw_specs.append(
                        context.artifact_store.write_text(context.task_id, "page-raw.txt", vis + "\n")
                    )
            if not markdown:
                result = self.sandbox.get_page_markdown()
                if result["success"]:
                    data = result["data"] or {}
                    markdown = str(data.get("markdown") or "").strip()
                    title = str(data.get("title") or "").strip()
                    if title and not context.state.get("title"):
                        context.state["title"] = title
                    mode = "readability"

            if not markdown:
                # 部分页面（例如纯脚本渲染页面）Readability 提取不到内容，退回可见文本。
                mode = "text"
                fallback = self.sandbox.get_page_text()
                if not fallback["success"]:
                    error = fallback["error"]
                    raise StepExecutionError(error["code"], error["message"])
                markdown = str(fallback["data"].get("text") or "").strip()
        context.state["extract_mode"] = mode

        if not markdown:
            raise StepExecutionError("ARTIFACT_EMPTY", "page body is empty")

        # 脚本渲染或需要登录的页面，常只留下导航文字或一张图片链接。
        # 这类内容虽非空，但对用户没有价值，按“正文过少”失败，避免产出空报告。
        cjk = len(_CJK.findall(markdown))
        latin = len(_WORD.findall(markdown))
        if cjk + latin < 20 and len(markdown) < 400:
            raise StepExecutionError(
                "CONTENT_EMPTY",
                "页面正文过少，可能是脚本渲染、需要登录或尚未加载完成。"
                "请换一个有正文的页面，或等页面完全打开后再试。",
            )

        base_url = str(context.state.get("url") or "")
        body = _tidy_markdown(_absolutize_links(markdown, base_url))
        words = _count_words(body)
        mode_label = {
            "trafilatura": "trafilatura 正文提取",
            "readability": "Readability 去噪",
        }.get(mode, "可见文本回退")
        article_spec = context.artifact_store.write_text(
            context.task_id,
            "article.md",
            self._header(context, words, mode_label) + body + "\n",
        )

        context.state.update(article=body, extraction=mode, article_spec=article_spec, words=words)
        return StepOutcome(
            output=f"正文提取完成（{mode_label}）：{words} 个词",
            artifacts=[article_spec, *extra_raw_specs],
        )

    def _extract_items(self) -> tuple[list[dict[str, str]], str]:
        """在页面里找重复条目块；少于 3 条视为普通文章页。"""
        result = self.sandbox.evaluate(_ITEM_SCRIPT)
        if not result["success"]:
            return [], ""
        data = result["data"] or {}
        if not isinstance(data, dict):
            return [], ""
        items = [
            item
            for item in data.get("items", [])
            if isinstance(item, dict) and (item.get("title") or item.get("link"))
        ]
        if len(items) < 3:
            return [], ""
        return items, str(data.get("selector") or "")

    def _header(self, context: TaskContext, words: int, mode: str, extra: list[str] | None = None) -> str:
        """生成正文开头的来源信息块，方便离线阅读时知道内容从哪来。"""
        lines = [
            f"> 来源：{context.state['url']}",
            f"> 标题：{context.state.get('title') or context.state['url']}",
            f"> 抓取时间：{datetime.now(timezone.utc).astimezone().strftime('%Y-%m-%d %H:%M:%S')}",
            f"> 提取方式：{mode}",
        ]
        if extra:
            lines.extend(extra)
        lines.extend([f"> 正文字数：{words}", "", "---", ""])
        return "\n".join(lines)

    def _write_structured(self, context: TaskContext, items: list[dict[str, str]], selector: str) -> StepOutcome:
        """把列表页抽成条目表，同时输出 JSON 和 CSV，正文只保留表格。"""
        columns = ["title", "price", "stock", "rating", "link", "image"]
        title = str(context.state.get("title") or "").strip() or context.state["url"]
        rows = []
        for index, item in enumerate(items, start=1):
            name = str(item.get("title") or "").replace("|", "\\|")
            link = str(item.get("link") or "")
            label = f"[{name}]({link})" if link else name
            rows.append(
                f"| {index} | {label} | {item.get('price') or ''} | "
                f"{item.get('stock') or ''} | {item.get('rating') or ''} |"
            )
        body = "\n".join(
            [
                f"# {title}",
                "",
                f"共识别 {len(items)} 个条目（页面结构：`{selector or '未记录'}`）。",
                "",
                "| # | 标题 | 价格 | 库存 | 评分 |",
                "|---|---|---|---|---|",
                *rows,
            ]
        )
        words = _count_words(body)
        article = (
            self._header(context, words, "结构化条目抽取", [f"> 条目数：{len(items)}"]) + body + "\n"
        )
        article_spec = context.artifact_store.write_text(context.task_id, "article.md", article)
        payload = {
            "url": context.state["url"],
            "title": title,
            "selector": selector,
            "count": len(items),
            "fields": columns,
            "items": items,
        }
        json_spec = context.artifact_store.write_text(
            context.task_id, "items.json", json.dumps(payload, ensure_ascii=False, indent=2)
        )
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(items)
        csv_spec = context.artifact_store.write_text(context.task_id, "items.csv", buffer.getvalue())

        context.state.update(
            article=body,
            extraction="structured",
            words=words,
            item_count=len(items),
            selector=selector,
            article_spec=article_spec,
        )
        return StepOutcome(
            output=f"识别到 {len(items)} 个条目，已生成条目表、JSON 和 CSV",
            artifacts=[article_spec, json_spec, csv_spec],
        )

    def _run_deep_research(self, context: TaskContext) -> StepOutcome:
        """有界 Deep Research：安全采集 ≤8 源、≤2 跳、证据抽取与观点级引用核验。"""
        # 沙箱浏览器共享单标签页，LangGraph Send 并发分支必须串行化页面导航与提取，防止多页互相覆盖抓出空壳。
        browser_lock = threading.Lock()

        def _clean_stub_markdown(raw: str) -> str:
            cleaned = _tidy_markdown(raw or "")
            # 过滤 Readability / Markdown 转换器在反爬或未加载完成时产出的 "Title: Content:" 空壳
            stripped = re.sub(r"(?im)^\s*(?:title|content|url\s*source)\s*[:：]\s*$", "", cleaned)
            stripped = re.sub(r"(?i)\btitle\s*[:：]\s*content\s*[:：]", "", stripped).strip()
            return cleaned if len(re.sub(r"\s+", "", stripped)) >= 40 else ""

        def _fetch_one(target_url: str) -> dict:
            # 轻量化优先：真实沙箱环境下先尝试直连 HTTP + trafilatura（不占浏览器锁，多页真并行）
            if settings.WEB_LIGHTWEIGHT_FETCH and isinstance(self.sandbox, SandboxAdapter):
                from backend.web_fetch import fetch_public_html

                light = fetch_public_html(target_url, timeout_s=min(10, settings.WEB_LIGHTWEIGHT_TIMEOUT_SECONDS))
                if light.get("ok"):
                    md = _clean_stub_markdown(str(light.get("markdown") or ""))
                    if md:
                        return {
                            "title": str(light.get("title") or target_url).strip(),
                            "markdown": md,
                            "links": list(light.get("links") or [])[:12],
                            "error": "",
                        }
                elif light.get("ssrf_blocked"):
                    return {"title": target_url, "markdown": "", "links": [], "error": f"SSRF_BLOCKED: {light.get('reason')}"}

            sandbox_lock = context.state.get("_sandbox_lock") or browser_lock
            with sandbox_lock:
                nav = self.sandbox.navigate(target_url, timeout_s=min(45, self.timeout_s))
                if not nav.get("success"):
                    err = (nav.get("error") or {}).get("message") or "页面打开失败"
                    return {"title": target_url, "markdown": "", "links": [], "error": err}
                nav_data = nav.get("data") or {}
                title = str(nav_data.get("title") or target_url).strip()
                html = ""
                if hasattr(self.sandbox, "get_page_html"):
                    hr = self.sandbox.get_page_html(settings.EXTRACT_MAX_HTML)
                    if hr.get("success"):
                        html = str((hr.get("data") or {}).get("html") or "")
                markdown = ""
                links: list[str] = []
                if html:
                    ext = extract_article(html, target_url)
                    markdown = _clean_stub_markdown(str(ext.get("markdown") or ""))
                    for m in re.finditer(r'href=["\'](https?://[^"\']+)["\']', html, re.I):
                        cand = m.group(1).strip()
                        if cand not in links:
                            links.append(cand)
                        if len(links) >= 12:
                            break
                if not markdown:
                    mr = self.sandbox.get_page_markdown()
                    if mr.get("success"):
                        markdown = _clean_stub_markdown(str((mr.get("data") or {}).get("markdown") or ""))
                if not markdown:
                    tr = self.sandbox.get_page_text()
                    if tr.get("success"):
                        markdown = _clean_stub_markdown(str((tr.get("data") or {}).get("text") or ""))
                for m in _MD_LINK.finditer(markdown):
                    cand = m.group(2).strip()
                    if cand.startswith(("http://", "https://")) and cand not in links:
                        links.append(cand)
                if not markdown:
                    return {
                        "title": title,
                        "markdown": "",
                        "links": links[:12],
                        "error": "页面正文为空或触发站点登录/反爬拦截，未提取到有效内容",
                    }
                return {"title": title, "markdown": markdown, "links": links[:12], "error": ""}

        res = run_deep_research_graph(
            research_goal=context.state["research_goal"],
            seed_urls=list(context.state.get("seed_urls") or []),
            fetch_url_fn=_fetch_one,
            strong_llm=self.llm,
            fast_llm=self.fast_llm,
            search_provider=self.search_provider,
            max_hops=int(context.params.get("max_hops") or settings.DEEP_RESEARCH_MAX_HOPS),
            max_sources=int(context.params.get("max_sources") or settings.DEEP_RESEARCH_MAX_SOURCES),
            thread_id=f"web-research-{context.task_id}",
        )
        context.state["deep_research"] = res
        source_specs: list[ArtifactSpec] = []
        for idx, src in enumerate(res["sources"], start=1):
            header = f"# [{idx}] {src['title']}\n\n> 来源：{src['url']}\n> 跳数：hop={src.get('hop', 0)}\n\n---\n\n"
            sp = context.artifact_store.write_text(context.task_id, f"source-{idx}.md", header + (src.get("markdown") or ""))
            source_specs.append(sp)
        return StepOutcome(
            output=f"有界深度研究采集完成：拆解 {len(res['sub_questions'])} 个子问题，有效来源 {len(res['sources'])} 篇",
            artifacts=source_specs,
        )

    def _capture_screenshot(self, context: TaskContext) -> StepOutcome:
        if self._is_deep_research(context):
            return StepOutcome(output="深度研究模式已保存全部来源正文，跳过单页截图")
        if context.state.get("skip_screenshot"):
            context.state.update(screenshot_spec=None, full_page=False)
            return StepOutcome(output="已通过备用通道获取正文，跳过浏览器整页截图")
        """保存整页截图，页面较长时也能在预览中看到完整内容；整页截图失败时自动回退首屏截图。"""
        task_dir = context.artifact_store.ensure_task_dir(context.task_id)
        screenshot_path = task_dir / "screenshot.png"
        full_page_used = True
        if context.state.get("lightweight_fetched"):
            # 轻量直连已完成正文提取，仅在截图瞬间按需加沙箱锁（最多等 15s，不因其他重任务阻塞整份导读交付）
            nav_timeout = min(25, max(15, int(self.timeout_s or 25)))
            with _acquire_sandbox_lock_optional(context, max_wait_s=15.0) as got_lock:
                if not got_lock:
                    context.state.update(screenshot_spec=None, full_page=False)
                    return StepOutcome(output="直连抓取已完成正文提取，沙箱当前繁忙，已跳过整页截图以优先交付导读")
                nav = self.sandbox.navigate(context.state["url"], timeout_s=nav_timeout)
                if not nav.get("success"):
                    context.state.update(screenshot_spec=None, full_page=False)
                    err_msg = str(((nav.get("error") or {}).get("message")) or "")[:120]
                    detail = f"（{err_msg}）" if err_msg else ""
                    return StepOutcome(output=f"直连抓取已完成正文提取，沙箱浏览器暂无法访问目标站{detail}，已跳过整页截图")
                result = self.sandbox.take_screenshot(screenshot_path, full_page=True)
                if not result.get("success"):
                    # 超长页面整页截图可能超内存或超时，自动回退首屏截图以保障截图产物交付
                    full_page_used = False
                    result = self.sandbox.take_screenshot(screenshot_path, full_page=False)
                if not result.get("success"):
                    context.state.update(screenshot_spec=None, full_page=False)
                    return StepOutcome(output="直连抓取已完成正文提取，截图服务暂不可用，已跳过整页截图")
        else:
            with _acquire_sandbox_lock_optional(context):
                result = self.sandbox.take_screenshot(screenshot_path, full_page=True)
                if not result.get("success"):
                    full_page_used = False
                    result = self.sandbox.take_screenshot(screenshot_path, full_page=False)
            if not result["success"]:
                error = result["error"]
                raise StepExecutionError(error["code"], error["message"])
        spec = ArtifactSpec(
            filename="screenshot.png",
            content_type="image/png",
            size_bytes=screenshot_path.stat().st_size,
        )
        context.state.update(screenshot_spec=spec, full_page=full_page_used)
        size_kb = max(1, round(spec.size_bytes / 1024))
        label = "整页截图" if full_page_used else "首屏截图（整页截图回退）"
        return StepOutcome(output=f"{label}已保存，大小约 {size_kb} KB", artifacts=[spec])

    def _goal_instruction(self, context: TaskContext) -> str:
        raw = str(context.params.get("goal") or "").strip()
        if not raw:
            return ""
        return GOAL_PRESETS.get(raw, raw)[:500]

    def _declared_fields(self, context: TaskContext) -> list[tuple[str, str]]:
        raw = context.params.get("fields") or []
        fields: list[tuple[str, str]] = []
        for item in raw if isinstance(raw, list) else []:
            if isinstance(item, dict):
                name = str(item.get("name") or "").strip()
                desc = str(item.get("description") or item.get("desc") or "").strip()
            else:
                name, _, desc = str(item).partition(":")
                name, desc = name.strip(), desc.strip()
            if name:
                fields.append((name[:40], desc[:120]))
        return fields[:8]

    def _extract_fields(
        self, fields: list[tuple[str, str]], markdown: str, context: TaskContext
    ) -> list[dict[str, str]]:
        listing = "\n".join(f"- {name}：{desc or '按名称理解'}" for name, desc in fields)
        data = self.llm.chat_json(
            [
                {"role": "system", "content": FIELDS_SYSTEM},
                {"role": "user", "content": f"字段：\n{listing}\n\n正文：\n{markdown[:10000]}"},
            ]
        )
        rows = [row for row in (data.get("rows") or []) if isinstance(row, dict)]
        normalized = []
        for row in rows:
            normalized.append({name: str(row.get(name) or "无数据") for name, _ in fields})

        payload = json.dumps(normalized, ensure_ascii=False, indent=2)
        spec = context.artifact_store.write_bytes(
            context.task_id, "fields.json", payload.encode("utf-8"), "application/json; charset=utf-8"
        )
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=[name for name, _ in fields])
        writer.writeheader()
        writer.writerows(normalized)
        csv_spec = context.artifact_store.write_bytes(
            context.task_id, "fields.csv", buffer.getvalue().encode("utf-8"), "text/csv; charset=utf-8"
        )
        context.state["field_specs"] = [
            ArtifactSpec("fields.json", spec.content_type, spec.size_bytes),
            ArtifactSpec("fields.csv", csv_spec.content_type, csv_spec.size_bytes),
        ]
        return normalized

    @staticmethod
    def _short_title(title: str) -> str:
        text = str(title or "").strip()
        lowered = text.lower()
        if any(mark in lowered for mark in ("未找到", "404", "not found", "page not found")):
            return "网页资料整理"
        for sep in (" | ", " — ", " - ", "：", ":"):
            if sep in text:
                head = text.split(sep)[0].strip()
                if head:
                    return head[:18]
        return text[:18] or "网页资料整理"

    def _write_report(self, context: TaskContext) -> StepOutcome:
        """生成轻量元数据报告；正文本身在 article.md，截图在 screenshot.png；深度研究模式输出 research-report.md。"""
        if self._is_deep_research(context):
            res = context.state["deep_research"]
            goal = context.state["research_goal"]
            report_md = res["report_markdown"]
            report_spec = context.artifact_store.write_text(context.task_id, "research-report.md", report_md)
            evidence_payload = {
                "mode": "deep_research",
                "research_goal": goal,
                "sub_questions": res["sub_questions"],
                "sources": [
                    {"index": idx, "title": s["title"], "url": s["url"], "hop": s.get("hop", 0), "excerpt": s.get("excerpt", "")}
                    for idx, s in enumerate(res["sources"], start=1)
                ],
                "gaps": res["gaps"],
                "citation_audit": res["citation_audit"],
                "degraded": res["degraded"],
                "error": res["error"],
                "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            ev_spec = context.artifact_store.write_text(
                context.task_id,
                "research-evidence.json",
                json.dumps(evidence_payload, ensure_ascii=False, indent=2),
            )
            digest_spec = context.artifact_store.write_text(
                context.task_id,
                "web-digest.json",
                json.dumps(evidence_payload, ensure_ascii=False, indent=2),
            )
            words = _count_words(report_md)
            conclusion = _brief_text(report_md, limit=260) or f"完成「{goal}」有界深度研究，覆盖 {len(res['sources'])} 篇来源。"
            return StepOutcome(
                output=f"有界深度研究报告已生成：{len(res['sources'])} 篇来源，{words} 词",
                artifacts=[report_spec, ev_spec, digest_spec],
                result={
                    "kind": "web_digest",
                    "mode": "deep_research",
                    "message": "有界深度研究完成",
                    "title": f"深度研究：{goal[:40]}",
                    "label": f"深研 · {goal[:18]}",
                    "url": context.state.get("url") or "",
                    "research_goal": goal,
                    "sub_questions": res["sub_questions"],
                    "source_count": len(res["sources"]),
                    "citation_audit": res["citation_audit"],
                    "words": words,
                    "reading_time_minutes": max(1, round(words / 250)),
                    "extraction": "deep_research",
                    "conclusion": conclusion,
                    "degraded": bool(res["degraded"]),
                    "summary_error": res["error"] or None,
                    "excerpt": conclusion,
                },
            )
        markdown = context.state["article"]
        words = _count_words(markdown)
        reading_minutes = max(1, round(words / 300))
        brief = _brief_text(markdown)
        screenshot_spec = context.state.get("screenshot_spec")
        screenshot_bytes = screenshot_spec.size_bytes if screenshot_spec is not None else 0

        extra_artifacts: list[ArtifactSpec] = []
        notes: list[str] = []
        goal_label = ""
        reading_words = 0
        field_rows: list[dict[str, str]] = []
        fields = self._declared_fields(context)
        llm_ready = bool(self.llm and getattr(self.llm, "available", lambda: False)())
        digest_label = ""
        digest_text = ""
        digest_error = ""

        goal = self._goal_instruction(context)
        if goal:
            goal_label = GOAL_LABELS.get(str(context.params.get("goal") or ""), goal)[:40]
            if not llm_ready:
                notes.append("未配置模型，已跳过精读")
            else:
                try:
                    _chat_fn = getattr(self.llm, "chat_complete", None) or self.llm.chat
                    reading_body = _slice_markdown_for_llm(markdown, 32_000)
                    result = _chat_fn(
                        [
                            {"role": "system", "content": READING_SYSTEM},
                            {
                                "role": "user",
                                "content": f"阅读目标：{goal}\n\n正文：\n{reading_body}",
                            },
                        ],
                        max_tokens=2800,
                    )
                    reading = self._header(context, words, "目标精读") + result.text.strip() + "\n"
                    spec = context.artifact_store.write_bytes(
                        context.task_id, "reading.md", reading.encode("utf-8"), "text/markdown; charset=utf-8"
                    )
                    extra_artifacts.append(ArtifactSpec("reading.md", spec.content_type, spec.size_bytes))
                    reading_words = _count_words(result.text)
                    notes.append("已生成目标精读")
                except LLMError as exc:
                    notes.append(f"精读生成失败：{exc.code}")

        if fields and llm_ready:
            try:
                field_rows = self._extract_fields(fields, markdown, context)
            except LLMError as exc:
                notes.append(f"字段抽取失败：{exc.code}")

        if not llm_ready:
            digest_error = "LLM_NOT_CONFIGURED"
            notes.append("未配置模型，已跳过内容导读")
        else:
            try:
                _chat_fn = getattr(self.llm, "chat_complete", None) or self.llm.chat
                digest_body = _slice_markdown_for_llm(markdown, 32_000)
                try:
                    intro = _chat_fn(
                        [
                            {"role": "system", "content": DIGEST_SYSTEM},
                            {
                                "role": "user",
                                "content": (
                                    f"页面标题：{context.state['title'] or '未获取'}\n"
                                    f"页面地址：{context.state['url']}\n\n"
                                    f"正文：\n{digest_body}"
                                ),
                            },
                        ],
                        max_tokens=2800,
                        timeout=75,
                        retries=1,
                    )
                except TypeError:
                    # 兼容单元测试中不接受 timeout/retries 关键字参数的轻量 FakeLLM
                    intro = _chat_fn(
                        [
                            {"role": "system", "content": DIGEST_SYSTEM},
                            {
                                "role": "user",
                                "content": (
                                    f"页面标题：{context.state['title'] or '未获取'}\n"
                                    f"页面地址：{context.state['url']}\n\n"
                                    f"正文：\n{digest_body}"
                                ),
                            },
                        ],
                        max_tokens=2800,
                    )
                lines = intro.text.strip().splitlines()
                if lines and re.match(r"^标题[：:]", lines[0].strip()):
                    digest_label = re.sub(r"^标题[：:]\s*", "", lines[0].strip())[:24]
                    digest_text = "\n".join(lines[1:]).strip()
                else:
                    digest_text = intro.text.strip()
                if not digest_text or digest_text.strip(" 。.!！?？\n") in {
                    "正文信息",
                    "正文信息不足",
                    "暂无",
                    "无",
                }:
                    digest_text = ""
                    digest_error = "EMPTY_SUMMARY"
                    notes.append("内容导读为空，已跳过")
                else:
                    digest = self._header(context, words, "内容导读") + digest_text + "\n"
                    spec = context.artifact_store.write_bytes(
                        context.task_id,
                        "digest.md",
                        digest.encode("utf-8"),
                        "text/markdown; charset=utf-8",
                    )
                    extra_artifacts.append(
                        ArtifactSpec("digest.md", spec.content_type, spec.size_bytes)
                    )
                    notes.append("已生成内容导读")
            except LLMError as exc:
                digest_error = exc.code
                notes.append(f"内容导读生成失败：{exc.code}，已降级输出正文摘录")
            except Exception as exc:  # noqa: BLE001 - 导读失败不应让整理任务失败
                digest_error = "SUMMARY_FAILED"
                notes.append(f"内容导读生成失败：{type(exc).__name__}，已降级输出正文摘录")

            # 模型导读因超时/网络波动失败时，基于已提取正文降级生成结构化摘录版 digest.md，避免只交付截图无导读
            if not digest_text and digest_error and digest_error != "EMPTY_SUMMARY" and markdown.strip():
                fallback_body = (
                    "> 模型导读暂不可用（" + digest_error + "），以下为基于已提取正文的快速结构化摘录，可直接追问继续解读。\n\n"
                    "## 核心摘录\n\n"
                    + (brief or markdown[:1200])
                    + "\n\n## 正文节选\n\n"
                    + markdown[:4000]
                )
                digest = self._header(context, words, "内容导读（快速摘录）") + fallback_body + "\n"
                spec = context.artifact_store.write_bytes(
                    context.task_id,
                    "digest.md",
                    digest.encode("utf-8"),
                    "text/markdown; charset=utf-8",
                )
                extra_artifacts.append(
                    ArtifactSpec("digest.md", spec.content_type, spec.size_bytes)
                )

        report = {
            "url": context.state["url"],
            "title": context.state["title"],
            "http_status": context.state["http_status"],
            "load_time_ms": context.state["load_time_ms"],
            "extraction": context.state["extraction"],
            "full_page": context.state["full_page"],
            "structured": {
                "detected": bool(context.state.get("item_count")),
                "count": context.state.get("item_count", 0),
                "selector": context.state.get("selector", ""),
                "fields": ["title", "price", "stock", "rating", "link", "image"]
                if context.state.get("item_count")
                else [],
            },
            "crawler": {
                "engine": "Direct HTTP (trafilatura)" if context.state.get("lightweight_fetched") else "AIO Sandbox Chromium",
                "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "final_url": context.state["url"],
                "http_status": context.state["http_status"],
                "load_time_ms": context.state["load_time_ms"],
                "items": context.state.get("item_count", 0),
            },
            "content": {
                "characters": len(markdown),
                "words": words,
                "reading_time_minutes": reading_minutes,
                "headings": len(_HEADING.findall(markdown)),
                "links": len(_LINK.findall(markdown)),
                "images": len(_IMAGE.findall(markdown)),
            },
            "screenshot_bytes": screenshot_bytes,
            "reading": {"goal": goal_label, "words": reading_words},
            "fields": {"declared": len(fields), "rows": len(field_rows)},
            "summary": {
                "label": digest_label or self._short_title(context.state["title"]),
                "conclusion": digest_text or brief,
                "degraded": bool(digest_error),
                "error": digest_error,
                "excerpt": brief,
            },
            "notes": notes,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        spec = context.artifact_store.write_text(
            context.task_id,
            "web-digest.json",
            json.dumps(report, ensure_ascii=False, indent=2),
        )
        artifacts = [spec, *extra_artifacts, *context.state.get("field_specs", [])]
        return StepOutcome(
            output=f"网页资料整理完成：{words} 词，约 {reading_minutes} 分钟阅读",
            artifacts=artifacts,
            result={
                "kind": "web_digest",
                "message": "网页资料整理完成",
                "title": context.state["title"],
                "url": context.state["url"],
                "http_status": context.state["http_status"],
                "words": words,
                "reading_time_minutes": reading_minutes,
                "extraction": context.state["extraction"],
                "full_page": True,
                "screenshot_bytes": screenshot_bytes,
                "item_count": context.state.get("item_count", 0),
                "goal": goal_label,
                "reading_words": reading_words,
                "field_count": len(fields),
                "field_rows": len(field_rows),
                "label": digest_label or self._short_title(context.state["title"]),
                "conclusion": digest_text or brief,
                "degraded": bool(digest_error),
                "summary_error": digest_error,
                "excerpt": brief,
            },
        )
