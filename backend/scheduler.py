"""文件职责：实现任务状态流转、取消、重试和固定步骤执行。

调度器按 PENDING -> RUNNING -> SUCCESS/FAILED/CANCELLED 推进任务；某一步失败后立即
停止后续步骤，避免在错误输入上继续执行。模板只负责定义步骤，本模块负责统一记录
状态、产物和结构化日志。
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterable

from backend.delivery import artifact_metadata, delivery_manifest
from backend.config import settings
from backend.db import TaskStore
from backend.logging_config import get_logger
from backend.naming import TYPE_LABELS
from backend.models import (
    TERMINAL_TASK_STATUSES,
    Artifact,
    StepStatus,
    TaskRecord,
    TaskStatus,
    TaskType,
)
from backend.sandbox_client import SandboxAdapter
from backend.storage import ArtifactStore
from backend.templates.base import (
    StepDefinition,
    StepExecutionError,
    StepOutcome,
    TaskCancelledError,
    TaskContext,
    TaskTemplate,
)


class TaskNotFound(KeyError):
    """任务不存在；路由层会转换为 404。"""

    def __init__(self, task_id: str) -> None:
        super().__init__(task_id)
        self.task_id = task_id


class TaskConflict(RuntimeError):
    """任务当前状态不允许该操作；路由层会转换为 409。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class TaskRunner:
    """按任务类型选择模板并顺序执行其固定步骤。"""

    def __init__(self, store: TaskStore, artifact_store: ArtifactStore, sandbox: SandboxAdapter) -> None:
        self.store = store
        self.artifact_store = artifact_store
        self.sandbox = sandbox
        self.templates: dict[TaskType, TaskTemplate] = {}
        # 演示环境共享一个浏览器实例，串行执行可避免页面导航互相覆盖。
        self._execution_lock = threading.Lock()
        # 取消请求通过 Event 实时广播到运行中的步骤检查点，同时在步骤边界兜底。
        self._state_lock = threading.Lock()
        self._cancel_requested: set[str] = set()
        self._cancel_events: dict[str, threading.Event] = {}
        # 记录当前因等待共享沙箱锁而排队的任务数，供多会话前端展示排队提示。
        self._waiting_count: int = 0
        # 失败后待自动重试的任务，等当前执行释放全局锁再逐个跑。
        self._auto_queue: list[str] = []
        self.kb = None
        self.on_task_finished = None
        self.log = get_logger("scheduler")

    def register(self, task_type: TaskType, template: TaskTemplate) -> None:
        """注册任务类型与模板的映射；未注册类型不会通过创建接口。"""
        self.templates[task_type] = template

    def supported_types(self) -> set[TaskType]:
        return set(self.templates)

    def _fire_finished_hook(self, task_id: str) -> None:
        hook = getattr(self, "on_task_finished", None)
        if hook is None:
            return
        try:
            hook(task_id)
        except Exception:
            self.log.exception("task_finished_hook_failed", extra={"task_id": task_id})

    def _needs_global_sandbox_lock(self, task_id: str) -> bool:
        """网页整理、深度研究与多网页对比在开启轻量直连抓取时无需全程独占沙箱锁，仅浏览器访问/截图瞬间按需加锁。"""
        if not (settings.WEB_LIGHTWEIGHT_FETCH and isinstance(self.sandbox, SandboxAdapter)):
            return True
        task = self.store.get_task(task_id)
        if task is None:
            return True
        if task.task_type in (TaskType.WEB_COMPARE, TaskType.WEB_DIGEST):
            return False
        return True

    def _acquire_execution_lock_cancellable(
        self,
        task_id: str,
        *,
        on_queue_wait=None,
        on_queue_acquired=None,
    ) -> bool:
        """可取消地获取全局沙箱执行锁：排队期间若任务被取消，≤100ms 退出排队并立刻扣减 _waiting_count。"""
        if self._execution_lock.acquire(blocking=False):
            return True
        with self._state_lock:
            self._waiting_count += 1
            ahead = self._waiting_count
        if on_queue_wait is not None:
            try:
                on_queue_wait(ahead)
            except Exception:
                pass
        cancel_event = self._get_cancel_event(task_id)
        acquired = False
        try:
            while True:
                if self._is_cancel_requested(task_id) or cancel_event.is_set():
                    return False
                task = self.store.get_task(task_id)
                if task is None or task.status in TERMINAL_TASK_STATUSES:
                    return False
                if self._execution_lock.acquire(timeout=0.1):
                    acquired = True
                    return True
        finally:
            with self._state_lock:
                self._waiting_count = max(0, self._waiting_count - 1)
            if acquired and on_queue_acquired is not None:
                try:
                    on_queue_acquired()
                except Exception:
                    pass

    def run(
        self,
        task_id: str,
        *,
        on_queue_wait=None,
        on_queue_acquired=None,
        on_step_progress=None,
    ) -> None:
        """按任务需求执行：需独占沙箱浏览器的任务可取消排队，可直连抓取的网页任务按需加锁支持多会话并发。"""
        if not self._needs_global_sandbox_lock(task_id):
            try:
                self._run_locked(task_id, sandbox_lock=self._execution_lock, on_step_progress=on_step_progress)
            finally:
                with self._state_lock:
                    self._cancel_requested.discard(task_id)
                    self._cancel_events.pop(task_id, None)
                self._notify(task_id)
                self._fire_finished_hook(task_id)
        else:
            acquired = self._acquire_execution_lock_cancellable(
                task_id,
                on_queue_wait=on_queue_wait,
                on_queue_acquired=on_queue_acquired,
            )
            if not acquired:
                task = self.store.get_task(task_id)
                if task is not None and task.status not in TERMINAL_TASK_STATUSES:
                    self._finish_cancelled(task_id, task.task_type, [], {})
                with self._state_lock:
                    self._cancel_requested.discard(task_id)
                    self._cancel_events.pop(task_id, None)
                self._fire_finished_hook(task_id)
                return
            try:
                self._run_locked(task_id, on_step_progress=on_step_progress)
            finally:
                try:
                    # 无论成功、失败还是取消，都不能让取消标记泄漏到下一次执行。
                    with self._state_lock:
                        self._cancel_requested.discard(task_id)
                        self._cancel_events.pop(task_id, None)
                    self._notify(task_id)
                    self._fire_finished_hook(task_id)
                finally:
                    self._execution_lock.release()
        # 自动重试放在锁外排队，避免递归获取同一个非重入锁；同样支持可取消等待。
        while self._auto_queue:
            next_id = self._auto_queue.pop(0)
            if not self._acquire_execution_lock_cancellable(next_id):
                with self._state_lock:
                    self._cancel_requested.discard(next_id)
                    self._cancel_events.pop(next_id, None)
                continue
            try:
                self._run_locked(next_id)
            finally:
                try:
                    with self._state_lock:
                        self._cancel_requested.discard(next_id)
                        self._cancel_events.pop(next_id, None)
                    self._notify(next_id)
                    self._fire_finished_hook(next_id)
                finally:
                    self._execution_lock.release()

    AUTO_RETRY_CODES = {
        "SANDBOX_UNAVAILABLE",
        "PAGE_OPEN_FAILED",
        "TASK_TIMEOUT",
        "STEP_TIMEOUT",
        "COMMAND_FAILED",
        "NETWORK_ERROR",
        "CLONE_FAILED",
    }

    def _schedule_auto_retry(self, task_id: str, code: str) -> None:
        """对基础设施类失败自动补跑一次，人工错误（参数/登录/产物为空）不重试。"""
        if code not in self.AUTO_RETRY_CODES:
            return
        task = self.store.get_task(task_id)
        if task is None or task.attempt > settings.AUTO_RETRY_ATTEMPTS:
            return
        try:
            retried = self.retry_task(task_id)
        except TaskConflict:
            return
        self._auto_queue.append(retried.id)
        self.log.info(
            "task_auto_retry",
            extra={
                "task_id": task_id,
                "retry_task_id": retried.id,
                "attempt": retried.attempt,
                "error_code": code,
            },
        )

    def _notify(self, task_id: str) -> None:
        """任务结束后写一条站内通知；没有归属账号的任务不通知。"""
        task = self.store.get_task(task_id)
        if task is None or not task.owner_id:
            return
        if task.status not in (TaskStatus.SUCCESS, TaskStatus.FAILED, TaskStatus.TIMEOUT):
            return
        ok = task.status == TaskStatus.SUCCESS
        title = f"{TYPE_LABELS.get(task.task_type, task.task_type.value)}任务{'完成' if ok else '失败'}"
        body = "执行成功，可查看产物。" if ok else (task.error_message or "执行失败，请查看详情。")
        try:
            self.store.create_notification(
                task.owner_id, task.id, task.task_type,
                "success" if ok else "error", title, body,
            )
        except Exception:  # 通知失败不能影响任务结果
            self.log.exception("notification_failed", extra={"task_id": task_id})

    def request_cancel(self, task_id: str) -> TaskRecord:
        """请求取消任务：等待中的任务立即结束，运行中的任务在下一步骤前结束。"""
        task = self.store.get_task(task_id)
        if task is None:
            raise TaskNotFound(task_id)
        if task.status in TERMINAL_TASK_STATUSES:
            raise TaskConflict(
                "TASK_NOT_CANCELLABLE",
                f"任务已结束（{task.status.value}），不能取消",
            )

        if task.status == TaskStatus.PENDING:
            # 先抢在后台线程启动前结束；如果此时已被调度器抢到，再退回标记方式。
            current = self._finish_cancelled(task_id, task.task_type, [], {})
            if current.status in TERMINAL_TASK_STATUSES:
                return current
            task = current

        with self._state_lock:
            self._cancel_requested.add(task_id)
            ev = self._cancel_events.setdefault(task_id, threading.Event())
            ev.set()
        self.log.info(
            "task_cancel_requested",
            extra={"task_id": task_id, "task_type": task.task_type.value, "status": task.status.value},
        )
        return self.store.get_task(task_id) or task

    def retry_task(self, task_id: str) -> TaskRecord:
        """为已失败/超时/取消的任务创建一次新执行，原任务记录保持不变。"""
        task = self.store.get_task(task_id)
        if task is None:
            raise TaskNotFound(task_id)
        if task.status not in {TaskStatus.FAILED, TaskStatus.TIMEOUT, TaskStatus.CANCELLED}:
            raise TaskConflict(
                "TASK_NOT_RETRYABLE",
                f"只有失败、超时或已取消的任务可以重试（当前 {task.status.value}）",
            )

        retried = self.store.reset_task_for_retry(task.id, task.attempt + 1)
        # 同一任务条重跑：清掉上一次失败的产物，CSV 任务的输入文件要保留。
        preserved = None
        if task.task_type == TaskType.CSV_ANALYSIS:
            try:
                preserved = self.artifact_store.resolve(task.id, "input.csv").read_bytes()
            except (FileNotFoundError, ValueError):
                pass
        try:
            self.artifact_store.delete_task_dir(task.id)
        except Exception:  # 清理失败不阻断重试
            self.log.warning("retry_cleanup_failed", extra={"task_id": task.id})
        if preserved is not None:
            self.artifact_store.write_bytes(task.id, "input.csv", preserved, "text/csv")

        self.log.info(
            "task_retried",
            extra={
                "task_id": retried.id,
                "task_type": task.task_type.value,
                "attempt": retried.attempt,
            },
        )
        return retried

    def _copy_csv_input(self, source_task_id: str, target_task_id: str) -> None:
        """把原任务的 CSV 输入复制到新任务目录，让重试复用同一份数据。"""
        source = self.artifact_store.resolve(source_task_id, "input.csv")
        self.artifact_store.write_bytes(target_task_id, "input.csv", source.read_bytes(), "text/csv")

    def _run_locked(
        self,
        task_id: str,
        *,
        sandbox_lock: threading.Lock | None = None,
        on_step_progress=None,
    ) -> None:
        # 只执行 PENDING 任务，防止同一任务被重复调度。
        task = self.store.get_task(task_id)
        if task is None or task.status != TaskStatus.PENDING:
            return

        template = self.templates.get(task.task_type)
        if template is None:
            self.store.start_task(task_id)
            self.store.finish_task(
                task_id,
                TaskStatus.FAILED,
                None,
                "VALIDATION_ERROR",
                f"no executor registered for {task.task_type.value}",
            )
            self.log.error(
                "task_failed",
                extra={
                    "task_id": task_id,
                    "task_type": task.task_type.value,
                    "error_code": "VALIDATION_ERROR",
                },
            )
            return

        if self._is_cancel_requested(task_id):
            self._finish_cancelled(task_id, task.task_type, [], {})
            return

        if self.store.start_task(task_id).status != TaskStatus.RUNNING:
            return
        self.log.info(
            "task_started",
            extra={
                "task_id": task_id,
                "task_type": task.task_type.value,
                "attempt": task.attempt,
                "step_count": len(template.steps),
            },
        )
        # Context 只暴露任务参数、产物目录与协作式取消事件，模板不能直接修改任务状态。
        cancel_event = self._get_cancel_event(task_id)
        context = TaskContext(
            task_id=task_id,
            params=task.params,
            artifact_store=self.artifact_store,
            cancel_event=cancel_event,
        )
        if sandbox_lock is not None:
            context.state["_sandbox_lock"] = sandbox_lock
        completed_steps: list[str] = []
        step_timings: list[dict] = []
        task_result: dict = {}
        task_started = time.perf_counter()
        task_deadline = time.monotonic() + max(1, settings.TASK_TIMEOUT_SECONDS)

        def _emit_step(payload: dict) -> None:
            if on_step_progress is not None:
                try:
                    on_step_progress(payload)
                except Exception:
                    pass
        try:
            for index, definition in enumerate(template.steps, start=1):
                # 只在线性步骤之间响应取消，已写入的产物保持可下载、可审查。
                if self._is_cancel_requested(task_id):
                    self._finish_cancelled(task_id, task.task_type, completed_steps, task_result)
                    return

                remaining = int(task_deadline - time.monotonic())
                if remaining <= 0:
                    message = f"任务总时长超过 {settings.TASK_TIMEOUT_SECONDS} 秒，已自动结束。"
                    self.store.finish_task(
                        task_id,
                        TaskStatus.TIMEOUT,
                        {"summary": {"kind": "failure", "reason": message, "code": "TASK_TIMEOUT"}},
                        "TASK_TIMEOUT",
                        message,
                    )
                    self._schedule_auto_retry(task_id, "TASK_TIMEOUT")
                    self.log.warning(
                        "task_timeout",
                        extra={"task_id": task_id, "step": definition.name, "step_index": index},
                    )
                    return

                step = self.store.add_step(task_id, index, definition.name)
                started = time.perf_counter()
                _emit_step({
                    "phase": "step_started",
                    "step": definition.name,
                    "step_index": index,
                    "step_count": len(template.steps),
                })
                self.log.info(
                    "step_started",
                    extra={"task_id": task_id, "step": definition.name, "step_index": index},
                )
                limit = min(definition.timeout_seconds or settings.STEP_TIMEOUT_SECONDS, remaining)
                try:
                    status, outcome = self._run_step(definition.action, context, task_id, limit)
                    if status == "cancelled":
                        self._finish_cancelled(task_id, task.task_type, completed_steps, task_result)
                        return
                    if status == "timeout":
                        message = f"步骤执行超过 {limit} 秒仍未返回，已停止等待并结束任务。"
                        self.store.finish_step(step.id, StepStatus.FAILED, None, "STEP_TIMEOUT", message)
                        self.store.finish_task(
                            task_id,
                            TaskStatus.TIMEOUT,
                            {"summary": {"kind": "failure", "reason": message, "code": "STEP_TIMEOUT"}},
                            "STEP_TIMEOUT",
                            message,
                        )
                        self._schedule_auto_retry(task_id, "STEP_TIMEOUT")
                        self.log.warning(
                            "step_timeout",
                            extra={
                                "task_id": task_id,
                                "step": definition.name,
                                "step_index": index,
                                "timeout_seconds": limit,
                            },
                        )
                        return
                    if outcome is None:
                        raise StepExecutionError("INTERNAL_ERROR", "步骤没有返回结果")
                    # 只有非空产物才登记，防止“命令说成功但实际没有文件”。
                    for spec in outcome.artifacts:
                        if spec.size_bytes <= 0:
                            raise StepExecutionError("ARTIFACT_EMPTY", f"artifact {spec.filename} is empty")
                        self.store.add_artifact(
                            Artifact(
                                task_id=task_id,
                                filename=spec.filename,
                                relative_path=spec.filename,
                                content_type=spec.content_type,
                                size_bytes=spec.size_bytes,
                                **artifact_metadata(self.artifact_store.resolve(task_id, spec.filename), task.task_type.value),
                            )
                        )
                    self.store.finish_step(step.id, StepStatus.SUCCESS, outcome.output[:4000], None, None)
                    step_ms = int((time.perf_counter() - started) * 1000)
                    completed_steps.append(definition.name)
                    step_timings.append({
                        "step": definition.name,
                        "step_index": index,
                        "status": "success",
                        "duration_ms": step_ms,
                    })
                    _emit_step({
                        "phase": "step_succeeded",
                        "step": definition.name,
                        "step_index": index,
                        "step_count": len(template.steps),
                        "duration_ms": step_ms,
                    })
                    if outcome.result:
                        task_result.update(outcome.result)
                    self.log.info(
                        "step_succeeded",
                        extra={
                            "task_id": task_id,
                            "step": definition.name,
                            "step_index": index,
                            "duration_ms": step_ms,
                        },
                    )
                except StepExecutionError as exc:
                    # 面向用户的错误信息与原始输出分开保存：前者直接展示，后者折叠在“技术详情”。
                    # 失败前已写好的产物（例如克隆失败说明）仍登记，避免用户拿不到任何结果。
                    for spec in exc.artifacts:
                        if spec.size_bytes <= 0:
                            continue
                        self.store.add_artifact(
                            Artifact(
                                task_id=task_id,
                                filename=spec.filename,
                                relative_path=spec.filename,
                                content_type=spec.content_type,
                                size_bytes=spec.size_bytes,
                                **artifact_metadata(self.artifact_store.resolve(task_id, spec.filename), task.task_type.value),
                            )
                        )
                    self.store.finish_step(
                        step.id,
                        StepStatus.FAILED,
                        (exc.detail or None),
                        exc.code,
                        exc.message,
                    )
                    self.store.finish_task(
                        task_id,
                        TaskStatus.FAILED,
                        {"summary": {"kind": "failure", "reason": exc.message, "code": exc.code}},
                        exc.code,
                        exc.message,
                    )
                    self._schedule_auto_retry(task_id, exc.code)
                    self.log.warning(
                        "step_failed",
                        extra={
                            "task_id": task_id,
                            "step": definition.name,
                            "step_index": index,
                            "duration_ms": int((time.perf_counter() - started) * 1000),
                            "error_code": exc.code,
                            "error_message": exc.message,
                        },
                    )
                    return
        except Exception as exc:
            # 未预期异常统一视为内部错误，保留任务记录供后续排查。
            self.store.finish_task(
                task_id,
                TaskStatus.FAILED,
                {"summary": {"kind": "failure", "reason": str(exc), "code": "INTERNAL_ERROR"}},
                "INTERNAL_ERROR",
                str(exc),
            )
            self._schedule_auto_retry(task_id, "INTERNAL_ERROR")
            self.log.exception(
                "task_crashed",
                extra={"task_id": task_id, "task_type": task.task_type.value},
            )
            return

        total_ms = int((time.perf_counter() - task_started) * 1000)
        self.store.finish_task(
            task_id,
            TaskStatus.SUCCESS,
            {
                "message": "任务执行完成",
                "task_type": task.task_type.value,
                "completed_steps": completed_steps,
                "timings": {"total_ms": total_ms, "steps": step_timings},
                "delivery": delivery_manifest(self.store.get_task(task_id)),
                "summary": task_result,
            },
            None,
            None,
        )
        self._auto_ingest(task_id, task)
        self.log.info(
            "task_succeeded",
            extra={
                "task_id": task_id,
                "task_type": task.task_type.value,
                "step_count": len(completed_steps),
                "total_ms": total_ms,
            },
        )

    def _auto_ingest(self, task_id: str, task) -> None:
        """任务成功后把可读产物归档到 owner 的自动知识库；失败不影响任务本身。"""
        from backend.config import settings

        if not settings.KB_AUTO_INGEST or self.kb is None or not task.owner_id:
            return
        try:
            kb = self.kb.auto_kb(task.owner_id)
            docs = self.kb.ingest_task_artifacts(
                kb.id, task.owner_id, task_id, allow_any=True,
            )
            self.log.info(
                "kb_auto_ingested",
                extra={"task_id": task_id, "kb_id": kb.id, "documents": len(docs)},
            )
        except Exception:
            self.log.exception("kb_auto_ingest_failed", extra={"task_id": task_id})

    def _run_step(
        self,
        action,
        context: TaskContext,
        task_id: str,
        timeout_s: int,
    ) -> tuple[str, StepOutcome | None]:
        """在守护线程里执行一步，主线程只等待有限时间。

        沙箱 HTTP 调用偶发会一直不返回；如果直接同步调用，任务会永久停在 RUNNING，
        并且占着全局执行锁让后续任务永远排队。这里用“有限等待 + 轮询取消”兜底：
        超时或取消时放弃等待，线程留在后台自行结束，调度器先把状态落库。
        """
        outcome_holder: list[StepOutcome] = []
        error_holder: list[BaseException] = []
        cancelled_flag = threading.Event()
        done_event = threading.Event()

        def invoke() -> None:
            try:
                context.check_cancelled()
                outcome_holder.append(action(context))
            except TaskCancelledError:
                cancelled_flag.set()
            except BaseException as exc:  # noqa: BLE001 - 原样转交给调用方处理
                error_holder.append(exc)
            finally:
                done_event.set()

        worker = threading.Thread(target=invoke, name=f"step-{task_id}", daemon=True)
        worker.start()
        deadline = time.monotonic() + timeout_s
        cancel_event = context.cancel_event
        cancel_grace_deadline: float | None = None
        while not done_event.is_set():
            if self._is_cancel_requested(task_id) or cancel_event.is_set():
                if not cancel_event.is_set():
                    cancel_event.set()
                if cancel_grace_deadline is None:
                    # 收到取消后给正在收尾的步骤 0.5s 优雅退出窗口（保留瞬间可写完的产物），
                    # 若步骤正阻塞在慢 IO（如 60s+ LLM/沙箱请求），0.5s 后立即放弃等待并释放全局锁！
                    cancel_grace_deadline = time.monotonic() + 0.5
                elif time.monotonic() >= cancel_grace_deadline:
                    return "cancelled", None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                cancel_event.set()
                return "timeout", None
            wait_s = min(0.05, remaining)
            if cancel_grace_deadline is not None:
                wait_s = min(wait_s, max(0.01, cancel_grace_deadline - time.monotonic()))
            done_event.wait(wait_s)
        if cancelled_flag.is_set():
            return "cancelled", None
        if error_holder:
            raise error_holder[0]
        return "ok", outcome_holder[0] if outcome_holder else None

    def _finish_cancelled(
        self,
        task_id: str,
        task_type: TaskType,
        completed_steps: list[str],
        task_result: dict,
    ) -> TaskRecord:
        """写入取消结果；已结束的任务不会被覆盖。"""
        current = self.store.get_task(task_id)
        if current is None:
            raise TaskNotFound(task_id)
        if current.status in TERMINAL_TASK_STATUSES:
            return current
        cancelled = self.store.finish_task(
            task_id,
            TaskStatus.CANCELLED,
            {
                "message": "任务已取消",
                "task_type": task_type.value,
                "completed_steps": completed_steps,
                "delivery": delivery_manifest(self.store.get_task(task_id)),
                "summary": task_result,
            },
            "TASK_CANCELLED",
            "任务被用户取消",
        )
        self.log.info(
            "task_cancelled",
            extra={"task_id": task_id, "task_type": task_type.value, "step_count": len(completed_steps)},
        )
        return cancelled

    def _get_cancel_event(self, task_id: str) -> threading.Event:
        with self._state_lock:
            ev = self._cancel_events.setdefault(task_id, threading.Event())
            if task_id in self._cancel_requested:
                ev.set()
            return ev

    def _is_cancel_requested(self, task_id: str) -> bool:
        with self._state_lock:
            if task_id in self._cancel_requested:
                return True
            ev = self._cancel_events.get(task_id)
            if ev is not None and ev.is_set():
                return True
        return False


def build_runner(
    store: TaskStore,
    artifact_store: ArtifactStore,
    sandbox: SandboxAdapter,
    templates: Iterable[tuple[TaskType, TaskTemplate]],
) -> TaskRunner:
    runner = TaskRunner(store, artifact_store, sandbox)
    for task_type, template in templates:
        runner.register(task_type, template)
    return runner
