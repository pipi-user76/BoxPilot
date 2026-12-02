"""文件职责：为云端工作空间会话生成高辨识度的中文标题（优先快模型精炼，不可用时走智能规则提炼）。"""

from __future__ import annotations

import re
from urllib.parse import urlparse


_URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+", re.I)
_REPO_URL_RE = re.compile(
    r"https?://(?:www\.)?(?:github\.com|gitee\.com|gitlab\.com)/[^/\s]+/([A-Za-z0-9_.-]+)",
    re.I,
)
_LEADING_NOISE_RE = re.compile(
    r"^(?:深度研究|深研|网页整理|多网页对比|网页对比|网页验收|仓库检查|检查仓库|代码仓库体检|数据分析|请帮我|帮我|请问|请|麻烦|[-•*·\d.、\s]+)[:：\s-]*",
    re.I,
)


def _clean_title(raw: str, max_len: int = 22) -> str:
    text = (raw or "").strip().splitlines()[0].strip()
    text = text.strip("「」『』《》\"'`*#-_ \t")
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"[。！？!?；;，,：:]+$", "", text).strip()
    if len(text) > max_len:
        text = text[:max_len].rstrip(" -_·，,、:：")
    return text


def derive_smart_title(prompt: str) -> str:
    """零延迟确定性标题提炼：剔除冗长网址与泛化前缀，保留辨识度最高的核心主题。"""
    raw = " ".join((prompt or "").strip().split())
    if not raw:
        return "新会话"

    # 1. 代码仓库场景：直接提取仓库名
    repo_match = _REPO_URL_RE.search(raw)
    if repo_match:
        repo_name = repo_match.group(1).removesuffix(".git")
        if re.search(r"导读|wiki|架构", raw, re.I):
            return _clean_title(f"{repo_name} 架构导读", 24) or f"{repo_name} 导读"
        return _clean_title(f"{repo_name} 仓库体检", 24) or repo_name

    # 2. CSV 分析场景
    csv_match = re.search(r"([A-Za-z0-9_\u4e00-\u9fff-]{1,30})\.csv\b", raw, re.I)
    if csv_match:
        stem = csv_match.group(1)
        return _clean_title(f"{stem} 数据分析", 22) or "CSV 数据分析"

    # 3. 剥离原始 URL 和开头泛化前缀，保留核心语义
    without_urls = _URL_RE.sub(" ", raw)
    cleaned = without_urls
    for _ in range(3):
        nxt = _LEADING_NOISE_RE.sub("", cleaned).strip()
        if nxt == cleaned:
            break
        cleaned = nxt
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    # 若剥离后还有清晰主题，按首句核心短语截断
    if len(cleaned) >= 4:
        first_clause = re.split(r"[。！？\n]", cleaned)[0].strip()
        # 去掉末尾“怎么做/怎么处理/如何做”类泛尾词如果前面已足够清晰
        candidate = first_clause or cleaned
        if re.search(r"深度研究|深研", raw) and len(candidate) <= 14:
            return _clean_title(f"{candidate}深研", 20)
        return _clean_title(candidate, 20) or "新会话"

    # 4. 若提示词几乎只有 URL，提取主域名作为区分标识
    urls = _URL_RE.findall(raw)
    if urls:
        hosts: list[str] = []
        for u in urls[:2]:
            host = (urlparse(u).hostname or "").removeprefix("www.")
            if host and host not in hosts:
                hosts.append(host)
        if hosts:
            if len(urls) >= 2 and re.search(r"对比|比较|vs", raw, re.I):
                return _clean_title(f"{' vs '.join(hosts)} 对比", 24)
            if re.search(r"验收|检查", raw):
                return _clean_title(f"{hosts[0]} 网页验收", 24)
            return _clean_title(f"{hosts[0]} 网页整理", 24)

    return _clean_title(raw, 20) or "新会话"


def generate_ai_session_title(prompt: str, *, fast_llm=None) -> str:
    """优先调用快模型生成 6–14 字高辨识度中文标题；模型不可用或超时自动回退至规则提炼。"""
    baseline = derive_smart_title(prompt)
    if fast_llm is None or not getattr(fast_llm, "available", lambda: False)():
        return baseline
    excerpt = (prompt or "").strip()[:600]
    if not excerpt:
        return baseline
    messages = [
        {
            "role": "system",
            "content": (
                "你是会话标题助手。请根据用户任务内容提炼一个简洁、高辨识度的中文标题。\n"
                "要求：6 到 14 个字；直击主题关键词；不要引号、不要句号、不要包含网址、不要使用“深度研究：”“请帮我”等泛化前缀；只输出标题本身。"
            ),
        },
        {"role": "user", "content": excerpt},
    ]
    try:
        if hasattr(fast_llm, "chat_with_tools"):
            res = fast_llm.chat_with_tools(messages, tools=None, max_tokens=48, timeout=8, retries=0)
        else:
            res = fast_llm.chat(messages, max_tokens=48, timeout=8, retries=0)
        candidate = _clean_title(res.text or "", max_len=22)
        if candidate and len(candidate) >= 2 and not candidate.lower().startswith(("http://", "https://")):
            return candidate
    except Exception:  # noqa: BLE001 - 标题生成永不阻断主流程
        pass
    return baseline
