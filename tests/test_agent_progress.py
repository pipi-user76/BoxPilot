"""文件职责：验证耗时操作结束前即可转发真实进度，异常不被吞掉。"""
from __future__ import annotations
from queue import Queue
from threading import Event
import unittest
from backend.agent.progress import stream_operation

class ProgressTests(unittest.TestCase):
    def test_progress_arrives_before_operation_finishes(self):
        events = Queue()
        release = Event()
        def operation():
            events.put(('execution_progress', {'message': '准备测试环境'}))
            if not release.wait(3):
                raise RuntimeError('test did not release')
            return 'complete'
        iterator = stream_operation(operation, events)
        try:
            self.assertEqual(next(iterator), ('execution_progress', {'message': '准备测试环境'}))
        finally:
            release.set()
        self.assertEqual(list(iterator)[-1], ('_result', 'complete'))

    def test_worker_exception_propagates(self):
        def operation():
            raise ValueError('expected')
        with self.assertRaisesRegex(ValueError, 'expected'):
            list(stream_operation(operation, Queue()))
