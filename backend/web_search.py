"""文件职责：可插拔外部搜索适配器（Tavily / Serper / Brave），未配置时优雅降级提示走种子 URL 拓展。"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Protocol
import urllib.error
import urllib.parse
import urllib.request

from backend.config import settings
from backend.validation import validate_public_url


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


class PluggableSearchProvider:
    """标准库实现的轻量外部搜索客户端，所有返回 URL 均经过 url_guard SSRF 安全过滤。"""

    def __init__(
        self,
        *,
        provider: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout_s: int = 20,
    ) -> None:
        self.provider = (provider if provider is not None else settings.SEARCH_PROVIDER).strip().lower()
        self.api_key = (api_key if api_key is not None else settings.SEARCH_API_KEY).strip()
        self.base_url = (base_url if base_url is not None else settings.SEARCH_API_BASE_URL).strip()
        self.timeout_s = timeout_s

    def available(self) -> bool:
        return bool(self.provider and self.api_key)

    def search(self, query: str, *, max_results: int = 6) -> list[SearchResultItem]:
        if not self.available() or not query.strip():
            return []
        limit = max(1, min(8, int(max_results)))
        raw_items: list[SearchResultItem] = []
        if self.provider == "tavily":
            raw_items = self._search_tavily(query, limit)
        elif self.provider == "serper":
            raw_items = self._search_serper(query, limit)
        elif self.provider == "brave":
            raw_items = self._search_brave(query, limit)
        else:
            return []

        # 全部外部搜索结果强制通过 SSRF 校验，防止恶意重定向或内网探测
        safe: list[SearchResultItem] = []
        for item in raw_items:
            if not item.url:
                continue
            try:
                safe_url = validate_public_url(item.url)
            except Exception:  # noqa: BLE001
                continue
            safe.append(SearchResultItem(title=item.title, url=safe_url, snippet=item.snippet, source=item.source))
            if len(safe) >= limit:
                break
        return safe

    def _post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", **headers},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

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
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "X-Subscription-Token": self.api_key},
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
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
