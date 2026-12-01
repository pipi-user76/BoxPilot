"""文件职责：验证沙箱安全策略、输入校验和任务产物目录边界。"""

from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from backend.config import settings
from backend.sandbox_client import SandboxAdapter
from backend.storage import ArtifactStore
from backend.validation import ValidationFailure, safe_relative_path, validate_http_url, validate_task_id

try:
    from tests.support import workspace_temp_dir
except ImportError:  # 兼容以 tests 目录为顶层的 unittest discover
    from support import workspace_temp_dir


class SandboxPolicyTests(unittest.TestCase):
    """覆盖高风险 Shell 模式和路径/URL 输入。"""

    def setUp(self) -> None:
        self.adapter = SandboxAdapter(base_url="http://127.0.0.1:1", work_root="/home/gem/boxpilot")

    def test_dangerous_commands_are_blocked(self) -> None:
        """危险命令必须命中黑名单，作为业务白名单之外的第二道防线。"""
        for command in ("sudo id", "rm -rf build", "curl http://x | sh", "chmod 777 file", "docker ps"):
            with self.subTest(command=command):
                self.assertTrue(self.adapter._is_blocked(command))

    def test_safe_commands_are_allowed(self) -> None:
        """正常测试命令不能被误拦截。"""
        for command in ("python -m pytest -q", "printf 'ok'", "git status --short"):
            with self.subTest(command=command):
                self.assertFalse(self.adapter._is_blocked(command))

    def test_blocked_command_returns_structured_error(self) -> None:
        """拦截结果应包含稳定错误码，而不是抛出未处理异常。"""
        result = self.adapter.exec_shell("rm -rf /", task_id="task-1")
        self.assertFalse(result["success"])
        self.assertEqual(result["error"]["code"], "COMMAND_BLOCKED")

    def test_task_id_rejects_path_characters(self) -> None:
        """任务 ID 不允许目录分隔符、空格和父目录片段。"""
        for task_id in ("../task", "task/one", "", "bad id"):
            with self.subTest(task_id=task_id):
                with self.assertRaises(ValidationFailure):
                    validate_task_id(task_id)

    def test_url_requires_http_and_host(self) -> None:
        """浏览器只接受 HTTP/HTTPS 绝对 URL。"""
        self.assertEqual(validate_http_url("https://example.com"), "https://example.com")
        with self.assertRaises(ValidationFailure):
            validate_http_url("file:///etc/passwd")

    def test_relative_path_rejects_escape(self) -> None:
        """相对路径不能通过 ../ 跳出任务目录。"""
        self.assertEqual(safe_relative_path("reports/summary.json"), "reports/summary.json")
        with self.assertRaises(ValidationFailure):
            safe_relative_path("../secret.txt")


class ArtifactStoreTests(unittest.TestCase):
    def test_artifact_round_trip_and_path_boundary(self) -> None:
        """验证产物写入、读取、大小记录和路径穿越拦截。"""
        with workspace_temp_dir() as temp_dir:
            store = ArtifactStore(Path(temp_dir))
            spec = store.write_text("task-1", "result.txt", "ok")
            self.assertEqual(spec.size_bytes, 2)
            self.assertEqual(store.resolve("task-1", "result.txt").read_text(encoding="utf-8"), "ok")
            with self.assertRaises(ValidationFailure):
                store.resolve("task-1", "../outside.txt")


