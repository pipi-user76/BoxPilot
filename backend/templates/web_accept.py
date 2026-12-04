"""文件职责：网页应用验收模板。

输入 URL 和预期标题，执行页面访问、标题比对与截图。页面访问或截图失败属于任务失败；
标题不匹配属于有效验收结果，任务仍然成功并生成包含 failed 结论的报告。
"""

from __future__ import annotations

import json
from backend.inspection import validate_config, evaluate, write_reports, LABELS
from datetime import datetime, timezone

from backend.config import settings
from backend.sandbox_client import SandboxAdapter
from backend.storage import ArtifactSpec
from backend.templates.base import StepDefinition, StepExecutionError, StepOutcome, TaskContext
from backend.templates.url_guard import guard_url


class WebAcceptTemplate:
    """按预期标题检查网页，并保留截图和结构化验收报告。"""

    name = "WEB_ACCEPTANCE"

    def __init__(self, sandbox: SandboxAdapter, timeout_s: int | None = None) -> None:
        self.sandbox = sandbox
        self.timeout_s = timeout_s or settings.WEB_ACCEPTANCE_TIMEOUT_SECONDS
        self.steps = (
            StepDefinition("校验验收参数", self._validate_input),
            StepDefinition("打开目标页面", self._open_page),
            StepDefinition("截取页面截图", self._capture_screenshot),
            StepDefinition("生成验收报告", self._write_report),
        )

    def _validate_input(self, context: TaskContext) -> StepOutcome:
        """URL 和预期标题都是必填字段，并在这里完成 URL 安全校验。"""
        if 'checks' in context.params:
            try:
                context.state['inspection_config'] = validate_config(context.params)
            except (ValueError, TypeError) as exc:
                raise StepExecutionError('VALIDATION_ERROR', str(exc)) from exc
            guard_url(context)
            return StepOutcome(output='检查配置通过：'+', '.join(context.state['inspection_config']['checks']))
        expected_title = str(context.params.get("expected_title", "")).strip()
        if not expected_title:
            raise StepExecutionError("VALIDATION_ERROR", "expected_title is required")
        url = guard_url(context)
        context.state["expected_title"] = expected_title
        return StepOutcome(output=f"目标地址校验通过：{url}")

    def _open_page(self, context: TaskContext) -> StepOutcome:
        """打开页面并保存导航元数据；瞬时导航异常自动重试 1 次，但绝不伪造验收结论。"""
        if 'inspection_config' in context.state:
            cfg = dict(context.state['inspection_config'], url=context.state['url'], trust_proxy_dns=settings.TRUST_PROXY_DNS)
            retried = False
            try:
                raw = self.sandbox.inspect_webpage(context.task_id, cfg)
            except Exception:
                retried = True
                raw = self.sandbox.inspect_webpage(context.task_id, cfg)
            context.state['inspection_raw'] = raw
            suffix = '（第 2 次重试完成）' if retried else ''
            return StepOutcome(output=f'已执行所选检查{suffix}；具体覆盖范围与异常见报告')
        result = self.sandbox.navigate(context.state["url"], timeout_s=self.timeout_s)
        retried = False
        if not result["success"]:
            err_code = str((result.get("error") or {}).get("code") or "")
            if err_code not in {"VALIDATION_ERROR", "INVALID_URL"}:
                retried = True
                result = self.sandbox.navigate(context.state["url"], timeout_s=self.timeout_s)
        if not result["success"]:
            error = result["error"]
            raise StepExecutionError(error["code"], error["message"])
        data = result["data"] or {}
        context.state.update(
            actual_title=str(data.get("title") or "").strip(),
            http_status=data.get("status"),
            load_time_ms=round(data["load_time_ms"], 1)
            if isinstance(data.get("load_time_ms"), (int, float))
            else None,
        )
        suffix = "（第 2 次重试成功）" if retried else ""
        return StepOutcome(output=f"页面已打开{suffix}，实际标题：{context.state['actual_title'] or '未获取到标题'}")

    def _capture_screenshot(self, context: TaskContext) -> StepOutcome:
        """截图写入任务目录，并记录非空产物供调度器统一登记。"""
        task_dir = context.artifact_store.ensure_task_dir(context.task_id)
        if 'inspection_config' in context.state:
            specs=[]
            for view in context.state['inspection_raw'].get('views', {}).values():
                name=view.get('screenshot')
                if name not in ('page.png', 'mobile.png'): continue
                res=self.sandbox.download_file(context.task_id,name,task_dir/name)
                if res['success'] and (task_dir/name).is_file() and (task_dir/name).stat().st_size:
                    specs.append(ArtifactSpec(name,'image/png',(task_dir/name).stat().st_size))
                else:
                    view['screenshot_error']='截图下载失败，证据缺失'
            context.state['inspection_screenshots']=specs
            return StepOutcome(output=f'已保存 {len(specs)} 份真实截图',artifacts=specs)
        screenshot_path = task_dir / "page.png"
        result = self.sandbox.take_screenshot(screenshot_path, full_page=False)
        if not result["success"]:
            error = result["error"]
            raise StepExecutionError(error["code"], error["message"])
        context.state["screenshot_spec"] = ArtifactSpec(
            filename="page.png",
            content_type="image/png",
            size_bytes=screenshot_path.stat().st_size,
        )
        size_kb = max(1, round(screenshot_path.stat().st_size / 1024))
        return StepOutcome(output=f"页面截图已保存，大小约 {size_kb} KB")

    def _write_report(self, context: TaskContext) -> StepOutcome:
        """标题使用空白归一和大小写无关比较，结果写入 acceptance.json。"""
        if 'inspection_config' in context.state:
            report=evaluate(context.state['inspection_config'],context.state['inspection_raw'],context.state['url'])
            report['checked_at']=datetime.now(timezone.utc).isoformat(timespec='seconds')
            report['screenshot_bytes']=next((s.size_bytes for s in context.state.get('inspection_screenshots',[]) if s.filename=='page.png'),0)
            report['screenshot_errors']=[v['screenshot_error'] for v in context.state['inspection_raw'].get('views',{}).values() if v.get('screenshot_error')]
            specs=write_reports(context,report)
            return StepOutcome(output='所选检查：'+LABELS[report['overall']],artifacts=specs,
                result=dict(report,kind='web_acceptance',message='所选检查：'+LABELS[report['overall']]))
        expected = " ".join(context.state["expected_title"].split()).casefold()
        actual = " ".join(context.state["actual_title"].split()).casefold()
        passed = bool(actual) and actual == expected
        report = {
            "url": context.state["url"],
            "expected_title": context.state["expected_title"],
            "actual_title": context.state["actual_title"],
            "passed": passed,
            "http_status": context.state["http_status"],
            "load_time_ms": context.state["load_time_ms"],
            "screenshot_bytes": context.state["screenshot_spec"].size_bytes,
            "failure_reason": None if passed else "页面标题与预期不一致",
            "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        report_spec = context.artifact_store.write_text(
            context.task_id,
            "acceptance.json",
            json.dumps(report, ensure_ascii=False, indent=2),
        )
        return StepOutcome(
            output="标题匹配，验收通过" if passed else "标题不匹配，验收未通过",
            artifacts=[report_spec, context.state["screenshot_spec"]],
            result={
                "kind": "web_acceptance",
                "message": "标题匹配" if passed else "标题不匹配",
                "passed": passed,
                "expected_title": context.state["expected_title"],
                "actual_title": context.state["actual_title"],
                "http_status": context.state["http_status"],
                "screenshot_bytes": context.state["screenshot_spec"].size_bytes,
            },
        )
