"""文件职责：云端 Agent 工作空间、资料导入、记忆管理、Skill 清单与 SSE 运行接口路由。"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, File, Query, Request, Response, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse

from backend.agent.service import AgentService
from backend.skills.registry import SkillRegistry
from backend.workspace.models import (
    AgentArtifactRecord,
    AgentRunCreate,
    AgentRunRecord,
    WorkspaceCreate,
    WorkspaceMemoryRecord,
    WorkspaceMemoryUpdate,
    WorkspaceRecord,
    WorkspaceResourceRecord,
    WorkspaceTaskImportRequest,
    WorkspaceWikiGenerateRequest,
    WorkspaceWikiPageRecord,
    WorkspaceWikiUpdate,
)
from backend.workspace.store import WorkspaceError, WorkspaceService
from backend.kb import KnowledgeBaseError
from pydantic import BaseModel, Field
from backend.task_drafts import TaskCardDraftCreate, build_draft
from uuid import uuid4

router = APIRouter(tags=["workspaces"])


@router.post('/work-drafts', status_code=201)
def save_task_card_draft(payload: TaskCardDraftCreate, request: Request):
    try:
        draft = build_draft(payload)
        draft_id = 'draft_' + uuid4().hex
        with _ws(request).store._connection(write=True) as db:
            db.execute('INSERT INTO work_drafts VALUES (?,?,?)', (draft_id, _uid(request), json.dumps(draft, ensure_ascii=False)))
        return {'draft_id': draft_id, **draft}
    except WorkspaceError as exc:
        return _err(exc)


class KnowledgeBindingsUpdate(BaseModel):
    kb_ids: list[str] = Field(default_factory=list, max_length=20)


class ArchiveProposalCreate(BaseModel):
    kb_id: str = Field(min_length=1, max_length=80)
    artifact_id: str = Field(min_length=1, max_length=80)


@router.get('/workspaces/{workspace_id}/knowledge-bindings')
def knowledge_bindings(workspace_id: str, request: Request):
    try:
        return {'kb_ids': request.app.state.knowledge_bridge.bindings(workspace_id, _uid(request))}
    except (WorkspaceError, KnowledgeBaseError) as exc:
        return _err(exc)


@router.put('/workspaces/{workspace_id}/knowledge-bindings')
def update_knowledge_bindings(workspace_id: str, payload: KnowledgeBindingsUpdate, request: Request):
    try:
        return {'kb_ids': request.app.state.knowledge_bridge.bind(workspace_id, _uid(request), payload.kb_ids)}
    except (WorkspaceError, KnowledgeBaseError) as exc:
        return _err(exc)


@router.post('/workspaces/{workspace_id}/archive-proposals', status_code=201)
def propose_archive(workspace_id: str, payload: ArchiveProposalCreate, request: Request):
    try:
        return request.app.state.knowledge_bridge.propose(workspace_id, _uid(request), payload.kb_id, payload.artifact_id)
    except (WorkspaceError, KnowledgeBaseError) as exc:
        return _err(exc)


@router.post('/archive-proposals/{proposal_id}/commit')
def commit_archive(proposal_id: str, request: Request):
    try:
        return request.app.state.knowledge_bridge.commit(proposal_id, _uid(request))
    except (WorkspaceError, KnowledgeBaseError) as exc:
        return _err(exc)


def _ws(request: Request) -> WorkspaceService:
    return request.app.state.workspace_service


def _agent(request: Request) -> AgentService:
    return request.app.state.agent_service


def _skills(request: Request) -> SkillRegistry:
    return request.app.state.skill_registry


def _uid(request: Request) -> str:
    return request.state.user.id


def _is_admin(request: Request) -> bool:
    return bool(getattr(request.state.user, "is_admin", False))


def _err(exc: WorkspaceError) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status,
        content={"detail": {"code": exc.code, "message": exc.message}},
    )


# ---------- 工作空间 ----------

@router.get("/workspaces", response_model=list[WorkspaceRecord])
def list_workspaces(request: Request, create_default: bool = True):
    ws = _ws(request)
    return ws.list_workspaces(_uid(request)) if create_default else ws.store.list_workspaces(_uid(request))


@router.post("/workspaces", response_model=WorkspaceRecord, status_code=status.HTTP_201_CREATED)
def create_workspace(payload: WorkspaceCreate, request: Request):
    return _ws(request).create_workspace(_uid(request), payload.name, payload.description)


@router.delete("/workspaces/{workspace_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workspace(workspace_id: str, request: Request):
    ws = _ws(request)
    try:
        ws.require_workspace(workspace_id, _uid(request))
        ws.store.delete_workspace(workspace_id, _uid(request))
    except WorkspaceError as exc:
        return _err(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------- 资料资源与任务一键导入 ----------

@router.get("/workspaces/{workspace_id}/resources", response_model=list[WorkspaceResourceRecord])
def list_resources(workspace_id: str, request: Request):
    ws = _ws(request)
    try:
        ws.require_workspace(workspace_id, _uid(request))
        return ws.store.list_resources(workspace_id)
    except WorkspaceError as exc:
        return _err(exc)


@router.post(
    "/workspaces/{workspace_id}/resources/upload",
    response_model=WorkspaceResourceRecord,
    status_code=status.HTTP_201_CREATED,
)
async def upload_resource(workspace_id: str, request: Request, file: UploadFile = File(...)):
    ws = _ws(request)
    data = await file.read()
    try:
        return ws.upload_file(workspace_id, _uid(request), file.filename or "upload.txt", data)
    except WorkspaceError as exc:
        return _err(exc)


@router.post(
    "/workspaces/{workspace_id}/resources/from-task",
    response_model=WorkspaceResourceRecord,
    status_code=status.HTTP_201_CREATED,
)
def import_from_task(workspace_id: str, payload: WorkspaceTaskImportRequest, request: Request):
    ws = _ws(request)
    try:
        target_ws_id = workspace_id
        if workspace_id == "default":
            target_ws_id = ws.ensure_default_workspace(_uid(request)).id
        return ws.import_from_task(
            target_ws_id,
            _uid(request),
            payload.task_id,
            allow_admin=_is_admin(request),
            include_chat=payload.include_chat,
        )
    except WorkspaceError as exc:
        return _err(exc)


@router.delete("/workspaces/{workspace_id}/resources/{resource_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_resource(workspace_id: str, resource_id: str, request: Request):
    ws = _ws(request)
    try:
        ws.delete_resource(workspace_id, _uid(request), resource_id)
    except WorkspaceError as exc:
        return _err(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/workspaces/{workspace_id}/resources/{resource_id}/preview")
def preview_resource_file(
    workspace_id: str,
    resource_id: str,
    request: Request,
    filename: str = Query(..., min_length=1),
):
    ws = _ws(request)
    try:
        ws.require_workspace(workspace_id, _uid(request))
        res, path, entry = ws.resolve_resource_file(workspace_id, resource_id, filename)
        raw = path.read_bytes()
        if path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
            return {"resource_id": res.id, "filename": entry.path, "kind": "image", "size_bytes": len(raw), "content": ""}
        if path.suffix.lower() == ".pdf":
            txt_path = path.parent.parent / "text" / f"{path.name}.txt"
            text = txt_path.read_text(encoding="utf-8", errors="replace") if txt_path.is_file() else ""
            if not text.strip():
                text = "（该 PDF 未提取到可读文字，可能为扫描件）"
        else:
            text = raw.decode("utf-8", errors="replace")
        truncated = len(text) > 12000
        return {
            "resource_id": res.id,
            "filename": entry.path,
            "kind": "text",
            "size_bytes": len(raw),
            "truncated": truncated,
            "content": text[:12000],
        }
    except WorkspaceError as exc:
        return _err(exc)


# ---------- 轻量跨会话记忆 memory.md ----------

@router.get("/workspaces/{workspace_id}/memory", response_model=WorkspaceMemoryRecord)
def get_memory(workspace_id: str, request: Request):
    try:
        return _ws(request).get_memory(workspace_id, _uid(request))
    except WorkspaceError as exc:
        return _err(exc)


@router.put("/workspaces/{workspace_id}/memory", response_model=WorkspaceMemoryRecord)
def update_memory(workspace_id: str, payload: WorkspaceMemoryUpdate, request: Request):
    try:
        return _ws(request).update_memory(workspace_id, _uid(request), payload.content)
    except WorkspaceError as exc:
        return _err(exc)


# ---------- Skill 清单 ----------

@router.get("/workspaces/{workspace_id}/skills")
def list_skills(workspace_id: str, request: Request) -> list[dict[str, Any]]:
    try:
        _ws(request).require_workspace(workspace_id, _uid(request))
    except WorkspaceError as exc:
        return _err(exc)  # type: ignore[return-value]
    return [meta.to_public_dict() for meta in _skills(request).list_enabled()]


# ---------- Agent 运行（同步 / SSE 流式 / 取消 / 历史） ----------

@router.get("/workspaces/{workspace_id}/runs", response_model=list[AgentRunRecord])
def list_runs(workspace_id: str, request: Request, conversation_id: str | None = None):
    ws = _ws(request)
    try:
        ws.require_workspace(workspace_id, _uid(request))
        return ws.store.list_runs(workspace_id, conversation_id=conversation_id)
    except WorkspaceError as exc:
        return _err(exc)


@router.get("/workspaces/{workspace_id}/runs/{run_id}", response_model=AgentRunRecord)
def get_run(workspace_id: str, run_id: str, request: Request):
    ws = _ws(request)
    try:
        ws.require_workspace(workspace_id, _uid(request))
        rec = ws.store.get_run(workspace_id, run_id, include_events=True)
        if rec is None:
            raise WorkspaceError("RUN_NOT_FOUND", "运行记录不存在", 404)
        return rec
    except WorkspaceError as exc:
        return _err(exc)


@router.post("/workspaces/{workspace_id}/runs", response_model=AgentRunRecord)
def create_run_sync(workspace_id: str, payload: AgentRunCreate, request: Request):
    try:
        return _agent(request).run_sync(
            workspace_id,
            _uid(request),
            payload.question,
            conversation_id=payload.conversation_id,
            resource_ids=payload.resource_ids,
            preferred_skill=payload.preferred_skill,
            model_tier=payload.model_tier,
            delivery_mode=payload.delivery_mode,
            request_id=payload.request_id,
            draft_id=payload.draft_id,
        )
    except WorkspaceError as exc:
        return _err(exc)


@router.post("/workspaces/{workspace_id}/runs/stream")
def create_run_stream(workspace_id: str, payload: AgentRunCreate, request: Request):
    uid = _uid(request)
    try:
        ws = _ws(request)
        ws.require_workspace(workspace_id, uid)
        if payload.draft_id:
            with ws.store._connection() as db:
                draft = db.execute('SELECT 1 FROM work_drafts WHERE id=? AND owner_id=?', (payload.draft_id, uid)).fetchone()
            if draft is None:
                raise WorkspaceError('DRAFT_NOT_FOUND', '任务卡片配置不存在或无权使用', 404)
    except WorkspaceError as exc:
        return _err(exc)

    agent = _agent(request)

    def event_generator():
        for ev in agent.run_stream(
            workspace_id,
            uid,
            payload.question,
            conversation_id=payload.conversation_id,
            resource_ids=payload.resource_ids,
            preferred_skill=payload.preferred_skill,
            model_tier=payload.model_tier,
            delivery_mode=payload.delivery_mode,
            request_id=payload.request_id,
            draft_id=payload.draft_id,
        ):
            name = ev["event"]
            body = json.dumps(ev["data"], ensure_ascii=False)
            yield f"event: {name}\ndata: {body}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/workspaces/{workspace_id}/runs/{run_id}/cancel")
def cancel_run(workspace_id: str, run_id: str, request: Request):
    ws = _ws(request)
    try:
        ws.require_workspace(workspace_id, _uid(request))
        ok = ws.store.request_cancel(workspace_id, run_id)
        if not ok:
            raise WorkspaceError("RUN_NOT_FOUND", "运行记录不存在", 404)
        return {"cancelled": True, "run_id": run_id}
    except WorkspaceError as exc:
        return _err(exc)


# ---------- 产物预览与下载 ----------

@router.get("/workspaces/{workspace_id}/artifacts", response_model=list[AgentArtifactRecord])
def list_artifacts(workspace_id: str, request: Request, run_id: str | None = None):
    ws = _ws(request)
    try:
        ws.require_workspace(workspace_id, _uid(request))
        return ws.store.list_artifacts(workspace_id, run_id=run_id)
    except WorkspaceError as exc:
        return _err(exc)


@router.get("/workspaces/{workspace_id}/artifacts/{artifact_id}/download")
def download_artifact(workspace_id: str, artifact_id: str, request: Request):
    try:
        art, path = _ws(request).resolve_artifact_path(workspace_id, _uid(request), artifact_id)
        return FileResponse(path, media_type=art.mime, filename=art.filename)
    except WorkspaceError as exc:
        return _err(exc)


@router.get("/workspaces/{workspace_id}/artifacts/{artifact_id}/content")
def preview_artifact_content(workspace_id: str, artifact_id: str, request: Request):
    try:
        art, path = _ws(request).resolve_artifact_path(workspace_id, _uid(request), artifact_id)
        if art.kind == "image":
            return {"artifact": art.model_dump(mode="json"), "content": "", "is_binary": True}
        text = path.read_text(encoding="utf-8", errors="replace")
        return {
            "artifact": art.model_dump(mode="json"),
            "content": text[:50_000],
            "truncated": len(text) > 50_000,
            "is_binary": False,
        }
    except WorkspaceError as exc:
        return _err(exc)


# ---------- L2 专题 Wiki（人机共编 + 用户手动触发更新） ----------

@router.get("/workspaces/{workspace_id}/wiki", response_model=list[WorkspaceWikiPageRecord])
def list_wiki_pages(workspace_id: str, request: Request):
    try:
        return _ws(request).list_wiki_pages(workspace_id, _uid(request))
    except WorkspaceError as exc:
        return _err(exc)


@router.get("/workspaces/{workspace_id}/wiki/{slug}", response_model=WorkspaceWikiPageRecord)
def get_wiki_page(workspace_id: str, slug: str, request: Request):
    try:
        return _ws(request).get_wiki_page(workspace_id, _uid(request), slug)
    except WorkspaceError as exc:
        return _err(exc)


@router.put("/workspaces/{workspace_id}/wiki/{slug}", response_model=WorkspaceWikiPageRecord)
def save_wiki_page(workspace_id: str, slug: str, payload: WorkspaceWikiUpdate, request: Request):
    try:
        return _ws(request).save_wiki_page(
            workspace_id, _uid(request), slug, payload.content, title=payload.title, expected_revision=payload.expected_revision
        )
    except WorkspaceError as exc:
        return _err(exc)


@router.get('/workspaces/{workspace_id}/wiki/{slug}/revisions')
def list_wiki_revisions(workspace_id: str, slug: str, request: Request):
    ws = _ws(request)
    try:
        ws.require_workspace(workspace_id, _uid(request))
        safe = ws._sanitize_slug(slug)
        with ws.store._connection() as db:
            rows = db.execute('SELECT revision,content,created_at FROM workspace_wiki_revisions WHERE workspace_id=? AND slug=? ORDER BY created_at DESC LIMIT 30', (workspace_id, safe)).fetchall()
        return [dict(r) for r in rows]
    except WorkspaceError as exc:
        return _err(exc)


@router.delete("/workspaces/{workspace_id}/wiki/{slug}")
def delete_wiki_page(workspace_id: str, slug: str, request: Request):
    try:
        deleted = _ws(request).delete_wiki_page(workspace_id, _uid(request), slug)
        return {"deleted": deleted, "slug": slug}
    except WorkspaceError as exc:
        return _err(exc)


@router.post("/workspaces/{workspace_id}/wiki/generate", response_model=WorkspaceWikiPageRecord)
def generate_wiki_page(workspace_id: str, payload: WorkspaceWikiGenerateRequest, request: Request):
    try:
        agent = _agent(request)
        return _ws(request).generate_or_update_wiki(
            workspace_id,
            _uid(request),
            slug=payload.slug,
            topic=payload.topic,
            draft_only=payload.draft_only,
            resource_ids=payload.resource_ids,
            llm=agent.strong_llm or agent.fast_llm,
        )
    except WorkspaceError as exc:
        return _err(exc)


@router.get("/workspaces/{workspace_id}/runs/{run_id}/checkpoint")
def get_run_checkpoint(workspace_id: str, run_id: str, request: Request):
    try:
        _ws(request).require_workspace(workspace_id, _uid(request))
        cp = getattr(request.app.state, "langgraph_checkpointer", None)
        if cp is None:
            return {"available": False, "run_id": run_id}
        state = cp.get_checkpoint_state(run_id)
        if state is None:
            return {"available": False, "run_id": run_id}
        cv = state.get("channel_values") or {}
        return {
            "available": True,
            "run_id": run_id,
            "checkpoint_id": state.get("checkpoint_id"),
            "ts": state.get("ts"),
            "steps_used": cv.get("steps_used", 0),
            "status": cv.get("status", ""),
            "soft_budget_triggered": bool(cv.get("soft_budget_triggered")),
        }
    except WorkspaceError as exc:
        return _err(exc)
