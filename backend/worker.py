"""文件职责：独立任务执行 Worker 进程（复用 SQLite WAL 队列 + 租约心跳 + 断点恢复）。

在 EXECUTION_MODE=queue 架构下：
- API 进程（FastAPI）只负责接收请求、写入 SQLite WAL 队列，可安全多进程扩展；
- 本 Worker 进程独立运行，负责：
  1. 启动时回收心跳超时的孤儿 RUNNING 任务（重新入队）及扫描 LangGraph SqliteSaver 中断断点；
  2. 独占运行定时任务调度器 ScheduleRunner，彻底消除多进程重复调度；
  3. 轮询 SQLite WAL 队列表原子领取 PENDING 任务、维护心跳并在完成后释放租约。

运行方式：
    uv run python -m backend.worker
"""

from __future__ import annotations

import os
import signal
import socket
import threading
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from backend.agent import AgentService, ToolGateway
from backend.agent.graphs import SharedSqliteCheckpointer
from backend.config import settings
from backend.kb import ChromaIndex, KnowledgeBaseService
from backend.llm import LLMClient, llm_client
from backend.logging_config import configure_logging, get_logger
from backend.models import TaskType
from backend.sandbox_client import SandboxAdapter, sandbox_adapter
from backend.scheduler import TaskRunner, build_runner
from backend.schedules import ScheduleRunner
from backend.skills import SkillRegistry
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore
from backend.templates.csv_analysis import CsvAnalysisTemplate
from backend.templates.mock import MockTemplate
from backend.templates.repo_check import RepoCheckTemplate
from backend.templates.web_accept import WebAcceptTemplate
from backend.templates.web_collect import WebDigestTemplate
from backend.templates.web_compare import WebCompareTemplate
from backend.workspace import SQLiteWorkspaceStore, WorkspaceService


class TaskQueueWorker:
    """基于 SQLite WAL 的独立任务消费与心跳恢复 Worker。"""

    def __init__(
        self,
        store: SQLiteTaskStore,
        runner: TaskRunner,
        *,
        worker_id: str | None = None,
        poll_seconds: float | None = None,
        heartbeat_seconds: float | None = None,
        stale_seconds: int | None = None,
        agent_service: AgentService | None = None,
        schedule_runner: ScheduleRunner | None = None,
    ) -> None:
        self.store = store
        self.runner = runner
        self.worker_id = worker_id or f"{socket.gethostname()}-{os.getpid()}-{uuid4().hex[:6]}"
        self.poll_seconds = poll_seconds if poll_seconds is not None else settings.WORKER_POLL_SECONDS
        self.heartbeat_seconds = (
            heartbeat_seconds if heartbeat_seconds is not None else settings.WORKER_HEARTBEAT_SECONDS
        )
        self.stale_seconds = stale_seconds if stale_seconds is not None else settings.WORKER_STALE_SECONDS
        self.agent_service = agent_service
        self.schedule_runner = schedule_runner
        self._stop_event = threading.Event()
        self.log = get_logger("worker")

    def recover_on_startup(self) -> dict[str, Any]:
        """启动恢复：回收过期 RUNNING 任务重新入队，并扫描中断的 LangGraph Agent 断点。"""
        reclaimed_tasks = self.store.reclaim_stale_tasks(self.stale_seconds)
        recovered_runs: list[dict[str, Any]] = []
        if self.agent_service is not None:
            recovered_runs = self.agent_service.recover_interrupted_runs()
        self.log.info(
            "worker_startup_recovery",
            extra={
                "worker_id": self.worker_id,
                "reclaimed_tasks": len(reclaimed_tasks),
                "recovered_runs": len(recovered_runs),
            },
        )
        return {
            "reclaimed_tasks": reclaimed_tasks,
            "recovered_runs": recovered_runs,
        }

    def run_once(self) -> str | None:
        """尝试领取并执行一条队列任务；若无待执行任务返回 None。"""
        task = self.store.claim_next_pending_task(self.worker_id)
        if task is None:
            return None
        hb_stop = threading.Event()

        def _heartbeat_loop() -> None:
            interval = max(0.2, self.heartbeat_seconds)
            while not hb_stop.wait(interval):
                try:
                    self.store.heartbeat_task(task.id, self.worker_id)
                except Exception:  # noqa: BLE001
                    self.log.exception("worker_heartbeat_failed", extra={"task_id": task.id})

        hb_thread = threading.Thread(
            target=_heartbeat_loop, name=f"hb-{task.id[:8]}", daemon=True
        )
        hb_thread.start()
        try:
            self.log.info(
                "worker_task_claimed",
                extra={"worker_id": self.worker_id, "task_id": task.id, "task_type": task.task_type.value},
            )
            self.runner.run(task.id)
        finally:
            hb_stop.set()
            hb_thread.join(timeout=1.0)
            self.store.release_lease(task.id)
        return task.id

    def stop(self) -> None:
        self._stop_event.set()

    def serve_forever(self) -> None:
        self.recover_on_startup()
        if self.schedule_runner is not None:
            self.schedule_runner.start()
        last_reclaim = time.monotonic()
        reclaim_interval = max(10.0, self.stale_seconds / 2.0)
        try:
            while not self._stop_event.is_set():
                task_id = self.run_once()
                now = time.monotonic()
                if now - last_reclaim >= reclaim_interval:
                    last_reclaim = now
                    try:
                        self.store.reclaim_stale_tasks(self.stale_seconds)
                    except Exception:  # noqa: BLE001
                        self.log.exception("worker_reclaim_failed")
                if task_id is None:
                    self._stop_event.wait(max(0.1, self.poll_seconds))
        finally:
            if self.schedule_runner is not None:
                self.schedule_runner.stop()


