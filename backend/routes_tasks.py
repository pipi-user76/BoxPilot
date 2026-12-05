"""文件职责：提供任务创建、分页查询、取消重试、批量清理和产物预览接口。

本模块只处理 HTTP 协议和输入输出，不直接执行沙箱命令。真正的任务执行由
TaskRunner 完成，任务数据由 TaskStore 保存。
"""

from __future__ import annotations

import io
import json
import math
import zipfile
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request, status
from fastapi.responses import FileResponse, StreamingResponse, Response
from urllib.parse import quote

from backend.config import settings
from backend.db import TaskStore
from backend.dedupe import build_dedupe_key
from backend.logging_config import get_logger
from backend.models import (
    Artifact,
    ArtifactPreviewResponse,
    BatchCreateItem,
    BatchCreateRequest,
    BatchCreateResponse,
    BatchDeleteRequest,
    BatchDeleteResponse,
    CleanupRequest,
    CreateTaskRequest,
    TaskChatRequest,
    TaskChatResponse,
    TaskListResponse,
    TaskRecord,
    TaskStatus,
    TaskType,
    UserRecord,
    utc_now,
)
from backend.naming import display_name, slug, task_stem
from backend.scheduler import TaskConflict, TaskNotFound, TaskRunner
from backend.storage import ArtifactStore


router = APIRouter()
log = get_logger("api")

# 只有这些扩展名和 MIME 类型按文本预览，其余二进制文件只提供下载。
_TEXT_SUFFIXES = {".txt", ".md", ".json", ".csv", ".log", ".yaml", ".yml", ".xml", ".html", ".htm"}


def _store(request: Request) -> TaskStore:
    """从应用状态中取得任务存储，避免路由内部重新创建存储导致数据割裂。"""
    return request.app.state.task_store


def _runner(request: Request) -> TaskRunner:
    return request.app.state.task_runner


def _artifact_store(request: Request) -> ArtifactStore:
    return request.app.state.artifact_store


def _user(request: Request) -> UserRecord:
    """认证中间件已保证存在；这里只做类型收敛，避免路由里到处 getattr。"""
    user = getattr(request.state, "user", None)
    if user is None:  # 理论上不会走到，auth_required=False 时也不会调用归属判断
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHORIZED", "message": "请先登录"},
        )
    return user


def _owner_filter(request: Request) -> str | None:
    """管理员看全部任务；普通用户只看自己的。"""
    user = _user(request)
    return None if user.is_admin else user.id


def _visible(task: TaskRecord | None, request: Request) -> bool:
    if task is None:
        return False
    user = _user(request)
    return user.is_admin or task.owner_id == user.id


def _scoped_task(request: Request, task_id: str) -> TaskRecord:
    """取任务并校验归属；无权访问统一返回 404，避免暴露任务是否存在。"""
    task = _store(request).get_task(task_id)
    if not _visible(task, request):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "TASK_NOT_FOUND", "message": f"task not found: {task_id}"},
        )
    assert task is not None
    return task


def _parse_task_types(raw: str | None) -> list[TaskType]:
    """支持 task_type=WEB_DIGEST,WEB_COMPARE 形式的多类型筛选。"""
    if not raw:
        return []
    values = [item.strip().upper() for item in raw.split(",") if item.strip()]
    try:
        return [TaskType(value) for value in values]
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "VALIDATION_ERROR", "message": f"unknown task type: {raw}"},
        ) from exc


def _parse_statuses(raw: str | None) -> list[TaskStatus] | None:
    """支持 status=FAILED,TIMEOUT 形式的多状态筛选。"""
    if not raw:
        return None
    values = [item.strip().upper() for item in raw.split(",") if item.strip()]
    try:
        return [TaskStatus(value) for value in values]
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "VALIDATION_ERROR", "message": f"unknown task status: {raw}"},
        ) from exc


