"""定时任务接口：增删改查、手动触发与执行历史。

定时任务只保存“模板 + 参数 + cron”，真正执行仍走统一 TaskRunner；
删除定时任务不会影响它已经创建的历史任务。
"""

from __future__ import annotations
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request, status

from backend.cron import CronError
from backend.db import TaskStore
from backend.models import (
    ScheduleCreate,
    ScheduleRecord,
    ScheduleUpdate,
    TaskRecord,
    UserRecord,
    utc_now,
    TaskType,
)
from backend.schedules import next_run_for

router = APIRouter(prefix="/schedules", tags=["schedules"])


def _store(request: Request) -> TaskStore:
    return request.app.state.task_store


def _runner(request: Request):
    return getattr(request.app.state, "schedule_runner", None)


def _user(request: Request) -> UserRecord:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "UNAUTHORIZED", "message": "请先登录"},
        )
    return user


def _owner(request: Request) -> str | None:
    user = _user(request)
    return None if user.is_admin else user.id


def _scoped(request: Request, schedule_id: str) -> ScheduleRecord:
    for record in _store(request).list_schedules(_owner(request)):
        if record.id == schedule_id:
            return record
    raise HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail={"code": "SCHEDULE_NOT_FOUND", "message": "定时任务不存在"},
    )


def _validate_cron(expression: str):
    try:
        return next_run_for(expression, utc_now())
    except (CronError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "INVALID_CRON", "message": str(exc)},
        ) from exc


def _prepare_csv(payload, request, previous=None):
    if payload.task_type != TaskType.CSV_ANALYSIS:
        return
    source_id = payload.params.get('csv_source_task_id')
    if previous and previous.task_type == TaskType.CSV_ANALYSIS and source_id == previous.params.get('csv_source_task_id'):
        payload.params = dict(previous.params)
        return
    source = _store(request).get_task(source_id) if isinstance(source_id, str) else None
    if source is None or source.task_type != TaskType.CSV_ANALYSIS or source.owner_id != _user(request).id:
        raise HTTPException(422, detail={'code':'CSV_SOURCE_REQUIRED','message':'请选择本人已上传 CSV 的分析任务。'})
    storage = request.app.state.artifact_store
    sources = source.params.get('sources') or [{'name':source.params.get('source_filename','input.csv'), 'artifact':source.params.get('csv_filename','input.csv')}]
    try:
        if not 1 <= len(sources) <= 5: raise ValueError('invalid source count')
        inputs = [(item, storage.resolve(source.id, item['artifact']).read_bytes()) for item in sources]
        if any(not data or len(data)>5*1024*1024 for _,data in inputs) or sum(len(data) for _,data in inputs)>20*1024*1024:
            raise ValueError('CSV size limit')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise HTTPException(422, detail={'code':'CSV_INPUT_UNAVAILABLE','message':'来源 CSV 文件缺失、无法读取或超出限制，请重新上传 CSV。'}) from exc
    snapshot = 'schedule-' + uuid4().hex
    specs=[]
    try:
        for i,(item,data) in enumerate(inputs):
            filename='input.csv' if len(inputs)==1 else f'input-{i+1:02d}.csv'
            storage.write_bytes(snapshot,filename,data,'text/csv')
            specs.append({'name':item.get('name',filename),'artifact':filename})
    except OSError as exc:
        storage.delete_task_dir(snapshot)
        raise HTTPException(503, detail={'code':'CSV_SNAPSHOT_FAILED','message':'无法保存定时任务的 CSV 输入快照。'}) from exc
    payload.params={'csv_source_task_id':source.id,'_csv_snapshot':snapshot,'sources':specs,'source_filename':source.params.get('source_filename','input.csv')}


@router.get("", response_model=list[ScheduleRecord])
def list_schedules(request: Request) -> list[ScheduleRecord]:
    return _store(request).list_schedules(_owner(request))


@router.post("", response_model=ScheduleRecord, status_code=status.HTTP_201_CREATED)
def create_schedule(payload: ScheduleCreate, request: Request) -> ScheduleRecord:
    _validate_cron(payload.cron)
    _prepare_csv(payload, request)
    templates = getattr(request.app.state, "templates", {})
    if templates and payload.task_type not in templates:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "TEMPLATE_NOT_AVAILABLE", "message": "该任务类型尚未注册"},
        )
    user = _user(request)
    runner = _runner(request)
    if runner is not None:
        record = runner.create(payload, owner_id=user.id)
    else:
        record = _store(request).create_schedule(
            payload.task_type,
            payload.params,
            payload.cron.strip(),
            next_run_for(payload.cron, utc_now()),
            owner_id=user.id,
            name=payload.name.strip(),
        )
    ws_service = getattr(request.app.state, "workspace_service", None)
    if ws_service is not None:
        try:
            ws_service.ensure_schedule_workspace(record.id, record.owner_id or user.id, record.name)
        except Exception:
            pass
    return record