def build_default_worker(
    *,
    database_path: Path | None = None,
    artifact_root: Path | None = None,
    adapter: SandboxAdapter | None = None,
) -> tuple[TaskQueueWorker, SharedSqliteCheckpointer]:
    """按 .env 配置装配默认独立 Worker 实例。"""
    db_path = Path(database_path or settings.DATABASE_PATH)
    store = SQLiteTaskStore(db_path)
    store.init_db()
    artifacts = ArtifactStore(Path(artifact_root or settings.ARTIFACT_ROOT), max_bytes=settings.MAX_ARTIFACT_BYTES)
    artifacts.root.mkdir(parents=True, exist_ok=True)
    selected_adapter = adapter or sandbox_adapter
    templates = [
        (TaskType.MOCK, MockTemplate(selected_adapter)),
        (TaskType.CSV_ANALYSIS, CsvAnalysisTemplate(selected_adapter, llm=llm_client)),
        (TaskType.WEB_DIGEST, WebDigestTemplate(selected_adapter)),
        (TaskType.WEB_COMPARE, WebCompareTemplate(selected_adapter)),
        (TaskType.REPO_CHECK, RepoCheckTemplate(selected_adapter)),
        (TaskType.WEB_ACCEPTANCE, WebAcceptTemplate(selected_adapter)),
    ]
    runner = build_runner(store, artifacts, selected_adapter, templates)
    try:
        kb_index = ChromaIndex(settings.CHROMA_PATH)
    except Exception:  # noqa: BLE001
        kb_index = None
    kb_answer_llm = (
        LLMClient(model=settings.KB_LLM_MODEL)
        if settings.KB_LLM_MODEL and settings.KB_LLM_MODEL != settings.LLM_MODEL
        else None
    )
    kb_service = KnowledgeBaseService(store, artifacts, llm_client, kb_index, kb_answer_llm)
    runner.kb = kb_service

    ws_store = SQLiteWorkspaceStore(db_path)
    ws_store.init_db()
    ws_service = WorkspaceService(
        ws_store, Path(settings.WORKSPACE_ROOT), task_store=store, artifact_store=artifacts
    )
    runner.on_task_finished = ws_service.sync_schedule_run_by_task_id
    skill_reg = SkillRegistry(Path(settings.SKILL_ROOT))
    tool_gw = ToolGateway(
        ws_service, skill_reg, sandbox_adapter=selected_adapter, kb_service=kb_service, workflow_runner=runner
    )
    checkpointer = SharedSqliteCheckpointer(db_path)
    agent_service = AgentService(
        ws_service, skill_reg, tool_gw, strong_llm=llm_client, fast_llm=llm_client, checkpointer=checkpointer
    )
    schedule_runner = ScheduleRunner(store, runner)
    worker = TaskQueueWorker(
        store,
        runner,
        agent_service=agent_service,
        schedule_runner=schedule_runner,
    )
    return worker, checkpointer


def main() -> int:
    configure_logging()
    worker, checkpointer = build_default_worker()

    def _handle_signal(_signum: int, _frame: Any) -> None:
        worker.stop()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    try:
        worker.serve_forever()
    finally:
        checkpointer.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
