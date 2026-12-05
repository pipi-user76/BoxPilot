"""网页检查与验收 v2：配置校验、规则判定和独立产物。"""

from __future__ import annotations

import csv
import io
import json
from urllib.parse import urlsplit

from backend.reporting import inspection_details, table

GOALS = {
    "navigation": "页面状态与最终地址",
    "content": "主体内容展示",
    "images": "图片加载",
    "console": "浏览器脚本异常",
    "network": "关键资源与接口",
    "responsive": "桌面与手机展示",
    "performance": "加载耗时",
    "title": "页面标题检查",
}
FILES = dict(
    zip(
        GOALS,
        [
            "navigation.json",
            "content-check.json",
            "images.json",
            "console.json",
            "network.json",
            "responsive.json",
            "performance.json",
            "title-check.json",
        ],
    )
)
LABELS = {
    "PASS": "通过",
    "FAIL": "未通过",
    "WARN": "需关注",
    "ERROR": "未完成",
    "NA": "不适用",
}


def validate_config(params):
    goals = params.get("checks")
    if (
        not isinstance(goals, list)
        or not goals
        or any(not isinstance(g, str) or g not in GOALS for g in goals)
    ):
        raise ValueError("请至少选择一项有效检查目标")
    cfg = dict(params.get("check_options") or {})
    cfg["checks"] = list(dict.fromkeys(goals))
    cfg["expected_title"] = str(params.get("expected_title") or "").strip()[:300]
    if "title" in goals and not cfg["expected_title"]:
        raise ValueError("选择标题检查后必须填写预期标题")
    for name, default, low, high in [
        ("wait_seconds", 8, 1, 20),
        ("observe_seconds", 2, 1, 10),
        ("scroll_steps", 3, 0, 8),
        ("samples", 1, 1, 3),
        ("threshold_ms", 0, 0, 120000),
    ]:
        try:
            value = float(cfg.get(name, default))
        except (ValueError, TypeError):
            raise ValueError(f"{name} 参数必须是数值")
        if not low <= value <= high:
            raise ValueError(f"{name} 超出允许范围 {low}-{high}")
        cfg[name] = int(value)
    if cfg["samples"] not in (1, 3):
        raise ValueError("测量次数只能为 1 或 3")
    for key in (
        "expected_text",
        "forbidden_text",
        "selector",
        "expected_domain",
        "expected_path",
        "critical_request",
        "ignore_requests",
        "ignore_errors",
        "forbidden_errors",
        "ignore_images",
        "layout_ignore",
        "description",
    ):
        cfg[key] = str(cfg.get(key) or "")[:1000]
    for key in ("allow_cross_domain", "require_request", "first_screen_only"):
        if key in cfg and not isinstance(cfg[key], bool):
            raise ValueError(f"{key} 必须为布尔值")
    cfg.setdefault("allow_cross_domain", False)
    cfg.setdefault("require_request", True)
    cfg.setdefault("first_screen_only", False)
    cfg["title_mode"] = "contains" if cfg.get("title_mode") == "contains" else "exact"
    try:
        cfg["status_codes"] = [
            int(n)
            for n in str(cfg.get("status_codes") or "").replace("，", ",").split(",")
            if n.strip()
        ]
    except ValueError:
        raise ValueError("状态码请用逗号分隔数字")
    if any(n < 100 or n > 599 for n in cfg["status_codes"]):
        raise ValueError("状态码应为100至599")
    if cfg.get("metric", "dom_ms") not in (
        "response_ms",
        "dom_ms",
        "load_ms",
        "ready_ms",
    ):
        raise ValueError("不支持的计时指标")
    cfg.setdefault("metric", "dom_ms")
    return cfg


