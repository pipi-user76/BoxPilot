"""文件职责：验证输出截断自愈、网页重试与 GitHub 换策略兜底、CSV 容错解析及编排层统一恢复策略。"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import patch

from backend.agent.csv_workflow import _analyze_csv_with_fallback
from backend.agent.planner import PlannedWorkflow, build_execution_plan
from backend.agent.service import AgentService
from backend.llm import ChatResult, LLMClient, LLMError
from backend.scheduler import TaskRunner
from backend.storage import ArtifactStore
from backend.templates.base import StepExecutionError, TaskContext
from backend.templates.web_accept import WebAcceptTemplate
from backend.templates.web_collect import WebDigestTemplate
from backend.templates.web_compare import WebCompareTemplate
from backend.web_fetch import parse_github_repo_url
from tests.support import make_temp_dir, remove_temp_dir


class _FlakyBrowserSandbox:
    """模拟首次导航失败、第二次成功的沙箱。"""

    def __init__(self, fail_times: int = 1, error_code: str = "PAGE_OPEN_FAILED") -> None:
        self.fail_times = fail_times
        self.error_code = error_code
        self.calls = 0

    def navigate(self, url: str, timeout_s: int | None = None) -> dict:
        self.calls += 1
        if self.calls <= self.fail_times:
            return {
                "success": False,
                "data": None,
                "error": {"code": self.error_code, "message": "timeout"},
            }
        return {
            "success": True,
            "data": {"title": "Recovered Title", "status": 200, "load_time_ms": 120.5},
            "error": None,
        }


class ResilienceAndTruncationTests(unittest.TestCase):
    def test_llm_chat_complete_continues_when_truncated_by_length(self) -> None:
        calls: list[dict] = []

        def transport(path: str, payload: dict, timeout: float) -> dict:
            calls.append(payload)
            if len(calls) == 1:
                return {
                    "model": "test-model",
                    "choices": [{"message": {"content": "位置编码实现与理论公式不一致，但正文未"}, "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 700, "total_tokens": 800},
                }
            return {
                "model": "test-model",
                "choices": [{"message": {"content": "解释两者差异的原因。"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 150, "completion_tokens": 20, "total_tokens": 170},
            }

        client = LLMClient(api_key="test-key", model="test-model", transport=transport)
        res = client.chat_complete([{"role": "user", "content": "总结文章"}], max_tokens=700)
        self.assertEqual(len(calls), 2)
        self.assertEqual(res.text, "位置编码实现与理论公式不一致，但正文未解释两者差异的原因。")
        self.assertEqual(res.finish_reason, "stop")
        self.assertEqual(res.usage["completion_tokens"], 720)

    def test_llm_chat_complete_keeps_partial_text_if_continuation_fails(self) -> None:
        state = {"count": 0}

        def transport(path: str, payload: dict, timeout: float) -> dict:
            state["count"] += 1
            if state["count"] == 1:
                return {
                    "model": "test-model",
                    "choices": [{"message": {"content": "已生成的前半段内容"}, "finish_reason": "length"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 20},
                }
            raise RuntimeError("network blip")

        client = LLMClient(api_key="test-key", model="test-model", transport=transport, max_retries=0)
        res = client.chat_complete([{"role": "user", "content": "总结"}], max_tokens=200)
        self.assertEqual(res.text, "已生成的前半段内容")
        self.assertEqual(res.finish_reason, "length")

    def test_parse_github_repo_url(self) -> None:
        self.assertEqual(
            parse_github_repo_url("https://github.com/pipi-user76/BoxPilot"),
            ("pipi-user76", "BoxPilot", ""),
        )
        self.assertEqual(
            parse_github_repo_url("https://github.com/pipi-user76/BoxPilot.git"),
            ("pipi-user76", "BoxPilot", ""),
        )
        self.assertEqual(
            parse_github_repo_url("https://github.com/pipi-user76/BoxPilot/tree/main"),
            ("pipi-user76", "BoxPilot", "main"),
        )
        self.assertIsNone(parse_github_repo_url("https://github.com/pipi-user76/BoxPilot/issues/1"))
        self.assertIsNone(parse_github_repo_url("https://example.com/pipi-user76/BoxPilot"))

    def test_web_digest_open_page_retries_and_falls_back_to_github_api(self) -> None:
        root = make_temp_dir()
        try:
            store = ArtifactStore(root)
            # 1) 首次失败、第二次成功
            flaky = _FlakyBrowserSandbox(fail_times=1)
            tpl = WebDigestTemplate(sandbox=flaky, llm=None)
            ctx = TaskContext(task_id="t1", params={}, artifact_store=store, state={"url": "https://example.com/a"})
            outcome = tpl._open_page(ctx)
            self.assertEqual(flaky.calls, 2)
            self.assertIn("重试成功", outcome.output)
            self.assertEqual(ctx.state["title"], "Recovered Title")

            # 2) GitHub 仓库页两次浏览均失败，自动切换 GitHub API/README 通道
            dead = _FlakyBrowserSandbox(fail_times=5)
            tpl2 = WebDigestTemplate(sandbox=dead, llm=None)
            ctx2 = TaskContext(
                task_id="t2",
                params={},
                artifact_store=store,
                state={"url": "https://github.com/pipi-user76/BoxPilot"},
            )
            fake_gh = {
                "ok": True,
                "status": 200,
                "title": "GitHub - pipi-user76/BoxPilot",
                "markdown": "# pipi-user76/BoxPilot\n\nBoxPilot README",
                "visible_text": "BoxPilot README",
                "load_time_ms": 88.0,
            }
            with patch("backend.web_fetch.fetch_github_repo_fallback", return_value=fake_gh):
                outcome2 = tpl2._open_page(ctx2)
            self.assertIn("GitHub 元信息/README 通道", outcome2.output)
            self.assertTrue(ctx2.state.get("lightweight_fetched"))
            self.assertTrue(ctx2.state.get("skip_screenshot"))
            shot = tpl2._capture_screenshot(ctx2)
            self.assertIn("跳过浏览器整页截图", shot.output)
        finally:
            remove_temp_dir(root)

    def test_web_accept_retries_transient_navigation_without_faking_verdict(self) -> None:
        root = make_temp_dir()
        try:
            store = ArtifactStore(root)
            flaky = _FlakyBrowserSandbox(fail_times=1)
            tpl = WebAcceptTemplate(sandbox=flaky)
            ctx = TaskContext(
                task_id="acc1",
                params={},
                artifact_store=store,
                state={"url": "https://example.com", "expected_title": "Recovered Title"},
            )
            outcome = tpl._open_page(ctx)
            self.assertEqual(flaky.calls, 2)
            self.assertIn("重试成功", outcome.output)
            self.assertEqual(ctx.state["actual_title"], "Recovered Title")
        finally:
            remove_temp_dir(root)

    def test_csv_fallback_handles_semicolon_and_gb18030(self) -> None:
        root = make_temp_dir()
        try:
            csv_path = Path(root) / "gbk_semi.csv"
            csv_path.write_bytes("城市;销量;利润\n北京;120;30\n上海;150;45\n".encode("gb18030"))
            summary = _analyze_csv_with_fallback(csv_path, Path(root))
            self.assertEqual(summary["rows"], 2)
            self.assertEqual(summary["columns"], 3)
        finally:
            remove_temp_dir(root)

    def test_orchestration_fallback_policy_matrix(self) -> None:
        # 1) WEB_DIGEST(GitHub) -> REPO_CHECK
        gh_plan = PlannedWorkflow(
            task_type="WEB_DIGEST",
            params={"url": "https://github.com/pipi-user76/BoxPilot"},
            skill="web-research",
            source="card",
        )
        fb = AgentService._build_fallback_workflow(
            gh_plan,
            {"ok": False, "error": "PAGE_OPEN_FAILED", "data": {"execution_status": "FAILED", "error_code": "PAGE_OPEN_FAILED"}},
        )
        self.assertIsNotNone(fb)
        assert fb is not None
        self.assertEqual(fb[0].task_type, "REPO_CHECK")
        self.assertEqual(fb[0].params["repo_url"], "https://github.com/pipi-user76/BoxPilot")
        self.assertFalse(fb[0].params["install_deps"])

        # 2) REPO_CHECK(install_deps=True) -> install_deps=False
        rc_plan = PlannedWorkflow(
            task_type="REPO_CHECK",
            params={"repo_url": "https://github.com/pipi-user76/BoxPilot", "install_deps": True},
            skill="repo-check",
            source="card",
        )
        fb_rc = AgentService._build_fallback_workflow(
            rc_plan,
            {"ok": False, "error": "INSTALL_TIMEOUT", "data": {"execution_status": "FAILED", "error_code": "STEP_TIMEOUT"}},
        )
        self.assertIsNotNone(fb_rc)
        assert fb_rc is not None
        self.assertFalse(fb_rc[0].params["install_deps"])

        # 3) CSV_ANALYSIS 指定文件名未命中 -> 全量 CSV
        csv_plan = PlannedWorkflow(
            task_type="CSV_ANALYSIS",
            params={"filenames": ["missing.csv"], "goal": "分析"},
            skill="csv-analysis",
            source="card",
        )
        fb_csv = AgentService._build_fallback_workflow(
            csv_plan,
            {"ok": False, "error": "工作区未找到对应的 CSV 文件"},
        )
        self.assertIsNotNone(fb_csv)
        assert fb_csv is not None
        self.assertNotIn("filenames", fb_csv[0].params)

        # 4) SSRF / VALIDATION_ERROR / WEB_ACCEPTANCE 均不得误切换
        self.assertIsNone(
            AgentService._build_fallback_workflow(
                gh_plan,
                {"ok": False, "error": "SSRF blocked", "data": {"error_code": "VALIDATION_ERROR"}},
            )
        )
        acc_plan = PlannedWorkflow(
            task_type="WEB_ACCEPTANCE",
            params={"url": "https://example.com"},
            skill="web-acceptance",
            source="card",
        )
        self.assertIsNone(
            AgentService._build_fallback_workflow(
                acc_plan,
                {"ok": False, "error": "PAGE_OPEN_FAILED", "data": {"error_code": "PAGE_OPEN_FAILED"}},
            )
        )

    def test_planner_respects_explicit_web_digest_on_github_url(self) -> None:
        plan = build_execution_plan(
            question="分析 normal.csv\n整理网页 https://github.com/pipi-user76/BoxPilot",
            cards=[],
            matched_skill_name=None,
            csv_names=["normal.csv"],
            supported_types={"WEB_DIGEST", "WEB_COMPARE", "REPO_CHECK", "WEB_ACCEPTANCE"},
            already_profiled_csv=False,
        )
        types = [w.task_type for w in plan.workflows]
        self.assertEqual(types, ["CSV_ANALYSIS", "WEB_DIGEST"])
        self.assertEqual(plan.workflows[1].params["url"], "https://github.com/pipi-user76/BoxPilot")

        repo_plan = build_execution_plan(
            question="检查仓库 https://github.com/pipi-user76/BoxPilot",
            cards=[],
            matched_skill_name=None,
            csv_names=[],
            supported_types={"WEB_DIGEST", "WEB_COMPARE", "REPO_CHECK", "WEB_ACCEPTANCE"},
            already_profiled_csv=False,
        )
        self.assertEqual([w.task_type for w in repo_plan.workflows], ["REPO_CHECK"])

    def test_web_compare_falls_back_to_non_streaming_chat_when_stream_fails(self) -> None:
        class _StreamBrokenLLM:
            def available(self) -> bool:
                return True

            def chat_stream(self, messages, max_tokens=2000):
                raise RuntimeError("SSE stream disconnected")

            def chat(self, messages, max_tokens=2000, timeout=None, retries=None):
                return ChatResult(text="标题：语录对比\n\n## 核心差异\n\n两页作者与标签分布存在显著差异 [1][2]。")

            def chat_complete(self, messages, max_tokens=2000):
                return self.chat(messages, max_tokens=max_tokens)

        root = make_temp_dir()
        try:
            store = ArtifactStore(root)
            tpl = WebCompareTemplate(sandbox=_FlakyBrowserSandbox(), llm=_StreamBrokenLLM())
            ctx = TaskContext(
                task_id="cmp1",
                params={"dimensions": ["作者", "标签"]},
                artifact_store=store,
                state={
                    "dimensions": ["作者", "标签"],
                    "pages": [
                        {"index": 1, "url": "https://quotes.toscrape.com/page/1/", "title": "Page 1", "markdown": "Albert Einstein quote", "visible_text": "Albert Einstein quote"},
                        {"index": 2, "url": "https://quotes.toscrape.com/page/2/", "title": "Page 2", "markdown": "Marilyn Monroe quote", "visible_text": "Marilyn Monroe quote"},
                    ],
                },
            )
            outcome = tpl._compare(ctx)
            self.assertFalse(ctx.state["compare"]["degraded"])
            self.assertIn("核心差异", ctx.state["compare"]["report"])
            self.assertIn("已生成对比分析", outcome.output)
        finally:
            remove_temp_dir(root)

    def test_web_digest_writes_fallback_digest_md_when_llm_fails_and_avoids_double_retry(self) -> None:
        class _FailingLLM:
            def available(self) -> bool:
                return True

            def chat(self, messages, **kwargs):
                raise LLMError("LLM_TIMEOUT", "timeout")

        root = make_temp_dir()
        try:
            store = ArtifactStore(root)
            # 1) 模型超时时仍应降级产出 digest.md，避免只留截图无导读
            tpl = WebDigestTemplate(sandbox=_FlakyBrowserSandbox(), llm=_FailingLLM())
            ctx = TaskContext(
                task_id="dg1",
                params={},
                artifact_store=store,
                state={
                    "url": "https://example.com/article",
                    "title": "示例文章",
                    "http_status": 200,
                    "load_time_ms": 80.0,
                    "extraction": "trafilatura",
                    "full_page": False,
                    "article": "# 示例文章\n\n这是一篇包含核心事实与结构说明的测试正文内容。",
                    "screenshot_spec": None,
                },
            )
            outcome = tpl._write_report(ctx)
            names = [a.filename for a in outcome.artifacts]
            self.assertIn("digest.md", names)
            digest_content = store.resolve("dg1", "digest.md").read_text(encoding="utf-8")
            self.assertIn("核心摘录", digest_content)

            # 2) 非 GitHub 页面穷尽浏览器重试后抛 PAGE_OPEN_EXHAUSTED，不在调度器 AUTO_RETRY_CODES 中，避免整任务重复白跑
            dead = _FlakyBrowserSandbox(fail_times=5)
            tpl_dead = WebDigestTemplate(sandbox=dead, llm=None)
            ctx_dead = TaskContext(task_id="dg2", params={}, artifact_store=store, state={"url": "https://example.com/down"})
            with self.assertRaises(StepExecutionError) as cm:
                tpl_dead._open_page(ctx_dead)
            self.assertEqual(cm.exception.code, "PAGE_OPEN_EXHAUSTED")
            self.assertNotIn("PAGE_OPEN_EXHAUSTED", TaskRunner.AUTO_RETRY_CODES)
        finally:
            remove_temp_dir(root)

    def test_deep_research_recovers_from_provider_content_filter_400(self) -> None:
        from backend.agent.graphs.deep_research_graph import run_deep_research_graph

        class _FilterOnRawBodyLLM:
            def __init__(self) -> None:
                self.calls = 0

            def available(self) -> bool:
                return True

            def chat(self, messages, **kwargs):
                self.calls += 1
                joined = "\n".join(str(m.get("content") or "") for m in messages)
                if "RAW_UNSAFE_EXTERNAL_SNIPPET" in joined:
                    raise LLMError("LLM_HTTP_ERROR", "模型服务返回 400 (Input data may contain inappropriate content.)")
                return ChatResult(text="> **核心结论**：通过多源交叉验证与引用锚定控制幻觉。\n\n## 一、核心要点\n- 要点一")

        llm = _FilterOnRawBodyLLM()
        fake_fetch = lambda url, **kw: {
            "ok": True,
            "url": url,
            "title": "LLM 溯源方法",
            "markdown": "RAW_UNSAFE_EXTERNAL_SNIPPET " + ("正文内容 " * 40),
            "links": [],
        }
        with patch("backend.agent.graphs.deep_research_graph.validate_public_url", side_effect=lambda u: u):
            out = run_deep_research_graph(
                research_goal="怎么控制来源可信度、减少幻觉",
                seed_urls=["https://example.com/rag"],
                strong_llm=llm,
                fast_llm=llm,
                fetch_url_fn=fake_fetch,
                max_hops=0,
                max_sources=1,
            )
        self.assertFalse(out["degraded"])
        self.assertIn("安全过滤提示", out["report_markdown"])
        self.assertIn("核心结论", out["report_markdown"])

    def test_deep_research_filters_irrelevant_search_results_and_off_topic_bodies(self) -> None:
        from backend.agent.graphs.deep_research_graph import (
            _build_clean_search_queries,
            run_deep_research_graph,
        )
        from backend.web_search import SearchResultItem

        queries = _build_clean_search_queries(
            "深度研究：网页爬虫 + LLM 摘要做深度研究，怎么控制来源可信度、减少幻觉，引用溯源怎么做？",
            ["核心概念与背景：RAG 引用溯源与幻觉评测"],
        )
        self.assertTrue(queries)
        self.assertIn("LLM", queries[0])
        self.assertNotIn("深度研究：", queries[0])

        class _NoisySearch:
            def available(self) -> bool:
                return True

            def search(self, query: str, *, max_results: int = 6):
                return [
                    SearchResultItem("用户登录 - 某站点", "https://example.com/login", "请登录", "bing"),
                    SearchResultItem("今日美食菜谱推荐", "https://example.com/food-recipe", "红烧肉做法大全", "bing"),
                    SearchResultItem("LLM 幻觉控制与引用溯源最佳实践", "https://example.com/llm-citation-guide", "讲解 RAG 摘要可信度与引用溯源", "bing"),
                    SearchResultItem("看似擦边但正文跑题的页面", "https://example.com/llm-clickbait", "LLM 减少幻觉 广告", "bing"),
                ]

        class _SimpleLLM:
            def available(self) -> bool:
                return True

            def chat(self, messages, **kwargs):
                return ChatResult(text="> **核心结论**：通过引用锚定降低幻觉 [1]。\n\n## 五、参考文献\n- [1] [LLM 幻觉控制与引用溯源最佳实践](https://example.com/llm-citation-guide)")

        def _fake_fetch(url: str):
            if "llm-citation-guide" in url:
                return {
                    "ok": True,
                    "url": url,
                    "title": "LLM 幻觉控制与引用溯源最佳实践",
                    "markdown": "使用网页爬虫与 LLM 摘要时，通过来源可信度评分、RAG 减少幻觉与严格引用溯源可显著提升质量。" * 4,
                    "links": ["https://example.com/about", "https://example.com/privacy"],
                }
            return {
                "ok": True,
                "url": url,
                "title": "促销活动首页",
                "markdown": "全场五折包邮限时秒杀，立即抢购新款运动鞋和家居用品。" * 6,
                "links": [],
            }

        with patch("backend.agent.graphs.deep_research_graph.validate_public_url", side_effect=lambda u: u):
            out = run_deep_research_graph(
                research_goal="网页爬虫 + LLM 摘要做深度研究，怎么控制来源可信度、减少幻觉，引用溯源怎么做？",
                seed_urls=[],
                strong_llm=_SimpleLLM(),
                fast_llm=_SimpleLLM(),
                fetch_url_fn=_fake_fetch,
                search_provider=_NoisySearch(),
                max_hops=1,
                max_sources=4,
            )
        urls = [s["url"] for s in out["sources"]]
        self.assertEqual(urls, ["https://example.com/llm-citation-guide"])
        # 跑题页应被标记为 OFF_TOPIC 过滤掉，不进入有效来源
        failed = [s for s in out["all_attempted_sources"] if not s.get("ok")]
        self.assertTrue(any("OFF_TOPIC" in str(s.get("error") or "") for s in failed))

    def test_deep_research_still_searches_web_when_seed_urls_are_provided(self) -> None:
        from backend.agent.graphs.deep_research_graph import run_deep_research_graph
        from backend.web_search import SearchResultItem, _unwrap_bing_href
        import base64

        # 1) Bing 跳转链接 Base64 解码
        real_url = "https://arxiv.org/abs/2405.02228"
        b64 = base64.urlsafe_b64encode(real_url.encode("utf-8")).decode("ascii").rstrip("=")
        self.assertEqual(_unwrap_bing_href(f"https://www.bing.com/ck/a?!&&u=a1{b64}&ntb=1"), real_url)

        # 2) 用户给了 1 个种子 URL，max_sources=4，仍应通过 search_public 补充其他高相关来源
        class _PublicOnlySearch:
            def __init__(self) -> None:
                self.called = 0

            def available(self) -> bool:
                return False

            def search_public(self, query: str, *, max_results: int = 6):
                self.called += 1
                return [
                    SearchResultItem(
                        "FACTUM: Citation Hallucination Detection in RAG",
                        "https://arxiv.org/abs/2601.05866",
                        "Mechanism for RAG hallucination control and citation attribution.",
                        "arxiv",
                    ),
                ]

        class _SimpleLLM:
            def available(self) -> bool:
                return True

            def chat(self, messages, **kwargs):
                return ChatResult(text='{"sub_questions":["如何减少RAG幻觉"],"search_queries":["RAG citation hallucination"],"focus_terms":["citation","hallucination","幻觉","引用溯源"]}')

        search_cli = _PublicOnlySearch()

        def _fake_fetch(url: str):
            return {
                "ok": True,
                "url": url,
                "title": f"RAG citation hallucination guide ({url})",
                "markdown": "本文详细探讨 RAG 系统中 hallucination 幻觉控制与 citation 引用溯源方法。" * 4,
                "links": [],
            }

        out = run_deep_research_graph(
            research_goal="RAG 减少幻觉与引用溯源方案",
            seed_urls=["https://example.com/user-seed"],
            strong_llm=_SimpleLLM(),
            fast_llm=_SimpleLLM(),
            fetch_url_fn=_fake_fetch,
            search_provider=search_cli,
            max_hops=1,
            max_sources=4,
        )
        self.assertGreaterEqual(search_cli.called, 1)
        urls = {s["url"] for s in out["sources"]}
        self.assertIn("https://example.com/user-seed", urls)
        self.assertIn("https://arxiv.org/abs/2601.05866", urls)

        # 3) planner 对齐 deepresearch / 技术选型 触发 web-deep-research Skill
        plan = build_execution_plan(
            question="帮我做一次 deepresearch：RAG 减少幻觉与引用溯源技术选型",
            cards=[],
            matched_skill_name=None,
            csv_names=[],
            supported_types={"WEB_DIGEST", "WEB_COMPARE", "REPO_CHECK", "WEB_ACCEPTANCE"},
            already_profiled_csv=False,
        )
        self.assertEqual(len(plan.workflows), 1)
        self.assertEqual(plan.workflows[0].task_type, "WEB_DIGEST")
        self.assertEqual(plan.workflows[0].params.get("mode"), "deep_research")
        self.assertEqual(plan.workflows[0].skill, "web-deep-research")


if __name__ == "__main__":
    unittest.main()
