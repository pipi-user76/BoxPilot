"""验收 v2 的真实规则语义、API、隔离与产物回归。"""

import copy
import json
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.db import InMemoryTaskStore
from backend.inspection import GOALS, evaluate, validate_config
from backend.main import create_app
from backend.storage import ArtifactStore
from tests.support import make_temp_dir, remove_temp_dir
from tests.test_templates import TemplateSandbox


def observation():
    desktop = {
        "status": 200,
        "final_url": "https://example.com/",
        "title": "Example",
        "content": {
            "visible_count": 5,
            "text_length": 200,
            "selector_visible": True,
            "expected_found": True,
        },
        "images": {"items": [{"state": "loaded"}]},
        "network": [],
        "console": [],
        "layout": {"overflow": [], "key_missing": False, "occluded": False},
        "timing": {"dom_ms": 100, "load_ms": 200},
    }
    return {
        "views": {"desktop": desktop, "mobile": copy.deepcopy(desktop)},
        "performance": [desktop["timing"]],
    }


class InspectionRules(unittest.TestCase):
    def test_missing_observations_and_screenshot_are_incomplete(self):
        cfg = validate_config({"checks": ["console"]})
        self.assertEqual(evaluate(cfg, {}, "https://example.com")["overall"], "ERROR")
        raw = observation()
        raw["views"]["desktop"]["screenshot_error"] = "download failed"
        report = evaluate(cfg, raw, "https://example.com")
        self.assertEqual(report["overall"], "ERROR")
        self.assertFalse(report["passed"])
        self.assertTrue(report["evidence_errors"])

    def check(self, goals, mutate=None, options=None):
        cfg = validate_config(
            {
                "checks": goals,
                "expected_title": "example",
                "check_options": options or {},
            }
        )
        raw = observation()
        if mutate:
            mutate(raw)
        return evaluate(cfg, raw, "https://example.com/")

    def test_all_goals_and_no_unselected_results(self):
        r = self.check(list(GOALS), options={"threshold_ms": 500})
        self.assertEqual(r["overall"], "PASS")
        self.assertEqual(len(r["checks"]), 8)
        self.assertEqual(len(self.check(["images"])["checks"]), 1)

    def test_404_does_not_pass_even_with_valid_title(self):
        r = self.check(
            ["navigation", "title"], lambda r: r["views"]["desktop"].update(status=404)
        )
        self.assertFalse(r["passed"])
        self.assertEqual(r["overall"], "FAIL")

    def test_unknown_status_is_incomplete(self):
        self.assertEqual(
            self.check(
                ["navigation"], lambda r: r["views"]["desktop"].update(status=None)
            )["overall"],
            "ERROR",
        )

    def test_cross_domain_without_business_rule_warns(self):
        self.assertEqual(
            self.check(
                ["navigation"],
                lambda r: r["views"]["desktop"].update(
                    final_url="https://other.example/"
                ),
            )["overall"],
            "WARN",
        )

    def test_content_required_text(self):
        self.assertEqual(
            self.check(
                ["content"],
                lambda r: r["views"]["desktop"]["content"].update(expected_found=False),
                {"expected_text": "missing"},
            )["overall"],
            "FAIL",
        )

    def test_lazy_images_are_not_passed(self):
        self.assertEqual(
            self.check(
                ["images"],
                lambda r: r["views"]["desktop"]["images"].update(
                    items=[{"state": "unobserved"}]
                ),
            )["overall"],
            "WARN",
        )

    def test_missing_image_not_same_as_no_images(self):
        self.assertEqual(
            self.check(
                ["images"],
                lambda r: r["views"]["desktop"]["images"].update(
                    items=[{"state": "failed"}]
                ),
            )["overall"],
            "FAIL",
        )
        self.assertEqual(
            self.check(
                ["images"], lambda r: r["views"]["desktop"]["images"].update(items=[])
            )["overall"],
            "NA",
        )

    def test_console_noise_and_ignore(self):
        def change(r):
            r["views"]["desktop"]["console"] = [{"message": "analytics broken"}]

        self.assertEqual(self.check(["console"], change)["overall"], "WARN")
        self.assertEqual(
            self.check(["console"], change, {"ignore_errors": "analytics"})["overall"],
            "PASS",
        )

    def test_critical_http_error_and_missing_request(self):
        options = {"critical_request": "/api/products"}
        self.assertEqual(self.check(["network"], options=options)["overall"], "FAIL")

        def change(r):
            r["views"]["desktop"]["network"] = [
                {
                    "url": "https://example.com/api/products",
                    "status": 500,
                    "error": None,
                }
            ]

        self.assertEqual(self.check(["network"], change, options)["overall"], "FAIL")

    def test_mobile_incomplete_and_overflow(self):
        self.assertEqual(
            self.check(["responsive"], lambda r: r["views"].pop("mobile"))["overall"],
            "ERROR",
        )
        self.assertEqual(
            self.check(
                ["responsive"],
                lambda r: r["views"]["mobile"]["layout"].update(
                    overflow=[{"tag": "DIV"}]
                ),
            )["overall"],
            "WARN",
        )

    def test_timing_samples_and_threshold(self):
        self.assertEqual(self.check(["performance"])["overall"], "WARN")
        self.assertEqual(
            self.check(["performance"], options={"samples": 3})["overall"], "ERROR"
        )
        self.assertEqual(
            self.check(["performance"], options={"threshold_ms": 50})["overall"], "FAIL"
        )

    def test_browser_unavailable_never_passes(self):
        self.assertEqual(
            self.check(list(GOALS), lambda r: r.update(error="browser missing"))[
                "counts"
            ]["ERROR"],
            8,
        )

    def test_config_rejects_invalid_selections_and_ranges(self):
        for p in (
            {"checks": []},
            {"checks": ["fake"]},
            {"checks": ["title"]},
            {"checks": ["performance"], "check_options": {"samples": 2}},
            {"checks": ["content"], "check_options": {"wait_seconds": 999}},
        ):
            with self.subTest(p=p), self.assertRaises(ValueError):
                validate_config(p)