def evaluate(cfg, raw, url):
    results = []
    issues = []

    def result(goal, status, reason, data):
        entries = []
        if status in ("FAIL", "WARN", "ERROR"):
            issue = {
                "id": f"I-{len(issues) + 1:03d}",
                "check": goal,
                "level": "严重" if status == "FAIL" else "提示",
                "message": reason,
                "expected": data.get("expected", "按配置检查"),
                "actual": data.get("actual", reason),
                "evidence": FILES[goal],
            }
            issues.append(issue)
            entries = [issue["id"]]
        results.append(
            {
                "id": goal,
                "label": GOALS[goal],
                "status": status,
                "reason": reason,
                "evidence": FILES[goal],
                "issues": entries,
                "data": data,
            }
        )

    desktop = (raw.get("views") or {}).get("desktop", {})
    if not desktop and not raw.get("error"):
        raw = dict(raw, error="执行器没有返回桌面观测数据")
    for goal in cfg["checks"]:
        try:
            d = desktop
            if raw.get("error") or d.get("navigation_error"):
                result(
                    goal,
                    "ERROR",
                    raw.get("error") or d["navigation_error"],
                    {"coverage": raw.get("coverage", "未能打开目标页面")},
                )
                continue
            if goal == "navigation":
                status = d.get("status")
                final = d.get("final_url", "")
                reasons = []
                warning = []
                allowed = cfg["status_codes"]
                if status is None:
                    result(goal, "ERROR", "未取得主文档状态码", d)
                    continue
                if status not in allowed if allowed else not 200 <= status < 400:
                    reasons.append(f"主文档响应 {status}")
                host = urlsplit(final).hostname or ""
                if cfg["expected_domain"] and host != cfg["expected_domain"]:
                    reasons.append("最终域名不符合预期")
                if cfg["expected_path"] and cfg["expected_path"] not in final:
                    reasons.append("最终地址不包含预期路径")
                if host != urlsplit(url).hostname and not cfg["allow_cross_domain"]:
                    (reasons if cfg["expected_domain"] else warning).append(
                        "发生跨域跳转，请确认是否符合预期"
                    )
                result(
                    goal,
                    "FAIL" if reasons else "WARN" if warning else "PASS",
                    "；".join(reasons + warning) or "状态与地址符合所设规则",
                    d,
                )
            elif goal == "title":
                actual = " ".join(str(d.get("title", "")).split()).casefold()
                expected = " ".join(cfg["expected_title"].split()).casefold()
                passed = bool(actual) and (
                    expected in actual
                    if cfg["title_mode"] == "contains"
                    else expected == actual
                )
                result(
                    goal,
                    "PASS" if passed else "FAIL",
                    "标题匹配" if passed else "标题不匹配",
                    {
                        "actual": d.get("title"),
                        "expected": cfg["expected_title"],
                        "mode": cfg["title_mode"],
                    },
                )
            elif goal == "content":
                c = d.get("content", {})
                problems = []
                if c.get("error"):
                    result(goal, "ERROR", c["error"], c)
                    continue
                if cfg["selector"] and not c.get("selector_visible"):
                    problems.append("指定关键区域未出现或不可见")
                if cfg["expected_text"] and not c.get("expected_found"):
                    problems.append("必要文字未出现")
                if cfg["forbidden_text"] and c.get("forbidden_found"):
                    problems.append("出现禁止文字")
                suspect = (
                    not c.get("visible_count")
                    or c.get("text_length", 0) < 20
                    or c.get("error_hint")
                )
                result(
                    goal,
                    "FAIL" if problems else "WARN" if suspect else "PASS",
                    "；".join(problems)
                    or (
                        "主体可能空白、未加载或为错误提示，请复核"
                        if suspect
                        else "所设内容规则满足，未发现基础展示异常"
                    ),
                    c,
                )
            elif goal == "images":
                if desktop.get("images", {}).get("error"):
                    result(goal, "ERROR", desktop["images"]["error"], desktop["images"])
                    continue
                data = d.get("images", {})
                items = data.get("items", [])
                failed = [x for x in items if x["state"] == "failed"]
                unknown = [x for x in items if x["state"] in ("unobserved", "timeout")]
                status = (
                    "FAIL"
                    if failed
                    else "WARN"
                    if unknown or data.get("truncated")
                    else "PASS"
                    if items
                    else "NA"
                )
                result(
                    goal,
                    status,
                    f"检查 {len(items)} 张图片，失败 {len(failed)} 张，未完成 {len(unknown)} 张"
                    + ("；记录已截断" if data.get("truncated") else ""),
                    data,
                )
            elif goal == "console":
                events = [
                    x
                    for x in d.get("console", [])
                    if not any(
                        t in x.get("message", "")
                        for t in cfg["ignore_errors"].splitlines()
                        if t
                    )
                ]
                prohibited = any(
                    t in e.get("message", "")
                    for e in events
                    for t in cfg["forbidden_errors"].splitlines()
                    if t
                )
                result(
                    goal,
                    "FAIL"
                    if prohibited
                    else "WARN"
                    if events or d.get("console_truncated")
                    else "PASS",
                    f"观察窗口内记录 {len(events)} 条异常；"
                    + ("命中禁止错误规则" if prohibited else "影响需结合页面证据确认"),
                    {
                        "events": events,
                        "observation_seconds": cfg["observe_seconds"],
                        "truncated": d.get("console_truncated", False),
                    },
                )
            elif goal == "network":
                entries = [
                    x
                    for x in d.get("network", [])
                    if not any(
                        t in x["url"] for t in cfg["ignore_requests"].splitlines() if t
                    )
                ]
                critical = [
                    x
                    for x in entries
                    if cfg["critical_request"] and cfg["critical_request"] in x["url"]
                ]
                bad = [
                    x
                    for x in entries
                    if x.get("error") or (x.get("status") or 0) >= 400
                ]
                failed = any(
                    x.get("error")
                    or x.get("status") not in (cfg["status_codes"] or [200])
                    for x in critical
                )
                if cfg["critical_request"] and cfg["require_request"] and not critical:
                    failed = True
                result(
                    goal,
                    "FAIL"
                    if failed
                    else "WARN"
                    if bad or d.get("network_truncated")
                    else "PASS",
                    f"关键请求 {len(critical)} 条，异常请求 {len(bad)} 条；HTTP 成功不代表业务成功",
                    {
                        "requests": entries,
                        "critical": critical,
                        "failed": bad,
                        "truncated": d.get("network_truncated", False),
                        "expected": cfg["critical_request"] or "观察资源与请求",
                    },
                )
            elif goal == "responsive":
                views = raw.get("views", {})
                data = {
                    k: {
                        "viewport": v.get("viewport"),
                        "layout": v.get("layout"),
                        "error": v.get("navigation_error"),
                    }
                    for k, v in views.items()
                }
                if any(v.get("layout", {}).get("error") for v in views.values()):
                    result(goal, "ERROR", "布局采集未完成", data)
                    continue
                if "mobile" not in views or views["mobile"].get("navigation_error"):
                    result(goal, "ERROR", "手机视口未完成", data)
                    continue
                missing = any(
                    v.get("layout", {}).get("key_missing") for v in views.values()
                )
                suspect = any(
                    v.get("layout", {}).get("overflow")
                    or v.get("layout", {}).get("occluded")
                    for v in views.values()
                )
                result(
                    goal,
                    "FAIL" if missing else "WARN" if suspect else "PASS",
                    "关键控件不可见"
                    if missing
                    else "疑似溢出或遮挡，请查看截图复核"
                    if suspect
                    else "所测两种视口未发现基础布局异常；不代表真机认证",
                    data,
                )
            elif goal == "performance":
                samples = raw.get("performance", [])
                metric = cfg["metric"]
                values = [
                    s[metric]
                    for s in samples
                    if isinstance(s.get(metric), (float, int)) and s[metric] >= 0
                ]
                import statistics

                median = statistics.median(values) if values else None
                data = {
                    "samples": samples,
                    "metric": metric,
                    "median_ms": median,
                    "threshold_ms": cfg["threshold_ms"],
                    "cache": "每次独立上下文，冷浏览器缓存",
                    "definitions": {
                        "response_ms": "导航开始至主文档首字节",
                        "dom_ms": "导航开始至 DOMContentLoaded",
                        "load_ms": "导航开始至 load 事件",
                        "ready_ms": "导航开始至约定主体就绪",
                    },
                }
                status = (
                    "ERROR"
                    if len(values) != cfg["samples"]
                    else "WARN"
                    if not cfg["threshold_ms"]
                    else "FAIL"
                    if median > cfg["threshold_ms"]
                    else "PASS"
                )
                result(
                    goal,
                    status,
                    "计时样本不完整"
                    if status == "ERROR"
                    else f"{len(values)} 次有效样本，中位数 {median} ms；"
                    + (
                        "未设置阈值，仅供观察"
                        if not cfg["threshold_ms"]
                        else "按配置阈值判断"
                    ),
                    data,
                )
        except Exception as exc:  # noqa: BLE001 - 执行边界将任意失败写入证据，不中止其余检查
            result(
                goal, "ERROR", f"该项未完成：{type(exc).__name__}: {str(exc)[:200]}", {}
            )
    evidence_errors = []
    for view_name, view in raw.get("views", {}).items():
        if view.get("screenshot_error"):
            message = f"{view_name} 截图证据缺失：{view['screenshot_error']}"
            evidence_errors.append(message)
            target = next((r for r in results if r["id"] == "responsive"), results[0])
            if target["status"] in ("PASS", "WARN", "NA"):
                target["status"] = "ERROR"
            target["reason"] += "；" + message
            issue = {
                "id": f"I-{len(issues) + 1:03d}",
                "check": target["id"],
                "level": "提示",
                "message": message,
                "expected": "生成实际页面截图",
                "actual": "未能保存截图",
                "evidence": "acceptance.json",
            }
            issues.append(issue)
            target["issues"].append(issue["id"])
    counts = {s: sum(r["status"] == s for r in results) for s in LABELS}
    overall = next(
        (s for s in ("FAIL", "ERROR", "WARN") if counts[s]),
        "PASS" if counts["PASS"] else "NA",
    )
    return {
        "report_version": 2,
        "url": url,
        "expected_title": cfg["expected_title"],
        "actual_title": desktop.get("title", ""),
        "passed": overall == "PASS",
        "http_status": desktop.get("status"),
        "load_time_ms": desktop.get("timing", {}).get("load_ms"),
        "overall": overall,
        "counts": counts,
        "selected_checks": cfg["checks"],
        "configuration": cfg,
        "checks": results,
        "issues": issues,
        "environment": raw.get("environment", {}),
        "evidence_errors": evidence_errors,
        "coverage": raw.get("coverage", "仅所选目标和观察窗口，不覆盖全部交互"),
        "failure_reason": None if overall == "PASS" else LABELS[overall],
    }


