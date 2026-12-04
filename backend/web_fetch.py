"""文件职责：轻量静态网页直连抓取器（httpx + trafilatura + SSRF 防护），用于减少 2C4G 环境下单沙箱浏览器占用与排队。"""

from __future__ import annotations

import html as html_lib
import re
import time
from typing import Any
from urllib.parse import urljoin, urlparse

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
_STRIP_BLOCKS_RE = re.compile(r"<(?:script|style|noscript|svg|template)\b[^>]*>.*?</(?:script|style|noscript|svg|template)>|<!--.*?-->", re.I | re.S)
_BLOCK_TAGS_RE = re.compile(r"</?(?:p|div|section|article|header|footer|aside|main|nav|li|ul|ol|tr|td|th|h[1-6]|br|hr|blockquote|pre|dl|dt|dd)\b[^>]*>", re.I)
_ANY_TAG_RE = re.compile(r"<[^>]+>")


def extract_visible_text(raw_html: str, *, max_chars: int = 80_000) -> str:
    """从原始 HTML 提取保留列表/标签/表格细节的干净可见文本（补充 trafilatura 可能过滤的结构化信息）。"""
    if not raw_html:
        return ""
    cleaned = _STRIP_BLOCKS_RE.sub(" ", raw_html)
    cleaned = _BLOCK_TAGS_RE.sub("\n", cleaned)
    cleaned = _ANY_TAG_RE.sub(" ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    lines = [re.sub(r"[ \t\r\f\v]+", " ", ln).strip() for ln in cleaned.splitlines()]
    non_empty = [ln for ln in lines if ln]
    text = "\n".join(non_empty)
    return text[:max_chars]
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


def parse_github_repo_url(url: str) -> tuple[str, str, str] | None:
    """识别 GitHub 仓库主页 URL（如 https://github.com/owner/repo[/tree/branch]），返回 (owner, repo, branch)。"""
    try:
        parsed = urlparse((url or "").strip())
    except Exception:  # noqa: BLE001
        return None
    if parsed.scheme not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower()
    if host not in {"github.com", "www.github.com"}:
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1]
    if repo.endswith(".git"):
        repo = repo[:-4]
    if not owner or not repo or owner.lower() in {"orgs", "topics", "search", "explore", "settings", "login", "signup", "features"}:
        return None
    # 仅处理仓库首页或分支首页，排除具体 issue/pull/commit/blob 详情页，避免误用 README 替代具体页面
    branch = ""
    if len(parts) == 2:
        return owner, repo, branch
    if len(parts) >= 4 and parts[2] == "tree":
        branch = parts[3]
        return owner, repo, branch
    return None


