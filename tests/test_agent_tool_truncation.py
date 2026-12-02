"""文件职责：验证工具调用参数被 max_tokens 截断时的显式反馈与非重复拦截恢复机制。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from backend.llm import ChatResult, LLMClient, ToolCall
from backend.main import create_app
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore


class _TruncatingFakeLLM:
    model = "fake-reasoning-model"

    def __init__(self) -> None:
        self.seen_max_tokens: list[int | None] = []
        self.calls = 0

    def available(self) -> bool:
        return True

    def chat_with_tools(self, messages, *, tools=None, max_tokens=None, **_kwargs) -> ChatResult:
        self.seen_max_tokens.append(max_tokens)
        self.calls += 1
        if self.calls in (1, 2):
            return ChatResult(
                text="",
                model=self.model,
                usage={"prompt_tokens": 100, "completion_tokens": 200, "total_tokens": 300},
                tool_calls=[
                    ToolCall(
                        id=f"tc_{self.calls}",
                        name="exec_python",
                        arguments={},
                        raw_arguments='{"code": "import csv\\n# truncated...',
                        parse_error="工具调用参数因模型输出长度上限被截断，JSON 不完整。",
                    )
                ],
            )
        if self.calls == 3:
            return ChatResult(
                text="",
                model=self.model,
                usage={"prompt_tokens": 120, "completion_tokens": 80, "total_tokens": 200},
                tool_calls=[
                    ToolCall(
                        id="tc_3",
                        name="exec_python",
                        arguments={"code": "print('OK_ROWS=2')"},
                        raw_arguments='{"code": "print(\'OK_ROWS=2\')"}',
                    )
                ],
            )
        return ChatResult(
            text="已完成统计：OK_ROWS=2。",
            model=self.model,
            usage={"prompt_tokens": 150, "completion_tokens": 40, "total_tokens": 190},
        )


class AgentToolTruncationTest(unittest.TestCase):
    def test_llm_marks_truncated_tool_arguments_with_parse_error(self) -> None:
        def transport(_path, _payload, _timeout):
            return {
                "model": "kimi-k3.1-pro",
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "type": "function",
                                    "function": {
                                        "name": "exec_python",
                                        "arguments": '{"code": "import csv\\nprint(1)',
                                    },
                                }
                            ],
                        },
                    }
                ],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2000, "total_tokens": 2010},
            }

        client = LLMClient(api_key="test-key", model="kimi-k3.1-pro", transport=transport)
        result = client.chat_with_tools([{"role": "user", "content": "hi"}], tools=[])
        self.assertEqual(len(result.tool_calls), 1)
        self.assertEqual(result.tool_calls[0].arguments, {})
        self.assertIsNotNone(result.tool_calls[0].parse_error)
        self.assertIn("截断", result.tool_calls[0].parse_error or "")

    def test_truncated_tool_call_is_not_duplicate_blocked_and_uses_larger_max_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "boxpilot.db"
            app = create_app(
                task_store=SQLiteTaskStore(db_path),
                artifact_store=ArtifactStore(root / "artifacts"),
                auth_required=False,
            )
            with TestClient(app):
                llm = _TruncatingFakeLLM()
                app.state.agent_service.strong_llm = llm
                app.state.agent_service.fast_llm = llm
                ws = app.state.workspace_service.create_workspace("u1", "CSV 测试")
                run = app.state.agent_service.run_sync(ws.id, "u1", "分析数据")

            self.assertEqual(run.status, "succeeded")
            self.assertIn("OK_ROWS=2", run.answer)
            self.assertGreaterEqual(llm.seen_max_tokens[0] or 0, 8192)
            tool_results = [e.payload for e in run.events if e.event_type == "tool_result"]
            self.assertEqual(len(tool_results), 3)
            self.assertIn("TOOL_ARGS_TRUNCATED", tool_results[0]["preview"])
            self.assertIn("TOOL_ARGS_TRUNCATED", tool_results[1]["preview"])
            self.assertNotIn("duplicate_blocked", tool_results[1]["preview"])
            self.assertTrue(tool_results[2]["ok"])

    def test_csv_card_delivers_report_and_echarts_deterministically(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "boxpilot.db"
            app = create_app(
                task_store=SQLiteTaskStore(db_path),
                artifact_store=ArtifactStore(root / "artifacts"),
                auth_required=False,
            )
            with TestClient(app) as client:
                draft = client.post(
                    "/work-drafts",
                    json={"capability": "CSV_ANALYSIS", "workflows": [], "filenames": ["sales.csv"]},
                )
                self.assertEqual(draft.status_code, 201)
                draft_data = draft.json()
                self.assertLess(len(draft_data["prompt"]), 40)

                ws_resp = client.post("/workspaces", json={"name": "销售分析"})
                self.assertEqual(ws_resp.status_code, 201)
                ws = ws_resp.json()
                owner_id = ws["owner_id"]
                csv_bytes = (
                    "门店,品类,实付金额_元\n"
                    "东湖店,饮料,120.5\n"
                    "西湖店,饮料,95.0\n"
                    "东湖店,日百,210.0\n"
                    "西湖店,日百,180.0\n"
                ).encode("utf-8")
                app.state.workspace_service.upload_file(ws["id"], owner_id, "sales.csv", csv_bytes)
                run = app.state.agent_service.run_sync(
                    ws["id"],
                    owner_id,
                    draft_data["prompt"],
                    delivery_mode="report",
                    draft_id=draft_data["draft_id"],
                )
                self.assertEqual(run.status, "succeeded")
                filenames = {a.filename for a in run.artifacts}
                self.assertEqual(filenames, {"report.md", "summary.json"})

    def test_exec_python_supports_flat_source_path_and_utf8_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            db_path = root / "boxpilot.db"
            app = create_app(
                task_store=SQLiteTaskStore(db_path),
                artifact_store=ArtifactStore(root / "artifacts"),
                auth_required=False,
            )
            with TestClient(app):
                ws = app.state.workspace_service.create_workspace("u1", "路径测试")
                app.state.workspace_service.upload_file(ws.id, "u1", "normal.csv", "a,b\n1,2\n".encode("utf-8"))
                from backend.agent.tools import ToolRunContext

                ctx = ToolRunContext(workspace_id=ws.id, run_id="run_flat_test", owner_id="u1")
                res = app.state.agent_service.tools.execute(
                    "exec_python",
                    {
                        "code": (
                            "import os\n"
                            "p = os.path.join(os.environ['WORKSPACE_SOURCES'], 'normal.csv')\n"
                            "print('✅', len(open(p, encoding='utf-8').readlines()))\n"
                        )
                    },
                    ctx,
                )
                self.assertTrue(res["ok"])
                self.assertEqual(res["data"]["exit_code"], 0)
                self.assertIn("2", res["data"]["stdout"])
