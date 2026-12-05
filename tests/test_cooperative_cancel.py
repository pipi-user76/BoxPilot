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


if __name__ == "__main__":
    unittest.main()
