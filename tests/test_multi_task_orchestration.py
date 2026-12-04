"""文件职责：回归验证仓库依赖安装修复、多任务卡片叠加以及自然语言/追加内容的多任务意图识别与 ReAct 编排。"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.llm import ChatResult, ToolCall
from backend.main import create_app
from backend.models import TaskType
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore
from backend.templates.base import StepDefinition, StepOutcome
from backend.templates.repo_check import (
    RepoCheckTemplate,
    _INSTALL_SCRIPT,
    _REPO_INSPECTOR,
    _SANDBOX_SMOKE_SCRIPT,
)


class _RecordingLLM:
    model = "fake-react"

    def __init__(self, script: list[ChatResult] | None = None) -> None:
        self.script = list(script or [])
        self.calls: list[dict] = []

    def available(self) -> bool:
        return True

    def chat_with_tools(self, messages, *, tools=None, **kwargs) -> ChatResult:
        self.calls.append({"messages": list(messages), "tools": tools})
        if self.script:
            return self.script.pop(0)
        return ChatResult(
            text="已完成多任务综合编排与结论汇总。",
            model=self.model,
            usage={"prompt_tokens": 100, "completion_tokens": 40, "total_tokens": 140},
        )


class _FakeDigestTemplate:
    name = "fake-digest"

    def __init__(self) -> None:
        self.seen: list[dict] = []
        self.steps = (StepDefinition("整理网页", self.execute),)

    def execute(self, context):
        self.seen.append(dict(context.params))
        url = str(context.params.get("url") or "https://example.com")
        art = context.artifact_store.write_text(context.task_id, "digest.md", f"# 网页摘要\n来源：{url}\n")
        return StepOutcome(output=f"已整理 {url}", artifacts=[art], result={"url": url, "title": url})


class _FakeRepoTemplate:
    name = "fake-repo"

    def __init__(self) -> None:
        self.seen: list[dict] = []
        self.steps = (StepDefinition("检查仓库", self.execute),)

    def execute(self, context):
        self.seen.append(dict(context.params))
        repo_url = str(context.params.get("repo_url") or "")
        art = context.artifact_store.write_text(context.task_id, "check-report.md", f"# 仓库报告\n{repo_url}\n")
        return StepOutcome(output=f"已检查 {repo_url}", artifacts=[art], result={"kind": "repo_check", "test_status": "passed"})


class _FakeAcceptTemplate:
    name = "fake-accept"

    def __init__(self) -> None:
        self.seen: list[dict] = []
        self.steps = (StepDefinition("验收网页", self.execute),)

    def execute(self, context):
        self.seen.append(dict(context.params))
        url = str(context.params.get("url") or "")
        art = context.artifact_store.write_text(context.task_id, "inspection-report.md", f"# 验收报告\n{url}\n")
        return StepOutcome(output=f"已验收 {url}", artifacts=[art], result={"overall": "PASS", "url": url})


class MultiTaskAndRepoInstallTests(unittest.TestCase):
    def test_repo_install_script_has_no_invalid_uv_flags_and_handles_comments_and_bom(self) -> None:
        # 1) uv pip install 严禁包含非法参数 --prefer-binary，且使用真正顺序 Fallback 而非 UV_EXTRA_INDEX_URL
        non_comment_lines = "\n".join(
            line for line in _INSTALL_SCRIPT.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertNotIn("--prefer-binary", non_comment_lines)
        self.assertIn("install_with_fallback", _INSTALL_SCRIPT)
        self.assertIn("env -u UV_INDEX_URL -u UV_DEFAULT_INDEX -u UV_EXTRA_INDEX_URL", _INSTALL_SCRIPT)

        class _DummySandbox:
            pass

        tpl = RepoCheckTemplate(_DummySandbox())  # type: ignore[arg-type]
        uv_env = tpl._uv_env()
        self.assertIn("BOXPILOT_PYPI_INDICES=", uv_env)
        self.assertIn("https://pypi.org/simple/", uv_env)
        self.assertNotIn("UV_EXTRA_INDEX_URL=", uv_env)
        self.assertNotIn("UV_DEFAULT_INDEX=", uv_env)

        # 2) _REPO_INSPECTOR 正确解析带注释的 pyproject.toml 和 dependency-groups
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            backend_dir = root / "backend"
            backend_dir.mkdir()
            (backend_dir / "pyproject.toml").write_text(
                '[project]\n'
                'name = "demo-backend"\n'
                'requires-python = ">=3.13"\n'
                'dependencies = [\n'
                '  "fastapi>=0.162", # 注释 [含方括号] 和 "引号"\n'
                '  "uvicorn[standard]>=0.54",\n'
                ']\n'
                '[dependency-groups]\n'
                'dev = ["pytest>=9.2"]\n',
                encoding="utf-8",
            )
            insp = root / "read_repo.py"
            insp.write_text(_REPO_INSPECTOR, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(insp), str(backend_dir), "--lines"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            deps = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            self.assertIn("fastapi>=0.162", deps)
            self.assertIn("uvicorn[standard]>=0.54", deps)
            self.assertIn("pytest>=9.2", deps)

            # 3) _SANDBOX_SMOKE_SCRIPT 读取带 UTF-8 BOM 的 .py 文件不会误报 U+FEFF 语法错误
            (backend_dir / "bom_ok.py").write_bytes("\ufeffx = 1\n".encode("utf-8"))
            smoke_py = root / "smoke.py"
            smoke_out = root / "smoke.json"
            smoke_py.write_text(_SANDBOX_SMOKE_SCRIPT, encoding="utf-8")
            sproc = subprocess.run(
                [sys.executable, str(smoke_py), str(root), str(smoke_out), "0"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(sproc.returncode, 0, sproc.stderr)
            smoke_data = json.loads(smoke_out.read_text(encoding="utf-8"))
            self.assertEqual(smoke_data["syntax_errors"], [])

    def test_multiple_task_cards_execute_sequentially_without_overwriting(self) -> None:
        digest_tpl = _FakeDigestTemplate()
        repo_tpl = _FakeRepoTemplate()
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
                templates=[
                    (TaskType.WEB_DIGEST, digest_tpl),
                    (TaskType.REPO_CHECK, repo_tpl),
                ],
            )
            with patch("backend.main.ChromaIndex", return_value=None), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "多卡片叠加"}).json()["id"]
                d1 = client.post(
                    "/work-drafts",
                    json={"capability": "WEB_DIGEST", "workflows": [{"task_type": "WEB_DIGEST", "params": {"url": "https://a.example.com"}}]},
                ).json()
                d2 = client.post(
                    "/work-drafts",
                    json={"capability": "REPO_CHECK", "workflows": [{"task_type": "REPO_CHECK", "params": {"repo_url": "https://github.com/demo/app", "generate_wiki": True}}]},
                ).json()

                combined_prompt = f"{d1['prompt']}\n{d2['prompt']}"
                resp = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={
                        "question": combined_prompt,
                        "draft_ids": [d1["draft_id"], d2["draft_id"]],
                        "delivery_mode": "report",
                    },
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                run = resp.json()
                self.assertEqual(run["status"], "succeeded")
                self.assertEqual(len(digest_tpl.seen), 1)
                self.assertEqual(len(repo_tpl.seen), 1)
                self.assertEqual(digest_tpl.seen[0]["url"], "https://a.example.com")
                self.assertEqual(repo_tpl.seen[0]["repo_url"], "https://github.com/demo/app")
                # 全部确定性交付，0 次多余模型调用，且两项产物均已发布
                self.assertEqual(len(llm.calls), 0)
                self.assertEqual(len(run["artifacts"]), 2)
                self.assertIn("2 项编排任务", run["answer"])

    def test_natural_language_multi_task_and_card_plus_manual_addition(self) -> None:
        digest_tpl = _FakeDigestTemplate()
        repo_tpl = _FakeRepoTemplate()
        accept_tpl = _FakeAcceptTemplate()
        llm = _RecordingLLM(
            script=[
                ChatResult(
                    text="",
                    tool_calls=[ToolCall(id="kb1", name="kb_search", arguments={"query": "发布规范"})],
                    usage={"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70},
                ),
                ChatResult(
                    text="已综合网页整理、仓库体检与知识库发布规范输出最终评估。",
                    usage={"prompt_tokens": 80, "completion_tokens": 30, "total_tokens": 110},
                ),
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(
                task_store=SQLiteTaskStore(root / "test.db"),
                artifact_store=ArtifactStore(root / "artifacts"),
                workspace_root=root / "workspaces",
                auth_required=False,
                agent_llm=llm,
                agent_fast_llm=llm,
                templates=[
                    (TaskType.WEB_DIGEST, digest_tpl),
                    (TaskType.REPO_CHECK, repo_tpl),
                    (TaskType.WEB_ACCEPTANCE, accept_tpl),
                ],
            )
            with patch("backend.main.ChromaIndex", return_value=None), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "多任务编排测试"}).json()["id"]

                # 场景 A：未经卡片，纯自然语言提出 2 个不同类型任务 -> 自动拆解并确定性顺序执行
                r1 = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={
                        "question": "整理网页 https://news.example.com，同时检查仓库 https://github.com/demo/repo 并生成架构导读",
                        "delivery_mode": "report",
                    },
                )
                self.assertEqual(r1.status_code, 200, r1.text)
                run1 = r1.json()
                self.assertEqual(run1["status"], "succeeded")
                self.assertEqual(len(digest_tpl.seen), 1)
                self.assertEqual(len(repo_tpl.seen), 1)
                self.assertTrue(repo_tpl.seen[0]["generate_wiki"])
                self.assertEqual(len(llm.calls), 0)

                # 场景 B：先保存 1 张网页整理卡片，再手动在对话框追加「验收网页 + 查知识库综合评估」
                # 应自动先跑卡片 + 追加的验收任务，再进入 ReAct（带 tools）完成知识库查询与综合总结
                d_card = client.post(
                    "/work-drafts",
                    json={"capability": "WEB_DIGEST", "workflows": [{"task_type": "WEB_DIGEST", "params": {"url": "https://site1.example.com"}}]},
                ).json()
                r2 = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={
                        "question": f"{d_card['prompt']}\n另外验收网页 https://site2.example.com，最后结合两者对照知识库给出综合评估报告",
                        "draft_id": d_card["draft_id"],
                        "delivery_mode": "report",
                    },
                )
                self.assertEqual(r2.status_code, 200, r2.text)
                run2 = r2.json()
                self.assertEqual(run2["status"], "succeeded")
                self.assertEqual(len(digest_tpl.seen), 2)
                self.assertEqual(digest_tpl.seen[-1]["url"], "https://site1.example.com")
                self.assertEqual(len(accept_tpl.seen), 1)
                self.assertEqual(accept_tpl.seen[0]["url"], "https://site2.example.com")
                # 关键验证：必须进入带工具的 ReAct 而不是被单轮 tools=None 拦截
                self.assertGreaterEqual(len(llm.calls), 2)
                self.assertIsNotNone(llm.calls[0]["tools"])
                self.assertIn("最终评估", run2["answer"])

    def test_deterministic_repo_failure_stops_cleanly_without_react_loop_or_duplicate_report(self) -> None:
        from backend.templates.base import StepExecutionError

        class _FailingRepoTemplate:
            name = "failing-repo"

            def __init__(self) -> None:
                self.steps = (StepDefinition("获取仓库代码", self.execute),)

            def execute(self, context):
                fail_art = context.artifact_store.write_text(
                    context.task_id,
                    "clone-failure.json",
                    json.dumps({"error_code": "CLONE_FAILED", "error_message": "模拟网络超时"}, ensure_ascii=False),
                )
                raise StepExecutionError("CLONE_FAILED", "代码下载失败，已自动重试仍未成功。", artifacts=(fail_art,))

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
                templates=[(TaskType.REPO_CHECK, _FailingRepoTemplate())],
            )
            with patch("backend.main.ChromaIndex", return_value=None), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "仓库失败止损"}).json()["id"]
                resp = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={
                        "question": "检查仓库 https://github.com/demo/fail-repo 并生成架构导读",
                        "delivery_mode": "report",
                    },
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                run = resp.json()
                self.assertEqual(run["status"], "failed")
                self.assertEqual(run["error_code"], "WORKFLOW_FAILED")
                # 关键断言：绝不掉入 ReAct 白耗 Token，也绝不生成重复的 report.md
                self.assertEqual(len(llm.calls), 0)
                art_names = [a["filename"] for a in run["artifacts"]]
                self.assertNotIn("report.md", art_names)
                self.assertIn("clone-failure.json", art_names)
                self.assertIn("代码下载失败", run["answer"])

    def test_auto_published_react_report_condenses_chat_answer_to_avoid_duplication(self) -> None:
        long_report = (
            "# 专项架构评估报告\n\n"
            "这是经过工具核查后整理的核心结论，说明系统各层职责清晰且无高危缺陷。\n\n"
            "## 一、系统概览\n"
            + ("详细分析正文内容，用于超过最小自动发布长度阈值。" * 12)
            + "\n\n## 二、风险与建议\n- 建议补充集成测试与超时保护。\n"
        )
        llm = _RecordingLLM([ChatResult(text=long_report, usage={"prompt_tokens": 50, "completion_tokens": 120, "total_tokens": 170})])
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
                ws_id = client.post("/workspaces", json={"name": "防重复报告测试"}).json()["id"]
                resp = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={"question": "请输出一份架构评估总结", "delivery_mode": "report"},
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                run = resp.json()
                self.assertEqual(run["status"], "succeeded")
                report_art = next((a for a in run["artifacts"] if a["filename"] == "report.md"), None)
                self.assertIsNotNone(report_art)
                full_content = client.get(f"/workspaces/{ws_id}/artifacts/{report_art['id']}/content").json()["content"]
                self.assertIn("详细分析正文内容", full_content)
                # 左侧聊天输出已精简为摘要与目录，不再整篇重复粘贴报告正文
                self.assertIn("report.md", run["answer"])
                self.assertIn("一、系统概览", run["answer"])
                self.assertLess(len(run["answer"]), len(full_content))

    def test_repo_mapper_handles_non_priority_subdirs_and_wiki_falls_back_on_graph_error(self) -> None:
        from backend.repo_mapper import scan_repository_directory
        from backend.templates.base import TaskContext

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            custom_sub = root / "service_core"
            custom_sub.mkdir()
            (custom_sub / "pyproject.toml").write_text(
                '[project]\nname="svc"\ndependencies=["fastapi>=0.115" # inline comment\n]\n',
                encoding="utf-8",
            )
            (custom_sub / "main.py").write_text('"""核心服务入口"""\nprint("hi")\n', encoding="utf-8")
            mapped = scan_repository_directory(root)
            self.assertIn("service_core/pyproject.toml", mapped["dependency_source"])
            self.assertIn("fastapi>=0.115", mapped["dependencies"])

            # 即使 run_repo_wiki_graph 抛出异常，_write_repo_wiki 也必须降级产出 repo-wiki.md
            class _MiniSandbox:
                def write_text_file(self, *args, **kwargs):
                    return {"success": True, "data": {}, "error": None}

                def exec_shell(self, *args, **kwargs):
                    return {"success": True, "data": {"output": "", "exit_code": 0}, "error": None}

                def read_text_file(self, task_id, rel):
                    if rel == "repo-map.json":
                        return {"success": True, "data": {"content": json.dumps(mapped, ensure_ascii=False)}, "error": None}
                    return {"success": False, "data": None, "error": {"code": "FILE_NOT_FOUND", "message": "missing"}}

            tpl = RepoCheckTemplate(_MiniSandbox())  # type: ignore[arg-type]
            art_store = ArtifactStore(root / "arts")
            ctx = TaskContext(task_id="wiki-fallback-test", params={"generate_wiki": True}, artifact_store=art_store)
            ctx.state.update(
                repo_url="https://github.com/demo/svc",
                project_name="svc",
                test_status="passed",
                repo_check_result={"message": "测试通过"},
            )
            with patch("backend.templates.repo_check.run_repo_wiki_graph", side_effect=RuntimeError("boom")):
                out = tpl._write_repo_wiki(ctx)
            filenames = [a.filename for a in out.artifacts]
            self.assertIn("repo-wiki.md", filenames)
            self.assertIn("repo-map.json", filenames)
            self.assertEqual(out.result["wiki_status"], "degraded")

    def test_web_digest_lightweight_fetch_succeeds_even_when_sandbox_browser_refuses_connection(self) -> None:
        from backend.sandbox_client import SandboxAdapter
        from backend.templates.base import TaskContext
        from backend.templates.web_collect import WebDigestTemplate

        class _RefusingBrowserSandbox(SandboxAdapter):
            def __init__(self) -> None:
                pass

            def navigate(self, url: str, timeout_s: int | None = None):
                return {"success": False, "data": None, "error": {"code": "COMMAND_FAILED", "message": "Page.goto: net::ERR_CONNECTION_REFUSED"}}

        class _NoLLM:
            def available(self):
                return False

        fake_light = {
            "ok": True,
            "url": "https://github.com/pipi-user76/BoxPilot",
            "status": 200,
            "title": "GitHub - pipi-user76/BoxPilot",
            "html": "<html><body><h1>BoxPilot</h1><p>BoxPilot 是基于 AIO Sandbox 的轻量任务执行与云端 Agent 协作工作台，采用双模式架构。</p></body></html>",
            "markdown": "# BoxPilot\n\nBoxPilot 是基于 AIO Sandbox 的轻量任务执行与云端 Agent 协作工作台，采用确定性工作流与受控智能探索双模式架构，支持网页整理、多页对比、数据分析与代码仓库体检。",
            "visible_text": "BoxPilot\nBoxPilot 是基于 AIO Sandbox 的轻量任务执行与云端 Agent 协作工作台。",
            "extract_mode": "trafilatura",
            "links": [],
            "load_time_ms": 120.5,
        }
        with tempfile.TemporaryDirectory() as tmp:
            tpl = WebDigestTemplate(_RefusingBrowserSandbox(), llm=_NoLLM(), fast_llm=_NoLLM())
            ctx = TaskContext(
                task_id="web-digest-light",
                params={"url": "https://github.com/pipi-user76/BoxPilot"},
                artifact_store=ArtifactStore(Path(tmp)),
            )
            with patch("backend.web_fetch.fetch_public_html", return_value=fake_light), patch(
                "backend.templates.url_guard.validate_public_url", return_value="https://github.com/pipi-user76/BoxPilot"
            ):
                arts: list[str] = []
                for step in tpl.steps:
                    out = step.action(ctx)
                    arts.extend(a.filename for a in out.artifacts)
            self.assertIn("article.md", arts)
            self.assertIn("page-raw.txt", arts)
            self.assertIn("web-digest.json", arts)
            self.assertNotIn("screenshot.png", arts)

    def test_web_compare_with_custom_prompt_preserves_base_artifacts_and_runs_react_for_custom_deliverable(self) -> None:
        class _FakeCompareTemplate:
            name = "fake-compare"

            def __init__(self) -> None:
                self.seen: list[dict] = []
                self.steps = (StepDefinition("抓取并对比", self.execute),)

            def execute(self, context):
                self.seen.append(dict(context.params))
                c_md = context.artifact_store.write_text(context.task_id, "compare.md", "# 网页对比分析\n基础横向对比表。")
                c_js = context.artifact_store.write_text(context.task_id, "compare.json", json.dumps({"dimensions": ["语录", "标签"]}))
                s1 = context.artifact_store.write_text(context.task_id, "source-1.raw.txt", "URL: https://quotes.toscrape.com/page/1/\n“Quote 1” by Albert Einstein\nTags: change thinking world\n")
                s2 = context.artifact_store.write_text(context.task_id, "source-2.raw.txt", "URL: https://quotes.toscrape.com/page/2/\n“Quote 2” by Marilyn Monroe\nTags: life love change\n")
                return StepOutcome(output="完成基础对比", artifacts=[c_md, c_js, s1, s2], result={"sources": 2})

        compare_tpl = _FakeCompareTemplate()
        custom_md = (
            "# 名人语录与高频关键词对比分析\n\n"
            "已对两页全部名人语录、作者与标签完成精确提取与词频统计，共同高频词为 `change`。\n\n"
            "## 一、两页名人语录与标签明细\n"
            "| 来源 | 作者 | 语录 | 标签 |\n| --- | --- | --- | --- |\n"
            "| 第1页 | Albert Einstein | Quote 1 | change, thinking, world |\n"
            "| 第2页 | Marilyn Monroe | Quote 2 | life, love, change |\n\n"
            "## 二、高频关键词对比统计\n"
            "- 两页共有高频关键词：`change`（共出现 2 次，分别位于第 1 页与第 2 页）。\n"
            "- 第 1 页独有关键词：`thinking`、`world`；第 2 页独有关键词：`life`、`love`。\n"
        )
        llm = _RecordingLLM(
            script=[
                ChatResult(
                    text="",
                    tool_calls=[
                        ToolCall(
                            id="w1",
                            name="write_work_file",
                            arguments={"filename": "名人语录与高频关键词对比.md", "content": custom_md},
                        ),
                        ToolCall(
                            id="p1",
                            name="publish_artifact",
                            arguments={"work_filename": "名人语录与高频关键词对比.md", "display_name": "名人语录与高频关键词对比.md"},
                        ),
                    ],
                    usage={"prompt_tokens": 120, "completion_tokens": 90, "total_tokens": 210},
                ),
                ChatResult(
                    text="已完成两页语录、作者与标签提取及高频词统计，详见右侧定制报告 `名人语录与高频关键词对比.md`。",
                    usage={"prompt_tokens": 140, "completion_tokens": 40, "total_tokens": 180},
                ),
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(
                task_store=SQLiteTaskStore(root / "test.db"),
                artifact_store=ArtifactStore(root / "artifacts"),
                workspace_root=root / "workspaces",
                auth_required=False,
                agent_llm=llm,
                agent_fast_llm=llm,
                templates=[(TaskType.WEB_COMPARE, compare_tpl)],
            )
            with patch("backend.main.ChromaIndex", return_value=None), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "语录高频词对比"}).json()["id"]
                resp = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={
                        "question": (
                            "页面 1：https://quotes.toscrape.com/page/1/\n"
                            "页面 2：https://quotes.toscrape.com/page/2/\n"
                            "分别提取两页名人语录、作者、标签，对比里面出现的高频关键词"
                        ),
                        "delivery_mode": "report",
                    },
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                run = resp.json()
                self.assertEqual(run["status"], "succeeded")
                # 1) 基础 WEB_COMPARE 正常执行并收到用户重点要求 focus
                self.assertEqual(len(compare_tpl.seen), 1)
                self.assertIn("高频关键词", compare_tpl.seen[0].get("focus", ""))
                # 2) 进入了带工具的 ReAct，并向模型提示了原始文件 source-1.raw.txt / source-2.raw.txt
                self.assertGreaterEqual(len(llm.calls), 2)
                self.assertIsNotNone(llm.calls[0]["tools"])
                sys_blob = "\n".join(str(m.get("content") or "") for m in llm.calls[0]["messages"] if m.get("role") == "system")
                self.assertIn("source-1.raw.txt", sys_blob)
                self.assertIn("高频关键词", sys_blob)
                # 3) 基础产物完整保留不变，同时追加输出了用户定制产物
                names = {a["filename"] for a in run["artifacts"]}
                self.assertIn("compare.md", names)
                self.assertIn("compare.json", names)
                self.assertIn("名人语录与高频关键词对比.md", names)

    def test_card_with_custom_prompt_auto_publishes_extra_artifact_while_keeping_base_artifacts(self) -> None:
        class _FakeCompareTemplate:
            name = "fake-compare"

            def __init__(self) -> None:
                self.steps = (StepDefinition("抓取并对比", self.execute),)

            def execute(self, context):
                c_md = context.artifact_store.write_text(context.task_id, "compare.md", "# 基础对比\n内容")
                c_js = context.artifact_store.write_text(context.task_id, "compare.json", "{}")
                return StepOutcome(output="完成", artifacts=[c_md, c_js], result={"sources": 2})

        # 模拟 LLM 直接输出结构化定制长文而未主动调 publish_artifact：系统应自动追加独立中文定制产物，保留 compare.md 不变
        llm = _RecordingLLM(
            script=[
                ChatResult(
                    text=(
                        "# 定价与条款对比清单\n\n"
                        "已基于两个页面的原始正文提取全部定价档位与核心服务条款，主要差异集中在企业版 SLA 与免费额度。\n\n"
                        "## 一、价格档位明细表\n"
                        "| 版本 | 站点 A | 站点 B |\n| --- | --- | --- |\n"
                        "| 免费版 | 100 次/月 | 500 次/月 |\n"
                        "| 专业版 | $19/月 | $29/月 |\n\n"
                        "## 二、采购决策建议\n"
                        "- 若为个人或小团队轻度使用，优先选择站点 B 的免费额度；若需要更高性价比付费档位，站点 A 专业版更优。\n"
                    ),
                    usage={"prompt_tokens": 100, "completion_tokens": 120, "total_tokens": 220},
                )
            ]
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(
                task_store=SQLiteTaskStore(root / "test.db"),
                artifact_store=ArtifactStore(root / "artifacts"),
                workspace_root=root / "workspaces",
                auth_required=False,
                agent_llm=llm,
                agent_fast_llm=llm,
                templates=[(TaskType.WEB_COMPARE, _FakeCompareTemplate())],
            )
            with patch("backend.main.ChromaIndex", return_value=None), TestClient(app) as client:
                ws_id = client.post("/workspaces", json={"name": "卡片定制追加产物"}).json()["id"]
                draft = client.post(
                    "/work-drafts",
                    json={
                        "capability": "WEB_COMPARE",
                        "workflows": [{"task_type": "WEB_COMPARE", "params": {"urls": ["https://a.example", "https://b.example"]}}],
                    },
                ).json()
                resp = client.post(
                    f"/workspaces/{ws_id}/runs",
                    json={
                        "question": draft["prompt"] + "\n额外提取全部定价档位与条款并生成采购决策对比表",
                        "draft_id": draft["draft_id"],
                        "delivery_mode": "report",
                    },
                )
                self.assertEqual(resp.status_code, 200, resp.text)
                run = resp.json()
                self.assertEqual(run["status"], "succeeded")
                names = [a["filename"] for a in run["artifacts"]]
                self.assertIn("compare.md", names)
                self.assertIn("compare.json", names)
                # 除基础产物外，额外追加了独立中文定制产物且不覆盖 compare.md
                extra_md = [n for n in names if n.endswith(".md") and n != "compare.md"]
                self.assertEqual(len(extra_md), 1, names)
                self.assertIn("基础产物已完整保留", run["answer"])


if __name__ == "__main__":
    unittest.main()
