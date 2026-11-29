"""沙箱内显式运行的真实 Chromium 回归；不加入默认无 Docker 测试。

将 inspection.py、inspection_worker.py 与本文件复制到容器同一目录，执行本文件。
DNS/浏览器解析仅在测试进程中替换，生产执行器不含内网放行选项。
"""

import json
import shutil
import socket
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from inspection import GOALS, evaluate, validate_config
from inspection_worker import run
from playwright.sync_api import BrowserType


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/start":
            self.send_response(302)
            self.send_header("Location", "/")
            self.end_headers()
            return
        status = (
            500
            if self.path == "/api/products"
            else 404
            if self.path == "/broken.png"
            else 200
        )
        self.send_response(status)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(
            b"""<title>Fixture</title><main><h1>Product list</h1><p>Controlled browser inspection fixture content.</p><img src="/broken.png"><div style="width:1800px">wide area</div></main><script>console.error('fixture console error');fetch('/api/products');setTimeout(()=>{throw new Error('fixture uncaught error')},30);</script>"""
        )

    def log_message(self, *args):
        pass


server = HTTPServer(("0.0.0.0", 80), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
original_launch = BrowserType.launch
original_dns = socket.getaddrinfo


def launch(self, **kwargs):
    kwargs["args"] = kwargs.get("args", []) + [
        "--host-resolver-rules=MAP inspection.test 127.0.0.1",
        "--no-proxy-server",
    ]
    return original_launch(self, **kwargs)


def dns(host, *args, **kwargs):
    return (
        [(2, 1, 6, "", ("93.184.216.34", 80))]
        if host == "inspection.test"
        else original_dns(host, *args, **kwargs)
    )


root = Path(tempfile.mkdtemp())
try:
    with (
        patch.object(BrowserType, "launch", launch),
        patch.object(socket, "getaddrinfo", dns),
    ):
        cfg = validate_config(
            {
                "checks": list(GOALS),
                "expected_title": "Fixture",
                "check_options": {
                    "expected_text": "Product list",
                    "selector": "main",
                    "critical_request": "/api/products",
                    "threshold_ms": 10000,
                    "samples": 3,
                    "observe_seconds": 1,
                    "wait_seconds": 3,
                    "forbidden_errors": "fixture uncaught",
                },
            }
        )
        cfg["url"] = "http://inspection.test/start"
        raw = run(cfg, str(root / "raw.json"))
        report = evaluate(cfg, raw, cfg["url"])
        states = {r["id"]: r["status"] for r in report["checks"]}
        assert states["navigation"] == "PASS", states
        assert states["content"] == "PASS", states
        assert states["images"] == "FAIL", states
        assert states["console"] == "FAIL", states
        assert states["network"] == "FAIL", states
        assert states["responsive"] == "WARN", states
        assert states["performance"] == "PASS", states
        assert states["title"] == "PASS", states
        assert len(raw["views"]["desktop"]["redirects"]) == 2, raw
        assert (root / "page.png").stat().st_size > 0 and (
            root / "mobile.png"
        ).stat().st_size > 0
        cfg = validate_config(
            {
                "checks": ["content"],
                "check_options": {
                    "expected_text": "missing sentinel",
                    "wait_seconds": 1,
                    "observe_seconds": 1,
                },
            }
        )
        cfg["url"] = "http://inspection.test/"
        missing = evaluate(cfg, run(cfg, str(root / "raw2.json")), cfg["url"])
        assert missing["overall"] == "FAIL", missing
        print(
            json.dumps(
                {
                    "real_chromium_checks": states,
                    "missing_content": missing["overall"],
                    "screenshots": "desktop+mobile",
                    "redirects": 2,
                    "samples": 3,
                },
                ensure_ascii=False,
            )
        )
finally:
    server.shutdown()
    shutil.rmtree(root)
