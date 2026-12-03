"""文件职责：宿主机持久工作空间存储、增强型 catalog.jsonl 索引、任务导入、轻量记忆与安全产物发布。"""

from __future__ import annotations

from contextlib import contextmanager
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import mimetypes
from pathlib import Path
import re
import shutil
import sqlite3
import threading
import os
from typing import Any
import uuid

from backend.config import settings
from backend.storage import ArtifactStore
from backend.workspace.models import (
    AgentArtifactRecord,
    AgentEventRecord,
    AgentRunRecord,
    ResourceFileEntry,
    WorkspaceFolderRecord,
    WorkspaceMemoryRecord,
    WorkspaceRecord,
    WorkspaceResourceRecord,
    WorkspaceWikiPageRecord,
)

_wiki_lock = threading.RLock()

WORKSPACE_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS workspace_folders (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        name TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ws_folder_owner ON workspace_folders(owner_id, updated_at DESC)",
    """CREATE TABLE IF NOT EXISTS workspaces (
        id TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        folder_id TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ws_owner ON workspaces(owner_id, updated_at DESC)",
    """CREATE TABLE IF NOT EXISTS workspace_resources (
        id TEXT PRIMARY KEY,
        workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        owner_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        title TEXT NOT NULL,
        current_revision TEXT NOT NULL,
        source_task_id TEXT,
        brief TEXT NOT NULL DEFAULT '',
        files_json TEXT NOT NULL DEFAULT '[]',
        content_hash TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ws_res_ws ON workspace_resources(workspace_id, updated_at DESC)",
    """CREATE TABLE IF NOT EXISTS resource_revisions (
        id TEXT PRIMARY KEY,
        resource_id TEXT NOT NULL REFERENCES workspace_resources(id) ON DELETE CASCADE,
        parent_id TEXT,
        manifest_hash TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'ready',
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ws_rev_res ON resource_revisions(resource_id, created_at DESC)",
    """CREATE TABLE IF NOT EXISTS agent_runs (
        id TEXT PRIMARY KEY,
        workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        owner_id TEXT NOT NULL,
        conversation_id TEXT NOT NULL DEFAULT 'default',
        question TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'queued',
        answer TEXT NOT NULL DEFAULT '',
        activated_skills_json TEXT NOT NULL DEFAULT '[]',
        steps_used INTEGER NOT NULL DEFAULT 0,
        soft_budget_triggered INTEGER NOT NULL DEFAULT 0,
        model_used TEXT NOT NULL DEFAULT '',
        token_usage_json TEXT NOT NULL DEFAULT '{}',
        evidences_json TEXT NOT NULL DEFAULT '[]',
        error_code TEXT,
        error_message TEXT,
        cancel_requested INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        finished_at TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS agent_run_ws ON agent_runs(workspace_id, created_at DESC)",
    """CREATE TABLE IF NOT EXISTS agent_events (
        id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
        sequence INTEGER NOT NULL,
        event_type TEXT NOT NULL,
        payload_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS agent_ev_run ON agent_events(run_id, sequence ASC)",
    """CREATE TABLE IF NOT EXISTS agent_artifacts (
        id TEXT PRIMARY KEY,
        workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
        run_id TEXT NOT NULL,
        owner_id TEXT NOT NULL,
        filename TEXT NOT NULL,
        relative_path TEXT NOT NULL,
        mime TEXT NOT NULL,
        size_bytes INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        kind TEXT NOT NULL DEFAULT 'file',
        pinned INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS agent_art_ws ON agent_artifacts(workspace_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS agent_art_run ON agent_artifacts(run_id, created_at ASC)",
)

DEFAULT_MEMORY_TEMPLATE = (
    "# 工作空间长期记忆（跨会话共享，可随时人工编辑或清空）\n\n"
    "## 用户偏好与输出风格\n"
    "- （暂无记录）\n\n"
    "## 核心资料与仓库结论备忘\n"
    "- （暂无记录）\n\n"
    "## 已确认业务口径\n"
    "- （暂无记录）\n"
)

ALLOWED_UPLOAD_EXTENSIONS = {
    ".md", ".txt", ".csv", ".json", ".jsonl", ".pdf",
    ".py", ".ts", ".tsx", ".js", ".yaml", ".yml", ".toml", ".html", ".xml", ".log",
    ".png", ".jpg", ".jpeg", ".webp",
}

_SAFE_NAME_RE = re.compile(r"[^0-9A-Za-z\u4e00-\u9fff._-]+")


class WorkspaceError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_dt(value: str | None) -> datetime:
    if not value:
        return datetime.now(timezone.utc)
    return datetime.fromisoformat(value)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sanitize_filename(name: str, fallback: str = "file.txt") -> str:
    base = Path(name or fallback).name.strip()
    cleaned = _SAFE_NAME_RE.sub("_", base).strip("._")
    return cleaned[:120] or fallback


def _decode_text(data: bytes) -> str | None:
    for enc in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _extract_pdf_pages(data: bytes) -> tuple[list[dict[str, Any]], str]:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages: list[dict[str, Any]] = []
        chunks: list[str] = []
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            pages.append({"page": idx, "chars": len(text), "text": text})
            if text:
                chunks.append(f"--- Page {idx} ---\n{text}")
        return pages, "\n\n".join(chunks).strip()
    except Exception as exc:  # noqa: BLE001 - 受损 PDF 显式提示，不崩溃
        return [], f"[PDF 提取失败：{exc}]"


def _analyze_file_metadata(filename: str, data: bytes, large_bytes: int) -> dict[str, Any]:
    """提取增强型 catalog.jsonl 所需的轻量 L0/L1 结构提示（零模型开销）。"""
    ext = Path(filename).suffix.lower()
    size = len(data)
    mime = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    info: dict[str, Any] = {
        "mime": mime,
        "headings": [],
        "columns": [],
        "top_keys": [],
        "page_count": None,
        "row_count": None,
        "hint": "",
        "brief_piece": "",
        "extracted_text": None,
        "pdf_pages": None,
    }
    if ext == ".pdf":
        pages, full_text = _extract_pdf_pages(data)
        info["page_count"] = len(pages)
        info["pdf_pages"] = pages
        info["extracted_text"] = full_text
        if not full_text or full_text.startswith("[PDF 提取失败"):
            info["hint"] = f"PDF 共 {len(pages)} 页，无可读文字（可能为扫描件），切勿编造内容"
            info["brief_piece"] = f"PDF({len(pages)}页，无提取文本)"
        else:
            first_line = next((ln.strip() for ln in full_text.splitlines() if ln.strip() and not ln.startswith("---")), "")
            info["hint"] = f"PDF 共 {len(pages)} 页，已提取按页文本至 text/pages.jsonl，请按页定位读取"
            info["brief_piece"] = f"PDF({len(pages)}页): {first_line[:90]}"
        return info

    if ext in {".png", ".jpg", ".jpeg", ".webp"}:
        info["hint"] = f"图像原件（{size} 字节），未配置视觉识别时不要根据文件名猜测内容"
        info["brief_piece"] = f"图像({ext.lstrip('.')}, {size}B)"
        return info

    text = _decode_text(data)
    if text is None:
        info["hint"] = f"二进制文件（{size} 字节）"
        return info

    if ext == ".csv":
        try:
            sample = text[:8192]
            try:
                dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
                delim = dialect.delimiter
            except csv.Error:
                delim = ","
            reader = csv.reader(io.StringIO(text), delimiter=delim)
            rows = list(reader)
            header = [c.strip() for c in rows[0][:20]] if rows else []
            data_rows = max(0, len(rows) - 1)
            info["columns"] = header
            info["row_count"] = data_rows
            if size >= large_bytes:
                info["hint"] = f"大CSV（{data_rows}行 x {len(header)}列，{size}B），请勿整读，使用 inspect_outline 或 Python 计算"
            else:
                info["hint"] = f"CSV（{data_rows}行 x {len(header)}列），数值计算请用 Python 脚本"
            cols_preview = ", ".join(header[:8])
            info["brief_piece"] = f"CSV({data_rows}行x{len(header)}列: {cols_preview})"
        except Exception:  # noqa: BLE001
            info["hint"] = "CSV 文件解析受限，请用 Python 脚本读取"
        return info

    if ext == ".json":
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                keys = [str(k) for k in list(parsed.keys())[:20]]
                info["top_keys"] = keys
                if size >= large_bytes:
                    info["hint"] = f"大JSON（{size}B，顶层键：{', '.join(keys[:8])}），严禁整读，请使用 inspect_outline 或 Python 提取字段"
                info["brief_piece"] = f"JSON({size}B, keys={', '.join(keys[:6])})"
            elif isinstance(parsed, list):
                info["row_count"] = len(parsed)
                if size >= large_bytes:
                    info["hint"] = f"大JSON数组（{len(parsed)}条，{size}B），严禁整读，请使用 inspect_outline 或 Python 过滤"
                info["brief_piece"] = f"JSON数组({len(parsed)}条)"
        except json.JSONDecodeError:
            if size >= large_bytes:
                info["hint"] = f"大文件（{size}B），请分页读取或用 search_files 定位"
        return info

    # Markdown / 文本 / 代码
    headings = [
        line.lstrip("#").strip()[:80]
        for line in text.splitlines()
        if line.lstrip().startswith("#") and line.lstrip("#").strip()
    ][:12]
    info["headings"] = headings
    if size >= large_bytes:
        info["hint"] = f"长文档（{size}B），请先用 search_files 定位再分页 read_file"
    first_meaningful = next(
        (ln.strip().lstrip("#").strip() for ln in text.splitlines() if ln.strip() and len(ln.strip()) > 3),
        "",
    )
    info["brief_piece"] = first_meaningful[:110]
    return info


class SQLiteWorkspaceStore:
    """工作空间元数据、运行记录、事件与产物持久化（共享 BoxPilot SQLite WAL 库）。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path).resolve()

    @contextmanager
    def _connection(self, *, write: bool = False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            with db:
                yield db
        finally:
            db.close()

    def init_db(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        try:
            db.execute("PRAGMA journal_mode = WAL")
        finally:
            db.close()
        with self._connection(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS agent_deliveries (run_id TEXT PRIMARY KEY REFERENCES agent_runs(id) ON DELETE CASCADE, payload_json TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS agent_run_requests (workspace_id TEXT NOT NULL, request_id TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE, PRIMARY KEY(workspace_id,request_id))")
            db.execute("CREATE TABLE IF NOT EXISTS work_drafts (id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, payload_json TEXT NOT NULL)")
            for stmt in WORKSPACE_SCHEMA:
                db.execute(stmt)
            art_cols = {row[1] for row in db.execute("PRAGMA table_info(agent_artifacts)").fetchall()}
            if "pinned" not in art_cols:
                db.execute("ALTER TABLE agent_artifacts ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0")
            ws_cols = {row[1] for row in db.execute("PRAGMA table_info(workspaces)").fetchall()}
            if "folder_id" not in ws_cols:
                db.execute("ALTER TABLE workspaces ADD COLUMN folder_id TEXT")
            if "schedule_id" not in ws_cols:
                db.execute("ALTER TABLE workspaces ADD COLUMN schedule_id TEXT")
            db.execute("CREATE INDEX IF NOT EXISTS ws_schedule ON workspaces(schedule_id)")
            db.execute("CREATE TABLE IF NOT EXISTS workspace_wiki_revisions (workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE, slug TEXT NOT NULL, revision TEXT NOT NULL, content TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(workspace_id,slug,revision))")

    # ---------- Workspaces & Folders ----------

    def create_workspace(
        self,
        owner_id: str,
        name: str,
        description: str = "",
        *,
        folder_id: str | None = None,
        schedule_id: str | None = None,
    ) -> WorkspaceRecord:
        ws_id = f"ws_{uuid.uuid4().hex[:12]}"
        now = _now_iso()
        clean_folder = (folder_id or "").strip() or None
        clean_schedule = (schedule_id or "").strip() or None
        with self._connection(write=True) as db:
            if clean_folder:
                exists = db.execute(
                    "SELECT 1 FROM workspace_folders WHERE id = ? AND owner_id = ?",
                    (clean_folder, owner_id),
                ).fetchone()
                if exists is None:
                    raise WorkspaceError("FOLDER_NOT_FOUND", "会话文件夹不存在或无权访问", 404)
            db.execute(
                "INSERT INTO workspaces (id, owner_id, name, description, folder_id, schedule_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ws_id, owner_id, name.strip(), description.strip(), clean_folder, clean_schedule, now, now),
            )
        return WorkspaceRecord(
            id=ws_id,
            owner_id=owner_id,
            name=name.strip(),
            description=description.strip(),
            folder_id=clean_folder,
            schedule_id=clean_schedule,
            resource_count=0,
            created_at=_parse_dt(now),
            updated_at=_parse_dt(now),
        )

    def list_workspaces(self, owner_id: str) -> list[WorkspaceRecord]:
        with self._connection() as db:
            rows = db.execute(
                """SELECT w.*, (SELECT COUNT(*) FROM workspace_resources r WHERE r.workspace_id = w.id) AS res_cnt
                   FROM workspaces w WHERE w.owner_id = ? ORDER BY w.updated_at DESC""",
                (owner_id,),
            ).fetchall()
        return [
            WorkspaceRecord(
                id=row["id"],
                owner_id=row["owner_id"],
                name=row["name"],
                description=row["description"],
                folder_id=row["folder_id"] if "folder_id" in row.keys() else None,
                schedule_id=row["schedule_id"] if "schedule_id" in row.keys() else None,
                resource_count=int(row["res_cnt"] or 0),
                created_at=_parse_dt(row["created_at"]),
                updated_at=_parse_dt(row["updated_at"]),
            )
            for row in rows
        ]

    def get_workspace(self, workspace_id: str) -> WorkspaceRecord | None:
        with self._connection() as db:
            row = db.execute(
                """SELECT w.*, (SELECT COUNT(*) FROM workspace_resources r WHERE r.workspace_id = w.id) AS res_cnt
                   FROM workspaces w WHERE w.id = ?""",
                (workspace_id,),
            ).fetchone()
        if not row:
            return None
        return WorkspaceRecord(
            id=row["id"],
            owner_id=row["owner_id"],
            name=row["name"],
            description=row["description"],
            folder_id=row["folder_id"] if "folder_id" in row.keys() else None,
            schedule_id=row["schedule_id"] if "schedule_id" in row.keys() else None,
            resource_count=int(row["res_cnt"] or 0),
            created_at=_parse_dt(row["created_at"]),
            updated_at=_parse_dt(row["updated_at"]),
        )

    def get_workspace_by_schedule(self, schedule_id: str) -> WorkspaceRecord | None:
        with self._connection() as db:
            row = db.execute(
                """SELECT w.*, (SELECT COUNT(*) FROM workspace_resources r WHERE r.workspace_id = w.id) AS res_cnt
                   FROM workspaces w WHERE w.schedule_id = ? ORDER BY w.updated_at DESC LIMIT 1""",
                (schedule_id,),
            ).fetchone()
        if not row:
            return None
        return WorkspaceRecord(
            id=row["id"],
            owner_id=row["owner_id"],
            name=row["name"],
            description=row["description"],
            folder_id=row["folder_id"] if "folder_id" in row.keys() else None,
            schedule_id=row["schedule_id"] if "schedule_id" in row.keys() else None,
            resource_count=int(row["res_cnt"] or 0),
            created_at=_parse_dt(row["created_at"]),
            updated_at=_parse_dt(row["updated_at"]),
        )

    def ensure_unique_workspace_name(
        self, owner_id: str, base_name: str, *, exclude_workspace_id: str | None = None
    ) -> str:
        """避免同一用户出现多个完全重名的历史会话：重名时自动追加 (2)、(3) 区分。"""
        clean = (base_name or "").strip()[:80] or "新会话"
        with self._connection() as db:
            if exclude_workspace_id:
                rows = db.execute(
                    "SELECT name FROM workspaces WHERE owner_id = ? AND id != ?",
                    (owner_id, exclude_workspace_id),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT name FROM workspaces WHERE owner_id = ?",
                    (owner_id,),
                ).fetchall()
        existing = {str(r["name"]).strip() for r in rows}
        if clean not in existing:
            return clean
        for idx in range(2, 100):
            suffix = f" ({idx})"
            candidate = f"{clean[: 80 - len(suffix)]}{suffix}"
            if candidate not in existing:
                return candidate
        return f"{clean[:70]} ({uuid.uuid4().hex[:4]})"

    def touch_workspace(self, workspace_id: str) -> None:
        with self._connection(write=True) as db:
            db.execute("UPDATE workspaces SET updated_at = ? WHERE id = ?", (_now_iso(), workspace_id))

    def rename_workspace(self, workspace_id: str, owner_id: str, name: str) -> WorkspaceRecord | None:
        cleaned = name.strip()
        if not cleaned:
            raise WorkspaceError("INVALID_NAME", "会话名称不能为空", 422)
        now = _now_iso()
        with self._connection(write=True) as db:
            cur = db.execute(
                "UPDATE workspaces SET name = ?, updated_at = ? WHERE id = ? AND owner_id = ?",
                (cleaned[:80], now, workspace_id, owner_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_workspace(workspace_id)

    def set_workspace_folder(
        self, workspace_id: str, owner_id: str, folder_id: str | None
    ) -> WorkspaceRecord | None:
        clean_folder = (folder_id or "").strip() or None
        now = _now_iso()
        with self._connection(write=True) as db:
            if clean_folder:
                exists = db.execute(
                    "SELECT 1 FROM workspace_folders WHERE id = ? AND owner_id = ?",
                    (clean_folder, owner_id),
                ).fetchone()
                if exists is None:
                    raise WorkspaceError("FOLDER_NOT_FOUND", "会话文件夹不存在或无权访问", 404)
            cur = db.execute(
                "UPDATE workspaces SET folder_id = ?, updated_at = ? WHERE id = ? AND owner_id = ?",
                (clean_folder, now, workspace_id, owner_id),
            )
            if cur.rowcount == 0:
                return None
        return self.get_workspace(workspace_id)

    def delete_workspace(self, workspace_id: str, owner_id: str) -> bool:
        with self._connection(write=True) as db:
            cur = db.execute(
                "DELETE FROM workspaces WHERE id = ? AND owner_id = ?",
                (workspace_id, owner_id),
            )
            return cur.rowcount > 0

    def list_folders(self, owner_id: str) -> list[WorkspaceFolderRecord]:
        with self._connection() as db:
            rows = db.execute(
                "SELECT * FROM workspace_folders WHERE owner_id = ? ORDER BY updated_at DESC",
                (owner_id,),
            ).fetchall()
        return [
            WorkspaceFolderRecord(
                id=row["id"],
                owner_id=row["owner_id"],
                name=row["name"],
                created_at=_parse_dt(row["created_at"]),
                updated_at=_parse_dt(row["updated_at"]),
            )
            for row in rows
        ]

    def create_folder(
        self, owner_id: str, name: str, workspace_ids: list[str] | None = None
    ) -> WorkspaceFolderRecord:
        cleaned = name.strip()
        if not cleaned:
            raise WorkspaceError("INVALID_NAME", "文件夹名称不能为空", 422)
        folder_id = f"fld_{uuid.uuid4().hex[:10]}"
        now = _now_iso()
        with self._connection(write=True) as db:
            db.execute(
                "INSERT INTO workspace_folders (id, owner_id, name, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (folder_id, owner_id, cleaned[:60], now, now),
            )
            for ws_id in dict.fromkeys(workspace_ids or []):
                db.execute(
                    "UPDATE workspaces SET folder_id = ?, updated_at = ? WHERE id = ? AND owner_id = ?",
                    (folder_id, now, ws_id, owner_id),
                )
        return WorkspaceFolderRecord(
            id=folder_id,
            owner_id=owner_id,
            name=cleaned[:60],
            created_at=_parse_dt(now),
            updated_at=_parse_dt(now),
        )

    def rename_folder(self, folder_id: str, owner_id: str, name: str) -> WorkspaceFolderRecord | None:
        cleaned = name.strip()
        if not cleaned:
            raise WorkspaceError("INVALID_NAME", "文件夹名称不能为空", 422)
        now = _now_iso()
        with self._connection(write=True) as db:
            cur = db.execute(
                "UPDATE workspace_folders SET name = ?, updated_at = ? WHERE id = ? AND owner_id = ?",
                (cleaned[:60], now, folder_id, owner_id),
            )
            if cur.rowcount == 0:
                return None
            row = db.execute("SELECT * FROM workspace_folders WHERE id = ?", (folder_id,)).fetchone()
        return (
            WorkspaceFolderRecord(
                id=row["id"],
                owner_id=row["owner_id"],
                name=row["name"],
                created_at=_parse_dt(row["created_at"]),
                updated_at=_parse_dt(row["updated_at"]),
            )
            if row
            else None
        )

    def delete_folder(self, folder_id: str, owner_id: str) -> bool:
        """解散会话文件夹：仅解除文件夹归属，绝不删除文件夹内的任何历史对话。"""
        with self._connection(write=True) as db:
            db.execute(
                "UPDATE workspaces SET folder_id = NULL WHERE folder_id = ? AND owner_id = ?",
                (folder_id, owner_id),
            )
            cur = db.execute(
                "DELETE FROM workspace_folders WHERE id = ? AND owner_id = ?",
                (folder_id, owner_id),
            )
            return cur.rowcount > 0

    # ---------- Resources ----------

    def find_workspace_by_source_task(
        self, owner_id: str, task_id: str, *, allow_admin: bool = False
    ) -> str | None:
        with self._connection() as db:
            if allow_admin:
                row = db.execute(
                    "SELECT r.workspace_id FROM workspace_resources r "
                    "JOIN workspaces w ON w.id = r.workspace_id "
                    "WHERE r.source_task_id = ? ORDER BY r.updated_at DESC LIMIT 1",
                    (task_id,),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT r.workspace_id FROM workspace_resources r "
                    "JOIN workspaces w ON w.id = r.workspace_id "
                    "WHERE r.source_task_id = ? AND w.owner_id = ? ORDER BY r.updated_at DESC LIMIT 1",
                    (task_id, owner_id),
                ).fetchone()
        return str(row["workspace_id"]) if row else None

    def find_resource_by_hash(
        self, workspace_id: str, content_hash: str, source_task_id: str | None = None
    ) -> WorkspaceResourceRecord | None:
        with self._connection() as db:
            if source_task_id:
                row = db.execute(
                    "SELECT * FROM workspace_resources WHERE workspace_id = ? AND source_task_id = ? AND content_hash = ?",
                    (workspace_id, source_task_id, content_hash),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT * FROM workspace_resources WHERE workspace_id = ? AND content_hash = ?",
                    (workspace_id, content_hash),
                ).fetchone()
        return self._row_to_resource(row) if row else None

    def upsert_resource(
        self,
        *,
        resource_id: str,
        workspace_id: str,
        owner_id: str,
        kind: str,
        title: str,
        revision_id: str,
        manifest_hash: str,
        content_hash: str,
        brief: str,
        files: list[ResourceFileEntry],
        source_task_id: str | None = None,
        parent_revision: str | None = None,
    ) -> WorkspaceResourceRecord:
        now = _now_iso()
        files_json = json.dumps([f.model_dump() for f in files], ensure_ascii=False)
        with self._connection(write=True) as db:
            exists = db.execute("SELECT id FROM workspace_resources WHERE id = ?", (resource_id,)).fetchone()
            if exists:
                db.execute(
                    """UPDATE workspace_resources
                       SET title = ?, current_revision = ?, brief = ?, files_json = ?, content_hash = ?, updated_at = ?
                       WHERE id = ?""",
                    (title, revision_id, brief, files_json, content_hash, now, resource_id),
                )
            else:
                db.execute(
                    """INSERT INTO workspace_resources
                       (id, workspace_id, owner_id, kind, title, current_revision, source_task_id, brief, files_json, content_hash, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        resource_id, workspace_id, owner_id, kind, title, revision_id,
                        source_task_id, brief, files_json, content_hash, now, now,
                    ),
                )
            db.execute(
                """INSERT INTO resource_revisions (id, resource_id, parent_id, manifest_hash, state, created_at)
                   VALUES (?, ?, ?, ?, 'ready', ?)""",
                (revision_id, resource_id, parent_revision, manifest_hash, now),
            )
            db.execute("UPDATE workspaces SET updated_at = ? WHERE id = ?", (now, workspace_id))
            row = db.execute("SELECT * FROM workspace_resources WHERE id = ?", (resource_id,)).fetchone()
        return self._row_to_resource(row)

    def list_resources(self, workspace_id: str) -> list[WorkspaceResourceRecord]:
        with self._connection() as db:
            rows = db.execute(
                "SELECT * FROM workspace_resources WHERE workspace_id = ? ORDER BY updated_at DESC",
                (workspace_id,),
            ).fetchall()
        return [self._row_to_resource(row) for row in rows]

    def get_resource(self, workspace_id: str, resource_id: str) -> WorkspaceResourceRecord | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM workspace_resources WHERE workspace_id = ? AND id = ?",
                (workspace_id, resource_id),
            ).fetchone()
        return self._row_to_resource(row) if row else None

    def delete_resource(self, workspace_id: str, resource_id: str) -> bool:
        with self._connection(write=True) as db:
            cur = db.execute(
                "DELETE FROM workspace_resources WHERE workspace_id = ? AND id = ?",
                (workspace_id, resource_id),
            )
            return cur.rowcount > 0

    def _row_to_resource(self, row: sqlite3.Row) -> WorkspaceResourceRecord:
        raw_files = json.loads(row["files_json"] or "[]")
        return WorkspaceResourceRecord(
            id=row["id"],
            workspace_id=row["workspace_id"],
            owner_id=row["owner_id"],
            kind=row["kind"],
            title=row["title"],
            current_revision=row["current_revision"],
            source_task_id=row["source_task_id"],
            brief=row["brief"] or "",
            files=[ResourceFileEntry.model_validate(item) for item in raw_files],
            created_at=_parse_dt(row["created_at"]),
            updated_at=_parse_dt(row["updated_at"]),
        )

    # ---------- Agent Runs & Events & Artifacts ----------

    def create_run(
        self, workspace_id: str, owner_id: str, question: str, *, conversation_id: str = "default", request_id: str | None = None
    ) -> AgentRunRecord:
        run_id = f"run_{uuid.uuid4().hex[:12]}"
        now = _now_iso()
        with self._connection(write=True) as db:
            existing = db.execute('SELECT run_id FROM agent_run_requests WHERE workspace_id=? AND request_id=?', (workspace_id, request_id)).fetchone() if request_id else None
            if existing:
                row = db.execute('SELECT * FROM agent_runs WHERE id=? AND owner_id=?', (existing[0], owner_id)).fetchone()
                if row is None:
                    raise WorkspaceError('RUN_NOT_FOUND', '执行记录不存在', 404)
                return self._row_to_run(row, events=[], artifacts=[]).model_copy(update={'deduplicated': True})
            db.execute(
                """INSERT INTO agent_runs
                   (id, workspace_id, owner_id, conversation_id, question, status, created_at)
                   VALUES (?, ?, ?, ?, ?, 'running', ?)""",
                (run_id, workspace_id, owner_id, conversation_id, question, now),
            )
            if request_id:
                db.execute('INSERT INTO agent_run_requests VALUES (?,?,?)', (workspace_id, request_id, run_id))
        return AgentRunRecord(
            id=run_id,
            workspace_id=workspace_id,
            owner_id=owner_id,
            conversation_id=conversation_id,
            question=question,
            status="running",
            created_at=_parse_dt(now),
        )

    def reset_run_for_regeneration(
        self,
        workspace_id: str,
        owner_id: str,
        run_id: str,
        question: str,
        *,
        request_id: str | None = None,
    ) -> tuple[AgentRunRecord, list[AgentArtifactRecord]]:
        """原地重置既有运行记录以重新生成：保留原记录 ID 与顺序，删除旧事件、旧交付记录与旧产物索引。"""
        with self._connection(write=True) as db:
            if request_id:
                existing = db.execute(
                    "SELECT run_id FROM agent_run_requests WHERE workspace_id=? AND request_id=?",
                    (workspace_id, request_id),
                ).fetchone()
                if existing:
                    row = db.execute(
                        "SELECT * FROM agent_runs WHERE id=? AND owner_id=?",
                        (existing[0], owner_id),
                    ).fetchone()
                    if row is None:
                        raise WorkspaceError("RUN_NOT_FOUND", "执行记录不存在", 404)
                    return self._row_to_run(row, events=[], artifacts=[]).model_copy(update={"deduplicated": True}), []

            target = db.execute(
                "SELECT * FROM agent_runs WHERE id = ? AND workspace_id = ? AND owner_id = ?",
                (run_id, workspace_id, owner_id),
            ).fetchone()
            if target is None:
                raise WorkspaceError("RUN_NOT_FOUND", "运行记录不存在或无权操作", 404)
            if target["status"] in ("queued", "running"):
                raise WorkspaceError("RUN_IN_PROGRESS", "当前运行尚未结束，无法重新生成", 409)

            old_art_rows = db.execute(
                "SELECT * FROM agent_artifacts WHERE workspace_id = ? AND run_id = ?",
                (workspace_id, run_id),
            ).fetchall()
            old_artifacts = [self._row_to_artifact(r) for r in old_art_rows]

            db.execute("DELETE FROM agent_artifacts WHERE workspace_id = ? AND run_id = ?", (workspace_id, run_id))
            db.execute("DELETE FROM agent_events WHERE run_id = ?", (run_id,))
            db.execute("DELETE FROM agent_deliveries WHERE run_id = ?", (run_id,))
            db.execute("DELETE FROM agent_run_requests WHERE workspace_id = ? AND run_id = ?", (workspace_id, run_id))

            cp_tables = {
                r[0]
                for r in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name IN ('checkpoints', 'writes')"
                ).fetchall()
            }
            if "checkpoints" in cp_tables:
                db.execute("DELETE FROM checkpoints WHERE thread_id = ?", (run_id,))
            if "writes" in cp_tables:
                db.execute("DELETE FROM writes WHERE thread_id = ?", (run_id,))

            db.execute(
                """UPDATE agent_runs
                   SET question = ?, status = 'running', answer = '',
                       activated_skills_json = '[]', steps_used = 0, soft_budget_triggered = 0,
                       model_used = '', token_usage_json = '{}', evidences_json = '[]',
                       error_code = NULL, error_message = NULL, cancel_requested = 0, finished_at = NULL
                   WHERE id = ? AND workspace_id = ? AND owner_id = ?""",
                (question, run_id, workspace_id, owner_id),
            )
            if request_id:
                db.execute("INSERT INTO agent_run_requests VALUES (?,?,?)", (workspace_id, request_id, run_id))
            updated = db.execute("SELECT * FROM agent_runs WHERE id = ?", (run_id,)).fetchone()
        return (
            AgentRunRecord(
                id=updated["id"],
                workspace_id=updated["workspace_id"],
                owner_id=updated["owner_id"],
                conversation_id=updated["conversation_id"] or "default",
                question=updated["question"],
                status="running",
                created_at=_parse_dt(updated["created_at"]),
            ),
            old_artifacts,
        )

    def add_event(self, run_id: str, sequence: int, event_type: str, payload: dict[str, Any]) -> AgentEventRecord:
        ev_id = f"ev_{uuid.uuid4().hex[:10]}"
        now = _now_iso()
        with self._connection(write=True) as db:
            db.execute(
                """INSERT INTO agent_events (id, run_id, sequence, event_type, payload_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (ev_id, run_id, sequence, event_type, json.dumps(payload, ensure_ascii=False), now),
            )
        return AgentEventRecord(
            id=ev_id,
            run_id=run_id,
            sequence=sequence,
            event_type=event_type,
            payload=payload,
            created_at=_parse_dt(now),
        )

    def finish_run(
        self,
        run_id: str,
        *,
        status: str,
        answer: str,
        activated_skills: list[str],
        steps_used: int,
        soft_budget_triggered: bool,
        model_used: str,
        token_usage: dict[str, int],
        evidences: list[dict[str, Any]],
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        now = _now_iso()
        with self._connection(write=True) as db:
            existing = db.execute(
                "SELECT cancel_requested, status, answer FROM agent_runs WHERE id = ?",
                (run_id,),
            ).fetchone()
            if existing and existing["cancel_requested"]:
                status = "cancelled"
                if not answer or status == "cancelled":
                    answer = existing["answer"] or "已按用户请求停止，可点击「继续执行」恢复任务。"
                error_code = None
                error_message = None
            db.execute(
                """UPDATE agent_runs
                   SET status = ?, answer = ?, activated_skills_json = ?, steps_used = ?,
                       soft_budget_triggered = ?, model_used = ?, token_usage_json = ?,
                       evidences_json = ?, error_code = ?, error_message = ?, finished_at = ?
                   WHERE id = ?""",
                (
                    status,
                    answer,
                    json.dumps(activated_skills, ensure_ascii=False),
                    steps_used,
                    1 if soft_budget_triggered else 0,
                    model_used,
                    json.dumps(token_usage, ensure_ascii=False),
                    json.dumps(evidences, ensure_ascii=False),
                    error_code,
                    error_message,
                    now,
                    run_id,
                ),
            )

    def request_cancel(self, workspace_id: str, run_id: str) -> bool:
        now = _now_iso()
        with self._connection(write=True) as db:
            cur = db.execute(
                """UPDATE agent_runs
                   SET cancel_requested = 1,
                       status = CASE WHEN status IN ('queued', 'running') THEN 'cancelled' ELSE status END,
                       answer = CASE
                           WHEN status IN ('queued', 'running') AND (answer IS NULL OR answer = '')
                           THEN '已按用户请求停止，可点击「继续执行」恢复任务。'
                           ELSE answer
                       END,
                       finished_at = CASE WHEN status IN ('queued', 'running') THEN ? ELSE finished_at END
                   WHERE workspace_id = ? AND id = ?""",
                (now, workspace_id, run_id),
            )
            return cur.rowcount > 0

    def is_cancel_requested(self, run_id: str) -> bool:
        with self._connection() as db:
            row = db.execute("SELECT cancel_requested FROM agent_runs WHERE id = ?", (run_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    def add_artifact(self, record: AgentArtifactRecord) -> AgentArtifactRecord:
        now = record.created_at.isoformat(timespec="seconds")
        with self._connection(write=True) as db:
            db.execute(
                """INSERT INTO agent_artifacts
                   (id, workspace_id, run_id, owner_id, filename, relative_path, mime, size_bytes, sha256, kind, pinned, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    record.id, record.workspace_id, record.run_id, record.owner_id,
                    record.filename, record.relative_path, record.mime, record.size_bytes,
                    record.sha256, record.kind, 1 if record.pinned else 0, now,
                ),
            )
        return record

    def set_artifact_pinned(self, workspace_id: str, artifact_id: str, pinned: bool) -> AgentArtifactRecord | None:
        with self._connection(write=True) as db:
            cur = db.execute(
                "UPDATE agent_artifacts SET pinned = ? WHERE workspace_id = ? AND id = ?",
                (1 if pinned else 0, workspace_id, artifact_id),
            )
            if cur.rowcount == 0:
                return None
            row = db.execute(
                "SELECT * FROM agent_artifacts WHERE workspace_id = ? AND id = ?",
                (workspace_id, artifact_id),
            ).fetchone()
        return self._row_to_artifact(row) if row else None

    def list_artifacts(self, workspace_id: str, run_id: str | None = None) -> list[AgentArtifactRecord]:
        with self._connection() as db:
            if run_id:
                rows = db.execute(
                    "SELECT * FROM agent_artifacts WHERE workspace_id = ? AND run_id = ? ORDER BY created_at ASC",
                    (workspace_id, run_id),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM agent_artifacts WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 100",
                    (workspace_id,),
                ).fetchall()
        return [self._row_to_artifact(row) for row in rows]

    def get_artifact(self, workspace_id: str, artifact_id: str) -> AgentArtifactRecord | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM agent_artifacts WHERE workspace_id = ? AND id = ?",
                (workspace_id, artifact_id),
            ).fetchone()
        return self._row_to_artifact(row) if row else None

    def _row_to_artifact(self, row: sqlite3.Row) -> AgentArtifactRecord:
        keys = row.keys()
        return AgentArtifactRecord(
            id=row["id"],
            workspace_id=row["workspace_id"],
            run_id=row["run_id"],
            owner_id=row["owner_id"],
            filename=row["filename"],
            relative_path=row["relative_path"],
            mime=row["mime"],
            size_bytes=int(row["size_bytes"]),
            sha256=row["sha256"],
            kind=row["kind"],
            pinned=bool(row["pinned"]) if "pinned" in keys else False,
            created_at=_parse_dt(row["created_at"]),
        )

    def get_run(self, workspace_id: str, run_id: str, *, include_events: bool = True) -> AgentRunRecord | None:
        with self._connection() as db:
            row = db.execute(
                "SELECT * FROM agent_runs WHERE workspace_id = ? AND id = ?",
                (workspace_id, run_id),
            ).fetchone()
            if not row:
                return None
            events: list[AgentEventRecord] = []
            if include_events:
                ev_rows = db.execute(
                    "SELECT * FROM agent_events WHERE run_id = ? ORDER BY sequence ASC",
                    (run_id,),
                ).fetchall()
                events = [
                    AgentEventRecord(
                        id=e["id"],
                        run_id=e["run_id"],
                        sequence=int(e["sequence"]),
                        event_type=e["event_type"],
                        payload=json.loads(e["payload_json"] or "{}"),
                        created_at=_parse_dt(e["created_at"]),
                    )
                    for e in ev_rows
                ]
        artifacts = self.list_artifacts(workspace_id, run_id=run_id)
        return self._row_to_run(row, events=events, artifacts=artifacts)

    def list_runs(
        self, workspace_id: str, *, conversation_id: str | None = None, limit: int = 30
    ) -> list[AgentRunRecord]:
        with self._connection() as db:
            if conversation_id:
                rows = db.execute(
                    "SELECT * FROM agent_runs WHERE workspace_id = ? AND conversation_id = ? ORDER BY created_at ASC LIMIT ?",
                    (workspace_id, conversation_id, limit),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM agent_runs WHERE workspace_id = ? ORDER BY created_at DESC LIMIT ?",
                    (workspace_id, limit),
                ).fetchall()
        result: list[AgentRunRecord] = []
        for row in rows:
            run_id = row["id"]
            with self._connection() as db:
                ev_rows = db.execute(
                    "SELECT * FROM agent_events WHERE run_id = ? ORDER BY sequence ASC",
                    (run_id,),
                ).fetchall()
            events = [
                AgentEventRecord(
                    id=e["id"],
                    run_id=e["run_id"],
                    sequence=int(e["sequence"]),
                    event_type=e["event_type"],
                    payload=json.loads(e["payload_json"] or "{}"),
                    created_at=_parse_dt(e["created_at"]),
                )
                for e in ev_rows
            ]
            artifacts = self.list_artifacts(workspace_id, run_id=run_id)
            result.append(self._row_to_run(row, events=events, artifacts=artifacts))
        return result

    def _row_to_run(
        self,
        row: sqlite3.Row,
        *,
        events: list[AgentEventRecord],
        artifacts: list[AgentArtifactRecord],
    ) -> AgentRunRecord:
        with self._connection() as db:
            delivery_row = db.execute('SELECT payload_json FROM agent_deliveries WHERE run_id=?', (row['id'],)).fetchone()
        delivery = json.loads(delivery_row[0]) if delivery_row else {}
        return AgentRunRecord(
            id=row["id"],
            delivery=delivery,
            workspace_id=row["workspace_id"],
            owner_id=row["owner_id"],
            conversation_id=row["conversation_id"] or "default",
            question=row["question"],
            status=row["status"],
            answer=row["answer"] or "",
            activated_skills=json.loads(row["activated_skills_json"] or "[]"),
            steps_used=int(row["steps_used"] or 0),
            soft_budget_triggered=bool(row["soft_budget_triggered"]),
            model_used=row["model_used"] or "",
            token_usage=json.loads(row["token_usage_json"] or "{}"),
            evidences=json.loads(row["evidences_json"] or "[]"),
            artifacts=artifacts,
            events=events,
            error_code=row["error_code"],
            error_message=row["error_message"],
            created_at=_parse_dt(row["created_at"]),
            finished_at=_parse_dt(row["finished_at"]) if row["finished_at"] else None,
        )


