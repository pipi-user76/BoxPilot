"""文件职责：定义云端 Agent 工作空间、资料资源、运行记录、事件与产物的数据契约。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from backend.models import utc_now


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=300)
    initial_prompt: str = Field(default="", max_length=4000)
    folder_id: str | None = Field(default=None, max_length=80)


class WorkspaceUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    folder_id: str | None = Field(default=None, max_length=80)


class WorkspaceAutoTitleRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)


class WorkspaceFolderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    workspace_ids: list[str] = Field(default_factory=list, max_length=200)


class WorkspaceFolderUpdate(BaseModel):
    name: str = Field(min_length=1, max_length=60)


class WorkspaceFolderRecord(BaseModel):
    id: str
    owner_id: str
    name: str
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class WorkspaceRecord(BaseModel):
    id: str
    owner_id: str
    name: str
    description: str = ""
    folder_id: str | None = None
    schedule_id: str | None = None
    resource_count: int = 0
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class ResourceFileEntry(BaseModel):
    path: str
    sha256: str
    size_bytes: int
    mime: str = "application/octet-stream"
    role: str = "original"
    truncated: bool = False
    hint: str = ""
    headings: list[str] = Field(default_factory=list)
    columns: list[str] = Field(default_factory=list)
    top_keys: list[str] = Field(default_factory=list)
    page_count: int | None = None
    row_count: int | None = None


class WorkspaceResourceRecord(BaseModel):
    id: str
    workspace_id: str
    owner_id: str
    kind: str
    title: str
    current_revision: str
    source_task_id: str | None = None
    brief: str = ""
    files: list[ResourceFileEntry] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class WorkspaceTaskImportRequest(BaseModel):
    task_id: str = Field(min_length=1, max_length=80)
    include_chat: bool = True


class WorkspaceMemoryRecord(BaseModel):
    workspace_id: str
    content: str = ""
    char_count: int = 0
    max_chars: int = 6000
    updated_at: datetime | None = None


class WorkspaceMemoryUpdate(BaseModel):
    content: str = ""


class WorkspaceWikiPageRecord(BaseModel):
    revision: str = ""
    is_draft: bool = False
    workspace_id: str
    slug: str
    title: str
    content: str = ""
    char_count: int = 0
    updated_at: datetime | None = None


class WorkspaceWikiUpdate(BaseModel):
    expected_revision: str | None = None
    title: str | None = None
    content: str = ""


class WorkspaceWikiGenerateRequest(BaseModel):
    draft_only: bool = False
    slug: str = Field(default="overview", min_length=1, max_length=60)
    topic: str = Field(default="", max_length=200)
    resource_ids: list[str] | None = None


class AgentRunCreate(BaseModel):
    draft_id: str | None = Field(default=None, min_length=1, max_length=80)
    draft_ids: list[str] | None = Field(default=None, max_length=10)
    request_id: str | None = Field(default=None, min_length=1, max_length=80)
    replace_run_id: str | None = Field(default=None, min_length=1, max_length=80)
    delivery_mode: str = Field(default="reply", pattern="^(reply|report)$")
    question: str = Field(min_length=1, max_length=4000)
    conversation_id: str = Field(default="default", min_length=1, max_length=80)
    resource_ids: list[str] | None = None
    preferred_skill: str | None = None
    model_tier: str = Field(default="auto", pattern="^(auto|fast|strong)$")


class AgentEventRecord(BaseModel):
    id: str
    run_id: str
    sequence: int
    event_type: str
    payload: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=utc_now)


class AgentArtifactRecord(BaseModel):
    id: str
    workspace_id: str
    run_id: str
    owner_id: str
    filename: str
    relative_path: str
    mime: str
    size_bytes: int
    sha256: str
    kind: str = "file"
    pinned: bool = False
    auto_archive_notice: str = ""
    created_at: datetime = Field(default_factory=utc_now)


class AgentRunRecord(BaseModel):
    deduplicated: bool = False
    delivery: dict[str, Any] = Field(default_factory=dict)
    id: str
    workspace_id: str
    owner_id: str
    conversation_id: str = "default"
    question: str
    status: str = "queued"
    answer: str = ""
    activated_skills: list[str] = Field(default_factory=list)
    steps_used: int = 0
    soft_budget_triggered: bool = False
    model_used: str = ""
    token_usage: dict[str, int] = Field(default_factory=dict)
    evidences: list[dict[str, Any]] = Field(default_factory=list)
    artifacts: list[AgentArtifactRecord] = Field(default_factory=list)
    events: list[AgentEventRecord] = Field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime = Field(default_factory=utc_now)
    finished_at: datetime | None = None
