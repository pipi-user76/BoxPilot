"""沙箱底层缓存重试、LLM 无缝去重续写与连接复用、Wiki 反文件名堆积专项单元测试。"""

from __future__ import annotations

import json
import unittest
from unittest.mock import MagicMock

import httpx

from backend.agent.graphs.repo_wiki_graph import (
    _collapse_filename_pileups,
    _compact_repo_map_prompt,
)
from backend.llm import LLMClient, _is_truncated_finish, _stitch_continuation
from backend.sandbox_client import SandboxAdapter


class SandboxLlmWikiHardeningTests(unittest.TestCase):
    def test_sandbox_caches_task_workspace_and_recovers_if_missing(self) -> None:
        adapter = SandboxAdapter(base_url="http://127.0.0.1:8080")
        calls: list[str] = []

        def fake_exec_raw(command: str, exec_dir: str, timeout_s=None, check_exit=True):
            calls.append(command)
            if command == "echo missing-dir" and len(calls) == 4:
                return {"success": False, "data": None, "error": {"code": "COMMAND_FAILED", "message": "chdir: no such file or directory"}}
            return {"success": True, "data": {"output": "ok", "exit_code": 0, "status": "completed"}, "error": None}

        adapter._exec_raw = fake_exec_raw  # type: ignore[method-assign]

        # 连续 2 次 exec_shell 应只做 1 次 mkdir -p
        r1 = adapter.exec_shell("echo 1", "task-cache-1")
        r2 = adapter.exec_shell("echo 2", "task-cache-1")
        self.assertTrue(r1["success"] and r2["success"])
        mkdir_calls = [c for c in calls if "mkdir -p" in c]
        self.assertEqual(len(mkdir_calls), 1)

        # 若容器重启导致目录丢失，应自动清缓存重建并重试成功
        r3 = adapter.exec_shell("echo missing-dir", "task-cache-1")
        self.assertTrue(r3["success"])
        mkdir_calls_after = [c for c in calls if "mkdir -p" in c]
        self.assertEqual(len(mkdir_calls_after), 2)

    def test_sandbox_call_with_retry_recovers_transient_disconnect(self) -> None:
        adapter = SandboxAdapter(base_url="http://127.0.0.1:8080")
        attempts = [0]

        def flaky():
            attempts[0] += 1
            if attempts[0] == 1:
                raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
            return "recovered"

        self.assertEqual(adapter._call_with_retry(flaky), "recovered")
        self.assertEqual(attempts[0], 2)

    def test_llm_stitch_continuation_deduplicates_overlap_and_handles_max_tokens(self) -> None:
        self.assertTrue(_is_truncated_finish("length"))
        self.assertTrue(_is_truncated_finish("MAX_TOKENS"))
        self.assertFalse(_is_truncated_finish("stop"))

        stitched = _stitch_continuation(
            "核心结论是：通过分阶段缓存可将耗时降低",
            "可将耗时降低至 30 秒以内。",
        )
        self.assertEqual(stitched, "核心结论是：通过分阶段缓存可将耗时降低至 30 秒以内。")

        stitched_heading = _stitch_continuation("第一段完成。", "## 二、详细方案")
        self.assertEqual(stitched_heading, "第一段完成。\n## 二、详细方案")

        seq = iter([
            {
                "model": "stub",
                "choices": [{"message": {"content": "前文分析到核心配置项 AGENT_LLM"}, "finish_reason": "max_tokens"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30},
            },
            {
                "model": "stub",
                "choices": [{"message": {"content": "核心配置项 AGENT_LLM_MODEL 与完整总结。"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 15, "total_tokens": 45},
            },
        ])
        client = LLMClient(api_key="test-key", model="stub", transport=lambda _p, _pl, _t: next(seq))
        res = client.chat_complete([{"role": "user", "content": "hi"}], max_tokens=200)
        self.assertEqual(res.text, "前文分析到核心配置项 AGENT_LLM_MODEL 与完整总结。")
        self.assertEqual(res.finish_reason, "stop")

    def test_llm_fallback_client_reuses_http_pool(self) -> None:
        client = LLMClient(api_key="test-key", model="primary")
        fb1 = client._get_fallback_client("backup-model")
        fb2 = client._get_fallback_client("backup-model")
        self.assertIs(fb1, fb2)
        self.assertIs(fb1._http_client, client._http_client)

    def test_wiki_compact_map_and_anti_filename_pileup(self) -> None:
        repo_map = {
            "total_files": 60,
            "languages": {"Python": 40, "TypeScript": 20},
            "top_directories": {"backend": 30, "frontend-src": 20},
            "entrypoints": ["backend/main.py"],
            "route_files": [f"backend/routes_{i}.py" for i in range(10)],
            "core_files": [f"backend/core_{i}.py" for i in range(12)],
            "directory_tree": [f"├── backend/file_{i}.py" for i in range(50)],
            "files": [{"path": "backend/main.py", "lines": 300, "summary": "应用入口"}],
        }
        compact = json.loads(_compact_repo_map_prompt(repo_map))
        self.assertNotIn("directory_tree", compact)
        self.assertIn("directory_layers", compact)
        self.assertLessEqual(len(compact["route_samples"]), 4)
        self.assertEqual(compact["route_total_count"], 10)

        noisy_md = (
            "# 项目架构导读\n\n"
            "```text\n"
            "├── backend/a.py\n├── backend/b.py\n├── backend/c.py\n├── backend/d.py\n"
            "├── backend/e.py\n├── backend/f.py\n├── backend/g.py\n└── backend/h.py\n"
            "```\n\n"
            "涉及文件：`a.py`、`b.py`、`c.py`、`d.py`、`e.py`、`f.py`。\n\n"
            "- `backend/r1.py`\n- `backend/r2.py`\n- `backend/r3.py`\n"
            "- `backend/r4.py`\n- `backend/r5.py`\n- `backend/r6.py`\n- `backend/r7.py`\n"
        )
        cleaned = _collapse_filename_pileups(noisy_md)
        self.assertNotIn("├── backend/h.py", cleaned)
        self.assertIn("完整目录树已省略", cleaned)
        self.assertIn("`a.py`、`b.py`、`c.py` 等 6 个模块", cleaned)
        self.assertIn("其余 4 个同类文件已折叠", cleaned)


if __name__ == "__main__":
    unittest.main()
