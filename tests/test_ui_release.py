"""静态资源版本与跨系统确定性回归。"""

import importlib.util
import hashlib
import json
import re
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.db import InMemoryTaskStore
from backend.main import create_app
from tests.support import make_temp_dir, remove_temp_dir


class UIReleaseTests(unittest.TestCase):
    def test_committed_manifest_and_html_match_current_assets(self):
        root = Path(__file__).resolve().parents[1] / "frontend" / "dist"
        manifest = json.loads((root / "version.json").read_text(encoding="utf8"))
        assets = {
            str(p.relative_to(root)).replace("\\", "/"): hashlib.sha256(
                p.read_text(encoding="utf8").encode("utf8")
            ).hexdigest()
            for p in root.rglob("*") if p.suffix in {".js", ".css"}
        }
        self.assertEqual(manifest["assets"], assets, "修改前端后请执行 scripts/version_frontend.py")
        version = hashlib.sha256(json.dumps(assets, sort_keys=True).encode()).hexdigest()[:16]
        self.assertEqual(manifest["version"], version)
        for page in root.glob("*.html"):
            for url in re.findall(r'(?:src|href)=["\']([^"\']+)["\']', page.read_text(encoding="utf8")):
                name, _, query = url.partition("?")
                if name in assets:
                    self.assertEqual(query, "v=" + assets[name][:16], (page.name, name))

    def test_cache_policy_and_manifest_header(self):
        client = TestClient(
            create_app(task_store=InMemoryTaskStore(), auth_required=False)
        )
        manifest = client.get("/ui/version.json")
        self.assertEqual(manifest.status_code, 200)
        body = manifest.json()
        version = body["version"]
        sample_assets = list(body["assets"].keys())[:2]
        for path in ("task_list.html", "kb.html", *sample_assets):
            r = client.get("/ui/" + path)
            self.assertEqual(r.status_code, 200, path)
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