@router.post("/tasks", response_model=TaskRecord, status_code=status.HTTP_202_ACCEPTED)
def create_task(
    payload: CreateTaskRequest,
    background_tasks: BackgroundTasks,
    request: Request,
) -> TaskRecord:
    # 先检查模板是否已注册，避免创建永远无法执行的任务记录。
    runner = _runner(request)
    if payload.task_type == TaskType.CSV_ANALYSIS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "CSV_UPLOAD_REQUIRED",
                "message": "CSV_ANALYSIS tasks must be submitted through POST /tasks/csv",
            },
        )
    if payload.task_type not in runner.supported_types():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "TEMPLATE_NOT_AVAILABLE",
                "message": f"task type {payload.task_type.value} is not registered yet",
            },
        )
    if payload.task_type == TaskType.WEB_ACCEPTANCE and 'checks' in payload.params:
        from backend.inspection import validate_config
        try: validate_config(payload.params)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail={'code':'VALIDATION_ERROR','message':str(exc)}) from exc
    store = _store(request)
    dedupe_key = build_dedupe_key(payload.task_type, payload.params)
    task = store.create_task(
        payload.task_type, payload.params, owner_id=_user(request).id, dedupe_key=dedupe_key,
        dedupe_since=utc_now() - timedelta(seconds=settings.DEDUPE_WINDOW_SECONDS),
    )
    if task.deduplicated:
        # 命中窗口内同参数任务：直接返回原任务，并用 deduplicated 标记，避免重复执行。
        log.info(
            "task_deduplicated",
            extra={"task_id": task.id, "task_type": task.task_type.value},
        )
        return task
    log.info(
        "task_created",
        extra={"task_id": task.id, "task_type": task.task_type.value, "attempt": task.attempt},
    )
    # 返回 202 表示任务已接收但尚未完成；inline 模式由后台线程驱动，queue 模式由独立 Worker 消费。
    if settings.EXECUTION_MODE.strip().lower() != "queue":
        background_tasks.add_task(runner.run, task.id)
    return task


@router.post("/tasks/batch", response_model=BatchCreateResponse, status_code=status.HTTP_202_ACCEPTED)
def create_batch(
    payload: BatchCreateRequest,
    background_tasks: BackgroundTasks,
    request: Request,
) -> BatchCreateResponse:
    """批量订阅：一行一个地址，统一挂在同一个批次名下。"""
    runner = _runner(request)
    if payload.task_type == TaskType.CSV_ANALYSIS:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "BATCH_UNSUPPORTED", "message": "CSV 任务一次只能上传一个文件"},
        )
    if payload.task_type == TaskType.WEB_COMPARE:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "BATCH_UNSUPPORTED",
                "message": "多页对比会合并成一个任务，请提交到 POST /tasks 并在 params.urls 里给出链接",
            },
        )
    if payload.task_type not in runner.supported_types():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "TEMPLATE_NOT_AVAILABLE",
                "message": f"task type {payload.task_type.value} is not registered yet",
            },
        )
    targets = list(dict.fromkeys(item.strip() for item in payload.targets if item.strip()))
    if not targets:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "VALIDATION_ERROR", "message": "没有可用的地址"},
        )
    if payload.task_type == TaskType.WEB_ACCEPTANCE and payload.inspection_params:
        from backend.inspection import validate_config
        try: validate_config(payload.inspection_params)
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=422, detail={'code':'VALIDATION_ERROR','message':str(exc)}) from exc
    param_key = "repo_url" if payload.task_type == TaskType.REPO_CHECK else "url"
    batch_id = uuid4().hex[:12]
    batch_name = payload.batch_name.strip()
    store = _store(request)
    dedupe_since = utc_now() - timedelta(seconds=settings.DEDUPE_WINDOW_SECONDS)
    items: list[BatchCreateItem] = []
    created = 0
    deduplicated = 0
    for target in targets:
        params = {param_key: target, "_batch_id": batch_id, "_batch_name": batch_name}
        if payload.task_type == TaskType.WEB_ACCEPTANCE:
            params.update({k:v for k,v in payload.inspection_params.items() if k in ('checks','check_options','expected_title')})
        task = store.create_task(
            payload.task_type,
            params,
            owner_id=_user(request).id,
            dedupe_key=build_dedupe_key(payload.task_type, params),
            dedupe_since=dedupe_since,
        )
        if task.deduplicated:
            deduplicated += 1
        else:
            created += 1
            if settings.EXECUTION_MODE.strip().lower() != "queue":
                background_tasks.add_task(runner.run, task.id)
        items.append(
            BatchCreateItem(
                target=target,
                task_id=task.id,
                deduplicated=task.deduplicated,
            )
        )
    log.info(
        "batch_created",
        extra={
            "batch_id": batch_id,
            "task_type": payload.task_type.value,
            "created_count": created,
            "dedupe_count": deduplicated,
        },
    )
    return BatchCreateResponse(
        batch_id=batch_id,
        batch_name=batch_name,
        created=created,
        deduplicated=deduplicated,
        items=items,
    )