def write_reports(context, report):
    store = context.artifact_store
    specs = []

    def write(name, obj):
        specs.append(
            store.write_text(
                context.task_id, name, json.dumps(obj, ensure_ascii=False, indent=2)
            )
        )

    write("acceptance.json", report)
    md = [
        "# 网页检查与验收报告",
        f"目标：{report['url']}",
        f"总体结论：{LABELS[report['overall']]}（{report['overall']}）",
        " / ".join(f"{LABELS[k]} {v} 项" for k, v in report["counts"].items()),
        f"检查时间：{report['checked_at']}",
        "## 检查范围",
        report["coverage"],
        "## 环境",
        table(["环境项目", "记录"], [[k, v] for k, v in report["environment"].items() if not isinstance(v, (dict, list))]),
        "## 检查项",
    ]
    for r in report["checks"]:
        write(FILES[r["id"]], r)
        md.extend(
            [
                f"### {r['label']}：{LABELS[r['status']]}",
                r["reason"],
                f"证据：{r['evidence']}",
                inspection_details(r),
            ]
        )
    md.append("## 问题清单")
    md.extend(
        f"[{i['id']}] {i['message']}；证据：{i['evidence']}" for i in report["issues"]
    )
    if not report["issues"]:
        md.append("本次所测范围内没有记录问题。")
    specs.append(
        store.write_text(context.task_id, "inspection-report.md", "\n\n".join(md))
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        ["问题编号", "检查类别", "级别", "问题描述", "预期", "实际", "证据"]
    )
    for i in report["issues"]:
        values = [
            i[k]
            for k in (
                "id",
                "check",
                "level",
                "message",
                "expected",
                "actual",
                "evidence",
            )
        ]
        writer.writerow(
            [
                ("'" + str(v)) if str(v).startswith(("=", "+", "-", "@")) else str(v)
                for v in values
            ]
        )
    specs.append(store.write_text(context.task_id, "issues.csv", buf.getvalue()))
    return specs
