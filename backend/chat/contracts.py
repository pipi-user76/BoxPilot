"""对话框架的最小契约：资料读取、资料片段、profile 与模型适配接口。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

from backend.chat.constants import CONTEXT_LIMIT
from backend.models import TaskRecord


class ArtifactReader(Protocol):
    """按任务读取单个文本产物；缺文件返回空串，不抛异常给调用方。"""

    def read(self, task_id: str, filename: str, limit: int | None = None) -> str:
        ...


@dataclass(frozen=True)
class ChatSection:
    """一段带可选来源编号的对话资料。

    citation > 0 时渲染为 `[n] 标题：正文`；没有编号的资料不参与引用。
    """

    label: str
    content: str
    citation: int = 0


@dataclass(frozen=True)
class ChatContext:
    """一次问答要注入模型的资料；render 统一处理编号、空段和总长度。"""

    sections: tuple[ChatSection, ...] = ()
    rules: str = ""
    limit: int = CONTEXT_LIMIT

    def render(self) -> str:
        parts: list[str] = []
        if self.rules.strip():
            parts.append(self.rules.strip())
        for section in self.sections:
            content = section.content.strip()
            if not content:
                continue
            if section.citation:
                label = f" {section.label}" if section.label else ""
                parts.append(f"[{section.citation}]{label}：\n{content}")
            elif section.label:
                parts.append(f"{section.label}：\n{content}")
            else:
                parts.append(content)
        return "\n\n".join(parts)[: self.limit]


class ChatProfile(Protocol):
    """每种任务如何生成开场白和模型资料。"""

    task_type: str

    def seed(self, task: TaskRecord) -> str:
        ...

    def context(
        self, task: TaskRecord, artifacts: ArtifactReader, question: str = ""
    ) -> ChatContext:
        ...


class ChatModel(Protocol):
    """模型适配边界；LangChain 等实现只需满足 chat/available。"""

    def available(self) -> bool:
        ...

    def chat(self, messages: list[dict[str, Any]], **kwargs: Any):
        ...