@router.get("/tasks", response_model=TaskListResponse)
def list_tasks(
    request: Request,
    q: str = Query("", max_length=200, description="按任务 ID、类型、参数或错误信息搜索"),
    status_filter: str | None = Query(None, alias="status", description="逗号分隔的状态筛选"),
    task_type: str | None = Query(None, description="逗号分隔的任务类型"),
    page: int = Query(1, ge=1),
    page_size: int = Query(settings.TASK_PAGE_SIZE_DEFAULT, ge=1, le=settings.TASK_PAGE_SIZE_MAX),
) -> TaskListResponse:
    store = _store(request)
    statuses = _parse_statuses(status_filter)
    types = _parse_task_types(task_type)
    type_values = [item.value for item in types]
    owner_id = _owner_filter(request)
    items, total = store.list_tasks(
        query=q,
        statuses=statuses,
        task_type=types[0] if len(types) == 1 else None,
        task_types=type_values or None,
        page=page,
        page_size=page_size,
        owner_id=owner_id,
    )
    for item in items:
        item.tags = store.get_task_tags(item.id)
    return TaskListResponse(
        items=items,
        total=total,
        page=page,
        page_size=page_size,
        pages=max(1, math.ceil(total / page_size)),
        counts=store.count_tasks(
            owner_id,
            types[0].value if len(types) == 1 else None,
            type_values or None,
        ),
    )


@router.post("/tasks/batch-delete", response_model=BatchDeleteResponse)
def batch_delete_tasks(payload: BatchDeleteRequest, request: Request) -> BatchDeleteResponse:
    """批量清理已结束任务；等待中或运行中的任务交给取消接口处理。"""
    store = _store(request)
    artifact_store = _artifact_store(request)
    deleted = 0
    skipped: list[str] = []
    for task_id in payload.task_ids:
        task = store.get_task(task_id)
        if task is None or not _visible(task, request) or task.status in {TaskStatus.PENDING, TaskStatus.RUNNING}:
            skipped.append(task_id)
            continue
        store.mark_kb_documents_orphaned(task_id)
        store.delete_task(task_id)
        artifact_store.delete_task_dir(task_id)
        deleted += 1
    log.info("tasks_batch_deleted", extra={"deleted": deleted, "skipped": len(skipped)})
    return BatchDeleteResponse(deleted=deleted, skipped=skipped)


@router.post("/tasks/cleanup", response_model=BatchDeleteResponse)
def cleanup_tasks(payload: CleanupRequest, request: Request) -> BatchDeleteResponse:
    """按状态和创建时间清理历史任务，默认保留最近 7 天。"""
    active = {TaskStatus.PENDING, TaskStatus.RUNNING}
    if active.intersection(payload.statuses):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "VALIDATION_ERROR", "message": "只能清理已结束的任务"},
        )
    store = _store(request)
    artifact_store = _artifact_store(request)
    cutoff = utc_now() - timedelta(days=payload.older_than_days)
    # 普通用户只清理自己的历史；管理员清理全部。
    deleted_ids = store.purge_tasks(payload.statuses, cutoff, _owner_filter(request))
    for task_id in deleted_ids:
        store.mark_kb_documents_orphaned(task_id)
        artifact_store.delete_task_dir(task_id)
    log.info("tasks_cleaned", extra={"deleted": len(deleted_ids), "older_than_days": payload.older_than_days})
    return BatchDeleteResponse(deleted=len(deleted_ids))


