"""文件职责：轻量静态网页直连抓取器（httpx + trafilatura + SSRF 防护），用于减少 2C4G 环境下单沙箱浏览器占用与排队。"""

from __future__ import annotations

import html as html_lib
import re
import time
from typing import Any
from urllib.parse import urljoin

import httpx

from backend.config import settings
from backend.extract import extract_article
from backend.validation import ValidationFailure, validate_public_url

_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)
_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_HREF_RE = re.compile(r'href=["\']([^"\'#]+)["\']', re.I)
_BOT_SHELL_PATTERNS = (
    re.compile(r"enable\s+javascript|please\s+turn\s+on\s+javascript|javascript\s+is\s+required", re.I),
    re.compile(r"just\s+a\s+moment|checking\s+your\s+browser|attention\s+required!\s*\|\s*cloudflare", re.I),
    re.compile(r"请开启\s*javascript|安全验证|人机验证|访问受限|登录后查看全部", re.I),
)


def _extract_html_title(raw_html: str) -> str:
    m = _TITLE_RE.search(raw_html or "")
    if not m:
        return ""
    title = html_lib.unescape(re.sub(r"<[^>]+>", " ", m.group(1)))
    return re.sub(r"\s+", " ", title).strip()[:200]


def _extract_public_links(raw_html: str, base_url: str, *, limit: int = 12) -> list[str]:
    links: list[str] = []
    seen: set[str] = set()
    for m in _HREF_RE.finditer(raw_html or ""):
        href = html_lib.unescape(m.group(1).strip())
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "data:")):
            continue
        resolved = urljoin(base_url, href)
        if not resolved.startswith(("http://", "https://")) or resolved in seen:
            continue
        seen.add(resolved)
        links.append(resolved)
        if len(links) >= limit:
            break
    return links


def _looks_like_shell(title: str, markdown: str) -> bool:
    sample = f"{title}\n{markdown[:500]}"
    compact_len = len(re.sub(r"\s+", "", markdown))
    if compact_len < 120:
        return True
    if compact_len < 500 and any(p.search(sample) for p in _BOT_SHELL_PATTERNS):
        return True
    return False


def fetch_public_html(
    url: str,
    *,
    timeout_s: int | None = None,
    max_bytes: int | None = None,
) -> dict[str, Any]:
    """直连抓取公网静态 HTML 并用 trafilatura 提取正文；遇动态渲染/反爬空壳时返回 ok=False 供沙箱浏览器回退。"""
    try:
        safe_url = validate_public_url(url)
    except ValidationFailure as exc:
        return {"ok": False, "ssrf_blocked": True, "reason": str(exc)}

    timeout = max(3, int(timeout_s or getattr(settings, "WEB_LIGHTWEIGHT_TIMEOUT_SECONDS", 12)))
    limit_bytes = max(64_000, int(max_bytes or getattr(settings, "EXTRACT_MAX_HTML", 1_500_000)))
    started = time.monotonic()

    try:
        with httpx.Client(
            follow_redirects=True,
            max_redirects=5,
            timeout=httpx.Timeout(timeout, connect=min(6.0, float(timeout))),
            headers={
                "User-Agent": _DEFAULT_UA,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            },
        ) as client:
            with client.stream("GET", safe_url) as resp:
                final_url = str(resp.url)
                # 二次 SSRF 校验：防止公网 URL 302 重定向到内网/回环地址
                try:
                    final_url = validate_public_url(final_url)
                except ValidationFailure as exc:
                    return {"ok": False, "ssrf_blocked": True, "reason": f"重定向目标被拦截：{exc}"}

                if resp.status_code >= 400:
                    return {"ok": False, "reason": f"HTTP {resp.status_code}"}

                ctype = (resp.headers.get("content-type") or "").lower()
                if ctype and not any(t in ctype for t in ("text/html", "application/xhtml", "text/plain", "text/markdown")):
                    return {"ok": False, "reason": f"非 HTML 内容：{ctype[:60]}"}

                chunks: list[bytes] = []
                total = 0
                for chunk in resp.iter_bytes():
                    if not chunk:
                        continue
                    remaining = limit_bytes - total
                    if remaining <= 0:
                        break
                    chunks.append(chunk[:remaining])
                    total += min(len(chunk), remaining)
                    if total >= limit_bytes:
                        break

                raw_bytes = b"".join(chunks)
                enc = resp.encoding or "utf-8"
                try:
                    raw_html = raw_bytes.decode(enc, errors="replace")
                except LookupError:
                    raw_html = raw_bytes.decode("utf-8", errors="replace")
                status_code = resp.status_code
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "reason": f"直连请求失败：{type(exc).__name__}"}

    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    title = _extract_html_title(raw_html) or final_url
    extracted = extract_article(raw_html, final_url)
    markdown = str(extracted.get("markdown") or "").strip()
    if _looks_like_shell(title, markdown):
        return {"ok": False, "reason": "静态正文不足或疑似动态渲染/反爬页，需回退浏览器"}

    links = _extract_public_links(raw_html, final_url, limit=12)
    return {
        "ok": True,
        "url": final_url,
        "status": status_code,
        "title": title,
        "html": raw_html,
        "markdown": markdown,
        "extract_mode": extracted.get("mode") or "trafilatura",
        "links": links,
        "load_time_ms": elapsed_ms,
    }
