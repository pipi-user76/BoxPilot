"""协作式取消（TaskRunner / TaskContext / stream_operation）单元测试。"""

from __future__ import annotations

import asyncio
import tempfile
import threading
import time
import unittest
from pathlib import Path
from queue import Queue

from backend.agent.progress import stream_operation
from backend.db import InMemoryTaskStore
from backend.models import TaskStatus, TaskType
from tests.test_api import FakeSandbox
from backend.scheduler import TaskRunner
from backend.storage import ArtifactStore
from backend.templates.base import StepDefinition, StepOutcome, TaskCancelledError, TaskContext


class _LongLoopTemplate:
    name = "long_loop"

    def __init__(self, started: threading.Event, iterations_done: list[int]) -> None:
        self.started = started
        self.iterations_done = iterations_done
        self.steps = (StepDefinition("loop_step", self._loop_step),)

    def _loop_step(self, context: TaskContext) -> StepOutcome:
        self.started.set()
        for i in range(500):
            context.check_cancelled()
            self.iterations_done.append(i)
            time.sleep(0.01)
        return StepOutcome(output="completed")


class CooperativeCancelTests(unittest.TestCase):
    def test_task_cancels_inside_running_step_via_checkpoint(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = InMemoryTaskStore()
            artifacts = ArtifactStore(Path(tmp))
            runner = TaskRunner(store, artifacts, FakeSandbox())
            started = threading.Event()
            iterations: list[int] = []
            runner.register(TaskType.MOCK, _LongLoopTemplate(started, iterations))

            task = store.create_task(TaskType.MOCK, {})
            t = threading.Thread(target=runner.run, args=(task.id,), daemon=True)
            t.start()
            self.assertTrue(started.wait(2.0))
            time.sleep(0.04)

            t0 = time.perf_counter()
            runner.request_cancel(task.id)
            t.join(2.0)
            elapsed = time.perf_counter() - t0

            self.assertFalse(t.is_alive())
            self.assertLess(elapsed, 1.5)
            self.assertLess(len(iterations), 150)
            final = store.get_task(task.id)
            self.assertIsNotNone(final)
            assert final is not None
            self.assertEqual(final.status, TaskStatus.CANCELLED)

    def test_async_checkpoint_triggers_on_asyncio_event(self) -> None:
        async def _run() -> int:
            ev = asyncio.Event()
            ctx = TaskContext(task_id="t1", params={}, artifact_store=ArtifactStore(Path(tempfile.gettempdir())))
            count = 0
            try:
                for i in range(100):
                    if i == 5:
                        ev.set()
                    await ctx.async_checkpoint(ev)
                    count += 1
            except TaskCancelledError:
                return count
            return count

        self.assertEqual(asyncio.run(_run()), 5)

    def test_stream_operation_cancels_promptly_via_event(self) -> None:
        cancel_ev = threading.Event()
        q: Queue = Queue()

        def slow_op() -> str:
            time.sleep(2.0)
            return "late"

        def trigger() -> None:
            time.sleep(0.06)
            cancel_ev.set()

        threading.Thread(target=trigger, daemon=True).start()
        t0 = time.perf_counter()
        events = list(stream_operation(slow_op, q, cancel_event=cancel_ev))
        elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 1.2)
        self.assertEqual(events[-1][0], "_cancelled")

    def test_cancelled_queued_task_leaves_queue_and_blocking_holder_releases_lock(self) -> None:
        """验证：排队任务取消后立即退出排队并清零 _waiting_count；卡在慢 IO 的持锁任务取消后 0.5s 释放锁不拖死后续任务。"""
        class _BlockingIoTemplate:
            name = "blocking_io"

            def __init__(self, started: threading.Event, unblock: threading.Event) -> None:
                self.started = started
                self.unblock = unblock
                self.steps = (StepDefinition("slow_io", self._slow_io),)

            def _slow_io(self, _context: TaskContext) -> StepOutcome:
                self.started.set()
                self.unblock.wait(5.0)
                return StepOutcome(output="done")

        class _FastTemplate:
            name = "fast"
            steps = (StepDefinition("quick", lambda _ctx: StepOutcome(output="fast-ok")),)

        with tempfile.TemporaryDirectory() as tmp:
            store = InMemoryTaskStore()
            artifacts = ArtifactStore(Path(tmp))
            runner = TaskRunner(store, artifacts, FakeSandbox())
            started = threading.Event()
            unblock = threading.Event()
            runner.register(TaskType.MOCK, _BlockingIoTemplate(started, unblock))
            runner.register(TaskType.CSV_ANALYSIS, _FastTemplate())

            t1 = store.create_task(TaskType.MOCK, {})
            th1 = threading.Thread(target=runner.run, args=(t1.id,), daemon=True)
            th1.start()
            self.assertTrue(started.wait(2.0))

            queued_ev = threading.Event()
            t2 = store.create_task(TaskType.MOCK, {})
            th2 = threading.Thread(
                target=lambda: runner.run(t2.id, on_queue_wait=lambda _a: queued_ev.set()),
                daemon=True,
            )
            th2.start()
            self.assertTrue(queued_ev.wait(2.0))
            self.assertEqual(runner._waiting_count, 1)

            runner.request_cancel(t2.id)
            th2.join(2.0)
            self.assertFalse(th2.is_alive())
            self.assertEqual(runner._waiting_count, 0)
            self.assertEqual(store.get_task(t2.id).status, TaskStatus.CANCELLED)

            t0 = time.perf_counter()
            runner.request_cancel(t1.id)
            th1.join(2.0)
            self.assertFalse(th1.is_alive())
            self.assertLess(time.perf_counter() - t0, 1.5)
            self.assertEqual(store.get_task(t1.id).status, TaskStatus.CANCELLED)

            t3 = store.create_task(TaskType.CSV_ANALYSIS, {})
            runner.run(t3.id)
            self.assertEqual(store.get_task(t3.id).status, TaskStatus.SUCCESS)
            unblock.set()


if __name__ == "__main__":
    unittest.main()