@router.get("/tasks/{task_id}", response_model=TaskRecord)
def get_task(task_id: str, request: Request) -> TaskRecord:
    task = _scoped_task(request, task_id)
    task.tags = _store(request).get_task_tags(task_id)
    return task


@router.post("/tasks/{task_id}/cancel", response_model=TaskRecord, status_code=status.HTTP_202_ACCEPTED)
def cancel_task(task_id: str, request: Request) -> TaskRecord:
    """取消等待中或运行中的任务；运行中任务在当前步骤结束后停止。"""
    _scoped_task(request, task_id)
    try:
        return _runner(request).request_cancel(task_id)
    except TaskNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "TASK_NOT_FOUND", "message": f"task not found: {task_id}"},
        ) from exc
    except TaskConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": exc.code, "message": exc.message},
        ) from exc


@router.post("/tasks/{task_id}/retry", response_model=TaskRecord, status_code=status.HTTP_202_ACCEPTED)
def retry_task(task_id: str, background_tasks: BackgroundTasks, request: Request) -> TaskRecord:
    """为失败、超时或取消的任务创建新的执行记录，原记录保留用于对比。"""
    _scoped_task(request, task_id)
    runner = _runner(request)
    try:
        retried = runner.retry_task(task_id)
    except TaskNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "TASK_NOT_FOUND", "message": f"task not found: {task_id}"},
        ) from exc
    except TaskConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    if settings.EXECUTION_MODE.strip().lower() != "queue":
        background_tasks.add_task(runner.run, retried.id)
    return retried


def _archive_response(ids: list[str], request: Request) -> StreamingResponse:
    """把任务产物打包成 zip，文件名统一用“类型_目标_时间_短ID”。"""
    store = _store(request)
    artifact_store = _artifact_store(request)
    unique_ids = list(dict.fromkeys(ids))
    tasks = []
    for task_id in unique_ids:
        task = store.get_task(task_id)
        # 任何一个 ID 不属于当前用户都按不存在处理，避免越权打包别人的产物。
        if not _visible(task, request):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail={"code": "TASK_NOT_FOUND", "message": f"task not found: {task_id}"},
            )
        tasks.append(task)
    stems = {task.id: task_stem(task) for task in tasks}
    single = len(tasks) == 1
    buffer = io.BytesIO()
    written = 0
    unavailable: list[dict[str, str]] = []
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for task in tasks:
            stem = stems[task.id]
            for artifact in task.artifacts:
                try:
                    path = artifact_store.resolve(task.id, artifact.relative_path)
                    # 先读取再写入 ZIP，避免失败文件在压缩包中留下空文件。
                    content = path.read_bytes()
                except (OSError, ValueError):
                    unavailable.append({"task_id": task.id, "filename": artifact.filename})
                    continue
                # 单任务下载把任务名带进每个文件，解压后同类任务不会互相覆盖。
                arcname = f"{stem}_{artifact.filename}" if single else f"{stem}/{artifact.filename}"
                archive.writestr(arcname, content)
                written += 1
        if unavailable and written:
            archive.writestr("_unavailable-artifacts.json", json.dumps({
                "message": "此压缩包不完整，以下产物未能读取；请检查产物目录配置、历史文件迁移与权限。",
                "artifacts": unavailable,
            }, ensure_ascii=False, indent=2))
    if written == 0:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "NO_ARTIFACTS", "message": (
                "任务有产物记录，但对应文件无法读取。请管理员检查 ARTIFACT_ROOT、历史产物迁移与文件权限；更新源码不会恢复历史文件。"
                if unavailable else "选中的任务没有可下载的产物"
            )},
        )
    buffer.seek(0)
    if single:
        filename = f"{stems[tasks[0].id]}.zip"
    else:
        batch_name = str(tasks[0].params.get("_batch_name") or "").strip()
        prefix = slug(batch_name, "boxpilot") if batch_name else "boxpilot"
        filename = f"{prefix}-{len(tasks)}-tasks.zip"
    return StreamingResponse(
        buffer,
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-BoxPilot-Archive-Incomplete": "true" if unavailable else "false",
        },
    )


