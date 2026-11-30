"""任务级对话服务：历史、资料 profile 分发、模型调用与持久化。"""

from __future__ import annotations

import re

from backend.chat.constants import HISTORY_LIMIT, MAX_ANSWER, SYSTEM
from backend.chat.registry import ChatProfileRegistry, build_default_registry
from backend.llm import llm_client
from backend.models import TaskChatMessage, TaskRecord


class StoreArtifactReader:
    """通过 ArtifactStore 读取任务产物；所有文件问题都降级为空串。"""

    def __init__(self, artifact_store) -> None:
        self.artifact_store = artifact_store

    def read(self, task_id: str, filename: str, limit: int | None = None) -> str:
        try:
            path = self.artifact_store.resolve(task_id, filename)
        except (FileNotFoundError, ValueError, OSError, TypeError):
            return ""
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            return ""
        return text if limit is None else text[:limit]


class TaskChatService:
    def __init__(
        self,
        store,
        artifact_store,
        llm=None,
        registry: ChatProfileRegistry | None = None,
        reader=None,
        readme_reader=None,
    ) -> None:
        self.store = store
        self.artifact_store = artifact_store
        self.llm = llm or llm_client
        self.registry = registry or build_default_registry(readme_reader=readme_reader)
        self.reader = reader or StoreArtifactReader(artifact_store)

    def _profile(self, task: TaskRecord):
        return self.registry.get(task.task_type)

    def _context(self, task: TaskRecord, question: str = "") -> str:
        return self._profile(task).context(task, self.reader, question).render()

    def _seed(self, task: TaskRecord) -> TaskChatMessage:
        text = self._profile(task).seed(task)
        return self.store.add_task_message(task.id, "assistant", text)

    def available(self) -> bool:
        """模型不可用时允许前端禁用输入；没有 available 方法的测试替身视为可用。"""
        checker = getattr(self.llm, "available", None)
        if checker is None:
            return True
        try:
            return bool(checker() if callable(checker) else checker)
        except Exception:  # noqa: BLE001 - 可用性检查不能影响聊天接口
            return False

    def unavailable_reason(self) -> str:
        if self.available():
            return ""
        return "未配置对话模型（LLM_API_KEY），配置后即可继续提问。"

    def history(self, task: TaskRecord) -> list[TaskChatMessage]:
        items = self.store.list_task_messages(task.id, 50)
        if items:
            return items
        if task.status.value in {"PENDING", "RUNNING"}:
            return []
        self._seed(task)
        return self.store.list_task_messages(task.id, 50)

    def ask(self, task: TaskRecord, question: str) -> TaskChatMessage:
        history = self.history(task)
        if history and history[0].role == "assistant":
            history = history[1:]  # 开场白由系统生成，不参与模型上下文
        messages = [
            {"role": "system", "content": SYSTEM + "\n\n" + self._context(task, question)}
        ]
        for item in history[-HISTORY_LIMIT:]:
            messages.append({"role": item.role, "content": item.content[:800]})
        messages.append({"role": "user", "content": question})

        text = ""
        for budget in (700, 1600):
            result = self.llm.chat(messages, max_tokens=budget, timeout=60, retries=0)
            text = (result.text or "").strip()
            if text:
                break
        if not text:
            summary = (task.result or {}).get("summary") or {}
            conclusion = str(summary.get("conclusion") or "").strip()
            text = (
                f"根据这份报告：{conclusion}"
                if conclusion
                else "这份资料里没有足够信息回答这个问题，可以打开上方来源查看原文。"
            )
        text = text[:MAX_ANSWER]
        citations = sorted({int(value) for value in re.findall(r"\[(\d{1,2})\]", text)})[:4]
        if citations:
            text += "\n\n引用：" + " ".join(f"[{index}]" for index in citations)

        self.store.add_task_message(task.id, "user", question)
        return self.store.add_task_message(task.id, "assistant", text)
