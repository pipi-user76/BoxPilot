"""独立 Worker SQLite WAL 队列、租约回收与 LangGraph Checkpoint 断点恢复单元测试。"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.agent.graphs.checkpointer import SharedSqliteCheckpointer
from backend.agent.service import AgentService
from backend.agent.tools import ToolGateway
from backend.llm import ChatResult
from backend.models import TaskStatus, TaskType
from tests.test_api import FakeSandbox
from backend.scheduler import build_runner
from backend.skills.registry import SkillRegistry
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore
from backend.templates.mock import MockTemplate
from backend.worker import TaskQueueWorker
from backend.workspace.store import SQLiteWorkspaceStore, WorkspaceService


class _StubLLM:
    model = "stub-model"

    def available(self) -> bool:
        return True

    def chat_with_tools(self, messages, tools=None, max_tokens=2000):
        return ChatResult(
            text="已从断点恢复并完成最终总结。",
            model=self.model,
            usage={"prompt_tokens": 20, "completion_tokens": 12, "total_tokens": 32},
        )

    def chat(self, messages, max_tokens=2000):
        return self.chat_with_tools(messages, max_tokens=max_tokens)


class WorkerQueueAndRecoveryTests(unittest.TestCase):
    def test_sqlite_queue_claim_heartbeat_and_stale_reclaim(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = SQLiteTaskStore(tmp_path / "queue.db")
            store.init_db()
            artifacts = ArtifactStore(tmp_path / "artifacts")
            runner = build_runner(store, artifacts, FakeSandbox(), [(TaskType.MOCK, MockTemplate(FakeSandbox()))])

            t1 = store.create_task(TaskType.MOCK, {"label": "first"})
            t2 = store.create_task(TaskType.MOCK, {"label": "second"})

            # 原子领取 t1 后，第二个 worker 只能领取到 t2
            claimed1 = store.claim_next_pending_task("worker-a")
            claimed2 = store.claim_next_pending_task("worker-b")
            claimed3 = store.claim_next_pending_task("worker-c")
            self.assertIsNotNone(claimed1)
            self.assertIsNotNone(claimed2)
            assert claimed1 is not None and claimed2 is not None
            self.assertEqual(claimed1.id, t1.id)
            self.assertEqual(claimed2.id, t2.id)
            self.assertIsNone(claimed3)

            # 模拟 worker-a 崩溃：t1 进入 RUNNING 且租约心跳已过期
            store.start_task(t1.id)
            old_ts = (datetime.now(timezone.utc) - timedelta(seconds=300)).isoformat(timespec="microseconds")
            with store._connection(write=True) as db:
                db.execute("UPDATE task_leases SET heartbeat_at = ? WHERE task_id = ?", (old_ts, t1.id))

            # 新 Worker 启动回收过期 RUNNING 任务，使其重新入队并成功执行
            worker = TaskQueueWorker(store, runner, worker_id="worker-recovery", stale_seconds=60)
            recovery = worker.recover_on_startup()
            self.assertIn(t1.id, recovery["reclaimed_tasks"])

            rec_after_reclaim = store.get_task(t1.id)
            self.assertIsNotNone(rec_after_reclaim)
            assert rec_after_reclaim is not None
            self.assertEqual(rec_after_reclaim.status, TaskStatus.PENDING)
            self.assertEqual(rec_after_reclaim.attempt, 2)

            ran_id = worker.run_once()
            self.assertEqual(ran_id, t1.id)
            done = store.get_task(t1.id)
            assert done is not None
            self.assertEqual(done.status, TaskStatus.SUCCESS)

    def test_langgraph_checkpoint_recovery_and_resume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / "agent.db"
            ws_store = SQLiteWorkspaceStore(db_path)
            ws_store.init_db()
            ws_service = WorkspaceService(ws_store, tmp_path / "ws")
            ws = ws_service.create_workspace("u1", "恢复测试空间")
            skill_reg = SkillRegistry(tmp_path / "skills")
            tool_gw = ToolGateway(ws_service, skill_reg)
            cp = SharedSqliteCheckpointer(db_path)
            agent = AgentService(
                ws_service,
                skill_reg,
                tool_gw,
                strong_llm=_StubLLM(),
                fast_llm=_StubLLM(),
                checkpointer=cp,
            )

            try:
                run = ws_store.create_run(ws.id, "u1", "请继续完成这份分析", conversation_id="default")
                # 模拟已写入 LangGraph SqliteSaver 的中间断点
                saver = cp.get_saver()
                from langgraph.checkpoint.base import empty_checkpoint

                ckpt = empty_checkpoint()
                ckpt["channel_values"] = {
                    "messages": [
                        {"role": "system", "content": "sys"},
                        {"role": "user", "content": "请继续完成这份分析"},
                    ],
                    "steps_used": 2,
                    "usage_total": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
                    "seen_signatures": {},
                    "soft_budget_triggered": False,
                }
                saver.put(
                    {"configurable": {"thread_id": run.id, "checkpoint_ns": ""}},
                    ckpt,
                    {"source": "loop", "step": 2, "writes": {}},
                    {},
                )

                # 启动扫描应识别出该中断运行并标记 SERVICE_RESTARTED_RESUMABLE
                recovered = agent.recover_interrupted_runs()
                self.assertEqual(len(recovered), 1)
                self.assertTrue(recovered[0]["has_checkpoint"])

                mid = ws_store.get_run(ws.id, run.id)
                assert mid is not None
                self.assertEqual(mid.error_code, "SERVICE_RESTARTED_RESUMABLE")

                # 调用断点恢复继续执行直到成功
                resumed = agent.resume_run_from_checkpoint(ws.id, "u1", run.id)
                self.assertEqual(resumed.status, "succeeded")
                self.assertIn("已从断点恢复", resumed.answer)
                self.assertGreaterEqual(resumed.token_usage.get("total_tokens", 0), 47)
            finally:
                cp.close()


if __name__ == "__main__":
    unittest.main()
