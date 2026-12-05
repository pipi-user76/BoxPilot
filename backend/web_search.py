"""文件职责：可插拔外部搜索适配器（Tavily / Serper / Brave），未配置密钥时自动降级到免密钥公网检索（DuckDuckGo / Bing / Wikipedia）。"""

from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import gzip
import html
import json
import re
from typing import Any, Protocol
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from backend.config import settings
from backend.validation import validate_public_url

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

# 免密钥公网检索阶段自动避开强反爬/强制登录墙域名，提升有效正文命中率（用户手动输入的种子 URL 不受此限）
_PUBLIC_SEARCH_BLOCKED_HOSTS: tuple[str, ...] = (
    "zhihu.com",
    "xiaohongshu.com",
    "douyin.com",
    "weibo.com",
    "baijiahao.baidu.com",
    "mp.weixin.qq.com",
    "pinterest.com",
    "instagram.com",
    "facebook.com",
    "tiktok.com",
)

# 明显属于导航/登录/条款/聚合页的噪声路径（自动发现阶段剔除，减少无关来源）
_NOISE_PATH_RE = re.compile(
    r"/(?:login|signin|signup|register|logout|account|profile|settings|privacy|terms|legal|"
    r"cookie|about|contact|careers|jobs|pricing|cart|checkout|search|tag|tags|category|"
    r"categories|author|archive|feed|rss|sitemap)(?:/|$)",
    re.I,
)
_BINARY_EXT_RE = re.compile(r"\.(?:jpg|jpeg|png|gif|webp|svg|ico|css|js|zip|rar|tar|gz|mp4|mp3|avi|exe|dmg)(?:$|\?)", re.I)


def _is_login_wall_host(url: str) -> bool:
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return any(host == blocked or host.endswith("." + blocked) for blocked in _PUBLIC_SEARCH_BLOCKED_HOSTS)


def is_low_value_search_url(url: str) -> bool:
    """识别明显非正文页面的噪声链接（登录/隐私条款/分类聚合/静态资源等）。"""
    parsed = urllib.parse.urlparse(url or "")
    path = (parsed.path or "").strip()
    if _BINARY_EXT_RE.search(path):
        return True
    if _NOISE_PATH_RE.search(path):
        return True
    return False


@dataclass(frozen=True)
class SearchResultItem:
    title: str
    url: str
    snippet: str = ""
    source: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "title": self.title,
            "url": self.url,
            "snippet": self.snippet,
            "source": self.source,
        }


class SearchProvider(Protocol):
    def available(self) -> bool: ...
    def search(self, query: str, *, max_results: int = 6) -> list[SearchResultItem]: ...


