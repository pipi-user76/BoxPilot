"""文件职责：在耗时执行期间持续转发公开操作事件，保持 SSE 可响应并支持实时取消中断。"""
from __future__ import annotations

import time
from queue import Queue, Empty
from threading import Event, Thread
from typing import Any, Callable, Iterator


def stream_operation(
    operation: Callable[[], Any],
    events: Queue,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    cancel_event: Event | None = None,
    heartbeat_interval: float = 0.5,
) -> Iterator[tuple[str, Any]]:
    def _cancelled() -> bool:
        if cancel_event is not None and cancel_event.is_set():
            return True
        return bool(is_cancelled is not None and is_cancelled())

    def work():
        try:
            events.put(('_result', operation()))
        except BaseException as exc:
            events.put(('_exception', exc))

    Thread(target=work, daemon=True).start()
    last_heartbeat = time.monotonic()
    while True:
        if _cancelled():
            yield '_cancelled', {}
            return
        try:
            # 50ms 短片轮询，使协作式取消可在毫秒级中断等待而不改变心跳节奏
            kind, payload = events.get(timeout=0.05)
        except Empty:
            if _cancelled():
                yield '_cancelled', {}
                return
            now = time.monotonic()
            if now - last_heartbeat >= heartbeat_interval:
                last_heartbeat = now
                yield 'heartbeat', {}
            continue
        if kind == '_exception':
            raise payload
        yield kind, payload
        if kind == '_result':
            return
