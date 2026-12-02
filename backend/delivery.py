"""文件职责：为产物登记业务角色、内容版本和交付检查，兼容既有任务模型。"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

PRIMARY = {'WEB_DIGEST': ('research-report.md', 'digest.md'), 'WEB_COMPARE': ('compare.md',), 'CSV_ANALYSIS': ('report.md',), 'REPO_CHECK': ('check-report.md',), 'WEB_ACCEPTANCE': ('inspection-report.md',)}


def artifact_metadata(path: Path, task_type: str) -> dict[str, Any]:
    data = path.read_bytes()
    filename = path.name
    role = 'primary_report' if filename in PRIMARY.get(task_type, ()) else 'report' if filename.endswith('.md') else 'chart' if filename.endswith('.echarts.json') else 'run_log' if filename.endswith('.log') else 'evidence'
    title = {'primary_report': '主要报告', 'chart': '可视化图表', 'run_log': '运行日志', 'evidence': '原始证据', 'report': '补充报告'}[role]
    if filename.endswith('.md'):
        for line in data.decode('utf-8', errors='replace').splitlines():
            if line.startswith('# '):
                title = line[2:].strip()[:120]
                break
    return {'sha256': hashlib.sha256(data).hexdigest(), 'role': role, 'title': title}


def delivery_manifest(task) -> dict[str, Any]:
    artifacts = task.artifacts
    primary = next((a for name in PRIMARY.get(task.task_type.value, ()) for a in artifacts if a.filename == name), None)
    return {'schema_version': 1, 'primary_artifact_id': primary.id if primary else None, 'delivery_status': 'ready' if primary else 'partial', 'checks': {'primary_report_present': primary is not None, 'nonempty_files': all(a.size_bytes > 0 for a in artifacts)}, 'artifacts': [{'artifact_id': a.id, 'revision': a.sha256, 'title': a.title, 'role': a.role} for a in artifacts]}
