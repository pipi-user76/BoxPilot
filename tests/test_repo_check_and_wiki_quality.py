"""仓库体检重型依赖精准识别、冒烟防误报与架构导读 Wiki 标准化回归测试。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from backend.agent.graphs.repo_wiki_graph import (
    _normalize_wiki_markdown,
    _sanitize_mermaid_flowchart,
    _sanitize_mermaid_mindmap,
    run_repo_wiki_graph,
)
from backend.llm import ChatResult
from backend.repo_mapper import verify_wiki_citations
from backend.templates.repo_check import (
    _REPO_INSPECTOR,
    _SANDBOX_SMOKE_SCRIPT,
    detect_heavy_ml_deps,
    partition_heavy_ml_deps,
)


class RepoCheckAndWikiQualityTests(unittest.TestCase):
    def test_heavy_ml_dep_precision_avoids_lightweight_and_optional_false_positives(self) -> None:
        # 轻量纯 Python 包与可选 extra 条件依赖不误判为重型 AI/GPU 依赖
        light_list = [
            "fastapi>=0.115",
            "spacy>=3.7",
            "transformers>=4.40",
            "diffusers>=0.30",
            "unstructured>=0.14",
            'torch>=2.4; extra == "gpu"',
        ]
        self.assertEqual(detect_heavy_ml_deps(light_list), [])

        # 真正重型包与带重型 extras 的声明能准确拆分
        mixed_list = [
            "fastapi>=0.115",
            "pydantic>=2.0",
            "docling>=2.145,<3",
            "transformers[torch]>=4.40",
            "unstructured[local-inference]>=0.14",
            "nvidia-cublas-cu12>=12.0",
        ]
        heavy, light = partition_heavy_ml_deps(mixed_list)
        self.assertEqual(heavy, ["docling", "transformers", "unstructured", "nvidia-cublas-cu12"])
        self.assertEqual(light, ["fastapi>=0.115", "pydantic>=2.0"])

    def test_repo_inspector_scopes_python_deps_and_filters_skip_deps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 根目录只有轻量 Python 依赖，examples 子目录与前端 package.json 不应污染 python_dependencies
            (root / "pyproject.toml").write_text(
                '[project]\nname = "demo-app"\ndependencies = ["fastapi>=0.115", "docling>=2.145"]\n',
                encoding="utf-8",
            )
            (root / "examples").mkdir()
            (root / "examples" / "requirements.txt").write_text("torch==2.5.1\nvllm>=0.6\n", encoding="utf-8")
            (root / "frontend").mkdir()
            (root / "frontend" / "package.json").write_text(
                '{"name": "demo-ui", "dependencies": {"react": "^19.0", "torch": "^0.1"}}',
                encoding="utf-8",
            )

            insp = root / "read_repo.py"
            insp.write_text(_REPO_INSPECTOR, encoding="utf-8")

            proc_meta = subprocess.run([sys.executable, str(insp), str(root)], capture_output=True, text=True, check=False)
            self.assertEqual(proc_meta.returncode, 0, proc_meta.stderr)
            meta = json.loads(proc_meta.stdout.strip())
            self.assertEqual(meta["python_dependencies"], ["fastapi>=0.115", "docling>=2.145"])
            self.assertNotIn("torch==2.5.1", meta["python_dependencies"])

            # --lines 模式下通过 BOXPILOT_SKIP_DEPS 精确剔除重型包
            env = dict(os.environ, BOXPILOT_SKIP_DEPS="docling")
            proc_lines = subprocess.run(
                [sys.executable, str(insp), str(root), "--lines"],
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            self.assertEqual(proc_lines.returncode, 0, proc_lines.stderr)
            lines = [ln.strip() for ln in proc_lines.stdout.splitlines() if ln.strip()]
            self.assertEqual(lines, ["fastapi>=0.115"])

    def test_smoke_script_ignores_function_lazy_try_and_type_checking_imports(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / "backend"
            pkg.mkdir()
            (pkg / "worker.py").write_text(
                "from __future__ import annotations\n"
                "from typing import TYPE_CHECKING\n"
                "import json\n"
                "if TYPE_CHECKING:\n"
                "    import fake_type_only_pkg\n"
                "try:\n"
                "    import fake_optional_pkg\n"
                "except ImportError:\n"
                "    fake_optional_pkg = None\n"
                "def run():\n"
                "    from playwright.sync_api import sync_playwright\n"
                "    return sync_playwright\n",
                encoding="utf-8",
            )
            smoke_py = root / "smoke.py"
            smoke_out = root / "smoke.json"
            smoke_py.write_text(_SANDBOX_SMOKE_SCRIPT, encoding="utf-8")
            proc = subprocess.run(
                [sys.executable, str(smoke_py), str(root), str(smoke_out), "1", ""],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(smoke_out.read_text(encoding="utf-8"))
            self.assertEqual(data["status"], "passed")
            self.assertEqual(data["missing_imports"], [])

    def test_wiki_normalization_fixes_mermaid_meta_text_and_truncation(self) -> None:
        repo_map = {
            "total_files": 5,
            "languages": {"Python": 5},
            "top_directories": {"backend": 5},
            "entrypoints": ["backend/main.py"],
            "route_files": ["backend/routes.py"],
            "core_files": ["backend/service.py"],
            "dependencies": ["fastapi>=0.115"],
            "files": [
                {"path": "backend/main.py", "lines": 120, "summary": "应用入口"},
                {"path": "backend/routes.py", "lines": 80, "summary": "接口路由"},
                {"path": "backend/service.py", "lines": 90, "summary": "核心服务"},
            ],
        }
        broken_md = (
            "```markdown\n"
            "> 本次已删除上一稿中不存在的 `routes_xxx.py` 引用。\n\n"
            "## 一、项目定位与全景架构\n\n"
            "示例项目。\n\n"
            "```mermaid\n"
            "mindmap\n"
            "  root((Demo))\n"
            "    后端服务\n"
            "      FastAPI 主应用 `backend/main.py`\n"
            "      核心路由 `backend/routes.py`\n"
            "      核心服务\n"
            "```\n\n"
            "```mermaid\n"
            "flowchart TD\n"
            "  subgraph “前端层” [Frontend]\n"
            "    A[FastAPI App<br>`backend/main.py`] --> B[Router<br>`/api/*`]\n"
            "  end\n"
            "```\n\n"
            "## 三、核心模块职责\n\n"
            "| 领域 | 文件 |\n"
            "| --- | --- |\n"
            "| 入口 | `backend/main.py` |\n"
            "| **被截断的残行\n"
            "*Generated by DeepWiki Architect v2.3*\n"
            "```"
        )
        normalized = _normalize_wiki_markdown(
            broken_md,
            repo_url="https://github.com/example/demo",
            project_name="Demo",
            test_status="passed",
            test_message="仓库测试通过",
            repo_map=repo_map,
        )
        self.assertTrue(normalized.startswith("# Demo 项目架构导读"))
        self.assertNotIn("上一稿", normalized)
        self.assertNotIn("Generated by DeepWiki", normalized)
        self.assertNotIn("“", normalized)
        self.assertNotIn("| **被截断的残行", normalized)
        self.assertIn('subgraph S1["前端层 · Frontend"]', normalized)
        self.assertIn('A["FastAPI App<br/>backend/main.py"]', normalized)
        self.assertIn("## 五、本次体检联动与风险提示", normalized)
        self.assertIn("仓库测试通过", normalized)
        # mindmap 不应残留反引号路径
        mm_part = normalized.split("```mermaid\n", 1)[1].split("```", 1)[0]
        self.assertNotIn("`", mm_part)
        self.assertNotIn("backend/main.py", mm_part)

    def test_wiki_graph_prefers_chat_complete_and_citation_verify_reduces_false_positives(self) -> None:
        repo_map = {
            "total_files": 4,
            "languages": {"Python": 4},
            "top_directories": {"backend": 4},
            "entrypoints": ["backend/main.py"],
            "route_files": ["backend/a/router.py", "backend/b/router.py"],
            "core_files": ["backend/service.py"],
            "dependencies": ["fastapi"],
            "files": [
                {"path": "backend/main.py", "lines": 100, "summary": "入口"},
                {"path": "backend/a/router.py", "lines": 60, "summary": "A 路由"},
                {"path": "backend/b/router.py", "lines": 80, "summary": "B 路由"},
                {"path": "backend/service.py", "lines": 90, "summary": "服务"},
            ],
        }

        class _CompleteStubLLM:
            def __init__(self) -> None:
                self.used_complete = False

            def available(self) -> bool:
                return True

            def chat_with_tools(self, messages, tools=None, max_tokens=2000, timeout=120):
                return ChatResult(text="已完成源码追踪。", model="stub-fast")

            def chat_complete(self, messages, max_tokens=4096, timeout=90, max_continuations=2, continuation_tokens=2048):
                self.used_complete = True
                return ChatResult(
                    text=(
                        "# Demo 项目架构导读\n\n"
                        "## 一、项目定位与全景架构\n\n"
                        "依据 `backend/main.py:L1-L50`、多路由 `router.py:L1-L50` 与产物 `repo-map.json`、`check-report.md`。\n\n"
                        "## 四、二次开发与扩展修改指南\n\n"
                        "- 新增模块可参考 `backend/agent/custom_graph.py`（新建）或 `frontend/dist/version.json`。\n\n"
                        "## 五、本次体检联动与风险提示\n\n"
                        "- 状态：`passed`。\n"
                    ),
                    model="stub-strong",
                )

        stub = _CompleteStubLLM()
        out = run_repo_wiki_graph(
            repo_url="https://github.com/example/demo",
            project_name="Demo",
            test_status="passed",
            test_message="仓库测试通过",
            repo_map=repo_map,
            read_file_fn=lambda p, s, e: "",
            search_repo_fn=lambda q: [],
            strong_llm=stub,
            fast_llm=stub,
        )
        self.assertTrue(stub.used_complete)
        self.assertEqual(out["wiki_status"], "ready")
        self.assertTrue(out["citation_report"]["passed"], out["citation_report"])
        self.assertNotIn("引用自动核验说明", out["wiki_markdown"])

        # 真正捏造的文件与越界行号仍必须被拦截
        bad_cite = verify_wiki_citations("参考 `backend/nonexistent.py` 和 `backend/main.py:L999`。", repo_map)
        self.assertFalse(bad_cite["passed"])
        self.assertEqual(bad_cite["invalid_count"], 2)

        # 损坏的 flowchart / mindmap 自动回退为确定性合法图表
        fc_fb = _sanitize_mermaid_flowchart("flowchart TD\n  subgraph A\n    X --> Y", "Demo", repo_map)
        self.assertIn("subgraph L0", fc_fb)
        mm_fb = _sanitize_mermaid_mindmap("not-a-mindmap", "Demo", repo_map)
        self.assertIn("mindmap", mm_fb)


if __name__ == "__main__":
    unittest.main()