@router.patch("/{schedule_id}", response_model=ScheduleRecord)
def update_schedule(
    schedule_id: str, payload: ScheduleUpdate, request: Request
) -> ScheduleRecord:
    record = _scoped(request, schedule_id)
    next_at = None
    if payload.enabled:
        next_at = _validate_cron(record.cron)
    updated = _store(request).set_schedule_enabled(
        schedule_id, payload.enabled, next_at
    )
    if updated is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "SCHEDULE_NOT_FOUND", "message": "定时任务不存在"},
        )
    runner = _runner(request)
    if runner is not None:
        runner.sync(updated)
    ws_service = getattr(request.app.state, "workspace_service", None)
    if ws_service is not None:
        try:
            ws_service.ensure_schedule_workspace(
                updated.id, updated.owner_id or _user(request).id, updated.name
            )
        except Exception:
            pass
    return updated


@router.put("/{schedule_id}", response_model=ScheduleRecord)
def edit_schedule(
    schedule_id: str, payload: ScheduleCreate, request: Request
) -> ScheduleRecord:
    previous = _scoped(request, schedule_id)
    next_at = _validate_cron(payload.cron)
    _prepare_csv(payload, request, previous)
    templates = getattr(request.app.state, "templates", {})
    if templates and payload.task_type not in templates:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail={"code": "TEMPLATE_NOT_AVAILABLE", "message": "该任务类型尚未注册"},
        )
    updated = _store(request).update_schedule(
        schedule_id,
        name=payload.name.strip(),
        task_type=payload.task_type,
        params=payload.params,
        cron=payload.cron.strip(),
        next_run_at=next_at,
    )
    if updated is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "SCHEDULE_NOT_FOUND", "message": "定时任务不存在"},
        )
    runner = _runner(request)
    if runner is not None:
        runner.sync(updated)
    ws_service = getattr(request.app.state, "workspace_service", None)
    if ws_service is not None:
        try:
            ws_service.ensure_schedule_workspace(
                updated.id, updated.owner_id or _user(request).id, updated.name
            )
        except Exception:
            pass
    return updated


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_schedule(schedule_id: str, request: Request) -> None:
    _scoped(request, schedule_id)
    runner = _runner(request)
    if runner is not None:
        runner.remove(schedule_id)
    if not _store(request).delete_schedule(schedule_id):
        raise HTTPException(
            status_code=404,
            detail={"code": "SCHEDULE_NOT_FOUND", "message": "定时任务不存在"},
        )
    return None


@router.post(
    "/{schedule_id}/run",
    response_model=TaskRecord,
    status_code=status.HTTP_202_ACCEPTED,
)
def run_schedule(schedule_id: str, request: Request) -> TaskRecord:
    record = _scoped(request, schedule_id)
    runner = _runner(request)
    if runner is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "SCHEDULER_UNAVAILABLE", "message": "调度器未启动"},
        )
    task = runner.fire(record.id)
    if task is None:
        raise HTTPException(
            status_code=404,
            detail={"code": "SCHEDULE_NOT_FOUND", "message": "定时任务不存在"},
        )
    return task


@router.get("/{schedule_id}/runs", response_model=list[TaskRecord])
def schedule_runs(schedule_id: str, request: Request, limit: int = 20) -> list[TaskRecord]:
    _scoped(request, schedule_id)
    return _store(request).schedule_runs(schedule_id, limit=min(max(limit, 1), 100))


@router.post("/{schedule_id}/workspace")
def open_schedule_workspace(schedule_id: str, request: Request) -> dict:
    """获取或创建该定时任务专属的【定时】历史会话，并补齐近期已完成记录。"""
    record = _scoped(request, schedule_id)
    ws_service = getattr(request.app.state, "workspace_service", None)
    if ws_service is None:
        raise HTTPException(
            status_code=503,
            detail={"code": "WORKSPACE_UNAVAILABLE", "message": "工作空间服务未就绪"},
        )
    user = _user(request)
    ws = ws_service.ensure_schedule_workspace(record.id, record.owner_id or user.id, record.name)
    # 兼容升级前的历史定时任务执行记录：若最近几次执行尚未入轮次，按时间正序补齐
    recent_runs = _store(request).schedule_runs(record.id, limit=10)
    for task in reversed(recent_runs):
        status_val = task.status.value if hasattr(task.status, "value") else str(task.status)
        if status_val in {"SUCCESS", "FAILED", "TIMEOUT"}:
            try:
                ws_service.sync_schedule_run_by_task_id(task.id)
            except Exception:
                continue
    return {"workspace_id": ws.id, "name": ws.name}
