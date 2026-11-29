"""覆盖有记录无文件的部署故障、权限、完整打包与非破坏恢复。"""
import hashlib
from contextlib import closing
import io
import json
from pathlib import Path
import sqlite3
import unittest
from unittest.mock import patch
import zipfile

from fastapi.testclient import TestClient
from backend.db import InMemoryTaskStore
from backend.main import create_app
from backend.models import Artifact, TaskType, TaskStatus
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore
from scripts.audit_artifacts import audit
from tests.test_api import FakeSandbox
from tests.support import make_temp_dir, remove_temp_dir


class ArtifactDeploymentTests(unittest.TestCase):
    def setUp(self):
        self.temp = make_temp_dir()
        self.storage = ArtifactStore(self.temp / "artifacts")
        self.store = InMemoryTaskStore()
        self.task = self.store.create_task(TaskType.CSV_ANALYSIS, {})
        self.client = TestClient(create_app(task_store=self.store, artifact_store=self.storage,
                                           adapter=FakeSandbox(), auth_required=False))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        remove_temp_dir(self.temp)

    def register(self, filename, content=None, content_type="application/json"):
        if content is not None:
            self.storage.write_bytes(self.task.id, filename, content, content_type)
        return self.store.add_artifact(Artifact(task_id=self.task.id, filename=filename,
            relative_path=filename, content_type=content_type, size_bytes=len(content or b"{}")))

    def test_missing_file_explains_deployment_without_changing_api(self):
        a = self.register("summary.json")
        for endpoint in ("preview", "download"):
            response = self.client.get(f"/artifacts/{a.id}/{endpoint}")
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response.json()["detail"]["code"], "ARTIFACT_NOT_FOUND")
            self.assertEqual(response.json()["detail"]["reason"], "FILE_MISSING")
            self.assertIn("ARTIFACT_ROOT", response.json()["detail"]["message"])
            self.assertNotIn(str(self.temp), response.text)

    def test_available_json_markdown_image_preview_and_download(self):
        for name, content, mime, kind in [("summary.json", b'{"rows":99}', "application/json", "text"),
                ("report.md", "分析完成".encode(), "text/markdown", "text"),
                ("page.png", b"\x89PNG\r\n\x1a\n", "image/png", "image")]:
            a = self.register(name, content, mime)
            response = self.client.get(f"/artifacts/{a.id}/preview")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["kind"], kind)
            downloaded = self.client.get(response.json()["url"])
            self.assertEqual(downloaded.status_code, 200)
            self.assertEqual(downloaded.content, content)

    def test_permission_errors_return_actionable_response(self):
        a = self.register("summary.json", b"{}")
        with patch.object(Path, "open", side_effect=PermissionError("private/path")):
            for endpoint in ("preview", "download"):
                response = self.client.get(f"/artifacts/{a.id}/{endpoint}")
                self.assertEqual(response.status_code, 403)
                self.assertEqual(response.json()["detail"]["code"], "ARTIFACT_UNREADABLE")
                self.assertNotIn("private/path", response.text)

    def test_archive_never_silently_claims_completeness(self):
        self.register("summary.json", b"{}")
        self.register("report.md")
        response = self.client.get(f"/tasks/{self.task.id}/artifacts/archive")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["X-BoxPilot-Archive-Incomplete"], "true")
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            manifest = json.loads(archive.read("_unavailable-artifacts.json"))
            self.assertEqual(manifest["artifacts"][0]["filename"], "report.md")
            self.assertEqual(len(archive.namelist()), 2)

    def test_unknown_artifact_does_not_disclose_storage(self):
        response = self.client.get("/artifacts/nonexistent/preview")
        self.assertEqual(response.status_code, 404)
        self.assertNotIn("FILE_MISSING", response.text)


class ArtifactRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = make_temp_dir()
        self.database = self.temp / "records.db"
        self.root = self.temp / "live"
        self.source = self.temp / "backup"
        self.source.mkdir()
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("CREATE TABLE artifacts (id TEXT,task_id TEXT,relative_path TEXT,payload TEXT)")

    def tearDown(self):
        remove_temp_dir(self.temp)

    def register(self, filename="summary.json", size=2, task_id="historical-task"):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?)",
                       (filename, task_id, filename, json.dumps({"size_bytes": size})))
        path = self.source / task_id / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"{}")
        return path

    def test_readonly_then_restore_then_idempotent_without_database_changes(self):
        self.register()
        before = hashlib.sha256(self.database.read_bytes()).hexdigest()
        report = audit(self.database, self.root, [self.source])
        self.assertEqual(report["counts"], {"recoverable": 1})
        self.assertFalse(self.root.exists())
        report = audit(self.database, self.root, [self.source], apply=True)
        self.assertEqual(report["counts"], {"restored": 1})
        self.assertEqual((self.root / "historical-task/summary.json").read_bytes(), b"{}")
        self.assertEqual(audit(self.database, self.root, [self.source], apply=True)["counts"], {"ok": 1})
        self.assertEqual(hashlib.sha256(self.database.read_bytes()).hexdigest(), before)

    def test_existing_files_are_never_overwritten(self):
        self.register()
        path = self.root / "historical-task/summary.json"
        path.parent.mkdir(parents=True)
        path.write_bytes(b"existing-data")
        self.assertEqual(audit(self.database, self.root, [self.source], True)["counts"], {"size_mismatch": 1})
        self.assertEqual(path.read_bytes(), b"existing-data")

    def test_wrong_size_and_conflicting_sources_are_not_restored(self):
        source = self.register()
        source.write_bytes(b"incomplete")
        self.assertEqual(audit(self.database, self.root, [self.source], True)["counts"], {"missing": 1})
        source.write_bytes(b"{}")
        other = self.temp / "other/historical-task"
        other.mkdir(parents=True)
        (other / "summary.json").write_bytes(b"[]")
        self.assertEqual(audit(self.database, self.root, [self.source, other.parent], True)["counts"], {"source_conflict": 1})
        self.assertFalse(self.root.exists())

    def test_invalid_database_does_not_create_empty_database(self):
        missing = self.temp / "wrong.db"
        with self.assertRaises(sqlite3.OperationalError):
            audit(missing, self.root)
        self.assertFalse(missing.exists())

    def test_traversal_record_is_rejected(self):
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("INSERT INTO artifacts VALUES(?,?,?,?)", ("bad", "historical-task", "../private.txt", '{"size_bytes":2}'))
        self.assertEqual(audit(self.database, self.root, [self.source], True)["counts"], {"invalid_record": 1})

    def test_task_directory_symlink_cannot_read_another_task(self):
        self.register()
        actual = self.root / "other-task"
        actual.mkdir(parents=True)
        (actual / "summary.json").write_bytes(b"{}")
        try:
            (self.root / "historical-task").symlink_to(actual, target_is_directory=True)
        except OSError:
            self.skipTest("system cannot create symbolic links")
        with self.assertRaises(ValueError):
            ArtifactStore(self.root).resolve("historical-task", "summary.json")
        self.assertEqual(audit(self.database, self.root, [self.source], True)["counts"], {"invalid_record": 1})

    def test_real_persisted_task_recovers_on_same_preview_and_download_urls(self):
        database = self.temp / "real-app.db"
        store = SQLiteTaskStore(database)
        store.init_db()
        task = store.create_task(TaskType.CSV_ANALYSIS, {})
        store.finish_task(task.id, TaskStatus.SUCCESS, {"summary": {"rows": 99}}, None, None)
        content = b'{"rows":99}'
        source_file = self.source / task.id / "summary.json"
        source_file.parent.mkdir(parents=True)
        source_file.write_bytes(content)
        artifact = store.add_artifact(Artifact(task_id=task.id, filename="summary.json",
            relative_path="summary.json", content_type="application/json", size_bytes=len(content)))
        app = create_app(database_path=database, artifact_store=ArtifactStore(self.root),
                         adapter=FakeSandbox(), auth_required=False)
        with patch("backend.main.ChromaIndex", side_effect=RuntimeError("isolated test")), TestClient(app) as client:
            preview_url = f"/artifacts/{artifact.id}/preview"
            self.assertEqual(client.get(preview_url).status_code, 404)
            report = audit(database, self.root, [self.source], apply=True)
            self.assertEqual(report["counts"], {"restored": 1})
            preview = client.get(preview_url)
            self.assertEqual(preview.status_code, 200)
            self.assertEqual(json.loads(preview.json()["text"]), {"rows": 99})
            self.assertEqual(client.get(preview.json()["url"]).content, content)
            detail = client.get(f"/tasks/{task.id}").json()
            self.assertEqual(detail["id"], task.id)
            self.assertEqual(detail["artifacts"][0]["id"], artifact.id)
