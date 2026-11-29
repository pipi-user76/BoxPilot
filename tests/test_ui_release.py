"""静态资源版本与跨系统确定性回归。"""

import importlib.util
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.db import InMemoryTaskStore
from backend.main import create_app
from tests.support import make_temp_dir, remove_temp_dir


class UIReleaseTests(unittest.TestCase):
    def test_cache_policy_and_manifest_header(self):
        client = TestClient(
            create_app(task_store=InMemoryTaskStore(), auth_required=False)
        )
        manifest = client.get("/ui/version.json")
        self.assertEqual(manifest.status_code, 200)
        version = manifest.json()["version"]
        for path in ("task_list.html", "kb.html", "layout.js", "layout.css"):
            r = client.get("/ui/" + path)
            self.assertEqual(r.headers["X-BoxPilot-UI-Version"], version)
            self.assertIn("no-store", r.headers["cache-control"])

    def test_windows_linux_and_repeat_generation_match(self):
        spec = importlib.util.spec_from_file_location(
            "version_frontend",
            Path(__file__).resolve().parents[1] / "scripts/version_frontend.py",
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        root = make_temp_dir()
        module.ROOT = root
        try:
            (root / "layout.js").write_bytes(b"const x=1;\r\nconst y=2;\r\n")
            (root / "task.html").write_text(
                '<script src="layout.js?v=old"></script>', encoding="utf8"
            )
            first = module.generate()
            html = (root / "task.html").read_bytes()
            (root / "layout.js").write_bytes(b"const x=1;\nconst y=2;\n")
            self.assertEqual(module.generate(), first)
            self.assertEqual((root / "task.html").read_bytes(), html)
            self.assertEqual(module.generate(), first)
        finally:
            remove_temp_dir(root)
