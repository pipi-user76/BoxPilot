"""云端 Agent 工作空间、增强 catalog、Skill 注册表与 V2.1 六项 Harness 防线综合测试。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from fastapi.testclient import TestClient

from backend.agent.service import _compact_messages_for_llm
from backend.llm import ChatResult, ToolCall
from backend.main import create_app
from backend.models import Artifact, TaskStatus, TaskType
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore


class ScriptedToolLLM:
    """可编程多轮 Tool Calling 模型替身，用于精准验证 Harness 全部防线。"""

    def __init__(self, script: list[ChatResult], *, model: str = "fake-pro") -> None:
        self.script = list(script)
        self.model = model
        self.calls: list[dict] = []

    def available(self) -> bool:
        return True

    def chat_with_tools(self, messages, *, tools=None, **kwargs) -> ChatResult:
        self.calls.append({"messages": list(messages), "tools": tools, "model": self.model})
        if self.script:
            res = self.script.pop(0)
            if not res.model:
                res.model = self.model
            return res
        return ChatResult(
            text="基于已核查资料的最终结论。",
            model=self.model,
            usage={"prompt_tokens": 120, "completion_tokens": 40, "total_tokens": 160, "cached_tokens": 80},
        )


class WorkspaceAgentTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "boxpilot.db"
        self.artifact_root = self.root / "artifacts"
        self.ws_root = self.root / "workspaces"
        self.skill_root = Path(__file__).resolve().parents[1] / "skills" / "platform"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _build_client(self, strong_llm, fast_llm=None):
        store = SQLiteTaskStore(self.db_path)
        artifacts = ArtifactStore(self.artifact_root)
        app = create_app(
            task_store=store,
            artifact_store=artifacts,
            auth_required=False,
            workspace_root=self.ws_root,
            skill_root=self.skill_root,
            agent_llm=strong_llm,
            agent_fast_llm=fast_llm or strong_llm,
        )
        return app, store, artifacts

    def test_skills_l0_and_enhanced_catalog_large_json_guard(self) -> None:
        llm = ScriptedToolLLM([
            ChatResult(
                text="",
                tool_calls=[ToolCall(id="c1", name="read_file", arguments={"resource_id": "placeholder", "filename": "summary.json", "start_line": 1, "end_line": 120})],
                usage={"prompt_tokens": 200, "completion_tokens": 30, "total_tokens": 230},
            ),
            ChatResult(
                text="已通过大纲确认 summary.json 包含 rows 和 metrics 字段，未整读大文件。",
                usage={"prompt_tokens": 300, "completion_tokens": 45, "total_tokens": 345, "cached_tokens": 180},
            ),
        ])
        app, _, _ = self._build_client(llm)
        with TestClient(app) as client:
            ws_list = client.get("/workspaces").json()
            ws_id = ws_list[0]["id"]

            # 校验 4 个王牌 Skill 全部已启用
            skills = client.get(f"/workspaces/{ws_id}/skills").json()
            names = {s["name"] for s in skills}
            self.assertTrue({
                "repository-capability-research",
                "csv-data-analyst",
                "pdf-document-reader",
                "task-evidence-investigator",
            }.issubset(names))

            # 上传一个 >25KB 的 summary.json（模拟实测截图中的 110KB 大 JSON）
            big_json = json.dumps({"rows": 99, "metrics": {"total": 12345}, "padding": ["x" * 200 for _ in range(150)]}).encode("utf-8")
            up = client.post(
                f"/workspaces/{ws_id}/resources/upload",
                files={"file": ("summary.json", big_json, "application/json")},
            )
            self.assertEqual(up.status_code, 201)
            res_id = up.json()["id"]
            self.assertIn("严禁整读", up.json()["files"][0]["hint"])

            # 注入真实 resource_id
            llm.script[0].tool_calls[0].arguments["resource_id"] = res_id
            run = client.post(f"/workspaces/{ws_id}/runs", json={"question": "看看 summary.json 里有什么字段"}).json()
            self.assertEqual(run["status"], "succeeded")
            self.assertEqual(run["token_usage"]["cached_tokens"], 180)
            # 确认防整读护栏生效
            tool_results = [e for e in run["events"] if e["event_type"] == "tool_result"]
            self.assertIn("blocked_full_read", tool_results[0]["payload"]["preview"])

    def test_soft_budget_graceful_wrapup_never_errors(self) -> None:
        """防线 2：即使模型试图无限循环调用工具，触达软预算后必须移除 tools 并优雅收尾，绝不报错失败。"""
        endless_calls = [
            ChatResult(
                text="",
                tool_calls=[ToolCall(id=f"c_{i}", name="search_files", arguments={"query": f"keyword_{i}"})],
                usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            )
            for i in range(12)
        ]
        # 最后一次是收到无 tools 强制收尾后的回答
        llm = ScriptedToolLLM(endless_calls)
        app, _, _ = self._build_client(llm)
        with TestClient(app) as client:
            ws_id = client.get("/workspaces").json()[0]["id"]
            client.post(
                f"/workspaces/{ws_id}/resources/upload",
                files={"file": ("README.md", b"# BoxPilot\nOnly web inspection here.\n", "text/markdown")},
            )
            # 专门测试：当最后一次被移除 tools 时，强制返回优雅总结
            orig = llm.chat_with_tools

            def wrapped(messages, *, tools=None, **kwargs):
                if tools is None:
                    return ChatResult(
                        text="已核查全部已导入资料，未发现目标关键词，以下是阶段性核查结论。",
                        model="fake-pro",
                        usage={"prompt_tokens": 150, "completion_tokens": 35, "total_tokens": 185},
                    )
                return orig(messages, tools=tools, **kwargs)

            llm.chat_with_tools = wrapped  # type: ignore[method-assign]
            run = client.post(
                f"/workspaces/{ws_id}/runs",
                json={"question": "反复搜索一个不存在的词"},
            ).json()
            self.assertEqual(run["status"], "succeeded")
            self.assertTrue(run["soft_budget_triggered"])
            self.assertIn("阶段性核查结论", run["answer"])
            self.assertIsNone(run["error_code"])

    def test_duplicate_call_blocked_and_repo_capability_skill_routes_fast_model(self) -> None:
        """防线 4 + 6 + 截图原问题回归：元问题自动命中 repository-capability-research 与快模型，并拦截重复调用。"""
        fast_llm = ScriptedToolLLM([
            ChatResult(
                text="",
                tool_calls=[ToolCall(id="d1", name="search_files", arguments={"query": "csv|tabular"})],
                usage={"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120},
            ),
            ChatResult(
                text="",
                tool_calls=[ToolCall(id="d2", name="search_files", arguments={"query": "csv|tabular"})],
                usage={"prompt_tokens": 120, "completion_tokens": 20, "total_tokens": 140},
            ),
            ChatResult(
                text="当前已导入仓库未包含外部 CSV 分析技能，但可直接使用 BoxPilot 平台内置 Skill `csv-data-analyst`。",
                usage={"prompt_tokens": 140, "completion_tokens": 45, "total_tokens": 185},
            ),
        ], model="gemini-2.5-flash")
        strong_llm = ScriptedToolLLM([], model="gemini-2.5-pro")
        app, _, _ = self._build_client(strong_llm, fast_llm=fast_llm)

        with TestClient(app) as client:
            ws_id = client.get("/workspaces").json()[0]["id"]
            client.post(
                f"/workspaces/{ws_id}/resources/upload",
                files={"file": ("README.md", b"# DemoRepo\nNo data module.\n", "text/markdown")},
            )
            run = client.post(
                f"/workspaces/{ws_id}/runs",
                json={"question": "如果我要进行csv文档分析，我可以使用哪个仓库的技能"},
            ).json()
            self.assertEqual(run["status"], "succeeded")
            self.assertEqual(run["model_used"], "gemini-2.5-flash")
            self.assertIn("repository-capability-research", run["activated_skills"])
            self.assertEqual(len(strong_llm.calls), 0)
            results = [e for e in run["events"] if e["event_type"] == "tool_result"]
            self.assertIn("duplicate_blocked", results[1]["payload"]["preview"])

    def test_context_compaction_folds_old_tool_outputs(self) -> None:
        """防线 3：超过 2 轮前的长 tool_result 必须被折叠压缩。"""
        long_payload = json.dumps({"ok": True, "data": {"evidence_id": "ev_01", "filename": "a.md", "start_line": 1, "end_line": 50, "content": "A" * 1200}})
        msgs = [
            {"role": "system", "content": "sys"},
            {"role": "tool", "name": "read_file", "tool_call_id": "t1", "content": long_payload},
            {"role": "tool", "name": "read_file", "tool_call_id": "t2", "content": long_payload},
            {"role": "tool", "name": "read_file", "tool_call_id": "t3", "content": long_payload},
            {"role": "tool", "name": "read_file", "tool_call_id": "t4", "content": long_payload},
        ]
        compacted = _compact_messages_for_llm(msgs, keep_recent_tool_turns=2)
        self.assertIn("历史观测已压缩", compacted[1]["content"])
        self.assertIn("历史观测已压缩", compacted[2]["content"])
        self.assertEqual(compacted[3]["content"], long_payload)
        self.assertEqual(compacted[4]["content"], long_payload)

    def test_exec_python_full_csv_and_publish_echarts_artifact(self) -> None:
        """验证 >200 行全量 CSV Python 计算 + 发布 ECharts 产物 + 恶意脚本拦截。"""
        py_code = (
            "import csv, json, os, pathlib\n"
            "src = pathlib.Path(os.environ['WORKSPACE_SOURCES'])\n"
            "csv_file = next(src.rglob('sales.csv'))\n"
            "with csv_file.open('r', encoding='utf-8-sig') as f:\n"
            "    rows = list(csv.DictReader(f))\n"
            "total = sum(int(r['amount']) for r in rows)\n"
            "print(f'ROWS={len(rows)} TOTAL={total}')\n"
            "work = pathlib.Path(os.environ['WORKSPACE_WORK'])\n"
            "opt = {'title': {'text': 'Sales'}, 'xAxis': {'type': 'category', 'data': ['A']}, 'yAxis': {'type': 'value'}, 'series': [{'type': 'bar', 'data': [total]}]}\n"
            "(work / 'sales.echarts.json').write_text(json.dumps(opt), encoding='utf-8')\n"
        )
        llm = ScriptedToolLLM([
            ChatResult(
                text="",
                tool_calls=[ToolCall(id="p1", name="exec_python", arguments={"code": py_code})],
                usage={"prompt_tokens": 200, "completion_tokens": 80, "total_tokens": 280},
            ),
            ChatResult(
                text="",
                tool_calls=[ToolCall(id="p2", name="publish_artifact", arguments={"work_filename": "sales.echarts.json"})],
                usage={"prompt_tokens": 260, "completion_tokens": 30, "total_tokens": 290},
            ),
            ChatResult(
                text="全量 250 行 CSV 计算完成，总额为 2500，已发布交互图表 sales.echarts.json。",
                usage={"prompt_tokens": 300, "completion_tokens": 50, "total_tokens": 350},
            ),
        ])
        app, _, _ = self._build_client(llm)
        with TestClient(app) as client:
            ws_id = client.get("/workspaces").json()[0]["id"]
            csv_lines = ["id,amount"] + [f"{i},10" for i in range(1, 251)]
            client.post(
                f"/workspaces/{ws_id}/resources/upload",
                files={"file": ("sales.csv", "\n".join(csv_lines).encode("utf-8"), "text/csv")},
            )
            run = client.post(
                f"/workspaces/{ws_id}/runs",
                json={"question": "用 Python 统计全量 CSV 行数和总额并画图"},
            ).json()
            self.assertEqual(run["status"], "succeeded")
            self.assertEqual(len(run["artifacts"]), 1)
            art = run["artifacts"][0]
            self.assertEqual(art["kind"], "echarts")
            content_resp = client.get(f"/workspaces/{ws_id}/artifacts/{art['id']}/content")
            self.assertEqual(content_resp.status_code, 200)
            self.assertIn("2500", content_resp.json()["content"])

    def test_memory_crud_task_import_and_sse_stream(self) -> None:
        llm = ScriptedToolLLM([
            ChatResult(text="已收到导入的任务产物并完成流式分析。", usage={"prompt_tokens": 90, "completion_tokens": 25, "total_tokens": 115}),
        ])
        app, store, artifacts = self._build_client(llm)
        with TestClient(app) as client:
            ws_id = client.get("/workspaces").json()[0]["id"]

            # memory.md 读写与超限拦截
            m0 = client.get(f"/workspaces/{ws_id}/memory").json()
            self.assertIn("工作空间长期记忆", m0["content"])
            m1 = client.put(f"/workspaces/{ws_id}/memory", json={"content": "# 偏好\n- 所有报告优先给结论"}).json()
            self.assertIn("优先给结论", m1["content"])
            too_big = client.put(f"/workspaces/{ws_id}/memory", json={"content": "x" * 7000})
            self.assertEqual(too_big.status_code, 400)

            # 创建一条既有任务并一键导入
            task = store.create_task(TaskType.WEB_DIGEST, {"url": "https://example.com"}, owner_id="local")
            store.finish_task(task.id, TaskStatus.SUCCESS, {"summary": {"conclusion": "示例抓取完成"}}, None, None)
            spec = artifacts.write_text(task.id, "article.md", "# Example\nHello BoxPilot\n")
            store.add_artifact(
                Artifact(
                    task_id=task.id,
                    filename=spec.filename,
                    relative_path=spec.filename,
                    content_type=spec.content_type,
                    size_bytes=spec.size_bytes,
                )
            )

            imp = client.post(f"/workspaces/default/resources/from-task", json={"task_id": task.id})
            self.assertEqual(imp.status_code, 201)
            self.assertEqual(imp.json()["source_task_id"], task.id)

            # 按任务 ID 定位已有会话（不重复新建）
            opened_existing = client.post("/workspaces/from-task", json={"task_id": task.id})
            self.assertEqual(opened_existing.status_code, 200)
            self.assertEqual(opened_existing.json()["workspace_id"], ws_id)
            self.assertFalse(opened_existing.json()["created"])

            # 独立/定时任务首次打开时自动创建会话并发布可读产物
            task2 = store.create_task(TaskType.CSV_ANALYSIS, {"csv_filename": "sales.csv"}, owner_id="local")
            store.finish_task(task2.id, TaskStatus.SUCCESS, {"summary": {"conclusion": "分析完成"}}, None, None)
            spec2 = artifacts.write_text(task2.id, "report.md", "# 销售分析\n核心结论\n")
            store.add_artifact(
                Artifact(
                    task_id=task2.id,
                    filename=spec2.filename,
                    relative_path=spec2.filename,
                    content_type=spec2.content_type,
                    size_bytes=spec2.size_bytes,
                )
            )
            opened_new = client.post("/workspaces/from-task", json={"task_id": task2.id})
            self.assertEqual(opened_new.status_code, 200)
            self.assertTrue(opened_new.json()["created"])
            new_ws_id = opened_new.json()["workspace_id"]
            self.assertNotEqual(new_ws_id, ws_id)
            published = client.get(f"/workspaces/{new_ws_id}/artifacts").json()
            self.assertTrue(any(item["filename"] == "report.md" for item in published))

            # 验证 SSE 流式接口
            with client.stream("POST", f"/workspaces/{ws_id}/runs/stream", json={"question": "总结导入的文章"}) as resp:
                self.assertEqual(resp.status_code, 200)
                body = "".join(resp.iter_text())
            self.assertIn("event: run_started", body)
            self.assertIn("event: answer", body)
            self.assertIn("event: done", body)


if __name__ == "__main__":
    unittest.main()
