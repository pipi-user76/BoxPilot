"""文件职责：保存用户任务卡配置并确定性生成提示词，保存不触发任务执行。"""

from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field
from backend.models import CreateTaskRequest
from backend.workspace.store import WorkspaceError

TITLES = {'WEB_DIGEST': '网页资料整理', 'WEB_COMPARE': '多网页对比', 'CSV_ANALYSIS': 'CSV 数据分析', 'REPO_CHECK': '代码仓库检查', 'WEB_ACCEPTANCE': '网页检查与验收'}
LABELS = {'url': '网页地址', 'urls': '来源地址', 'repo_url': '仓库地址', 'dimensions': '对比维度', 'goal': '任务目标', 'research_goal': '研究问题', 'mode': '工作模式', 'checks': '检查项', 'expected_title': '预期标题', 'generate_wiki': '生成架构导读', 'install_deps': '安装依赖', 'allow_version_mismatch': '允许版本降级', 'check_options': '检查配置', 'fields': '提取字段'}


class TaskCardDraftCreate(BaseModel):
    capability: str = Field(pattern='^(WEB_DIGEST|WEB_COMPARE|CSV_ANALYSIS|REPO_CHECK|WEB_ACCEPTANCE)$')
    workflows: list[CreateTaskRequest] = Field(default_factory=list, max_length=10)
    filenames: list[str] = Field(default_factory=list, max_length=20)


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
    lines = [f'请完成{TITLES[payload.capability]}。']
    if payload.filenames:
        lines.append('使用资料：' + '、'.join(payload.filenames))
    for index, workflow in enumerate(payload.workflows, 1):
        if len(payload.workflows) > 1:
            lines.append(f'任务 {index}：{TITLES[workflow.task_type.value]}')
        for name, value in workflow.params.items():
            if value is None or value == '':
                continue
            shown = '是' if value is True else '否' if value is False else '、'.join(str(v) for v in value) if isinstance(value, list) else json.dumps(value, ensure_ascii=False) if isinstance(value, dict) else str(value)
            lines.append(f'{LABELS.get(name, name)}：{shown}')
    if payload.capability == 'CSV_ANALYSIS':
        lines.append('在沙箱中对全量数据计算，核对缺失、重复、指标与异常候选；多个文件先核对口径，不擅自连接。')
    lines.append('先给出关键结论，再结合实际数据或来源解释，说明局限与建议，交付可阅读的报告及适用图表。执行结论必须依据真实证据。')
    prompt = '\n'.join(lines)
    if len(prompt) > 4000:
        raise WorkspaceError('PROMPT_TOO_LONG', '生成提示词超过 4000 字，请精简卡片配置', 422)
    return {'capability': payload.capability, 'prompt': prompt, 'workflows': [w.model_dump(mode='json') for w in payload.workflows], 'filenames': payload.filenames}