def fetch_github_repo_fallback(
    url: str,
    *,
    timeout_s: int | None = None,
) -> dict[str, Any]:
    """GitHub 仓库页换策略兜底：通过 GitHub API 与 Raw README（含可选镜像）获取仓库元信息与文档正文。"""
    parsed = parse_github_repo_url(url)
    if not parsed:
        return {"ok": False, "reason": "非 GitHub 仓库主页"}
    owner, repo, hint_branch = parsed
    timeout = max(3, min(8, int(timeout_s or getattr(settings, "WEB_LIGHTWEIGHT_TIMEOUT_SECONDS", 8))))
    started = time.monotonic()

    meta: dict[str, Any] = {}
    default_branch = hint_branch
    api_url = f"https://api.github.com/repos/{owner}/{repo}"

    with httpx.Client(
        follow_redirects=True,
        max_redirects=5,
        timeout=httpx.Timeout(float(timeout), connect=min(3.5, float(timeout))),
        headers={
            "User-Agent": _DEFAULT_UA,
            "Accept": "application/vnd.github+json",
        },
    ) as client:
        try:
            safe_api = validate_public_url(api_url)
            resp = client.get(safe_api)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict):
                    meta = data
                    if not default_branch:
                        default_branch = str(data.get("default_branch") or "").strip()
        except Exception:  # noqa: BLE001 - API 受限时继续尝试 raw README / 镜像
            pass

        branches = [b for b in dict.fromkeys([default_branch, "main", "master"]) if b][:2]
        mirror_prefix = str(getattr(settings, "REPO_GITHUB_MIRROR_PREFIX", "") or "").strip().rstrip("/")
        readme_candidates: list[str] = []
        for br in branches:
            raw_url = f"https://raw.githubusercontent.com/{owner}/{repo}/{br}/README.md"
            if mirror_prefix:
                readme_candidates.append(f"{mirror_prefix}/{raw_url}")
            readme_candidates.append(raw_url)

        readme_text = ""
        readme_source = ""
        for cand in readme_candidates[:4]:
            try:
                safe_cand = validate_public_url(cand)
                r = client.get(safe_cand)
                if r.status_code == 200 and r.text and len(r.text.strip()) >= 30:
                    readme_text = r.text.strip()
                    readme_source = safe_cand
                    break
            except Exception:  # noqa: BLE001
                continue

    if not meta and not readme_text:
        return {"ok": False, "reason": "GitHub API 与 README 通道均不可达"}

    full_name = str(meta.get("full_name") or f"{owner}/{repo}")
    desc = str(meta.get("description") or "").strip()
    lines = [f"# {full_name}"]
    if desc:
        lines.extend(["", desc])
    facts: list[str] = []
    if meta.get("language"):
        facts.append(f"- **主要语言**：{meta['language']}")
    if isinstance(meta.get("stargazers_count"), int):
        facts.append(f"- **Stars / Forks**：{meta['stargazers_count']} / {meta.get('forks_count', 0)}")
    if isinstance(meta.get("open_issues_count"), int):
        facts.append(f"- **Open Issues**：{meta['open_issues_count']}")
    topics = meta.get("topics")
    if isinstance(topics, list) and topics:
        facts.append(f"- **标签**：{', '.join(str(t) for t in topics[:12])}")
    if meta.get("homepage"):
        facts.append(f"- **主页**：{meta['homepage']}")
    if default_branch:
        facts.append(f"- **默认分支**：{default_branch}")
    if facts:
        lines.extend(["", "## 仓库元信息", *facts])
    if readme_text:
        lines.extend(["", "## README 正文", "", readme_text[:120_000]])

    markdown = "\n".join(lines).strip()
    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    return {
        "ok": True,
        "url": url,
        "status": 200,
        "title": f"GitHub - {full_name}" + (f": {desc[:80]}" if desc else ""),
        "html": "",
        "markdown": markdown,
        "visible_text": markdown,
        "extract_mode": "github_api_fallback",
        "fallback_source": readme_source or api_url,
        "links": [],
        "load_time_ms": elapsed_ms,
    }


def fetch_public_html(
    url: str,
    *,
    timeout_s: int | None = None,
    max_bytes: int | None = None,
    max_attempts: int = 2,
) -> dict[str, Any]:
    """直连抓取公网静态 HTML 并用 trafilatura 提取正文；对瞬时网络抖动自动退避重试，遇动态渲染/反爬空壳时返回 ok=False 供沙箱浏览器回退。"""
    try:
        safe_url = validate_public_url(url)
    except ValidationFailure as exc:
        return {"ok": False, "ssrf_blocked": True, "reason": str(exc)}

    timeout = max(3, min(10, int(timeout_s or getattr(settings, "WEB_LIGHTWEIGHT_TIMEOUT_SECONDS", 10))))
    limit_bytes = max(64_000, int(max_bytes or getattr(settings, "EXTRACT_MAX_HTML", 1_500_000)))
    attempts = max(1, int(max_attempts))
    started = time.monotonic()

    raw_html = ""
    final_url = safe_url
    status_code = 0
    last_reason = "直连请求失败"

    for attempt in range(1, attempts + 1):
        try:
            with httpx.Client(
                follow_redirects=True,
                max_redirects=5,
                timeout=httpx.Timeout(float(timeout), connect=min(4.0, float(timeout))),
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
                        last_reason = f"HTTP {resp.status_code}"
                        if resp.status_code in {429, 500, 502, 503, 504} and attempt < attempts:
                            time.sleep(0.6 * attempt)
                            continue
                        return {"ok": False, "reason": last_reason}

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
                    break
        except Exception as exc:  # noqa: BLE001
            last_reason = f"直连请求失败：{type(exc).__name__}"
            if attempt < attempts:
                time.sleep(0.6 * attempt)
                continue
            return {"ok": False, "reason": last_reason}

    elapsed_ms = round((time.monotonic() - started) * 1000, 1)
    title = _extract_html_title(raw_html) or final_url
    extracted = extract_article(raw_html, final_url)
    markdown = str(extracted.get("markdown") or "").strip()
    if _looks_like_shell(title, markdown):
        return {"ok": False, "reason": "静态正文不足或疑似动态渲染/反爬页，需回退浏览器"}

    links = _extract_public_links(raw_html, final_url, limit=12)
    visible_text = extract_visible_text(raw_html)
    return {
        "ok": True,
        "url": final_url,
        "status": status_code,
        "title": title,
        "html": raw_html,
        "markdown": markdown,
        "visible_text": visible_text,
        "extract_mode": extracted.get("mode") or "trafilatura",
        "links": links,
        "load_time_ms": elapsed_ms,
    }
