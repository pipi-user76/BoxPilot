"""第二档/第三档任务提速优化专项单元测试。"""

from __future__ import annotations

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from backend.db import InMemoryTaskStore
from backend.llm import ChatResult
from backend.models import TaskStatus, TaskType
from backend.scheduler import TaskRunner
from backend.storage import ArtifactStore
from backend.templates.base import StepDefinition, StepOutcome, TaskContext
from backend.templates.repo_check import RepoCheckTemplate
from backend.templates.web_collect import WebDigestTemplate
from backend.templates.web_compare import WebCompareTemplate
from tests.test_api import FakeSandbox


class _TimedFastLLM:
    def __init__(self, delay_s: float = 0.08) -> None:
        self.delay_s = delay_s
        self.lock = threading.Lock()
        self.calls = 0
        self.active = 0
        self.peak_active = 0

    def available(self) -> bool:
        return True

    def chat(self, messages, **_kwargs) -> ChatResult:
        with self.lock:
            self.active += 1
            if self.active > self.peak_active:
                self.peak_active = self.active
        try:
            time.sleep(self.delay_s)
            with self.lock:
                self.calls += 1
        finally:
            with self.lock:
                self.active -= 1
        user_text = str(messages[-1].get("content") or "")
        # 返回与原文匹配的摘录 JSON，验证并发抽取正常落盘
        snippet = user_text.split("原文：", 1)[-1][:20]
        return ChatResult(
            text=json.dumps({"定位": {"summary": "测试结论", "quote": snippet}}, ensure_ascii=False),
            model="fast-stub",
        )


class _StrongSynthesisLLM:
    def __init__(self) -> None:
        self.calls = 0

    def available(self) -> bool:
        return True

    def chat(self, messages, **_kwargs) -> ChatResult:
        self.calls += 1
        return ChatResult(text="# 对比报告\n\n综合结论 [1][2]。", model="strong-stub")


