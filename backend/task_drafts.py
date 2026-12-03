"""文件职责：保存用户任务卡配置并生成高辨识度提示词，保存不触发任务执行。"""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field
from backend.models import CreateTaskRequest
from backend.workspace.store import WorkspaceError

TITLES = {
    'WEB_DIGEST': '网页整理',
    'WEB_COMPARE': '多网页对比',
    'CSV_ANALYSIS': '数据分析',
    'REPO_CHECK': '仓库检查',
    'WEB_ACCEPTANCE': '网页验收',
}


class TaskCardDraftCreate(BaseModel):
    capability: str = Field(pattern='^(WEB_DIGEST|WEB_COMPARE|CSV_ANALYSIS|REPO_CHECK|WEB_ACCEPTANCE)$')
    workflows: list[CreateTaskRequest] = Field(default_factory=list, max_length=10)
    filenames: list[str] = Field(default_factory=list, max_length=20)


def _host_label(raw_url: str) -> str:
    text = str(raw_url or '').strip()
    if not text:
        return ''
    if text.startswith('demo://'):
        return text
    parsed = urlparse(text)
    host = (parsed.hostname or '').removeprefix('www.')
    if not host:
        return text[:32]
    segs = [s for s in (parsed.path or '').split('/') if s]
    if host.lower() in {'github.com', 'gitee.com', 'gitlab.com'} and len(segs) >= 2:
        return segs[1].removesuffix('.git')
    return host


def _collect_distinct_labels(urls: list[str], limit: int = 2) -> list[str]:
    out: list[str] = []
    for u in urls:
        label = _host_label(u)
        if label and label not in out:
            out.append(label)
        if len(out) >= limit:
            break
    return out


def _short_prompt(payload: TaskCardDraftCreate) -> str:
    if payload.capability == 'CSV_ANALYSIS':
        names = '、'.join(payload.filenames[:3])
        suffix = f' 等 {len(payload.filenames)} 份数据' if len(payload.filenames) > 3 else ''
        return f'分析 {names}{suffix}'

    first = payload.workflows[0].params if payload.workflows else {}
    count = len(payload.workflows)
    batch_name = str(first.get('batch_name') or '').strip()

    if payload.capability == 'WEB_DIGEST':
        if first.get('mode') == 'deep_research' and first.get('research_goal'):
            goal = re.sub(r'^[-•*·:：\s]+', '', str(first['research_goal']).strip())
            return f"深度研究：{goal[:80]}"
        url = str(first.get('url') or '').strip()
        if count == 1 and url:
            return f'整理网页 {url}'
        if batch_name:
            return f'整理网页 · {batch_name}（{count} 个）'
        urls = [str(w.params.get('url') or '') for w in payload.workflows]
        labels = _collect_distinct_labels(urls, limit=2)
        if labels:
            suffix = ' 等' if count > len(labels) else ''
            return f"整理 {count} 个网页（{'、'.join(labels)}{suffix}）"
        return f'整理 {count} 个网页'

    if payload.capability == 'WEB_COMPARE':
        urls = [str(u) for u in (first.get('urls') if isinstance(first.get('urls'), list) else [])]
        dims = first.get('dimensions') if isinstance(first.get('dimensions'), list) else []
        dim_text = f"（{'、'.join(str(d) for d in dims[:3])}）" if dims else ''
        labels = _collect_distinct_labels(urls, limit=2)
        total = len(urls) or count
        if len(labels) == 2 and total == 2:
            return f'对比 {labels[0]} 与 {labels[1]}{dim_text}'
        if labels:
            return f"对比 {total} 个网页（{'、'.join(labels)} 等）{dim_text}"
        return f'对比 {total} 个网页{dim_text}'

    if payload.capability == 'REPO_CHECK':
        repo = str(first.get('repo_url') or '').strip()
        wiki = ' 并生成架构导读' if first.get('generate_wiki') else ''
        if count == 1 and repo:
            return f'检查仓库 {repo}{wiki}'
        if batch_name:
            return f'检查仓库 · {batch_name}（{count} 个）{wiki}'
        repos = [str(w.params.get('repo_url') or '') for w in payload.workflows]
        labels = _collect_distinct_labels(repos, limit=2)
        if labels:
            suffix = ' 等' if count > len(labels) else ''
            return f"检查 {count} 个代码仓库（{'、'.join(labels)}{suffix}）{wiki}"
        return f'检查 {count} 个代码仓库{wiki}'

    if payload.capability == 'WEB_ACCEPTANCE':
        url = str(first.get('url') or '').strip()
        if count == 1 and url:
            return f'验收网页 {url}'
        if batch_name:
            return f'验收网页 · {batch_name}（{count} 个）'
        urls = [str(w.params.get('url') or '') for w in payload.workflows]
        labels = _collect_distinct_labels(urls, limit=2)
        if labels:
            suffix = ' 等' if count > len(labels) else ''
            return f"验收 {count} 个网页（{'、'.join(labels)}{suffix}）"
        return f'验收 {count} 个网页'

    return TITLES[payload.capability]


def build_draft(payload: TaskCardDraftCreate) -> dict[str, Any]:
    if len(json.dumps(payload.model_dump(), ensure_ascii=False)) > 32_000:
        raise WorkspaceError('DRAFT_TOO_LARGE', '卡片配置过长，请减少来源或缩短字段说明', 422)
    if any(w.task_type.value not in TITLES or w.task_type.value == 'CSV_ANALYSIS' for w in payload.workflows):
        raise WorkspaceError('INVALID_DRAFT', 'CSV 请使用资料上传，其他卡片必须使用已支持的专业流程', 422)
    if payload.capability == 'CSV_ANALYSIS' and (not payload.filenames or payload.workflows):
        raise WorkspaceError('INVALID_DRAFT', '数据分析卡片需要选择 CSV 文件', 422)
    if any(w.task_type.value != payload.capability for w in payload.workflows):
        raise WorkspaceError('INVALID_DRAFT', '卡片类型与执行流程不一致', 422)
    if payload.capability != 'CSV_ANALYSIS' and not payload.workflows:
        raise WorkspaceError('INVALID_DRAFT', '卡片缺少执行参数', 422)
    prompt = _short_prompt(payload).strip()
    if len(prompt) > 4000:
        raise WorkspaceError('PROMPT_TOO_LONG', '生成提示词超过 4000 字，请精简卡片配置', 422)
    return {
        'capability': payload.capability,
        'prompt': prompt,
        'workflows': [w.model_dump(mode='json') for w in payload.workflows],
        'filenames': payload.filenames,
    }