class WorkspaceService:
    """宿主机本地资料工作空间管理：对象去重、增强 catalog.jsonl、任务导入、memory.md 与产物发布。"""

    def __init__(
        self,
        store: SQLiteWorkspaceStore,
        root: Path,
        *,
        task_store=None,
        artifact_store: ArtifactStore | None = None,
    ) -> None:
        self.store = store
        self.root = Path(root).resolve()
        self.task_store = task_store
        self.artifact_store = artifact_store
        self.root.mkdir(parents=True, exist_ok=True)

    # ---------- 路径边界工具 ----------

    def workspace_dir(self, workspace_id: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", workspace_id):
            raise WorkspaceError("INVALID_WORKSPACE_ID", "非法工作空间 ID", 400)
        path = (self.root / workspace_id).resolve()
        if not path.is_relative_to(self.root):
            raise WorkspaceError("INVALID_PATH", "工作空间路径越界", 400)
        return path

    def resource_dir(self, workspace_id: str, resource_id: str, revision_id: str) -> Path:
        base = self.workspace_dir(workspace_id)
        path = (base / "resources" / resource_id / "revisions" / revision_id).resolve()
        if not path.is_relative_to(base):
            raise WorkspaceError("INVALID_PATH", "资源路径越界", 400)
        return path

    def run_work_dir(self, workspace_id: str, run_id: str) -> Path:
        base = self.workspace_dir(workspace_id)
        path = (base / "runs" / run_id / "work").resolve()
        if not path.is_relative_to(base):
            raise WorkspaceError("INVALID_PATH", "运行目录越界", 400)
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ---------- 工作空间生命周期 ----------

    def ensure_default_workspace(self, owner_id: str) -> WorkspaceRecord:
        existing = self.store.list_workspaces(owner_id)
        if existing:
            return existing[0]
        return self.create_workspace(owner_id, "默认云端工作空间", "集中存放文档、任务快照与沙箱分析产物")

    def create_workspace(
        self,
        owner_id: str,
        name: str,
        description: str = "",
        *,
        folder_id: str | None = None,
        schedule_id: str | None = None,
    ) -> WorkspaceRecord:
        ws = self.store.create_workspace(
            owner_id, name, description, folder_id=folder_id, schedule_id=schedule_id
        )
        ws_dir = self.workspace_dir(ws.id)
        (ws_dir / "objects").mkdir(parents=True, exist_ok=True)
        (ws_dir / "resources").mkdir(parents=True, exist_ok=True)
        (ws_dir / "runs").mkdir(parents=True, exist_ok=True)
        (ws_dir / "exports").mkdir(parents=True, exist_ok=True)
        mem_path = ws_dir / "memory.md"
        if not mem_path.exists():
            mem_path.write_text(DEFAULT_MEMORY_TEMPLATE, encoding="utf-8")
        self.rebuild_catalog(ws.id)
        return ws

    def require_workspace(self, workspace_id: str, owner_id: str, *, allow_admin: bool = False) -> WorkspaceRecord:
        ws = self.store.get_workspace(workspace_id)
        if ws is None or (ws.owner_id != owner_id and not allow_admin):
            raise WorkspaceError("WORKSPACE_NOT_FOUND", "工作空间不存在或无权访问", 404)
        return ws

    def list_workspaces(self, owner_id: str) -> list[WorkspaceRecord]:
        items = self.store.list_workspaces(owner_id)
        if not items:
            items = [self.ensure_default_workspace(owner_id)]
        return items

    # ---------- 轻量跨会话记忆 memory.md ----------

    def get_memory(self, workspace_id: str, owner_id: str) -> WorkspaceMemoryRecord:
        self.require_workspace(workspace_id, owner_id)
        mem_path = self.workspace_dir(workspace_id) / "memory.md"
        if not mem_path.is_file():
            content = DEFAULT_MEMORY_TEMPLATE
            updated_at = None
        else:
            content = mem_path.read_text(encoding="utf-8")
            updated_at = datetime.fromtimestamp(mem_path.stat().st_mtime, tz=timezone.utc)
        return WorkspaceMemoryRecord(
            workspace_id=workspace_id,
            content=content,
            char_count=len(content),
            max_chars=settings.AGENT_MEMORY_MAX_CHARS,
            updated_at=updated_at,
        )

    def update_memory(self, workspace_id: str, owner_id: str, content: str) -> WorkspaceMemoryRecord:
        self.require_workspace(workspace_id, owner_id)
        max_chars = settings.AGENT_MEMORY_MAX_CHARS
        cleaned = (content or "").strip()
        if len(cleaned) > max_chars:
            raise WorkspaceError(
                "MEMORY_TOO_LARGE",
                f"工作空间记忆超过长度上限（{len(cleaned)} > {max_chars} 字符），请精简保留高价值结论",
                400,
            )
        ws_dir = self.workspace_dir(workspace_id)
        ws_dir.mkdir(parents=True, exist_ok=True)
        mem_path = ws_dir / "memory.md"
        final_text = cleaned or DEFAULT_MEMORY_TEMPLATE
        mem_path.write_text(final_text, encoding="utf-8")
        return self.get_memory(workspace_id, owner_id)

    def append_memory_facts(self, workspace_id: str, owner_id: str, facts: list[str]) -> None:
        cleaned = [f.strip().lstrip("-• ").strip() for f in facts if f and f.strip()]
        if not cleaned:
            return
        record = self.get_memory(workspace_id, owner_id)
        existing_lines = record.content.splitlines()
        new_lines = list(existing_lines)
        for fact in cleaned:
            if any(fact in line for line in existing_lines):
                continue
            new_lines.append(f"- {fact}")
        merged = "\n".join(new_lines)
        if len(merged) <= settings.AGENT_MEMORY_MAX_CHARS:
            self.update_memory(workspace_id, owner_id, merged)

    # ---------- 资料导入（上传文件 & 任务一键导入） ----------

    def _store_object(self, workspace_id: str, data: bytes) -> str:
        digest = _sha256_bytes(data)
        obj_dir = self.workspace_dir(workspace_id) / "objects"
        obj_dir.mkdir(parents=True, exist_ok=True)
        obj_path = obj_dir / digest
        if not obj_path.exists():
            tmp = obj_dir / f".tmp_{uuid.uuid4().hex[:8]}"
            tmp.write_bytes(data)
            tmp.replace(obj_path)
        return digest

    def _commit_files_resource(
        self,
        *,
        workspace_id: str,
        owner_id: str,
        kind: str,
        title: str,
        file_payloads: list[tuple[str, bytes, str]],  # (rel_path, raw_bytes, role)
        source_meta: dict[str, Any],
        source_task_id: str | None = None,
        brief_override: str = "",
    ) -> WorkspaceResourceRecord:
        if not file_payloads:
            raise WorkspaceError("EMPTY_RESOURCE", "没有可导入的文件内容", 400)
        large_bytes = settings.AGENT_LARGE_FILE_OUTLINE_BYTES
        entries: list[ResourceFileEntry] = []
        hash_parts: list[str] = []
        brief_pieces: list[str] = []

        # 先计算内容整体哈希，做幂等去重
        prepared: list[tuple[str, bytes, str, str, dict[str, Any]]] = []
        for raw_rel, data, role in file_payloads:
            rel = _sanitize_filename(raw_rel)
            digest = self._store_object(workspace_id, data)
            meta = _analyze_file_metadata(rel, data, large_bytes)
            prepared.append((rel, data, role, digest, meta))
            hash_parts.append(f"{rel}:{digest}")
            if meta["brief_piece"]:
                brief_pieces.append(meta["brief_piece"])
            entries.append(
                ResourceFileEntry(
                    path=rel,
                    sha256=digest,
                    size_bytes=len(data),
                    mime=meta["mime"],
                    role=role,
                    truncated=False,
                    hint=meta["hint"],
                    headings=meta["headings"],
                    columns=meta["columns"],
                    top_keys=meta["top_keys"],
                    page_count=meta["page_count"],
                    row_count=meta["row_count"],
                )
            )

        content_hash = _sha256_bytes("|".join(sorted(hash_parts)).encode("utf-8"))
        existing = self.store.find_resource_by_hash(workspace_id, content_hash, source_task_id=source_task_id)
        if existing is not None:
            return existing

        resource_id = f"res_{uuid.uuid4().hex[:10]}"
        revision_id = f"rev_{uuid.uuid4().hex[:16]}"
        ws_dir = self.workspace_dir(workspace_id)
        stage_dir = ws_dir / "resources" / f".stage_{uuid.uuid4().hex[:8]}"
        files_dir = stage_dir / "files"
        text_dir = stage_dir / "text"
        files_dir.mkdir(parents=True, exist_ok=True)
        text_dir.mkdir(parents=True, exist_ok=True)

        try:
            for rel, data, _role, _digest, meta in prepared:
                (files_dir / rel).write_bytes(data)
                if meta["pdf_pages"] is not None:
                    pages_jsonl = "\n".join(json.dumps(p, ensure_ascii=False) for p in meta["pdf_pages"])
                    (text_dir / f"{rel}.pages.jsonl").write_text(pages_jsonl, encoding="utf-8")
                if meta["extracted_text"] is not None:
                    (text_dir / f"{rel}.txt").write_text(meta["extracted_text"], encoding="utf-8")

            brief = (brief_override or "；".join(brief_pieces[:3]))[:220]
            manifest = {
                "schema_version": 1,
                "resource_id": resource_id,
                "revision_id": revision_id,
                "kind": kind,
                "title": title,
                "brief": brief,
                "source": source_meta,
                "files": [e.model_dump() for e in entries],
            }
            manifest_bytes = json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8")
            manifest_hash = _sha256_bytes(manifest_bytes)
            (stage_dir / "manifest.json").write_bytes(manifest_bytes)

            target_dir = ws_dir / "resources" / resource_id / "revisions" / revision_id
            target_dir.parent.mkdir(parents=True, exist_ok=True)
            stage_dir.replace(target_dir)
        except Exception:
            shutil.rmtree(stage_dir, ignore_errors=True)
            raise

        record = self.store.upsert_resource(
            resource_id=resource_id,
            workspace_id=workspace_id,
            owner_id=owner_id,
            kind=kind,
            title=title,
            revision_id=revision_id,
            manifest_hash=manifest_hash,
            content_hash=content_hash,
            brief=brief,
            files=entries,
            source_task_id=source_task_id,
        )
        self.rebuild_catalog(workspace_id)
        return record

    def upload_file(
        self, workspace_id: str, owner_id: str, filename: str, data: bytes
    ) -> WorkspaceResourceRecord:
        self.require_workspace(workspace_id, owner_id)
        if not data:
            raise WorkspaceError("EMPTY_FILE", "上传文件不能为空", 400)
        if len(data) > settings.WORKSPACE_UPLOAD_MAX_BYTES:
            raise WorkspaceError("FILE_TOO_LARGE", "上传文件超过大小上限", 413)
        ext = Path(filename).suffix.lower()
        if ext not in ALLOWED_UPLOAD_EXTENSIONS:
            raise WorkspaceError("UNSUPPORTED_FILE_TYPE", f"暂不支持的文件类型：{ext or '无后缀'}", 400)

        kind = "document"
        if ext == ".csv":
            kind = "csv"
        elif ext == ".pdf":
            kind = "pdf"
        elif ext in {".png", ".jpg", ".jpeg", ".webp"}:
            kind = "image"
        elif ext in {".py", ".ts", ".tsx", ".js"}:
            kind = "code"

        return self._commit_files_resource(
            workspace_id=workspace_id,
            owner_id=owner_id,
            kind=kind,
            title=Path(filename).name[:120],
            file_payloads=[(filename, data, "original")],
            source_meta={"type": "upload", "filename": Path(filename).name, "collected_at": _now_iso()},
        )

    def import_from_task(
        self,
        workspace_id: str,
        owner_id: str,
        task_id: str,
        *,
        allow_admin: bool = False,
        include_chat: bool = True,
    ) -> WorkspaceResourceRecord:
        """从既有 BoxPilot 任务一键导入真实原件与产物（只读复制，不修改原任务产物）。"""
        self.require_workspace(workspace_id, owner_id, allow_admin=allow_admin)
        if self.task_store is None or self.artifact_store is None:
            raise WorkspaceError("TASK_IMPORT_UNAVAILABLE", "任务存储未初始化", 503)
        task = self.task_store.get_task(task_id)
        if task is None or (task.owner_id != owner_id and not allow_admin):
            raise WorkspaceError("TASK_NOT_FOUND", "任务不存在或无权访问", 404)

        artifacts = list(task.artifacts or [])
        file_payloads: list[tuple[str, bytes, str]] = []
        for art in artifacts:
            try:
                path = self.artifact_store.resolve(task_id, art.filename)
                if path.is_file():
                    file_payloads.append((art.filename, path.read_bytes(), "task_artifact"))
            except (FileNotFoundError, ValueError, OSError):
                continue

        # 如果是 CSV 任务，尽量保留原始 CSV 上传文件
        task_type_val = task.task_type.value if hasattr(task.task_type, "value") else str(task.task_type)
        params = task.params or {}
        if task_type_val == "CSV_ANALYSIS":
            for raw_item in params.get("files") or []:
                stored_path = Path(str(raw_item.get("path") or "")) if isinstance(raw_item, dict) else None
                name = str(raw_item.get("filename") or "input.csv") if isinstance(raw_item, dict) else "input.csv"
                if stored_path and stored_path.is_file():
                    file_payloads.append((name, stored_path.read_bytes(), "original_csv"))

        if include_chat and hasattr(self.task_store, "list_task_messages"):
            msgs = self.task_store.list_task_messages(task_id, 50)
            if msgs:
                lines = [
                    json.dumps(
                        {
                            "role": m.role,
                            "content": m.content,
                            "created_at": m.created_at.isoformat() if hasattr(m.created_at, "isoformat") else str(m.created_at),
                            "note": "历史对话仅供参考，助手旧回答不等同于原始事实证据",
                        },
                        ensure_ascii=False,
                    )
                    for m in msgs
                ]
                file_payloads.append(("task_chat.jsonl", "\n".join(lines).encode("utf-8"), "chat_history"))

        if not file_payloads:
            # 兜底：至少保存任务摘要 JSON
            meta_bytes = json.dumps(
                {"task_id": task.id, "task_type": task_type_val, "params": params, "result": task.result},
                ensure_ascii=False,
                indent=2,
            ).encode("utf-8")
            file_payloads.append(("task_summary.json", meta_bytes, "task_meta"))

        kind_map = {
            "CSV_ANALYSIS": "csv_task",
            "REPO_CHECK": "repository",
            "WEB_DIGEST": "web_digest",
            "WEB_COMPARE": "web_compare",
            "WEB_ACCEPTANCE": "web_acceptance",
        }
        kind = kind_map.get(task_type_val, "task")
        summary = (task.result or {}).get("summary") or {}
        target = params.get("repo_url") or params.get("url") or params.get("title") or task.id[:8]
        title = f"[{task_type_val}] {str(target)[:80]}"
        conclusion = str(summary.get("conclusion") or "").strip()
        brief = f"{task_type_val} 归档（来源任务 {task.id[:8]}）" + (f"：{conclusion[:120]}" if conclusion else "")

        return self._commit_files_resource(
            workspace_id=workspace_id,
            owner_id=owner_id,
            kind=kind,
            title=title,
            file_payloads=file_payloads,
            source_meta={
                "type": "boxpilot_task",
                "task_id": task.id,
                "task_type": task_type_val,
                "repo_url": params.get("repo_url"),
                "url": params.get("url"),
                "collected_at": _now_iso(),
            },
            source_task_id=task.id,
            brief_override=brief,
        )

    @staticmethod
    def _format_schedule_workspace_name(schedule_name: str) -> str:
        clean = (schedule_name or "").strip() or "定时任务"
        if clean.startswith("【定时】"):
            return clean[:80]
        return f"【定时】{clean}"[:80]

    def ensure_schedule_workspace(
        self, schedule_id: str, owner_id: str, schedule_name: str
    ) -> WorkspaceRecord:
        """为定时任务获取或创建专属的【定时】历史会话；同一 schedule_id 始终复用同一条会话。"""
        target_name = self._format_schedule_workspace_name(schedule_name)
        existing = self.store.get_workspace_by_schedule(schedule_id)
        if existing is not None:
            if existing.name != target_name:
                renamed = self.store.rename_workspace(existing.id, existing.owner_id, target_name)
                if renamed is not None:
                    return renamed
            return existing
        return self.create_workspace(
            owner_id,
            name=target_name,
            description=f"定时任务 #{schedule_id[:8]} 专属会话（每次执行自动叠放为新一轮成果）",
            schedule_id=schedule_id,
        )

    def sync_schedule_run_by_task_id(self, task_id: str) -> WorkspaceRecord | None:
        """定时任务执行完成后，将本次结果作为新一轮运行与成果叠放到其专属【定时】会话中。"""
        if self.task_store is None or self.artifact_store is None:
            return None
        task = self.task_store.get_task(task_id)
        if task is None:
            return None
        params = task.params or {}
        schedule_id = str(params.get("_schedule_id") or "").strip()
        if not schedule_id:
            return None

        status_val = task.status.value if hasattr(task.status, "value") else str(task.status)
        if status_val not in {"SUCCESS", "FAILED", "TIMEOUT"}:
            return None

        schedule = self.task_store.get_schedule(schedule_id)
        owner_id = task.owner_id or (schedule.owner_id if schedule else None) or "local"
        sched_name = schedule.name if schedule else f"定时任务 {schedule_id[:8]}"
        ws = self.ensure_schedule_workspace(schedule_id, owner_id, sched_name)

        req_key = f"sched_task_{task.id}"
        with self.store._connection() as db:
            already = db.execute(
                "SELECT run_id FROM agent_run_requests WHERE workspace_id = ? AND request_id = ?",
                (ws.id, req_key),
            ).fetchone()
        if already is not None:
            return ws

        ts = (task.finished_at or task.created_at or datetime.now(timezone.utc)).astimezone().strftime("%m/%d %H:%M")
        run = self.store.create_run(
            ws.id,
            ws.owner_id,
            f"【定时】{sched_name}（{ts}）",
            conversation_id="default",
            request_id=req_key,
        )

        try:
            self.import_from_task(
                ws.id,
                ws.owner_id,
                task.id,
                allow_admin=True,
                include_chat=False,
            )
        except Exception:
            pass

        published_names: list[str] = []
        run_dir = self.workspace_dir(ws.id) / "runs" / run.id
        run_dir.mkdir(parents=True, exist_ok=True)
        published_exts = (".md", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".csv")
        published_whitelist = {"summary.json", "acceptance.json"}
        for art in list(task.artifacts or []):
            fname = art.filename or ""
            lower = fname.lower()
            if not (lower.endswith(published_exts) or lower.endswith(".echarts.json") or lower in published_whitelist):
                continue
            try:
                src = self.artifact_store.resolve(task.id, fname)
                if not src.is_file():
                    continue
                staged = run_dir / _sanitize_filename(fname, fallback="artifact.txt")
                staged.write_bytes(src.read_bytes())
                rec = self.publish_artifact(
                    workspace_id=ws.id,
                    run_id=run.id,
                    owner_id=ws.owner_id,
                    source_path=staged,
                    filename=fname,
                )
                published_names.append(rec.filename)
            except Exception:
                continue

        ok = status_val == "SUCCESS"
        summary = (task.result or {}).get("summary") if isinstance(task.result, dict) else {}
        if not isinstance(summary, dict):
            summary = {}
        conclusion = str(summary.get("conclusion") or summary.get("message") or "").strip()
        lines: list[str] = []
        if ok:
            lines.append(f"定时任务「{sched_name}」本轮执行完成（任务 `#{task.id[:8]}`）。")
        else:
            lines.append(
                f"定时任务「{sched_name}」本轮执行失败（任务 `#{task.id[:8]}`）：{task.error_message or '请检查配置或网络后重试。'}"
            )
        if conclusion:
            lines.append(f"\n> {conclusion[:400]}")
        if published_names:
            lines.append("\n本轮成果已自动交付至右侧面板：" + "、".join(f"`{n}`" for n in published_names))

        self.store.finish_run(
            run.id,
            status="succeeded" if ok else "failed",
            answer="\n".join(lines),
            activated_skills=[],
            steps_used=len(task.steps or []),
            soft_budget_triggered=False,
            model_used="",
            token_usage={},
            evidences=[],
            error_code=None if ok else (task.error_code or "SCHEDULE_TASK_FAILED"),
            error_message=None if ok else (task.error_message or "定时任务执行失败"),
        )
        self.store.touch_workspace(ws.id)
        return ws

    def open_workspace_for_task(
        self,
        owner_id: str,
        task_id: str,
        *,
        allow_admin: bool = False,
        include_chat: bool = False,
    ) -> dict[str, Any]:
        """定位任务所属的云端工作台会话；定时任务复用【定时】会话，独立历史任务自动导入并发布关键产物。"""
        if self.task_store is not None:
            task_probe = self.task_store.get_task(task_id)
            if task_probe is not None and (task_probe.owner_id == owner_id or allow_admin):
                sched_id = str((task_probe.params or {}).get("_schedule_id") or "").strip()
                if sched_id:
                    existing_sched_ws = self.store.get_workspace_by_schedule(sched_id)
                    synced = self.sync_schedule_run_by_task_id(task_id)
                    if synced is not None:
                        return {"workspace_id": synced.id, "created": existing_sched_ws is None}
                    if existing_sched_ws is not None:
                        return {"workspace_id": existing_sched_ws.id, "created": False}

        existing_ws_id = self.store.find_workspace_by_source_task(
            owner_id, task_id, allow_admin=allow_admin
        )
        if existing_ws_id:
            return {"workspace_id": existing_ws_id, "created": False}

        if self.task_store is None or self.artifact_store is None:
            raise WorkspaceError("TASK_IMPORT_UNAVAILABLE", "任务存储未初始化", 503)
        task = self.task_store.get_task(task_id)
        if task is None or (task.owner_id != owner_id and not allow_admin):
            raise WorkspaceError("TASK_NOT_FOUND", "任务不存在或无权访问", 404)

        task_type_val = task.task_type.value if hasattr(task.task_type, "value") else str(task.task_type)
        type_labels = {
            "WEB_DIGEST": "网页整理",
            "WEB_COMPARE": "网页对比",
            "CSV_ANALYSIS": "数据分析",
            "REPO_CHECK": "代码仓库体检",
            "WEB_ACCEPTANCE": "网页验收",
            "MOCK": "任务结果",
        }
        params = task.params or {}
        target = (
            params.get("csv_filename")
            or params.get("title")
            or params.get("repo_url")
            or params.get("url")
            or task.id[:8]
        )
        if isinstance(params.get("files"), list) and params["files"]:
            first_file = params["files"][0]
            if isinstance(first_file, dict) and first_file.get("filename"):
                target = first_file["filename"]
        ws_name = f"{type_labels.get(task_type_val, task_type_val)} · {str(target)[:36]}"
        ws = self.create_workspace(owner_id, name=ws_name, description=f"来源任务 #{task.id[:8]}")
        self.import_from_task(
            ws.id,
            owner_id,
            task.id,
            allow_admin=allow_admin,
            include_chat=include_chat,
        )

        # 将任务的主要可读产物同步发布到会话成果区，进入工作台后即可直接预览
        publish_run_id = f"task_{task.id[:10]}"
        run_dir = self.workspace_dir(ws.id) / "runs" / publish_run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        published_exts = (".md", ".png", ".jpg", ".jpeg", ".webp", ".svg", ".csv")
        published_names = {"summary.json", "acceptance.json"}
        for art in list(task.artifacts or []):
            fname = art.filename or ""
            lower = fname.lower()
            if not (lower.endswith(published_exts) or lower.endswith(".echarts.json") or lower in published_names):
                continue
            try:
                src = self.artifact_store.resolve(task.id, fname)
                if not src.is_file():
                    continue
                staged = run_dir / _sanitize_filename(fname, fallback="artifact.txt")
                staged.write_bytes(src.read_bytes())
                self.publish_artifact(
                    workspace_id=ws.id,
                    run_id=publish_run_id,
                    owner_id=owner_id,
                    source_path=staged,
                    filename=fname,
                )
            except Exception:
                continue

        return {"workspace_id": ws.id, "created": True}

    def delete_resource(self, workspace_id: str, owner_id: str, resource_id: str) -> None:
        self.require_workspace(workspace_id, owner_id)
        ok = self.store.delete_resource(workspace_id, resource_id)
        if not ok:
            raise WorkspaceError("RESOURCE_NOT_FOUND", "资料不存在", 404)
        res_root = self.workspace_dir(workspace_id) / "resources" / resource_id
        if res_root.exists():
            shutil.rmtree(res_root, ignore_errors=True)
        self.rebuild_catalog(workspace_id)

    # ---------- 增强型 catalog.jsonl 构建与读取 ----------

    def rebuild_catalog(self, workspace_id: str) -> Path:
        """按当前授权资源重建增强型 catalog.jsonl（内含 L0 摘要、大文件提示与结构大纲）。"""
        resources = self.store.list_resources(workspace_id)
        lines: list[str] = []
        for res in resources:
            key_files: list[dict[str, Any]] = []
            for f in res.files[:15]:
                entry: dict[str, Any] = {
                    "name": f.path,
                    "bytes": f.size_bytes,
                    "role": f.role,
                }
                if f.headings:
                    entry["headings"] = f.headings[:6]
                if f.columns:
                    entry["columns"] = f.columns[:10]
                if f.top_keys:
                    entry["top_keys"] = f.top_keys[:10]
                if f.row_count is not None:
                    entry["rows"] = f.row_count
                if f.page_count is not None:
                    entry["pages"] = f.page_count
                if f.hint:
                    entry["hint"] = f.hint
                key_files.append(entry)
            row = {
                "resource_id": res.id,
                "revision_id": res.current_revision,
                "kind": res.kind,
                "title": res.title,
                "source_task_id": res.source_task_id,
                "brief": res.brief,
                "key_files": key_files,
            }
            lines.append(json.dumps(row, ensure_ascii=False))
        ws_dir = self.workspace_dir(workspace_id)
        ws_dir.mkdir(parents=True, exist_ok=True)
        catalog_path = ws_dir / "catalog.jsonl"
        catalog_path.write_text("\n".join(lines), encoding="utf-8")
        return catalog_path

    def render_catalog_prompt(
        self, workspace_id: str, resource_ids: list[str] | None = None, *, max_chars: int = 4500
    ) -> str:
        """将增强型 catalog.jsonl 渲染为紧凑文本注入首轮上下文，实现零中间件 L0/L1 分层。"""
        catalog_path = self.workspace_dir(workspace_id) / "catalog.jsonl"
        if not catalog_path.is_file():
            self.rebuild_catalog(workspace_id)
        raw = catalog_path.read_text(encoding="utf-8").strip()
        if not raw:
            return "（当前工作空间暂无已导入资料，可直接回答通用问题或提示用户上传资料 / 导入任务）"
        allowed = set(resource_ids) if resource_ids else None
        selected: list[str] = []
        for line in raw.splitlines():
            if not line.strip():
                continue
            if allowed is not None:
                try:
                    obj = json.loads(line)
                    if obj.get("resource_id") not in allowed:
                        continue
                except json.JSONDecodeError:
                    continue
            selected.append(line)
        text = "\n".join(selected)
        if len(text) > max_chars:
            text = text[:max_chars] + "\n...（目录较长已截断，可用 search_files 或 inspect_outline 定向查询）"
        return text or "（选定范围内无匹配资料）"

    # ---------- 文件安全解析与读取 ----------

    def resolve_resource_file(
        self, workspace_id: str, resource_id: str, filename: str
    ) -> tuple[WorkspaceResourceRecord, Path, ResourceFileEntry]:
        res = self.store.get_resource(workspace_id, resource_id)
        if res is None:
            raise WorkspaceError("RESOURCE_NOT_FOUND", f"未找到资料 {resource_id}", 404)
        rev_dir = self.resource_dir(workspace_id, res.id, res.current_revision)
        files_dir = (rev_dir / "files").resolve()
        text_dir = (rev_dir / "text").resolve()

        cleaned = filename.replace("\\", "/").lstrip("/")
        if ".." in Path(cleaned).parts:
            raise WorkspaceError("PATH_ESCAPE", "禁止使用上级目录路径", 403)

        # 优先在 files/ 查找，也允许读取 text/ 提取文本
        if cleaned.startswith("text/"):
            candidate = (text_dir / cleaned[5:]).resolve()
            allowed_root = text_dir
        else:
            candidate = (files_dir / cleaned).resolve()
            allowed_root = files_dir

        if not candidate.is_relative_to(allowed_root) or candidate.is_symlink() or not candidate.is_file():
            raise WorkspaceError("FILE_NOT_FOUND", f"文件不存在或路径非法：{filename}", 404)

        entry = next((f for f in res.files if f.path == Path(cleaned).name), None)
        if entry is None:
            entry = ResourceFileEntry(
                path=cleaned,
                sha256=_sha256_bytes(candidate.read_bytes()),
                size_bytes=candidate.stat().st_size,
                mime=mimetypes.guess_type(cleaned)[0] or "text/plain",
            )
        return res, candidate, entry

    # ---------- 产物安全发布 ----------

    def publish_artifact(
        self,
        *,
        workspace_id: str,
        run_id: str,
        owner_id: str,
        source_path: Path,
        filename: str | None = None,
        kind: str = "file",
    ) -> AgentArtifactRecord:
        ws_dir = self.workspace_dir(workspace_id)
        resolved = source_path.resolve()
        run_root = (ws_dir / "runs" / run_id).resolve()
        if not resolved.is_relative_to(run_root) or resolved.is_symlink() or not resolved.is_file():
            raise WorkspaceError("INVALID_ARTIFACT_PATH", "只能发布当前运行工作目录内的普通文件", 403)
        data = resolved.read_bytes()
        if len(data) > settings.MAX_ARTIFACT_BYTES:
            raise WorkspaceError("ARTIFACT_TOO_LARGE", "产物超过大小限制", 413)

        safe_name = _sanitize_filename(filename or resolved.name, fallback="output.txt")
        if safe_name.endswith('.echarts.json'):
            from backend.chart_safety import validate_chart
            try:
                validate_chart(data)
            except (ValueError, UnicodeError) as exc:
                raise WorkspaceError('INVALID_CHART', str(exc), 422) from exc
        art_id = f"art_{uuid.uuid4().hex[:10]}"
        exports_dir = ws_dir / "exports" / run_id
        exports_dir.mkdir(parents=True, exist_ok=True)
        dest = (exports_dir / f"{art_id}_{safe_name}").resolve()
        if not dest.is_relative_to(ws_dir):
            raise WorkspaceError("INVALID_PATH", "产物导出路径越界", 400)
        dest.write_bytes(data)

        mime = mimetypes.guess_type(safe_name)[0] or "application/octet-stream"
        if safe_name.endswith(".echarts.json"):
            kind = "echarts"
        elif safe_name.endswith((".png", ".jpg", ".jpeg", ".webp", ".svg")):
            kind = "image"
        elif safe_name.endswith(".md"):
            kind = "markdown"
        elif safe_name.endswith(".csv"):
            kind = "csv"

        record = AgentArtifactRecord(
            id=art_id,
            workspace_id=workspace_id,
            run_id=run_id,
            owner_id=owner_id,
            filename=safe_name,
            relative_path=str(dest.relative_to(ws_dir)).replace("\\", "/"),
            mime=mime,
            size_bytes=len(data),
            sha256=_sha256_bytes(data),
            kind=kind,
        )
        return self.store.add_artifact(record)

    def resolve_artifact_path(self, workspace_id: str, owner_id: str, artifact_id: str) -> tuple[AgentArtifactRecord, Path]:
        self.require_workspace(workspace_id, owner_id)
        art = self.store.get_artifact(workspace_id, artifact_id)
        if art is None:
            raise WorkspaceError("ARTIFACT_NOT_FOUND", "产物不存在", 404)
        ws_dir = self.workspace_dir(workspace_id)
        path = (ws_dir / art.relative_path).resolve()
        if not path.is_relative_to(ws_dir) or not path.is_file():
            raise WorkspaceError("ARTIFACT_MISSING", "产物文件缺失", 404)
        if _sha256_bytes(path.read_bytes()) != art.sha256:
            raise WorkspaceError("ARTIFACT_CHANGED", "产物内容与已发布版本不一致", 409)
        return art, path

    def reset_run_for_regeneration(
        self,
        workspace_id: str,
        owner_id: str,
        run_id: str,
        question: str,
        *,
        request_id: str | None = None,
    ) -> AgentRunRecord:
        """原地重置运行记录，并从磁盘彻底清理该轮旧产物与工作目录。"""
        self.require_workspace(workspace_id, owner_id)
        run, old_artifacts = self.store.reset_run_for_regeneration(
            workspace_id,
            owner_id,
            run_id,
            question,
            request_id=request_id,
        )
        if run.deduplicated:
            return run
        ws_dir = self.workspace_dir(workspace_id)
        for art in old_artifacts:
            try:
                art_path = (ws_dir / art.relative_path).resolve()
                if art_path.is_relative_to(ws_dir) and art_path.is_file():
                    art_path.unlink(missing_ok=True)
            except OSError:
                pass
        for subdir in (ws_dir / "exports" / run.id, ws_dir / "runs" / run.id):
            try:
                resolved = subdir.resolve()
                if resolved.is_relative_to(ws_dir) and resolved.exists():
                    shutil.rmtree(resolved, ignore_errors=True)
            except OSError:
                pass
        return run

    # ---------- L2 专题 Wiki（wiki/*.md，纯文件、人机共编、零图数据库） ----------

    def _wiki_dir(self, workspace_id: str) -> Path:
        d = self.workspace_dir(workspace_id) / "wiki"
        d.mkdir(parents=True, exist_ok=True)
        return d

    @staticmethod
    def _sanitize_slug(slug: str) -> str:
        cleaned = re.sub(r"[^a-zA-Z0-9_\-\u4e00-\u9fff]+", "-", (slug or "").strip()).strip("-")
        if not cleaned:
            cleaned = "overview"
        return cleaned[:60]

    @staticmethod
    def _extract_wiki_title(content: str, fallback: str) -> str:
        for ln in (content or "").splitlines():
            s = ln.strip()
            if s.startswith("#"):
                return s.lstrip("#").strip()[:80] or fallback
        return fallback

    def list_wiki_pages(self, workspace_id: str, owner_id: str) -> list[WorkspaceWikiPageRecord]:
        self.require_workspace(workspace_id, owner_id)
        wdir = self._wiki_dir(workspace_id)
        pages: list[WorkspaceWikiPageRecord] = []
        for p in sorted(wdir.glob("*.md")):
            if not p.is_file() or p.is_symlink():
                continue
            slug = p.stem
            snapshot = p.read_bytes()
            content = snapshot.decode("utf-8", errors="replace")
            stat = p.stat()
            pages.append(
                WorkspaceWikiPageRecord(
                    workspace_id=workspace_id,
                    slug=slug,
                    title=self._extract_wiki_title(content, slug),
                    content=content,
                    revision=_sha256_bytes(snapshot),
                    char_count=len(content),
                    updated_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
                )
            )
        pages.sort(key=lambda item: (0 if item.slug == "overview" else 1, item.slug))
        return pages

    def get_wiki_page(self, workspace_id: str, owner_id: str, slug: str) -> WorkspaceWikiPageRecord:
        self.require_workspace(workspace_id, owner_id)
        safe = self._sanitize_slug(slug)
        wdir = self._wiki_dir(workspace_id).resolve()
        target = (wdir / f"{safe}.md").resolve()
        if not target.is_relative_to(wdir) or not target.is_file():
            raise WorkspaceError("WIKI_NOT_FOUND", f"专题 Wiki 页面 {safe} 不存在", 404)
        snapshot = target.read_bytes()
        content = snapshot.decode("utf-8", errors="replace")
        stat = target.stat()
        return WorkspaceWikiPageRecord(
            workspace_id=workspace_id,
            slug=safe,
            title=self._extract_wiki_title(content, safe),
            content=content,
            revision=_sha256_bytes(snapshot),
            char_count=len(content),
            updated_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
        )

    def save_wiki_page(
        self, workspace_id: str, owner_id: str, slug: str, content: str, *, title: str | None = None, expected_revision: str | None = None
    ) -> WorkspaceWikiPageRecord:
        self.require_workspace(workspace_id, owner_id)
        safe = self._sanitize_slug(slug)
        wdir = self._wiki_dir(workspace_id).resolve()
        target = (wdir / f"{safe}.md").resolve()
        if not target.is_relative_to(wdir):
            raise WorkspaceError("PATH_ESCAPE", "Wiki 路径非法", 403)
        body = (content or "").strip()
        if title and not body.startswith("#"):
            body = f"# {title.strip()}\n\n{body}"
        if len(body) > 40_000:
            raise WorkspaceError('WIKI_TOO_LARGE', 'Wiki 超过 40000 字符，未截断保存', 422)
        with _wiki_lock:
            previous = target.read_bytes() if target.is_file() else b''
            current_revision = _sha256_bytes(previous) if previous else ''
            if expected_revision is not None and expected_revision != current_revision:
                raise WorkspaceError('WIKI_REVISION_CONFLICT', 'Wiki 已被更新，请重新读取并审核差异', 409)
            with self.store._connection(write=True) as db:
                if previous:
                    db.execute('INSERT OR IGNORE INTO workspace_wiki_revisions VALUES (?,?,?,?,?)', (workspace_id, safe, current_revision, previous.decode('utf-8'), _now_iso()))
                revision = _sha256_bytes((body + '\n').encode('utf-8'))
                db.execute('INSERT OR IGNORE INTO workspace_wiki_revisions VALUES (?,?,?,?,?)', (workspace_id, safe, revision, body + '\n', _now_iso()))
                temporary = target.with_suffix('.' + uuid.uuid4().hex + '.tmp')
                temporary.write_bytes((body + '\n').encode('utf-8'))
                os.replace(temporary, target)
        stat = target.stat()
        return WorkspaceWikiPageRecord(
            workspace_id=workspace_id,
            slug=safe,
            title=self._extract_wiki_title(body, title or safe),
            content=body,
            revision=revision,
            char_count=len(body),
            updated_at=datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc),
        )

    def delete_wiki_page(self, workspace_id: str, owner_id: str, slug: str) -> bool:
        self.require_workspace(workspace_id, owner_id)
        safe = self._sanitize_slug(slug)
        wdir = self._wiki_dir(workspace_id).resolve()
        target = (wdir / f"{safe}.md").resolve()
        if not target.is_relative_to(wdir) or not target.is_file():
            return False
        target.unlink()
        return True

    def render_wiki_prompt(self, workspace_id: str, *, max_chars: int = 2600) -> str:
        """渲染 L2 专题 Wiki 摘要，供 Agent 在钻取 L3 原始资料前优先读取。"""
        wdir = self.workspace_dir(workspace_id) / "wiki"
        if not wdir.is_dir():
            return ""
        files = sorted(p for p in wdir.glob("*.md") if p.is_file() and not p.is_symlink())
        if not files:
            return ""
        parts: list[str] = []
        used = 0
        # overview.md 优先展示正文，其余页面展示标题与导语
        files.sort(key=lambda p: (0 if p.stem == "overview" else 1, p.stem))
        for p in files[:6]:
            text = p.read_text(encoding="utf-8", errors="replace").strip()
            if not text:
                continue
            budget = min(1400 if p.stem == "overview" else 450, max_chars - used)
            if budget <= 120:
                break
            chunk = text[:budget] + ("..." if len(text) > budget else "")
            parts.append(f"### wiki/{p.name}\n{chunk}")
            used += len(chunk)
        return "\n\n".join(parts)

    def generate_or_update_wiki(
        self,
        workspace_id: str,
        owner_id: str,
        *,
        slug: str = "overview",
        topic: str = "",
        resource_ids: list[str] | None = None,
        llm=None,
        draft_only: bool = False,
    ) -> WorkspaceWikiPageRecord:
        """用户手动触发：基于 L1 catalog.jsonl 与 L3 资料摘要生成或增量更新 L2 专题 Wiki。"""
        base_revision = ''
        def publish(workspace_id, owner_id, slug, content, *, title=None):
            if not draft_only:
                return self.save_wiki_page(workspace_id, owner_id, slug, content, title=title, expected_revision=base_revision)
            return WorkspaceWikiPageRecord(workspace_id=workspace_id, slug=slug, title=title or slug, content=content, char_count=len(content), revision=base_revision, is_draft=True)

        ws = self.require_workspace(workspace_id, owner_id)
        safe = self._sanitize_slug(slug)
        resources = self.store.list_resources(workspace_id)
        if resource_ids:
            allowed = set(resource_ids)
            resources = [r for r in resources if r.id in allowed]

        catalog_text = self.render_catalog_prompt(workspace_id, resource_ids=resource_ids, max_chars=4500)
        snippets: list[str] = []
        for res in resources[:8]:
            rev_dir = self.resource_dir(workspace_id, res.id, res.current_revision)
            for fname in ("research-report.md", "repo-wiki.md", "check-report.md", "report.md", "compare.md", "digest.md", "README.md"):
                cand = rev_dir / "files" / fname
                if cand.is_file():
                    txt = _decode_text(cand.read_bytes())[:1200].strip()
                    if txt:
                        snippets.append(f"[{res.id}] {res.title} ({fname}):\n{txt}")
                        break

        existing = ""
        existing_path = self._wiki_dir(workspace_id) / f"{safe}.md"
        if existing_path.is_file():
            base_revision = _sha256_bytes(existing_path.read_bytes())
            existing = existing_path.read_text(encoding="utf-8", errors="replace")[:2500]

        llm_ready = llm is not None and getattr(llm, "available", lambda: False)()
        if llm_ready and resources:
            try:
                prompt = (
                    f"请为工作空间「{ws.name}」撰写/增量更新 L2 专题知识 Wiki（`wiki/{safe}.md`，中文 Markdown）。\n"
                    f"专题聚焦：{topic or '工作空间全部已导入资料综合概览'}\n"
                    "要求结构清晰、易于理解，包含：\n"
                    "1. 专题一页概览（核心脉络与结论）\n"
                    "2. 核心概念与关键指标/发现对照\n"
                    "3. 各来源资产速查表（标明 resource_id 与关键文件）\n"
                    "4. 待补充的信息缺口与后续建议\n"
                    "严禁编造资料中未出现的数据。\n\n"
                    f"### L1 catalog.jsonl\n{catalog_text}\n\n"
                    + (f"### L3 关键报告节选\n" + "\n\n---\n\n".join(snippets) + "\n\n" if snippets else "")
                    + (f"### 现有 Wiki 内容（请保留有效人工编辑并增量融合）\n{existing}\n" if existing else "")
                )
                if hasattr(llm, "chat_with_tools"):
                    res_llm = llm.chat_with_tools(
                        [
                            {"role": "system", "content": "你是 BoxPilot 知识空间 Wiki 整理助手，基于真实证据维护清晰可读的 Markdown 专题文档。"},
                            {"role": "user", "content": prompt},
                        ],
                        tools=None,
                        max_tokens=1800,
                    )
                else:
                    res_llm = llm.chat(
                        [
                            {"role": "system", "content": "你是 BoxPilot 知识空间 Wiki 整理助手，基于真实证据维护清晰可读的 Markdown 专题文档。"},
                            {"role": "user", "content": prompt},
                        ],
                        max_tokens=1800,
                    )
                if (res_llm.text or "").strip():
                    return publish(workspace_id, owner_id, safe, res_llm.text.strip())
            except Exception:  # noqa: BLE001
                pass

        # 确定性兜底：无 LLM 或资料为空时直接生成清晰的专题资产概览 Markdown
        title = topic.strip() or f"{ws.name} · 专题知识概览"
        lines = [
            f"# {title}",
            "",
            f"> 生成时间：{_now_iso()} | 覆盖资料数：{len(resources)} 份（确定性自动汇总，可直接编辑）",
            "",
            "## 一、已纳入资料资产索引（L1 → L3）",
            "",
        ]
        if not resources:
            lines.append("- 当前工作空间尚未导入资料；请上传 PDF/CSV/Markdown 或从任务详情点击「转入云端工作空间」。")
        else:
            lines.append("| 资源 ID | 类型 | 标题 | 定位摘要 | 核心文件 |")
            lines.append("|---|---|---|---|---|")
            for res in resources:
                fnames = "、".join(f.path for f in res.files[:4]) or "无"
                brief = (res.brief or "").replace("|", " ").replace("\n", " ")[:90]
                lines.append(f"| `{res.id}` | `{res.kind}` | {res.title} | {brief} | {fnames} |")
        if snippets:
            lines += ["", "## 二、关键报告摘要摘录", ""]
            for sn in snippets[:5]:
                first_line, _, rest = sn.partition("\n")
                lines.append(f"### {first_line}")
                lines.append(rest[:400].strip())
                lines.append("")
        return publish(workspace_id, owner_id, safe, "\n".join(lines), title=title)