class PerformanceOptimizationsTests(unittest.TestCase):
    def test_web_compare_short_text_skips_per_page_cards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fast = _TimedFastLLM(delay_s=0.05)
            strong = _StrongSynthesisLLM()
            tpl = WebCompareTemplate(FakeSandbox(), llm=strong, fast_llm=fast)
            ctx = TaskContext(
                task_id="cmp-short",
                params={"dimensions": ["定位", "价格"]},
                artifact_store=ArtifactStore(Path(tmp)),
            )
            ctx.state["dimensions"] = ["定位", "价格"]
            ctx.state["pages"] = [
                {"index": 1, "url": "https://a.example", "title": "A", "markdown": "产品 A 定位轻量。", "visible_text": "产品 A 定位轻量。"},
                {"index": 2, "url": "https://b.example", "title": "B", "markdown": "产品 B 定位企业。", "visible_text": "产品 B 定位企业。"},
            ]
            outcome = tpl._compare(ctx)
            self.assertEqual(fast.calls, 0)
            self.assertEqual(strong.calls, 1)
            self.assertIn("对比报告", ctx.state["compare"]["report"])
            self.assertIsNotNone(outcome)

    def test_web_compare_long_pages_extract_concurrently_with_fast_llm(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fast = _TimedFastLLM(delay_s=0.12)
            strong = _StrongSynthesisLLM()
            tpl = WebCompareTemplate(FakeSandbox(), llm=strong, fast_llm=fast)
            ctx = TaskContext(
                task_id="cmp-long",
                params={"dimensions": ["定位"]},
                artifact_store=ArtifactStore(Path(tmp)),
            )
            ctx.state["dimensions"] = ["定位"]
            long_body = "定位说明：" + ("详细架构与特性对比正文内容。" * 260)
            ctx.state["pages"] = [
                {"index": i, "url": f"https://p{i}.example", "title": f"P{i}", "markdown": long_body, "visible_text": long_body}
                for i in range(1, 5)
            ]
            t0 = time.perf_counter()
            tpl._compare(ctx)
            elapsed = time.perf_counter() - t0
            # 4 并发抽取应出现并行在途调用（peak_active >= 2），避免在 2C4G 容器 CPU 抖动下因绝对墙钟阈值误报
            self.assertEqual(fast.calls, 4)
            self.assertEqual(strong.calls, 1)
            self.assertGreaterEqual(fast.peak_active, 2)
            self.assertLess(elapsed, 1.5)

    def test_repo_check_uv_env_has_persistent_caches(self) -> None:
        tpl = RepoCheckTemplate(FakeSandbox())
        env_str = tpl._uv_env()
        self.assertIn("UV_CACHE_DIR=/home/gem/.cache/uv", env_str)
        self.assertIn("PIP_CACHE_DIR=/home/gem/.cache/pip", env_str)
        self.assertIn("UV_LINK_MODE=copy", env_str)

    def test_scheduler_records_step_timings_and_emits_progress(self) -> None:
        class _TwoStepTpl:
            name = "two_step"
            steps = (
                StepDefinition("阶段一", lambda _ctx: (time.sleep(0.02), StepOutcome(output="ok1"))[1]),
                StepDefinition("阶段二", lambda _ctx: (time.sleep(0.02), StepOutcome(output="ok2"))[1]),
            )

        with tempfile.TemporaryDirectory() as tmp:
            store = InMemoryTaskStore()
            runner = TaskRunner(store, ArtifactStore(Path(tmp)), FakeSandbox())
            runner.register(TaskType.MOCK, _TwoStepTpl())
            task = store.create_task(TaskType.MOCK, {})
            progress_events: list[dict] = []
            runner.run(task.id, on_step_progress=progress_events.append)

            done = store.get_task(task.id)
            assert done is not None
            self.assertEqual(done.status, TaskStatus.SUCCESS)
            timings = done.result["timings"]
            self.assertGreaterEqual(timings["total_ms"], 20)
            self.assertEqual(len(timings["steps"]), 2)
            self.assertEqual([s["step"] for s in timings["steps"]], ["阶段一", "阶段二"])
            phases = [e["phase"] for e in progress_events]
            self.assertEqual(phases, ["step_started", "step_succeeded", "step_started", "step_succeeded"])

    def test_web_digest_screenshot_timeout_and_viewport_fallback(self) -> None:
        class _FallbackShotSandbox(FakeSandbox):
            def __init__(self) -> None:
                super().__init__()
                self.nav_timeouts: list[int] = []
                self.shot_modes: list[bool] = []

            def navigate(self, url: str, timeout_s: int = 30):
                self.nav_timeouts.append(timeout_s)
                return {"success": True, "data": {"title": "GitHub", "status": 200}}

            def take_screenshot(self, destination: Path, full_page: bool = False):
                self.shot_modes.append(full_page)
                if full_page:
                    return {"success": False, "error": {"code": "SCREENSHOT_FAILED", "message": "too tall"}}
                destination.write_bytes(b"\x89PNG\r\n\x1a\nfake-png-data")
                return {"success": True}

        with tempfile.TemporaryDirectory() as tmp:
            sb = _FallbackShotSandbox()
            tpl = WebDigestTemplate(sb)
            ctx = TaskContext(task_id="digest-shot", params={}, artifact_store=ArtifactStore(Path(tmp)))
            ctx.state.update(url="https://github.com/pipi-user76/BoxPilot", lightweight_fetched=True)
            outcome = tpl._capture_screenshot(ctx)
            self.assertEqual(sb.nav_timeouts, [25])
            self.assertEqual(sb.shot_modes, [True, False])
            self.assertEqual(len(outcome.artifacts), 1)
            self.assertEqual(outcome.artifacts[0].filename, "screenshot.png")
            self.assertFalse(ctx.state["full_page"])

    def test_slice_markdown_and_github_source_tag_no_midword_truncation(self) -> None:
        from types import SimpleNamespace
        from backend.agent.tools import ToolGateway
        from backend.templates.web_collect import _slice_markdown_for_llm

        # 1. 20,000 字长文在 32,000 上限内应完整保留不截断
        doc_20k = ("# 标题\n\n段落内容 AGENT_LLM_MODEL=qwen-plus\n\n" * 600)
        self.assertEqual(_slice_markdown_for_llm(doc_20k, 32_000), doc_20k.strip())

        # 2. 超限文本按段落边界保留头尾，不腰斩词元且保留文末配置
        huge = "\n\n".join(f"段落 {i}：配置项 AGENT_LLM_MODEL_{i}" for i in range(400))
        sliced = _slice_markdown_for_llm(huge, 4000)
        self.assertIn("中段省略", sliced)
        self.assertIn("AGENT_LLM_MODEL_399", sliced)

        # 3. GitHub 标题提炼来源标签不再截断为 BoxPilo
        fake_task = SimpleNamespace(
            id="t12345678",
            params={"url": "https://github.com/pipi-user76/BoxPilot"},
            result={"summary": {"title": "GitHub - pipi-user76/BoxPilot: 沙箱调度系统 · GitHub"}},
        )
        tag = ToolGateway._workflow_source_tag(fake_task, 1)
        self.assertEqual(tag, "pipi-user76_BoxPilot")

    def test_web_acceptance_normalizes_dict_and_chinese_checks(self) -> None:
        from backend.agent.tools import ToolGateway
        from backend.inspection import GOALS, validate_config

        # validate_config 遇到 dict 元素应抛 ValueError 而非 TypeError
        with self.assertRaises(ValueError):
            validate_config({"checks": [{"type": "navigation"}]})

        # Agent 传入字典 + 中文别名 + 顶层 expected_text 时应自动归一化并通过校验
        raw = {
            "url": "https://docs.python.org/3/",
            "checks": [
                {"type": "reachability"},
                {"type": "content", "expected_text": "Python"},
                "图片加载",
                "移动端布局",
                "加载性能",
            ],
        }
        normalized = ToolGateway._normalize_web_acceptance_params(raw, GOALS)
        cfg = validate_config(normalized)
        self.assertEqual(cfg["checks"], ["navigation", "content", "images", "responsive", "performance"])
        self.assertEqual(cfg["expected_text"], "Python")


if __name__ == "__main__":
    unittest.main()
