"""按任务类型选择对话 profile 的注册表。"""

from __future__ import annotations

from collections.abc import Callable

from backend.chat.contracts import ChatProfile


def _task_type_value(task_type) -> str:
    return str(getattr(task_type, "value", None) or task_type)


class ChatProfileRegistry:
    def __init__(self, default: ChatProfile | None = None) -> None:
        self._profiles: dict[str, ChatProfile] = {}
        self._default = default

    def register(self, profile: ChatProfile) -> None:
        self._profiles[_task_type_value(profile.task_type)] = profile

    def get(self, task_type) -> ChatProfile:
        profile = self._profiles.get(_task_type_value(task_type)) or self._default
        if profile is None:
            raise LookupError(f"no chat profile for task type: {task_type}")
        return profile


def build_default_registry(
    readme_reader: Callable[[str], tuple[str, str, bool]] | None = None,
) -> ChatProfileRegistry:
    """装配所有任务类型的 profile；MOCK 等未注册类型使用通用资料。"""
    from backend.chat.profiles import (
        CsvAnalysisProfile,
        GenericProfile,
        WebAcceptanceProfile,
        WebCompareProfile,
        WebDigestProfile,
    )
    from backend.chat.repo_profile import RepoCheckProfile

    registry = ChatProfileRegistry(GenericProfile())
    for profile in (
        WebAcceptanceProfile(),
        WebDigestProfile(),
        CsvAnalysisProfile(),
        WebCompareProfile(),
        RepoCheckProfile(readme_reader=readme_reader),
    ):
        registry.register(profile)
    return registry
