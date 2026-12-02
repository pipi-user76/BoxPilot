"""文件职责：回归验证 Skill 确定性直连快路径、全量原版产物保留（图表/截图/结构化 JSON/CSV）与 ReAct 零产物自动发布兜底。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.config import settings
from backend.llm import ChatResult, ToolCall
from backend.main import create_app
from backend.models import TaskType
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore
from backend.templates.base import StepDefinition, StepOutcome


def _sample_sales_csv() -> bytes:
    rows = [
        "订单编号,交易日期,门店,品类,数量,单价_元,实付金额_元,支付方式",
    ]
    stores = ["上海店", "北京店", "深圳店"]
    cats = ["数码", "家居", "食品"]
    pays = ["微信", "支付宝", "银行卡"]
    for i in range(1, 31):
        day = f"2026-01-{(i % 15) + 1:02d}"
        store = stores[i % 3]
        cat = cats[i % 3]
        qty = (i % 5) + 1
        price = 100 + (i % 4) * 50
        amount = qty * price
        pay = "" if i in (5, 10) else pays[i % 3]
        rows.append(f"ORD{i:03d},{day},{store},{cat},{qty},{price},{amount},{pay}")
    return ("\n".join(rows) + "\n").encode("utf-8")


class _RecordingLLM:
    model = "fake-fast"

    def __init__(self, script: list[ChatResult] | None = None) -> None:
        self.script = list(script or [])
        self.calls: list[dict] = []

    def available(self) -> bool:
        return True

    def chat_with_tools(self, messages, *, tools=None, **kwargs) -> ChatResult:
        self.calls.append({"messages": list(messages), "tools": tools})
        if self.script:
            return self.script.pop(0)
        return ChatResult(text="基于确定性结果的单轮解读完成。", model=self.model, usage={"prompt_tokens": 80, "completion_tokens": 30, "total_tokens": 110})


class SkillFastPathTests(unittest.TestCase):
    def test_csv_natural_language_fast_path_produces_full_v3_summary_and_all_charts_with_zero_llm_calls(self) -> None:
        llm = _RecordingLLM()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(
                task_store=SQLiteTaskStore(root / "test.db"),
                artifact_store=ArtifactStore(root / "artifacts"),
                workspace_root=root / "workspaces",
                auth_required=False,
                agent_llm=llm,
                agent_fast_llm=llm,
            )
            with patch("backend.main.ChromaIndex", return_value=None), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "CSV快路径测试"}).json()["id"]
                up = client.post(
                    f"/workspaces/{ws_id}/resources/upload",
                    files={"file": ("normal.csv", _sample_sales_csv(), "text/csv")},
                )
                self.assertEqual(up.status_code, 201, up.text)

                # 即使用户粘贴了旧版长提示词且未传 draft_id，也必须走确定性快路径、0 次模型调用、产出全量原版成果
                resp = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={
                        "question": "请完成CSV 数据分析。\n使用资料：normal.csv\n核对缺失、重复与指标并交付报告和图表。",
                        "delivery_mode": "report",
                    },
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                run = resp.json()
                self.assertEqual(run["status"], "succeeded")
                self.assertEqual(len(llm.calls), 0)
                self.assertIn("csv-data-analyst", run["activated_skills"])

                names = {a["filename"] for a in run["artifacts"]}
                # 图表展示仅保留交互式图表看板 summary.json 与主报告 report.md，不再冗余拆分多张 .echarts.json
                self.assertEqual(names, {"report.md", "summary.json"})

                summary_art = next(a for a in run["artifacts"] if a["filename"] == "summary.json")
                summary_payload = json.loads(
                    client.get(f"/workspaces/{ws_id}/artifacts/{summary_art['id']}/content").json()["content"]
                )
                self.assertEqual(summary_payload["version"], 3)
                self.assertEqual(summary_payload["rows"], 30)
                self.assertGreater(len(summary_payload["column_summary"]), 0)
                self.assertGreater(len(summary_payload["view_options"]), 3)
                self.assertIn("bar", summary_payload["charts"])
                self.assertIn("line", summary_payload["charts"])

                report_art = next(a for a in run["artifacts"] if a["filename"] == "report.md")
                report_text = client.get(f"/workspaces/{ws_id}/artifacts/{report_art['id']}/content").json()["content"]
                self.assertIn("## 一、核心数据结论", report_text)
                self.assertIn("数据规模与质量", report_text)
                self.assertIn("核心数值表现", report_text)
                self.assertIn("结构与分布特征", report_text)
                self.assertIn("均值", report_text)
                self.assertIn("中位数", report_text)

    def test_csv_edited_card_uses_single_shot_interpretation_without_react_loop(self) -> None:
        llm = _RecordingLLM()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(
                task_store=SQLiteTaskStore(root / "test.db"),
                artifact_store=ArtifactStore(root / "artifacts"),
                workspace_root=root / "workspaces",
                auth_required=False,
                agent_llm=llm,
                agent_fast_llm=llm,
            )
            with patch("backend.main.ChromaIndex", return_value=None), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "CSV改写卡片测试"}).json()["id"]
                client.post(
                    f"/workspaces/{ws_id}/resources/upload",
                    files={"file": ("normal.csv", _sample_sales_csv(), "text/csv")},
                )
                draft = client.post(
                    "/work-drafts",
                    json={"capability": "CSV_ANALYSIS", "filenames": ["normal.csv"]},
                ).json()
                resp = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={
                        "question": draft["prompt"] + "，重点总结门店表现",
                        "draft_id": draft["draft_id"],
                        "delivery_mode": "report",
                    },
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                run = resp.json()
                self.assertEqual(run["status"], "succeeded")
                # 仅做 1 次无工具解读，绝不进入慢速多轮 ReAct
                self.assertEqual(len(llm.calls), 1)
                self.assertIsNone(llm.calls[0]["tools"])
                names = [a["filename"] for a in run["artifacts"]]
                self.assertIn("report.md", names)
                self.assertIn("summary.json", names)

    def test_execute_workflow_preserves_screenshots_acceptance_json_and_csv_artifacts(self) -> None:
        class FakeAcceptTemplate:
            name = "fake-accept"

            def __init__(self) -> None:
                self.steps = (StepDefinition("执行网页检查", self.execute),)

            def execute(self, context):
                rep = context.artifact_store.write_text(context.task_id, "inspection-report.md", "# 网页验收报告\nFAIL")
                acc = context.artifact_store.write_text(
                    context.task_id,
                    "acceptance.json",
                    json.dumps({"report_version": 2, "overall": "FAIL", "counts": {"FAIL": 1}, "checks": [], "issues": []}),
                )
                csv_spec = context.artifact_store.write_text(context.task_id, "issues.csv", "id,level,message\nI1,FAIL,broken image\n")
                png = context.artifact_store.write_bytes(context.task_id, "page.png", b"\x89PNG\r\n\x1a\nfake", "image/png")
                return StepOutcome(output="完成检查", artifacts=[rep, acc, csv_spec, png], result={"overall": "FAIL"})

        llm = _RecordingLLM()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(
                task_store=SQLiteTaskStore(root / "test.db"),
                artifact_store=ArtifactStore(root / "artifacts"),
                workspace_root=root / "workspaces",
                auth_required=False,
                agent_llm=llm,
                agent_fast_llm=llm,
                templates=[(TaskType.WEB_ACCEPTANCE, FakeAcceptTemplate())],
            )
            with patch("backend.main.ChromaIndex", return_value=None), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "验收产物保留"}).json()["id"]
                resp = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={"question": "验收网页 https://demo.example", "delivery_mode": "report"},
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                run = resp.json()
                self.assertEqual(run["status"], "succeeded")
                self.assertEqual(len(llm.calls), 0)
                names = {a["filename"] for a in run["artifacts"]}
                self.assertEqual(names, {"inspection-report.md", "acceptance.json", "issues.csv", "page.png"})

    def test_react_auto_publishes_work_files_when_soft_budget_interrupts(self) -> None:
        py_code = (
            "import json, os, pathlib\n"
            "work = pathlib.Path(os.environ['WORKSPACE_WORK'])\n"
            "(work / 'notes.md').write_text('# 自动兜底报告\\n数据已计算。\\n', encoding='utf-8')\n"
            "opt = {'title': {'text': 'Auto'}, 'xAxis': {'type': 'category', 'data': ['A']}, 'yAxis': {'type': 'value'}, 'series': [{'type': 'bar', 'data': [42]}]}\n"
            "(work / 'auto.echarts.json').write_text(json.dumps(opt), encoding='utf-8')\n"
            "print('DONE')\n"
        )
        llm = _RecordingLLM([
            ChatResult(
                text="",
                tool_calls=[ToolCall(id="py1", name="exec_python", arguments={"code": py_code})],
                usage={"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            ),
            ChatResult(text="已达软预算，基于已执行结果收尾。", usage={"prompt_tokens": 120, "completion_tokens": 30, "total_tokens": 150}),
        ])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(
                task_store=SQLiteTaskStore(root / "test.db"),
                artifact_store=ArtifactStore(root / "artifacts"),
                workspace_root=root / "workspaces",
                auth_required=False,
                agent_llm=llm,
                agent_fast_llm=llm,
            )
            with patch("backend.main.ChromaIndex", return_value=None), patch.object(settings, "AGENT_SOFT_STEPS", 1), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "零产物兜底"}).json()["id"]
                resp = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={"question": "用 Python 写脚本输出报告和图", "delivery_mode": "report"},
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                run = resp.json()
                self.assertEqual(run["status"], "succeeded")
                self.assertTrue(run["soft_budget_triggered"])
                names = {a["filename"] for a in run["artifacts"]}
                self.assertEqual(names, {"notes.md", "auto.echarts.json"})

    def test_repo_check_defaults_to_installing_dependencies(self) -> None:
        seen_params: list[dict] = []

        class FakeRepoTemplate:
            name = "fake-repo"

            def __init__(self) -> None:
                self.steps = (StepDefinition("准备环境并检查", self.execute),)

            def execute(self, context):
                seen_params.append(dict(context.params))
                rep = context.artifact_store.write_text(context.task_id, "check-report.md", "# 仓库报告\nOK")
                return StepOutcome(output="完成", artifacts=[rep], result={"ok": True})

        llm = _RecordingLLM()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(
                task_store=SQLiteTaskStore(root / "test.db"),
                artifact_store=ArtifactStore(root / "artifacts"),
                workspace_root=root / "workspaces",
                auth_required=False,
                agent_llm=llm,
                agent_fast_llm=llm,
                templates=[(TaskType.REPO_CHECK, FakeRepoTemplate())],
            )
            with patch("backend.main.ChromaIndex", return_value=None), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "仓库依赖默认开启"}).json()["id"]
                resp = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={"question": "检查仓库 https://github.com/demo/project并生成架构导读"},
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                self.assertEqual(len(seen_params), 1)
                self.assertEqual(seen_params[0].get("repo_url"), "https://github.com/demo/project")
                self.assertTrue(seen_params[0].get("install_deps"))
                self.assertTrue(seen_params[0].get("generate_wiki"))

    def test_repo_wiki_contains_mermaid_mindmap_and_passes_citation_check(self) -> None:
        from backend.agent.graphs.repo_wiki_graph import run_repo_wiki_graph

        repo_map = {
            "exists": True,
            "total_files": 4,
            "languages": {"Python": 3, "Markdown": 1},
            "top_directories": {"backend": 3},
            "directory_tree": ["README.md", "backend/", "  main.py", "  routes.py", "  service.py"],
            "entrypoints": ["backend/main.py"],
            "route_files": ["backend/routes.py"],
            "core_files": ["backend/__init__.py", "backend/service.py"],
            "dependency_source": "pyproject.toml",
            "dependencies": ["fastapi>=0.162.0", "pydantic>=2.0"],
            "readmes": [{"path": "README.md", "headings": ["DemoApp"], "summary": "轻量化任务执行与架构导读平台。"}],
            "files": [
                {"path": "README.md", "bytes": 100, "lines": 10, "lang": "Markdown", "summary": "DemoApp"},
                {"path": "backend/__init__.py", "bytes": 0, "lines": 0, "lang": "Python", "summary": ""},
                {"path": "backend/main.py", "bytes": 200, "lines": 20, "lang": "Python", "summary": "应用启动与路由挂载入口"},
                {"path": "backend/routes.py", "bytes": 200, "lines": 25, "lang": "Python", "summary": "任务与接口路由"},
                {"path": "backend/service.py", "bytes": 300, "lines": 40, "lang": "Python", "summary": "核心任务调度服务"},
            ],
        }
        out = run_repo_wiki_graph(
            repo_url="https://github.com/demo/app",
            project_name="DemoApp",
            test_status="passed",
            test_message="测试通过",
            repo_map=repo_map,
            read_file_fn=lambda *_: "",
            search_repo_fn=lambda *_: [],
            strong_llm=None,
            fast_llm=None,
        )
        self.assertIn("```mermaid\nmindmap", out["wiki_markdown"])
        self.assertIn("```mermaid\nflowchart TD", out["wiki_markdown"])
        self.assertIn("subgraph L0", out["wiki_markdown"])
        self.assertIn("应用启动与路由挂载入口", out["wiki_markdown"])
        self.assertNotIn("backend/__init__.py", out["wiki_markdown"])
        self.assertTrue(out["citation_report"]["passed"], out["citation_report"])

    def test_sandbox_exec_raw_treats_running_status_as_timeout(self) -> None:
        from types import SimpleNamespace
        from backend.sandbox_client import SandboxAdapter

        adapter = SandboxAdapter()
        fake_resp = SimpleNamespace(
            success=True,
            message="ok",
            data=SimpleNamespace(status="running", output="Cloning into 'repo-1'...", exit_code=None),
        )
        fake_client = SimpleNamespace(shell=SimpleNamespace(exec_command=lambda **_: fake_resp))
        adapter.client = fake_client
        res = adapter._exec_raw("git clone ...", "/home/gem", timeout_s=60, check_exit=True)
        self.assertFalse(res["success"])
        self.assertEqual(res["error"]["code"], "TIMEOUT")

    def test_repo_clone_command_is_never_blocked_by_sandbox_policy(self) -> None:
        from backend.sandbox_client import SandboxAdapter

        cmd = (
            "GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/false "
            "git clone --depth 1 --single-branch --no-tags -- 'https://github.com/demo/app' repo-1 "
            "&& mv repo-1 repo && test -d repo"
        )
        self.assertFalse(SandboxAdapter._is_blocked(cmd))

    def test_cancel_run_immediately_marks_cancelled_and_prevents_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(
                task_store=SQLiteTaskStore(root / "test.db"),
                artifact_store=ArtifactStore(root / "artifacts"),
                workspace_root=root / "workspaces",
                auth_required=False,
            )
            with patch("backend.main.ChromaIndex", return_value=None), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "停止测试"}).json()["id"]
                run = app.state.workspace_service.store.create_run(ws_id, "local", "分析长期任务")
                res = client.post(f"/workspaces/{ws_id}/runs/{run.id}/cancel")
                self.assertEqual(res.status_code, 200)
                fetched = client.get(f"/workspaces/{ws_id}/runs/{run.id}").json()
                self.assertEqual(fetched["status"], "cancelled")
                self.assertIn("继续执行", fetched["answer"])

                # 模拟后台线程稍后才结束，绝不能把用户已取消的状态覆盖回 succeeded
                app.state.workspace_service.store.finish_run(
                    run.id,
                    status="succeeded",
                    answer="迟到的后台输出",
                    activated_skills=[],
                    steps_used=1,
                    soft_budget_triggered=False,
                    model_used="m",
                    token_usage={},
                    evidences=[],
                )
                fetched_after = client.get(f"/workspaces/{ws_id}/runs/{run.id}").json()
                self.assertEqual(fetched_after["status"], "cancelled")


if __name__ == "__main__":
    unittest.main()
