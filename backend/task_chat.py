"""兼容门面：任务对话实现已拆到 backend.chat 包，保留原导入路径。"""

from __future__ import annotations

from backend.chat.constants import (
    CONTEXT_LIMIT,
    HISTORY_LIMIT,
    MAX_ANSWER,
    REPO_CONTEXT_LIMIT,
    SYSTEM,
    VIEW_LABELS,
    view_label,
)
from backend.chat.service import StoreArtifactReader, TaskChatService

__all__ = [
    "CONTEXT_LIMIT",
    "HISTORY_LIMIT",
    "MAX_ANSWER",
    "REPO_CONTEXT_LIMIT",
    "StoreArtifactReader",
    "SYSTEM",
    "TaskChatService",
    "VIEW_LABELS",
    "view_label",
]
