"""文件职责：保存用户任务卡配置并生成简洁提示词，保存不触发任务执行。"""

from __future__ import annotations

import json
from typing import Any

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


def _short_prompt(payload: TaskCardDraftCreate) -> str:
    if payload.capability == 'CSV_ANALYSIS':
        names = '、'.join(payload.filenames[:3])
        suffix = f' 等 {len(payload.filenames)} 份数据' if len(payload.filenames) > 3 else ''
        return f'分析 {names}{suffix}'

    first = payload.workflows[0].params if payload.workflows else {}
    count = len(payload.workflows)
    if payload.capability == 'WEB_DIGEST':
        if first.get('mode') == 'deep_research' and first.get('research_goal'):
            return f"深度研究：{str(first['research_goal']).strip()[:80]}"
        url = str(first.get('url') or '').strip()
        return f'整理网页 {url}' if count == 1 and url else f'整理 {count} 个网页'
    if payload.capability == 'WEB_COMPARE':
        urls = first.get('urls') if isinstance(first.get('urls'), list) else []
        dims = first.get('dimensions') if isinstance(first.get('dimensions'), list) else []
        dim_text = f"（{'、'.join(str(d) for d in dims[:4])}）" if dims else ''
        return f'对比 {len(urls) or count} 个网页{dim_text}'
    if payload.capability == 'REPO_CHECK':
        repo = str(first.get('repo_url') or '').strip()
        wiki = ' 并生成架构导读' if first.get('generate_wiki') else ''
        return f'检查仓库 {repo}{wiki}' if count == 1 and repo else f'检查 {count} 个代码仓库{wiki}'
    if payload.capability == 'WEB_ACCEPTANCE':
        url = str(first.get('url') or '').strip()
        return f'验收网页 {url}' if count == 1 and url else f'验收 {count} 个网页'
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
