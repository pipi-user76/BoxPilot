"""文件职责：在耗时执行期间持续转发公开操作事件，保持 SSE 可响应并支持实时取消中断。"""
from __future__ import annotations

from queue import Queue, Empty
from threading import Thread
from typing import Any, Callable, Iterator


def stream_operation(
    operation: Callable[[], Any],
    events: Queue,
    *,
    is_cancelled: Callable[[], bool] | None = None,
) -> Iterator[tuple[str, Any]]:
    def work():
        try:
            events.put(('_result', operation()))
        except BaseException as exc:
            events.put(('_exception', exc))
    Thread(target=work, daemon=True).start()
    while True:
        if is_cancelled is not None and is_cancelled():
            yield '_cancelled', {}
            return
        try:
            kind, payload = events.get(timeout=0.5)
        except Empty:
            if is_cancelled is not None and is_cancelled():
                yield '_cancelled', {}
                return
            yield 'heartbeat', {}
            continue
        if kind == '_exception':
            raise payload
        yield kind, payload
        if kind == '_result':
            return
