"""CPU 密集操作挪出事件循环的单元测试。"""

from __future__ import annotations

import asyncio
import threading
import time
import unittest

from backend.async_offload import run_cpu_bound


class AsyncOffloadTests(unittest.TestCase):
    def test_cpu_bound_does_not_block_event_loop(self) -> None:
        async def _scenario() -> tuple[str, int]:
            main_thread = threading.current_thread().name
            worker_thread = ""
            ticks = 0

            def heavy_work() -> str:
                nonlocal worker_thread
                worker_thread = threading.current_thread().name
                time.sleep(0.15)
                return "done"

            async def heartbeat() -> None:
                nonlocal ticks
                for _ in range(5):
                    await asyncio.sleep(0.02)
                    ticks += 1

            res, _ = await asyncio.gather(run_cpu_bound(heavy_work), heartbeat())
            self.assertEqual(res, "done")
            self.assertNotEqual(worker_thread, main_thread)
            return worker_thread, ticks

        worker_name, ticks = asyncio.run(_scenario())
        self.assertTrue(worker_name.startswith("boxpilot-cpu"))
        self.assertEqual(ticks, 5)


if __name__ == "__main__":
    unittest.main()
