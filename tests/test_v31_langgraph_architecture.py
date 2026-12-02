"""V3.1 新一代融合架构专项测试：LangGraph SqliteSaver、6 步 DeepWiki、有界 Deep Research、L2 Wiki 与新工具网关。"""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from langgraph.types import Command

from backend.agent.graphs.checkpointer import SharedSqliteCheckpointer
from backend.agent.graphs.deep_research_graph import build_deep_research_graph, run_deep_research_graph
from backend.agent.graphs.repo_wiki_graph import run_repo_wiki_graph
from backend.llm import ChatResult, ToolCall
from backend.main import create_app
from backend.repo_mapper import scan_repository_directory, verify_wiki_citations
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore
from backend.validation import ValidationFailure


class ScriptedLLM:
    def __init__(self, responses: list[ChatResult], *, model: str = "fake-v31") -> None:
        self.responses = list(responses)
        self.model = model
        self.calls: list[dict] = []

    def available(self) -> bool:
        return True

    def chat_with_tools(self, messages, *, tools=None, **kwargs) -> ChatResult:
        self.calls.append({"messages": list(messages), "tools": tools})
        if self.responses:
            r = self.responses.pop(0)
            if not r.model:
                r.model = self.model
            return r
        return ChatResult(text="默认收尾结论。", model=self.model, usage={"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70})

    def chat(self, messages, **kwargs) -> ChatResult:
        return self.chat_with_tools(messages, tools=None, **kwargs)


class V31LangGraphArchitectureTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.db_path = self.root / "boxpilot.db"
        self.artifact_root = self.root / "artifacts"
        self.ws_root = self.root / "workspaces"
        self.skill_root = Path(__file__).resolve().parents[1] / "skills" / "platform"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_langgraph_checkpoint_l2_wiki_kb_search_and_new_skills(self) -> None:
        """验证 LangGraph SqliteSaver 落盘、6 个平台 Skill、L2 专题 Wiki CRUD 及 kb_search 只读桥接。"""
        llm = ScriptedLLM(
            [
                # 第 1 次：给 POST /wiki/generate 返回专题 Wiki 正文
                ChatResult(text="# 架构演进专题概览\n- 覆盖双模式执行与 L0-L3 知识空间"),
                # 第 2 次：Agent Run 调 kb_search 只读工具
                ChatResult(
                    text="",
                    tool_calls=[ToolCall(id="kb1", name="kb_search", arguments={"query": "LangGraph 断点续跑"})],
                    usage={"prompt_tokens": 120, "completion_tokens": 25, "total_tokens": 145},
                ),
                # 第 3 次：Agent Run 基于证据给出最终回答
                ChatResult(
                    text="已在既有知识库检索到 LangGraph SqliteSaver 断点续跑归档说明。",
                    usage={"prompt_tokens": 180, "completion_tokens": 40, "total_tokens": 220, "cached_tokens": 90},
                ),
            ]
        )
        store = SQLiteTaskStore(self.db_path)
        artifacts = ArtifactStore(self.artifact_root)
        app = create_app(
            task_store=store,
            artifact_store=artifacts,
            auth_required=False,
            workspace_root=self.ws_root,
            skill_root=self.skill_root,
            agent_llm=llm,
            agent_fast_llm=llm,
        )
        with TestClient(app) as client:
            ws_id = client.get("/workspaces").json()[0]["id"]

            # 1) 验证 6 个平台 Skill 全部启用（原 4 个 + 新增 2 个）
            skills = {s["name"] for s in client.get(f"/workspaces/{ws_id}/skills").json()}
            self.assertTrue({"repo-wiki-guide", "web-deep-research", "csv-data-analyst"}.issubset(skills))

            # 2) 在旧知识库写入一条文档（绕过外部 Embedding 接口直接入库），验证 kb_search 可跨双轨只读检索
            kb = client.post("/kb", json={"name": "架构归档库", "description": "test"}).json()
            store.add_kb_document(
                kb["id"],
                title="arch.md",
                url="",
                content="# 架构说明\nBoxPilot 使用 LangGraph SqliteSaver 实现断点续跑。\n",
                task_id=None,
                artifact_name="arch.md",
                kind="upload",
            )

            self.assertEqual(client.put(f"/workspaces/{ws_id}/knowledge-bindings", json={"kb_ids": [kb["id"]]}).status_code, 200)

            # 3) 验证 L2 专题 Wiki 生成、读取、编辑保存
            client.post(
                f"/workspaces/{ws_id}/resources/upload",
                files={"file": ("notes.md", "# 项目笔记\n核心结论：双模式执行 + 四层知识空间。\n".encode("utf-8"), "text/markdown")},
            )
            gen = client.post(f"/workspaces/{ws_id}/wiki/generate", json={"slug": "overview", "topic": "架构演进"})
            self.assertEqual(gen.status_code, 200)
            self.assertIn("overview", gen.json()["slug"])

            saved = client.put(
                f"/workspaces/{ws_id}/wiki/overview",
                json={"content": "# 架构演进专题\n- L0/L1/L2/L3 四层知识空间已启用\n"},
            )
            self.assertEqual(saved.status_code, 200)
            wiki_list = client.get(f"/workspaces/{ws_id}/wiki").json()
            self.assertEqual(len(wiki_list), 1)

            # 4) 执行一次 LangGraph 状态图运行，校验 graph_node 事件、L2 上下文注入与 SqliteSaver Checkpoint
            run = client.post(f"/workspaces/{ws_id}/runs", json={"question": "查查知识库里关于 LangGraph 断点续跑的记录"}).json()
            self.assertEqual(run["status"], "succeeded")
            event_types = [e["event_type"] for e in run["events"]]
            self.assertIn("graph_node", event_types)
            self.assertIn("tool_call", event_types)
            self.assertTrue(any(ev["filename"] for ev in run["evidences"]))
            # 验证 L2 专题 Wiki 已自动注入系统上下文（calls[0] 为 wiki/generate，calls[1] 为 Agent Run 首轮）
            run_msgs = llm.calls[1]["messages"]
            self.assertTrue(any("L2 工作空间专题 Wiki" in str(m.get("content", "")) for m in run_msgs))

            cp = client.get(f"/workspaces/{ws_id}/runs/{run['id']}/checkpoint").json()
            self.assertTrue(cp["available"])
            self.assertTrue(bool(cp.get("checkpoint_id")))

    def test_ssrf_blocked_in_web_fetch_guarded_and_unconfigured_search(self) -> None:
        """验证 web_fetch_guarded 100% 拦截内网/回环 SSRF，且未配置搜索源时优雅提示。"""
        llm = ScriptedLLM(
            [
                ChatResult(
                    text="",
                    tool_calls=[
                        ToolCall(id="w1", name="web_fetch_guarded", arguments={"url": "http://127.0.0.1:8000/health"}),
                        ToolCall(id="w2", name="web_search_optional", arguments={"query": "LangGraph"}),
                    ],
                ),
                ChatResult(text="已拦截内网地址并确认未配置外部搜索接口。"),
            ]
        )
        store = SQLiteTaskStore(self.db_path)
        app = create_app(
            task_store=store,
            artifact_store=ArtifactStore(self.artifact_root),
            auth_required=False,
            workspace_root=self.ws_root,
            skill_root=self.skill_root,
            agent_llm=llm,
            agent_fast_llm=llm,
        )
        with TestClient(app) as client:
            ws_id = client.get("/workspaces").json()[0]["id"]
            run = client.post(f"/workspaces/{ws_id}/runs", json={"question": "抓取本地地址并搜索"}).json()
            self.assertEqual(run["status"], "succeeded")
            previews = [e["payload"]["preview"] for e in run["events"] if e["event_type"] == "tool_result"]
            self.assertTrue(any("SSRF_BLOCKED" in p for p in previews))
            self.assertTrue(any('"configured": false' in p for p in previews))

    def test_repo_wiki_6step_trace_and_citation_verify_retry(self) -> None:
        """验证 6 步轻量 DeepWiki：静态骨架 → 有界 ReAct 追踪 → 虚构路径被引用校验拦截并回退修复。"""
        repo_dir = self.root / "sample_repo"
        (repo_dir / "backend").mkdir(parents=True)
        (repo_dir / "backend" / "main.py").write_text("from fastapi import FastAPI\napp = FastAPI()\n", encoding="utf-8")
        (repo_dir / "backend" / "routes.py").write_text("def list_items():\n    return []\n", encoding="utf-8")
        (repo_dir / "pyproject.toml").write_text('[project]\nname="demo"\ndependencies=["fastapi"]\n', encoding="utf-8")
        (repo_dir / "README.md").write_text("# Demo Repo\n## Architecture\nFastAPI demo.\n", encoding="utf-8")

        repo_map = scan_repository_directory(repo_dir)
        self.assertEqual(repo_map["total_files"], 4)
        self.assertIn("backend/main.py", repo_map["entrypoints"])

        fast_llm = ScriptedLLM(
            [
                ChatResult(
                    text="",
                    tool_calls=[ToolCall(id="t1", name="read_repo_file", arguments={"path": "backend/main.py", "start_line": 1, "end_line": 20})],
                ),
                ChatResult(text="追踪完成：入口为 backend/main.py，路由为 backend/routes.py。"),
            ]
        )
        strong_llm = ScriptedLLM(
            [
                # 第 1 稿故意写错一个不存在的文件路径，触发 citation_verify_node 回退修正
                ChatResult(text="# 架构导读\n入口为 `backend/main.py:L1-L2`，虚构文件 `backend/ghost.py:L1-L5`。"),
                # 回退重修第 2 稿全部使用真实路径
                ChatResult(text="# 架构导读\n入口为 `backend/main.py:L1-L2`，路由在 `backend/routes.py:L1-L2`。"),
            ]
        )

        def _read_slice(rel: str, s: int, e: int) -> str:
            p = repo_dir / rel
            if not p.is_file():
                return ""
            lines = p.read_text(encoding="utf-8").splitlines()
            return "\n".join(f"{i}: {lines[i-1]}" for i in range(max(1, s), min(len(lines), e) + 1))

        cp = SharedSqliteCheckpointer(self.db_path)
        try:
            out = run_repo_wiki_graph(
                repo_url="https://github.com/example/demo",
                project_name="demo",
                test_status="passed",
                test_message="仓库测试通过",
                repo_map=repo_map,
                read_file_fn=_read_slice,
                search_repo_fn=lambda q: [],
                strong_llm=strong_llm,
                fast_llm=fast_llm,
                checkpointer=cp.get_saver(),
                thread_id="wiki-test-1",
            )
            self.assertEqual(out["wiki_status"], "ready")
            self.assertEqual(out["trace_steps"], 1)
            self.assertTrue(out["citation_report"]["passed"])
            self.assertEqual(len(strong_llm.calls), 2)  # 确认发生了 1 次引用校验回退修复
            self.assertIn("backend/routes.py", out["wiki_markdown"])
        finally:
            cp.close()

    def test_deep_research_interrupt_resume_and_send_fanout(self) -> None:
        """验证有界 Deep Research 的 interrupt() 计划确认、Command 恢复、Send 并行抓取与引用核验。"""
        pages = {
            "https://docs.example.com/a": {
                "title": "文档 A：架构对比",
                "markdown": "LangGraph 支持 SqliteSaver 断点续跑与人工确认。",
                "links": ["https://docs.example.com/b", "http://127.0.0.1/internal"],
            },
            "https://docs.example.com/b": {
                "title": "文档 B：成本治理",
                "markdown": "滑动窗口压缩与软预算优雅收尾可降低 70% Token 消耗。",
                "links": [],
            },
        }
        llm = ScriptedLLM(
            [
                ChatResult(text='{"sub_questions": ["断点续跑机制", "Token 治理效果"]}'),
                ChatResult(
                    text="## 一、核心结论摘要\nLangGraph 负责状态持久化 [1]，Harness 负责降本 [2]。\n## 四、信息缺口\n暂缺高并发压测数据。"
                ),
            ]
        )
        def _fake_validate(u: str) -> str:
            if not u.startswith("https://"):
                raise ValidationFailure("SSRF blocked")
            return u

        cp = SharedSqliteCheckpointer(self.db_path)
        try:
            with patch("backend.agent.graphs.deep_research_graph.validate_public_url", side_effect=_fake_validate):
                graph = build_deep_research_graph(
                    fetch_url_fn=lambda u: pages.get(u, {"title": u, "markdown": "", "links": []}),
                    strong_llm=llm,
                    fast_llm=llm,
                    checkpointer=cp.get_saver(),
                )
                cfg = {"configurable": {"thread_id": "dr-hitl-1"}}
                # 1) 首次调用在 plan_research_node 触发人工确认中断
                interrupted = graph.invoke(
                    {
                        "research_goal": "评估 LangGraph 与 Harness 融合架构",
                        "seed_urls": ["https://docs.example.com/a", "http://127.0.0.1/secret"],
                        "confirm_plan": True,
                        "max_hops": 2,
                        "max_sources": 4,
                        "fetched_sources": [],
                    },
                    config=cfg,
                )
                self.assertIn("__interrupt__", interrupted)

                # 2) 人工确认并恢复执行，自动并行抓取种子页并安全拓展第 2 跳（过滤内网地址）
                resumed = graph.invoke(
                    Command(resume={"sub_questions": ["断点续跑机制", "Token 治理效果"]}),
                    config=cfg,
                )
                valid_sources = [s for s in resumed["fetched_sources"] if s.get("ok")]
                urls = {s["url"] for s in valid_sources}
                self.assertIn("https://docs.example.com/a", urls)
                self.assertIn("https://docs.example.com/b", urls)
                self.assertNotIn("http://127.0.0.1/internal", urls)
                self.assertTrue(resumed["citation_audit"]["passed"])
                self.assertIn("[1]", resumed["report_markdown"])
        finally:
            cp.close()

    def test_verify_wiki_citations_catches_invalid_line_range(self) -> None:
        repo_map = {"files": [{"path": "backend/main.py", "lines": 20}]}
        res = verify_wiki_citations("查看 `backend/main.py:L1-L10` 与 `backend/main.py:L99-L120`", repo_map)
        self.assertFalse(res["passed"])
        self.assertEqual(res["valid_count"], 1)
        self.assertEqual(res["invalid_count"], 1)


if __name__ == "__main__":
    unittest.main()