class InspectionAPI(unittest.TestCase):
    def test_ai_grounding_and_issue_citation(self):
        from backend.models import TaskStatus, TaskType
        from backend.task_chat import TaskChatService
        from tests.test_task_chat import FakeLLM

        t = self.store.create_task(
            TaskType.WEB_ACCEPTANCE, {"checks": ["network"]}, owner_id="local"
        )
        cfg = validate_config(
            {
                "checks": ["network"],
                "check_options": {"critical_request": "/api/products"},
            }
        )
        report = evaluate(cfg, observation(), "https://example.com")
        self.client.app.state.artifact_store.write_text(
            t.id, "acceptance.json", json.dumps(report, ensure_ascii=False)
        )
        self.store.finish_task(
            t.id,
            TaskStatus.SUCCESS,
            {"summary": dict(report, kind="web_acceptance")},
            None,
            None,
        )
        t = self.store.get_task(t.id)
        llm = FakeLLM("关键接口没有出现，应先检查接口调用 [I-001]。")
        service = TaskChatService(self.store, self.client.app.state.artifact_store, llm)
        reply = service.ask(t, "哪些接口需要优先处理？")
        self.assertIn("[I-001]", reply.content)
        prompt = llm.prompts[0][0]["content"]
        self.assertIn("/api/products", prompt)
        self.assertIn("不重新执行检查", prompt)
        self.assertIn("network", prompt)

    def setUp(self):
        self.root = make_temp_dir()
        self.store = InMemoryTaskStore()
        self.sandbox = TemplateSandbox()
        self.sandbox.inspect_webpage = lambda task_id, cfg: observation()
        self.client = TestClient(
            create_app(
                task_store=self.store,
                artifact_store=ArtifactStore(self.root),
                adapter=self.sandbox,
                auth_required=False,
            )
        )
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        remove_temp_dir(self.root)

    def test_create_artifacts_chat_and_batch_config(self):
        params = {
            "checks": ["navigation", "images"],
            "check_options": {"expected_domain": "example.com"},
        }
        with patch(
            "backend.validation.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("93.184.216.34", 443))],
        ):
            response = self.client.post(
                "/tasks",
                json={
                    "task_type": "WEB_ACCEPTANCE",
                    "params": dict(params, url="https://example.com/"),
                },
            )
            self.assertEqual(response.status_code, 202, response.text)
            task = self.client.get("/tasks/" + response.json()["id"]).json()
            self.assertEqual(task["status"], "SUCCESS", task)
            self.assertEqual(task["result"]["summary"]["report_version"], 2)
            names = {a["filename"] for a in task["artifacts"]}
            self.assertTrue(
                {
                    "acceptance.json",
                    "inspection-report.md",
                    "issues.csv",
                    "navigation.json",
                    "images.json",
                }
                <= names
            )
            self.assertNotIn("console.json", names)
            seed = self.client.get("/tasks/" + task["id"] + "/chat").json()["messages"][
                0
            ]["content"]
            self.assertIn("本次所选检查", seed)
            batch = self.client.post(
                "/tasks/batch",
                json={
                    "task_type": "WEB_ACCEPTANCE",
                    "targets": ["https://example.com/a", "https://example.com/b"],
                    "inspection_params": params,
                    "batch_name": "test",
                },
            )
            self.assertEqual(batch.status_code, 202, batch.text)
            for item in batch.json()["items"]:
                t = self.client.get("/tasks/" + item["task_id"]).json()
                self.assertEqual(t["params"]["checks"], params["checks"])

    def test_invalid_config_rejected_before_task_created(self):
        r = self.client.post(
            "/tasks",
            json={
                "task_type": "WEB_ACCEPTANCE",
                "params": {"url": "https://example.com", "checks": []},
            },
        )
        self.assertEqual(r.status_code, 422)

    def test_missing_runtime_retains_incomplete_report(self):
        self.sandbox.inspect_webpage = lambda *args: {
            "error": "missing runtime",
            "views": {},
        }
        with patch(
            "backend.validation.socket.getaddrinfo",
            return_value=[(2, 1, 6, "", ("93.184.216.34", 443))],
        ):
            r = self.client.post(
                "/tasks",
                json={
                    "task_type": "WEB_ACCEPTANCE",
                    "params": {"url": "https://example.com", "checks": ["network"]},
                },
            )
        t = self.client.get("/tasks/" + r.json()["id"]).json()
        self.assertEqual(t["result"]["summary"]["overall"], "ERROR")
        self.assertNotIn("page.png", [a["filename"] for a in t["artifacts"]])