@router.get("/tasks/{task_id}/artifacts/archive")
def download_task_archive(task_id: str, request: Request) -> StreamingResponse:
    return _archive_response([task_id], request)


@router.get("/tasks/artifacts/archive")
def download_task_archives(task_ids: str, request: Request) -> StreamingResponse:
    """把选中任务的产物打成一个 zip，供工作台批量下载。"""
    ids = [item.strip() for item in task_ids.split(",") if item.strip()]
    if not ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "TASK_IDS_REQUIRED", "message": "至少选择一个任务"},
        )
    if len(ids) > 50:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "TOO_MANY_TASKS", "message": "一次最多下载 50 个任务"},
        )
    return _archive_response(ids, request)


@router.get("/tasks/{task_id}/artifacts", response_model=list[Artifact])
def list_artifacts(task_id: str, request: Request) -> list[Artifact]:
    return _scoped_task(request, task_id).artifacts


def _resolve_artifact(artifact_id: str, request: Request) -> tuple[TaskRecord, Artifact, Path]:
    """查找产物记录并解析真实路径，下载与预览共用同一套校验。"""
    found = _store(request).get_artifact(artifact_id)
    if found is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ARTIFACT_NOT_FOUND", "message": f"artifact not found: {artifact_id}"},
        )
    artifact, task_id = found
    task = _store(request).get_task(task_id)
    if task is None or not _visible(task, request):
        # 产物 ID 命中但不属于当前用户时同样返回 404，避免泄露存在性。
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ARTIFACT_NOT_FOUND", "message": "artifact not found"},
        )
    try:
        path = _artifact_store(request).resolve(task_id, artifact.relative_path)
    except FileNotFoundError as exc:
        log.warning("artifact_file_missing", extra={
            "task_id": task_id, "artifact_id": artifact_id,
            "artifact_root": str(_artifact_store(request).root),
            "relative_path": artifact.relative_path,
        })
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "ARTIFACT_NOT_FOUND", "reason": "FILE_MISSING", "message": (
                f"产物文件“{artifact.filename}”不存在，任务记录仍在。请管理员检查 ARTIFACT_ROOT 是否指向原产物目录，"
                "并确认历史产物已迁移；仅更新代码不能恢复文件。"
            )},
        ) from exc
    except PermissionError as exc:
        raise _artifact_read_error(artifact, task_id) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail={
            "code": "ARTIFACT_NOT_FOUND", "message": "产物路径无效，请联系管理员检查记录。",
        }) from exc
    return task, artifact, path


def _artifact_read_error(artifact: Artifact, task_id: str) -> HTTPException:
    log.warning("artifact_unreadable", extra={"task_id": task_id, "artifact_id": artifact.id})
    return HTTPException(status_code=403, detail={
        "code": "ARTIFACT_UNREADABLE",
        "message": f"产物文件“{artifact.filename}”无法读取，请管理员检查运行服务账号的目录和文件权限。",
    })


def _chat_available(service) -> bool:
    checker = getattr(service, "available", None)
    return bool(checker()) if callable(checker) else True


def _chat_unavailable_reason(service) -> str:
    checker = getattr(service, "unavailable_reason", None)
    if callable(checker):
        return str(checker())
    return "对话模型暂时不可用。"


@router.get("/tasks/{task_id}/chat", response_model=TaskChatResponse)
def get_task_chat(task_id: str, request: Request) -> TaskChatResponse:
    """返回任务的对话上下文；首次访问会生成一条基于任务结论的开场消息。"""
    task = _scoped_task(request, task_id)
    service = request.app.state.task_chat
    available = _chat_available(service)
    return TaskChatResponse(
        messages=service.history(task),
        reply=None,
        available=available,
        degraded_reason=None if available else _chat_unavailable_reason(service),
    )