def _strip_tags(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", raw or "")
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _unwrap_ddg_href(href: str) -> str:
    raw = html.unescape((href or "").strip())
    if raw.startswith("//"):
        raw = "https:" + raw
    parsed = urllib.parse.urlparse(raw)
    if "duckduckgo.com" in (parsed.hostname or "").lower() and parsed.path.startswith("/l/"):
        qs = urllib.parse.parse_qs(parsed.query)
        target = (qs.get("uddg") or [""])[0]
        if target:
            return urllib.parse.unquote(target)
    return raw


def _unwrap_bing_href(href: str) -> str:
    """解码 Bing 搜索结果中的 /ck/a?...&u=a1<base64> 跳转链接，还原真实目标 URL。"""
    raw = html.unescape((href or "").strip())
    parsed = urllib.parse.urlparse(raw)
    if "bing.com" in (parsed.hostname or "").lower() and parsed.path.startswith("/ck/"):
        qs = urllib.parse.parse_qs(parsed.query)
        encoded = (qs.get("u") or [""])[0]
        if encoded.startswith("a1") and len(encoded) > 4:
            payload = encoded[2:]
            payload += "=" * (-len(payload) % 4)
            try:
                decoded = base64.urlsafe_b64decode(payload.encode("ascii")).decode("utf-8", errors="ignore").strip()
                if decoded.startswith(("http://", "https://")):
                    return decoded
            except Exception:  # noqa: BLE001
                pass
    return raw


class PluggableSearchProvider:
    """标准库实现的轻量外部搜索客户端；支持商业 API 与免配置公网检索兜底，全部 URL 均经 url_guard 校验。"""

    def __init__(
        self,
        *,
        provider: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout_s: int = 12,
        enable_public_fallback: bool = True,
    ) -> None:
        self.provider = (provider if provider is not None else settings.SEARCH_PROVIDER).strip().lower()
        self.api_key = (api_key if api_key is not None else settings.SEARCH_API_KEY).strip()
        self.base_url = (base_url if base_url is not None else settings.SEARCH_API_BASE_URL).strip()
        self.timeout_s = timeout_s
        self.enable_public_fallback = enable_public_fallback

    def has_configured_api(self) -> bool:
        return bool(self.provider in {"tavily", "serper", "brave"} and self.api_key)

    def available(self) -> bool:
        return self.has_configured_api()

    def _filter_safe(self, raw_items: list[SearchResultItem], limit: int) -> list[SearchResultItem]:
        # 全部外部搜索结果强制通过 SSRF 校验，防止恶意重定向或内网探测
        safe: list[SearchResultItem] = []
        seen: set[str] = set()
        for item in raw_items:
            if not item.url:
                continue
            try:
                safe_url = validate_public_url(item.url)
            except Exception:  # noqa: BLE001
                continue
            if safe_url in seen:
                continue
            seen.add(safe_url)
            safe.append(SearchResultItem(title=item.title, url=safe_url, snippet=item.snippet, source=item.source))
            if len(safe) >= limit:
                break
        return safe

    def search_public(self, query: str, *, max_results: int = 6) -> list[SearchResultItem]:
        """无种子 URL 且未配置商业搜索 API 时的免密钥公网检索兜底（全量过 url_guard 并避开强登录墙与噪声路径）。"""
        if not self.enable_public_fallback or self.provider in {"none", "off", "disabled"} or not query.strip():
            return []
        limit = max(1, min(10, int(max_results)))
        raw = self._search_public_fallback(query, min(16, limit * 2 + 4))
        open_items = [
            item
            for item in raw
            if not _is_login_wall_host(item.url) and not is_low_value_search_url(item.url)
        ]
        return self._filter_safe(open_items, limit)

    def search(self, query: str, *, max_results: int = 6) -> list[SearchResultItem]:
        if not self.available() or not query.strip():
            return []
        limit = max(1, min(8, int(max_results)))
        raw_items: list[SearchResultItem] = []
        try:
            if self.provider == "tavily":
                raw_items = self._search_tavily(query, limit)
            elif self.provider == "serper":
                raw_items = self._search_serper(query, limit)
            elif self.provider == "brave":
                raw_items = self._search_brave(query, limit)
        except Exception:  # noqa: BLE001
            raw_items = []
        return self._filter_safe(raw_items, limit)

    def _get_text(self, url: str, *, headers: dict[str, str] | None = None, timeout: int | None = None) -> str:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": _DEFAULT_UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8", **(headers or {})},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout or self.timeout_s) as resp:
            raw = resp.read()
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            return raw.decode("utf-8", errors="replace")

    def _post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": _DEFAULT_UA, **headers},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    def _search_public_fallback(self, query: str, limit: int) -> list[SearchResultItem]:
        """免密钥公网检索：并发调用多个开放检索通道（Bing 解码、DuckDuckGo、HN Algolia、arXiv、Wikipedia 全文），6 秒快速收敛。"""
        has_ascii_words = bool(re.search(r"[A-Za-z]{2,}", query))
        engines: list[Any] = [
            self._search_bing_html,
            self._search_duckduckgo_html,
            self._search_wikipedia,
        ]
        if has_ascii_words:
            engines = [
                self._search_hackernews,
                self._search_stackoverflow,
                self._search_github_repos,
                self._search_arxiv,
                *engines,
            ]

        per_engine = max(3, min(6, limit))

        def _call(fn) -> list[SearchResultItem]:
            try:
                return fn(query, per_engine)
            except Exception:  # noqa: BLE001
                return []

        items: list[SearchResultItem] = []
        with ThreadPoolExecutor(max_workers=len(engines)) as pool:
            for batch in pool.map(_call, engines):
                items.extend(batch)
                if len(items) >= limit * 2:
                    break
        return items[: limit * 2]

    def _search_hackernews(self, query: str, limit: int) -> list[SearchResultItem]:
        """Hacker News Algolia 官方免密钥检索 API：精准召回工程博客、技术评测与开源实践。"""
        qs = urllib.parse.urlencode({"query": query[:120], "tags": "story", "hitsPerPage": str(max(4, limit * 2))})
        raw = self._get_text(f"https://hn.algolia.com/api/v1/search?{qs}", timeout=min(self.timeout_s, 6))
        data = json.loads(raw)
        results: list[SearchResultItem] = []
        for hit in data.get("hits") or []:
            url = str(hit.get("url") or "").strip()
            title = str(hit.get("title") or "").strip()[:160]
            if not url.startswith(("http://", "https://")) or not title:
                continue
            points = hit.get("points") or 0
            comments = hit.get("num_comments") or 0
            snippet = f"Hacker News 讨论（{points} 赞 / {comments} 评论）：{title}"
            results.append(SearchResultItem(title=title, url=url, snippet=snippet, source="hackernews"))
            if len(results) >= limit:
                break
        return results

    def _search_stackoverflow(self, query: str, limit: int) -> list[SearchResultItem]:
        """StackExchange 官方免密钥检索 API：精准召回工程实现、排障与框架机制对比问答。"""
        ascii_q = " ".join(re.findall(r"[A-Za-z][A-Za-z0-9_+.\-]{1,24}", query)[:6])
        if not ascii_q:
            return []
        qs = urllib.parse.urlencode({
            "order": "desc",
            "sort": "relevance",
            "q": ascii_q,
            "site": "stackoverflow",
            "pagesize": str(max(3, limit)),
        })
        raw = self._get_text(
            f"https://api.stackexchange.com/2.3/search/advanced?{qs}",
            headers={"User-Agent": "BoxPilotResearch/3.4", "Accept": "application/json"},
            timeout=min(self.timeout_s, 6),
        )
        data = json.loads(raw)
        results: list[SearchResultItem] = []
        for item in data.get("items") or []:
            url = str(item.get("link") or "").strip()
            title = html.unescape(str(item.get("title") or "").strip())[:160]
            if not url.startswith(("http://", "https://")) or not title:
                continue
            tags = ", ".join(str(t) for t in (item.get("tags") or [])[:5])
            snippet = f"StackOverflow 技术问答（score={item.get('score', 0)}, tags={tags}）：{title}"
            results.append(SearchResultItem(title=title, url=url, snippet=snippet, source="stackoverflow"))
            if len(results) >= limit:
                break
        return results

    def _search_github_repos(self, query: str, limit: int) -> list[SearchResultItem]:
        """GitHub Search 官方免密钥 API：精准召回开源框架、文档与工程参考实现。"""
        ascii_q = " ".join(re.findall(r"[A-Za-z][A-Za-z0-9_+.\-]{1,24}", query)[:5])
        if not ascii_q:
            return []
        qs = urllib.parse.urlencode({"q": ascii_q, "sort": "stars", "per_page": str(max(3, limit))})
        raw = self._get_text(
            f"https://api.github.com/search/repositories?{qs}",
            headers={"User-Agent": "BoxPilotResearch/3.4", "Accept": "application/vnd.github+json"},
            timeout=min(self.timeout_s, 6),
        )
        data = json.loads(raw)
        results: list[SearchResultItem] = []
        for item in data.get("items") or []:
            url = str(item.get("html_url") or "").strip()
            full_name = str(item.get("full_name") or "").strip()
            desc = str(item.get("description") or "").strip()[:260]
            if not url.startswith("https://") or not full_name:
                continue
            stars = item.get("stargazers_count") or 0
            title = f"{full_name}: {desc[:90]}" if desc else full_name
            snippet = f"GitHub 开源项目（{stars} stars）：{desc}"
            results.append(SearchResultItem(title=title[:160], url=url, snippet=snippet[:320], source="github"))
            if len(results) >= limit:
                break
        return results

    def _search_arxiv(self, query: str, limit: int) -> list[SearchResultItem]:
        """arXiv 官方免密钥检索 API：精准召回英文技术/算法研究论文。"""
        ascii_terms = [t for t in re.findall(r"[A-Za-z][A-Za-z0-9_\-]{1,24}", query) if len(t) >= 2][:4]
        if not ascii_terms:
            return []
        expr = " AND ".join(f"all:{t}" for t in ascii_terms)
        qs = urllib.parse.urlencode({"search_query": expr, "max_results": str(max(3, limit)), "sortBy": "relevance"})
        raw = self._get_text(f"https://export.arxiv.org/api/query?{qs}", timeout=min(self.timeout_s, 7))
        root = ET.fromstring(raw)
        ns = {"a": "http://www.w3.org/2005/Atom"}
        results: list[SearchResultItem] = []
        for entry in root.findall("a:entry", ns):
            url = (entry.findtext("a:id", "", ns) or "").strip().replace("http://", "https://")
            title = re.sub(r"\s+", " ", entry.findtext("a:title", "", ns) or "").strip()[:160]
            summary = re.sub(r"\s+", " ", entry.findtext("a:summary", "", ns) or "").strip()[:320]
            if url.startswith("https://") and title:
                results.append(SearchResultItem(title=title, url=url, snippet=summary, source="arxiv"))
            if len(results) >= limit:
                break
        return results

    def _search_duckduckgo_html(self, query: str, limit: int) -> list[SearchResultItem]:
        qs = urllib.parse.urlencode({"q": query})
        body = self._get_text(f"https://html.duckduckgo.com/html/?{qs}", timeout=min(self.timeout_s, 6))
        pattern = re.compile(
            r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            re.I | re.S,
        )
        snippets = re.findall(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div|span)>', body, re.I | re.S)
        results: list[SearchResultItem] = []
        for idx, m in enumerate(pattern.finditer(body)):
            url = _unwrap_ddg_href(m.group(1))
            title = _strip_tags(m.group(2))[:160]
            snippet = _strip_tags(snippets[idx])[:320] if idx < len(snippets) else ""
            if url.startswith(("http://", "https://")) and title:
                results.append(SearchResultItem(title=title, url=url, snippet=snippet, source="duckduckgo"))
            if len(results) >= limit:
                break
        return results

    def _search_bing_html(self, query: str, limit: int) -> list[SearchResultItem]:
        qs = urllib.parse.urlencode({"q": query, "count": str(limit + 4)})
        body = self._get_text(f"https://www.bing.com/search?{qs}", timeout=min(self.timeout_s, 6))
        results: list[SearchResultItem] = []
        for block in re.findall(r'<li[^>]+class="b_algo"[^>]*>(.*?)</li>', body, re.I | re.S):
            m = re.search(r'<h2[^>]*>.*?<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', block, re.I | re.S)
            if not m:
                continue
            url = _unwrap_bing_href(m.group(1))
            title = _strip_tags(m.group(2))[:160]
            snip_m = re.search(r"<p[^>]*>(.*?)</p>", block, re.I | re.S)
            snippet = _strip_tags(snip_m.group(1))[:320] if snip_m else ""
            if url.startswith(("http://", "https://")) and title and "bing.com/ck/" not in url.lower():
                results.append(SearchResultItem(title=title, url=url, snippet=snippet, source="bing"))
            if len(results) >= limit:
                break
        return results

    def _search_wikipedia(self, query: str, limit: int) -> list[SearchResultItem]:
        """使用规范 Bot User-Agent 与 list=search 全文检索接口，避免 429 与前缀匹配空结果。"""
        has_cjk = bool(re.search(r"[\u4e00-\u9fff]", query))
        hosts = ["zh.wikipedia.org", "en.wikipedia.org"] if has_cjk else ["en.wikipedia.org", "zh.wikipedia.org"]
        wiki_headers = {"User-Agent": "BoxPilotResearch/3.4 (https://github.com/pipi-user76/BoxPilot)"}
        results: list[SearchResultItem] = []
        for host in hosts:
            if len(results) >= limit:
                break
            qs = urllib.parse.urlencode(
                {
                    "action": "query",
                    "list": "search",
                    "srsearch": query[:100],
                    "srlimit": str(min(4, limit - len(results))),
                    "format": "json",
                }
            )
            try:
                raw = self._get_text(f"https://{host}/w/api.php?{qs}", headers=wiki_headers, timeout=min(self.timeout_s, 6))
                parsed = json.loads(raw)
                hits = (parsed.get("query") or {}).get("search") or []
                for item in hits:
                    title = str(item.get("title") or "").strip()[:160]
                    if not title:
                        continue
                    slug = urllib.parse.quote(title.replace(" ", "_"))
                    url = f"https://{host}/wiki/{slug}"
                    snippet = _strip_tags(str(item.get("snippet") or ""))[:320]
                    results.append(SearchResultItem(title=title, url=url, snippet=snippet, source="wikipedia"))
            except Exception:  # noqa: BLE001
                continue
        return results

    def _search_tavily(self, query: str, limit: int) -> list[SearchResultItem]:
        url = self.base_url or "https://api.tavily.com/search"
        data = self._post_json(
            url,
            {"api_key": self.api_key, "query": query, "max_results": limit, "search_depth": "basic"},
            {},
        )
        return [
            SearchResultItem(
                title=str(r.get("title") or "")[:160],
                url=str(r.get("url") or "").strip(),
                snippet=str(r.get("content") or "")[:360],
                source="tavily",
            )
            for r in (data.get("results") or [])
            if isinstance(r, dict)
        ]

    def _search_serper(self, query: str, limit: int) -> list[SearchResultItem]:
        url = self.base_url or "https://google.serper.dev/search"
        data = self._post_json(url, {"q": query, "num": limit}, {"X-API-KEY": self.api_key})
        return [
            SearchResultItem(
                title=str(r.get("title") or "")[:160],
                url=str(r.get("link") or "").strip(),
                snippet=str(r.get("snippet") or "")[:360],
                source="serper",
            )
            for r in (data.get("organic") or [])
            if isinstance(r, dict)
        ]

    def _search_brave(self, query: str, limit: int) -> list[SearchResultItem]:
        qs = urllib.parse.urlencode({"q": query, "count": limit})
        url = (self.base_url or "https://api.search.brave.com/res/v1/web/search") + f"?{qs}"
        raw = self._get_text(url, headers={"Accept": "application/json", "X-Subscription-Token": self.api_key})
        data = json.loads(raw)
        web = (data.get("web") or {}).get("results") or []
        return [
            SearchResultItem(
                title=str(r.get("title") or "")[:160],
                url=str(r.get("url") or "").strip(),
                snippet=str(r.get("description") or "")[:360],
                source="brave",
            )
            for r in web
            if isinstance(r, dict)
        ]


default_search_provider = PluggableSearchProvider()