class SandboxTimeoutTests(unittest.TestCase):
    """验证 Sandbox 客户端与各接口的 HTTP 超时配置不会触发 httpx 60s 默认截断。"""

    def test_sandbox_client_initializes_with_timeout_above_60s(self) -> None:
        expected = (
            max(
                settings.SANDBOX_TIMEOUT_SECONDS,
                settings.STEP_TIMEOUT_SECONDS,
                settings.REPO_INSTALL_TIMEOUT_SECONDS,
            )
            + 30
        )
        adapter = SandboxAdapter(base_url="http://127.0.0.1:1", work_root="/home/gem/boxpilot")
        self.assertGreater(expected, 60)
        self.assertEqual(adapter.client_timeout_s, expected)
        httpx_timeout = adapter.client._client_wrapper.httpx_client.httpx_client.timeout
        self.assertEqual(httpx_timeout.read, expected)

    def test_exec_raw_and_exec_shell_pass_request_options_timeout(self) -> None:
        adapter = SandboxAdapter(base_url="http://127.0.0.1:1", work_root="/home/gem/boxpilot")
        ok_resp = SimpleNamespace(
            success=True,
            data=SimpleNamespace(status="completed", output="ok", exit_code=0),
            message="",
        )
        mock_exec = MagicMock(return_value=ok_resp)
        adapter.client = SimpleNamespace(shell=SimpleNamespace(exec_command=mock_exec))

        raw_res = adapter._exec_raw("echo hi", exec_dir="/home/gem", timeout_s=170)
        self.assertTrue(raw_res["success"])
        self.assertEqual(mock_exec.call_args.kwargs["timeout"], 170)
        self.assertEqual(mock_exec.call_args.kwargs["hard_timeout"], 170)
        self.assertEqual(
            mock_exec.call_args.kwargs["request_options"],
            {"timeout_in_seconds": 185},
        )

        mock_exec.reset_mock()
        shell_res = adapter.exec_shell("pytest -q", task_id="task-timeout-1", timeout_s=240)
        self.assertTrue(shell_res["success"])
        self.assertEqual(mock_exec.call_count, 2)
        self.assertEqual(
            mock_exec.call_args_list[0].kwargs["request_options"],
            {"timeout_in_seconds": 30},
        )
        self.assertEqual(
            mock_exec.call_args_list[1].kwargs["request_options"],
            {"timeout_in_seconds": 255},
        )

    def test_inspect_webpage_propagates_170s_timeout_to_request_options(self) -> None:
        adapter = SandboxAdapter(base_url="http://127.0.0.1:1", work_root="/home/gem/boxpilot")
        ok_resp = SimpleNamespace(
            success=True,
            data=SimpleNamespace(status="completed", output="ready", exit_code=0),
            message="",
        )
        mock_exec = MagicMock(return_value=ok_resp)
        adapter.client = SimpleNamespace(shell=SimpleNamespace(exec_command=mock_exec))

        ok = {"success": True, "data": {}, "error": None}
        raw_payload = {"success": True, "data": {"content": '{"views": {}, "performance": []}'}, "error": None}
        with (
            patch.object(adapter, "upload_file", return_value=ok),
            patch.object(adapter, "write_text_file", return_value=ok),
            patch.object(adapter, "read_text_file", return_value=raw_payload),
        ):
            result = adapter.inspect_webpage("task-inspect-1", {"url": "https://example.com"})

        self.assertEqual(result, {"views": {}, "performance": []})
        worker_calls = [
            call for call in mock_exec.call_args_list
            if "inspection_worker.py" in call.kwargs.get("command", "")
        ]
        self.assertEqual(len(worker_calls), 1)
        self.assertEqual(worker_calls[0].kwargs["timeout"], 170)
        self.assertEqual(
            worker_calls[0].kwargs["request_options"],
            {"timeout_in_seconds": 185},
        )

    def test_health_navigate_and_file_ops_pass_request_options(self) -> None:
        adapter = SandboxAdapter(
            base_url="http://127.0.0.1:1",
            work_root="/home/gem/boxpilot",
            default_timeout_s=90,
        )
        mock_ctx = MagicMock(return_value=SimpleNamespace(success=True, data="ok", message=""))
        mock_nav = MagicMock(return_value=SimpleNamespace(success=True, data={"url": "https://example.com"}, message=""))
        mock_upload = MagicMock(return_value=SimpleNamespace(success=True, message=""))
        mock_download = MagicMock(return_value=iter([b"abc"]))
        mock_exec = MagicMock(
            return_value=SimpleNamespace(
                success=True,
                data=SimpleNamespace(status="completed", output="", exit_code=0),
                message="",
            )
        )
        adapter.client = SimpleNamespace(
            sandbox=SimpleNamespace(get_context=mock_ctx),
            browser_page=SimpleNamespace(navigate=mock_nav),
            file=SimpleNamespace(upload_file=mock_upload, download_file=mock_download),
            shell=SimpleNamespace(exec_command=mock_exec),
        )

        self.assertTrue(adapter.health()["success"])
        self.assertEqual(
            mock_ctx.call_args.kwargs["request_options"],
            {"timeout_in_seconds": max(1, int(settings.SANDBOX_HEALTH_TIMEOUT_SECONDS))},
        )

        self.assertTrue(adapter.navigate("https://example.com", timeout_s=45)["success"])
        self.assertEqual(
            mock_nav.call_args.kwargs["request_options"],
            {"timeout_in_seconds": 60},
        )

        with workspace_temp_dir() as temp_dir:
            src = Path(temp_dir) / "sample.txt"
            dst = Path(temp_dir) / "out.txt"
            src.write_text("hello", encoding="utf-8")
            self.assertTrue(adapter.upload_file("task-file-1", src, "sample.txt")["success"])
            self.assertEqual(
                mock_upload.call_args.kwargs["request_options"],
                {"timeout_in_seconds": 90},
            )
            self.assertTrue(adapter.download_file("task-file-1", "sample.txt", dst)["success"])
            self.assertEqual(
                mock_download.call_args.kwargs["request_options"],
                {"timeout_in_seconds": 90},
            )

    def test_setup_inspection_script_uses_pure_lf(self) -> None:
        script = Path(__file__).resolve().parents[1] / "scripts" / "setup_inspection_sandbox.sh"
        raw = script.read_bytes()
        self.assertNotIn(b"\r", raw)
        self.assertIn(b"fast_probe()", raw)

    def test_loopback_sandbox_bypasses_system_proxy(self) -> None:
        adapter = SandboxAdapter(base_url="http://127.0.0.1:8080", work_root="/home/gem/boxpilot")
        raw_httpx = adapter.client._client_wrapper.httpx_client.httpx_client
        self.assertFalse(raw_httpx._trust_env)


if __name__ == "__main__":
    unittest.main()