@router.post("/tasks/{task_id}/chat", response_model=TaskChatResponse)
def post_task_chat(task_id: str, payload: TaskChatRequest, request: Request) -> TaskChatResponse:
    """基于任务资料回答问题，并把这一轮问答写进任务对话。"""
    task = _scoped_task(request, task_id)
    service = request.app.state.task_chat
    if not _chat_available(service):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "LLM_NOT_CONFIGURED",
                "message": _chat_unavailable_reason(service),
            },
        )
    try:
        reply = service.ask(task, payload.question.strip())
    except Exception as exc:  # noqa: BLE001 - 统一转成可读错误
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "LLM_UNAVAILABLE", "message": f"对话模型暂时不可用：{exc}"},
        ) from exc
    return TaskChatResponse(messages=service.history(task), reply=reply)


@router.get("/artifacts/{artifact_id}/download")
def download_artifact(artifact_id: str, request: Request, inline: bool = False, expected_sha256: str | None = None) -> Response:
    # 下载入口只接受产物 ID，真实路径必须来自已登记记录并经过 ArtifactStore 校验。
    task, artifact, path = _resolve_artifact(artifact_id, request)
    import hashlib
    try:
        payload = path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
    except OSError as exc:
        raise _artifact_read_error(artifact, task.id) from exc
    if (artifact.sha256 and digest != artifact.sha256) or (expected_sha256 and digest != expected_sha256):
        raise HTTPException(status_code=409, detail={'code': 'ARTIFACT_CHANGED', 'message': '内容已变化，请重新打开预览'})
    safe_inline = inline and artifact.content_type in {'image/png', 'image/jpeg', 'image/webp', 'image/gif', 'text/plain', 'application/json'}
    # 附件下载带上任务名，避免不同任务的同名产物在下载目录里互相覆盖。
    filename = artifact.filename if inline else f"{task_stem(task)}_{artifact.filename}"
    disposition = 'inline' if safe_inline else 'attachment'
    return Response(
        content=payload,
        media_type=artifact.content_type,
        headers={"ETag": f'"{digest}"', "X-Content-Type-Options": "nosniff", 'Content-Disposition': f"{disposition}; filename*=utf-8''{quote(filename)}"},
    )


@router.get("/artifacts/{artifact_id}/preview", response_model=ArtifactPreviewResponse)
def preview_artifact(artifact_id: str, request: Request) -> ArtifactPreviewResponse:
    """返回文本预览内容或图片元数据；大文件会截断并标记 truncated。"""
    task, artifact, path = _resolve_artifact(artifact_id, request)
    import hashlib
    try:
        payload = path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
    except OSError as exc:
        raise _artifact_read_error(artifact, task.id) from exc
    if artifact.sha256 and digest != artifact.sha256:
        raise HTTPException(status_code=409, detail={'code': 'ARTIFACT_CHANGED', 'message': '产物与登记版本不一致'})
    suffix = path.suffix.lower()
    is_image = artifact.content_type in {"image/png", "image/jpeg", "image/webp", "image/gif"}
    is_text = (
        artifact.content_type.startswith("text/")
        or artifact.content_type in {"application/json", "application/xml"}
        or suffix in _TEXT_SUFFIXES
    )
    kind = "image" if is_image else "text" if is_text else "binary"
    text: str | None = None
    truncated = False
    if kind == "text":
        # 先限制读取字节数，再按字符上限截断，避免大文件占满内存。
        byte_limit = settings.PREVIEW_TEXT_LIMIT * 4
        raw = payload[:byte_limit]
        truncated = len(payload) > len(raw)
        decoded = raw.decode("utf-8", errors="replace")
        if len(decoded) > settings.PREVIEW_TEXT_LIMIT:
            decoded = decoded[: settings.PREVIEW_TEXT_LIMIT]
            truncated = True
        text = decoded
    return ArtifactPreviewResponse(
        id=artifact.id,
        filename=artifact.filename,
        content_type=artifact.content_type,
        size_bytes=artifact.size_bytes,
        kind=kind,
        text=text,
        truncated=truncated,
        sha256=digest,
        url=f"/artifacts/{artifact.id}/download?inline=1&expected_sha256={digest}",
    )
