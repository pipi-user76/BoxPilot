"""仓库体检资料：整理仓库元数据，供任务结果和对话资料使用。

README 正文不写入任何产物，只在用户提问时从沙箱按需读取并交给对话模型。
README 属于不可信数据，对话提示词会明确要求模型把它当作资料而不是指令。
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

SCHEMA_VERSION = 1
README_CANDIDATES: tuple[str, ...] = (
    "README.md",
    "README.MD",
    "README.rst",
    "README.txt",
    "README",
    "readme.md",
    "docs/README.md",
)
MAX_README_CHARS = 12000


def _repo_name(repo_url: str) -> str:
    value = str(repo_url or "").rstrip("/")
    if not value:
        return ""
    name = value.rsplit("/", 1)[-1]
    return name[:-4] if name.endswith(".git") else name


@dataclass(frozen=True)
class RepositoryKnowledge:
    """一次仓库体检整理出的仓库元数据，用于任务结果和问答上下文。"""

    schema_version: int = SCHEMA_VERSION
    repo_url: str = ""
    name: str = ""
    description: str = ""
    toolchain: str = ""
    test_status: str = ""
    test_command: str | None = None
    requires_python: str = ""
    dependencies: tuple[str, ...] = ()
    dependency_source: str = ""
    generated_at: str = ""

    @classmethod
    def empty(
        cls,
        repo_url: str = "",
        name: str = "",
        description: str = "",
        toolchain: str = "",
        test_status: str = "",
        test_command: str | None = None,
        requires_python: str = "",
        dependencies: tuple[str, ...] = (),
        dependency_source: str = "",
    ) -> "RepositoryKnowledge":
        return cls(
            repo_url=repo_url,
            name=name,
            description=description,
            toolchain=toolchain,
            test_status=test_status,
            test_command=test_command,
            requires_python=requires_python,
            dependencies=tuple(dependencies),
            dependency_source=dependency_source,
            generated_at=datetime.now(timezone.utc).isoformat(),
        )

    @classmethod
    def from_state(cls, state: dict) -> "RepositoryKnowledge":
        state = state if isinstance(state, dict) else {}
        repo_url = str(state.get("repo_url") or "")
        raw_dependencies = state.get("declared_dependency_names") or ()
        if not isinstance(raw_dependencies, (list, tuple)):
            raw_dependencies = ()
        dependencies = tuple(
            dict.fromkeys(str(item).strip() for item in raw_dependencies if str(item).strip())
        )
        test_command = state.get("test_command")
        return cls(
            repo_url=repo_url,
            name=str(state.get("project_name") or _repo_name(repo_url)),
            description=str(state.get("project_description") or ""),
            toolchain=str(state.get("toolchain") or ""),
            test_status=str(state.get("test_status") or ""),
            test_command=str(test_command) if test_command else None,
            requires_python=str(state.get("requires_python") or ""),
            dependencies=dependencies,
            dependency_source=str(state.get("dependency_source") or ""),
            generated_at=datetime.now(timezone.utc).isoformat(),
        )

    @classmethod
    def from_dict(cls, payload: dict) -> "RepositoryKnowledge":
        data = payload if isinstance(payload, dict) else {}
        dependencies = data.get("dependencies") or ()
        if not isinstance(dependencies, (list, tuple)):
            dependencies = ()
        schema_version = data.get("schema_version") or SCHEMA_VERSION
        try:
            schema_version = int(schema_version)
        except (TypeError, ValueError):
            schema_version = SCHEMA_VERSION
        test_command = data.get("test_command")
        return cls(
            schema_version=schema_version,
            repo_url=str(data.get("repo_url") or ""),
            name=str(data.get("name") or ""),
            description=str(data.get("description") or ""),
            toolchain=str(data.get("toolchain") or ""),
            test_status=str(data.get("test_status") or ""),
            test_command=str(test_command) if test_command else None,
            requires_python=str(data.get("requires_python") or ""),
            dependencies=tuple(str(item) for item in dependencies if str(item).strip()),
            dependency_source=str(data.get("dependency_source") or ""),
            generated_at=str(data.get("generated_at") or ""),
        )

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n"

    def summary(self) -> dict:
        """给任务 result 的精简版；README 只在对话时按需读取，不进入产物。"""
        return {
            "schema_version": self.schema_version,
            "repo_url": self.repo_url,
            "name": self.name,
            "description": self.description,
            "toolchain": self.toolchain,
            "test_status": self.test_status,
            "test_command": self.test_command,
            "requires_python": self.requires_python,
            "dependencies": list(self.dependencies[:10]),
            "dependency_source": self.dependency_source,
            "generated_at": self.generated_at,
        }


class SandboxReadmeReader:
    """按需从任务沙箱读取 README，供对话上下文使用，不写入产物。"""

    def __init__(self, sandbox, max_readme_chars: int = MAX_README_CHARS) -> None:
        self.sandbox = sandbox
        self.max_readme_chars = max(1000, int(max_readme_chars))

    def read(self, task_id: str) -> tuple[str, str, bool]:
        for candidate in README_CANDIDATES:
            try:
                # 仓库固定在任务目录的 repo/ 下，README 候选是仓库内相对路径。
                result = self.sandbox.read_text_file(task_id, f"repo/{candidate}")
            except Exception:  # noqa: BLE001 - 读取失败时按没有 README 处理
                continue
            if not isinstance(result, dict) or not result.get("success"):
                continue
            data = result.get("data") or {}
            content = str(data.get("content") or "") if isinstance(data, dict) else ""
            content = content.lstrip("\ufeff").replace("\x00", "")
            if not content.strip():
                continue
            truncated = len(content) > self.max_readme_chars
            return candidate, content[: self.max_readme_chars], truncated
        return "", "", False
