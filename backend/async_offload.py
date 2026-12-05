"""文件职责：将 CPU 密集型与阻塞型文件/解析操作挪出 FastAPI asyncio 事件循环。

单 Worker 架构下并发响应慢的主要瓶颈在于事件循环被 PDF 文本提取、大产物 JSON/Markdown 解析、
大文件 SHA256 与同步入库阻塞。本模块提供有界工作线程池，避免阻塞事件循环也避免无上限创建线程。
"""

from __future__ import annotations

import asyncio
import functools
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, TypeVar

T = TypeVar("T")

_pool_lock = threading.Lock()
_cpu_pool: ThreadPoolExecutor | None = None


def _default_workers() -> int:
    # 2C4G 环境下保持较小有界池（默认 4 线程），避免过多线程导致内存与 GIL 抖动
    cpu = os.cpu_count() or 2
    return max(2, min(8, cpu * 2))


def get_cpu_pool() -> ThreadPoolExecutor:
    """获取进程内共享的有界 CPU/解析卸载线程池。"""
    global _cpu_pool
    with _pool_lock:
        if _cpu_pool is None:
            _cpu_pool = ThreadPoolExecutor(
                max_workers=_default_workers(),
                thread_name_prefix="boxpilot-cpu",
            )
        return _cpu_pool


async def run_cpu_bound(fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """在有界线程池中异步执行 CPU 密集或同步阻塞调用，不阻塞 asyncio 事件循环。"""
    loop = asyncio.get_running_loop()
    call = functools.partial(fn, *args, **kwargs)
    return await loop.run_in_executor(get_cpu_pool(), call)


def shutdown_cpu_pool(wait: bool = False) -> None:
    """应用关闭时释放卸载线程池。"""
    global _cpu_pool
    with _pool_lock:
        if _cpu_pool is not None:
            _cpu_pool.shutdown(wait=wait, cancel_futures=False)
            _cpu_pool = None
