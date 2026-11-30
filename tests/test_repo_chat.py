"""代码仓库体检的资料采集与问答资料测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.chat.repo_profile import RepoCheckProfile
from backend.db import InMemoryTaskStore
from backend.llm import ChatResult
from backend.main import create_app
from backend.models import TaskStatus, TaskType
from backend.repo_knowledge import (
    RepositoryKnowledge,
    SandboxReadmeReader,
)
from backend.storage import ArtifactStore
from backend.task_chat import TaskChatService

try:
    from tests.support import make_temp_dir, remove_temp_dir
except ImportError:  # 兼容以 tests 目录为顶层的 unittest discover
    from support import make_temp_dir, remove_temp_dir


class FakeSandbox:
    def __init__(self, readme: str = "# Demo\n\n一个演示仓库。") -> None:
        self.readme = readme
        self.paths: list[str] = []

    def read_text_file(self, task_id: str, relative_path: str) -> dict:  # noqa: ARG002
        self.paths.append(relative_path)
        if relative_path == "repo/README.md":
            return {"success": True, "data": {"content": self.readme}, "error": None}
        return {"success": False, "data": None, "error": {"code": "FILE_NOT_FOUND"}}


class FakeArtifacts:
    def __init__(self, root: Path) -> None:
        self.root = root

    def resolve(self, task_id: str, filename: str) -> Path:
        path = self.root / task_id / filename
        if not path.exists():
            raise FileNotFoundError(filename)
        return path

    def write(self, task_id: str, filename: str, text: str) -> None:
        path = self.root / task_id / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def read(self, task_id: str, filename: str, limit: int | None = None) -> str:
        try:
            path = self.resolve(task_id, filename)
        except FileNotFoundError:
            return ""
        text = path.read_text(encoding="utf-8")
        return text if limit is None else text[:limit]


class FakeLLM:
    def __init__(self) -> None:
        self.prompts: list[list[dict]] = []

    def chat(self, messages, max_tokens=None, **kwargs):  # noqa: ARG002
        self.prompts.append(messages)
        return ChatResult(text="这个仓库是一个演示项目 [1]", model="fake", usage={}, raw={})


class RepoKnowledgeTests(unittest.TestCase):
    def test_roundtrip_and_summary(self) -> None:
        knowledge = RepositoryKnowledge(
            repo_url="https://github.com/example/demo",
            name="demo",
            description="演示仓库",
            toolchain="python",
            test_status="passed",
            test_command="python -m pytest -q",
            requires_python=">=3.12",
            dependencies=("fastapi>=0.1", "pytest"),
            dependency_source="pyproject.toml",
            generated_at="2026-01-01T00:00:00+00:00",
        )
        restored = RepositoryKnowledge.from_dict(json.loads(knowledge.to_json()))
        self.assertEqual(restored.name, "demo")
        self.assertEqual(restored.dependencies, ("fastapi>=0.1", "pytest"))
        summary = knowledge.summary()
        self.assertNotIn("readme", summary)
        self.assertNotIn("readme_excerpt", summary)
        self.assertEqual(summary["dependencies"], ["fastapi>=0.1", "pytest"])

    def test_readme_reader_reads_from_repository_root(self) -> None:
        sandbox = FakeSandbox()
        reader = SandboxReadmeReader(sandbox)
        path, content, truncated = reader.read("task-1")
        self.assertEqual(path, "README.md")
        self.assertIn("演示仓库", content)
        self.assertFalse(truncated)
        self.assertEqual(sandbox.paths[0], "repo/README.md")

    def test_readme_reader_tolerates_missing_readme(self) -> None:
        reader = SandboxReadmeReader(FakeSandbox(readme=""))
        self.assertEqual(reader.read("task-1"), ("", "", False))

    def test_knowledge_from_state_does_not_include_readme(self) -> None:
        knowledge = RepositoryKnowledge.from_state(
            {
                "repo_url": "https://github.com/example/demo.git",
                "project_name": "demo",
                "project_description": "演示仓库",
                "toolchain": "python",
                "test_status": "passed",
                "test_command": "python -m pytest -q",
                "requires_python": ">=3.12",
                "declared_dependency_names": ["fastapi>=0.1", "fastapi>=0.1"],
                "dependency_source": "pyproject.toml",
            }
        )
        self.assertEqual(knowledge.name, "demo")
        self.assertEqual(knowledge.dependencies, ("fastapi>=0.1",))
        self.assertEqual(knowledge.test_status, "passed")
        self.assertNotIn("readme", knowledge.to_json())


class RepoChatProfileTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(self._cleanup)
        self.artifacts = FakeArtifacts(self.root)
        self.readme_reader = SandboxReadmeReader(FakeSandbox()).read
        self.store = InMemoryTaskStore()
        self.task = self.store.create_task(
            TaskType.REPO_CHECK,
            {"repo_url": "https://github.com/example/demo"},
            owner_id="u1",
        )
        knowledge = RepositoryKnowledge(
            repo_url="https://github.com/example/demo",
            name="demo",
            description="一个演示仓库",
            toolchain="python",
            test_status="failed",
            test_command="python -m pytest -q",
            dependencies=("fastapi>=0.1",),
            dependency_source="pyproject.toml",
        )
        self.artifacts.write(self.task.id, "test.log", "FAILED test_demo.py::test_ok")
        self.store.finish_task(
            self.task.id,
            TaskStatus.SUCCESS,
            {
                "summary": {
                    "kind": "repo_check",
                    "message": "仓库测试未通过",
                    "test_status": "failed",
                    "toolchain": "python",
                    "knowledge": knowledge.summary(),
                }
            },
            None,
            None,
        )
        self.task = self.store.get_task(self.task.id)

    def _cleanup(self) -> None:
        import shutil

        shutil.rmtree(self.root, ignore_errors=True)

    def test_seed_mentions_repository_instead_of_compare(self) -> None:
        profile = RepoCheckProfile(self.readme_reader)
        seed = profile.seed(self.task)
        self.assertIn("demo", seed)
        self.assertIn("README", seed)
        self.assertNotIn("对比", seed)

    def test_context_contains_readme_and_log_for_failure_question(self) -> None:
        profile = RepoCheckProfile(self.readme_reader)
        text = profile.context(self.task, self.artifacts, "测试为什么失败？").render()
        self.assertIn("[1] 仓库资料", text)
        self.assertIn("[2] README", text)
        self.assertIn("不可信", text)
        self.assertIn("FAILED test_demo.py", text)

    def test_service_uses_repo_profile(self) -> None:
        llm = FakeLLM()
        service = TaskChatService(
            self.store,
            self.artifacts,
            llm,
            readme_reader=self.readme_reader,
        )
        reply = service.ask(self.task, "这个项目是做什么的？")
        self.assertIn("演示项目", reply.content)
        prompt = llm.prompts[0][0]["content"]
        self.assertIn("一个演示仓库", prompt)
        self.assertIn("只能依据", prompt)


class RepoChatApiTests(unittest.TestCase):
    def test_chat_api_reports_availability_and_rejects_blank_question(self) -> None:
        temp_dir = make_temp_dir()
        self.addCleanup(remove_temp_dir, temp_dir)
        app = create_app(
            database_path=temp_dir / "tasks.db",
            artifact_store=ArtifactStore(temp_dir),
            adapter=FakeSandbox(),
            auth_required=False,
        )
        with TestClient(app) as client:
            task = app.state.task_store.create_task(TaskType.MOCK, {}, owner_id=None)
            app.state.task_chat = UnavailableChat()
            response = client.get(f"/tasks/{task.id}/chat")
            self.assertEqual(response.status_code, 200)
            self.assertFalse(response.json()["available"])
            self.assertIn("未配置", response.json()["degraded_reason"])

            rejected = client.post(f"/tasks/{task.id}/chat", json={"question": "   "})
            self.assertEqual(rejected.status_code, 422)

            blocked = client.post(f"/tasks/{task.id}/chat", json={"question": "这个仓库是做什么的？"})
            self.assertEqual(blocked.status_code, 503)
            self.assertEqual(blocked.json()["detail"]["code"], "LLM_NOT_CONFIGURED")


class UnavailableChat:
    def available(self) -> bool:
        return False

    def unavailable_reason(self) -> str:
        return "未配置对话模型（LLM_API_KEY）。"

    def history(self, task):  # noqa: ARG002
        return []

    def ask(self, task, question):  # noqa: ARG002
        raise AssertionError("不可用时不应调用模型")


if __name__ == "__main__":
    unittest.main()
