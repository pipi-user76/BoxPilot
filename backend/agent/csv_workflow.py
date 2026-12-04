"""文件职责：工作空间内 CSV 确定性分析执行器，完整保留原版 CsvAnalysisTemplate 的 v3 summary.json、report.md 与全量安全图表产物。"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import time
from pathlib import Path
from typing import Any

from backend.chart_safety import validate_chart
from backend.csv_analyzer import analyze_csv
from backend.reporting import csv_report
from backend.templates.csv_analysis import PALETTE, TABLE_LABELS, VIEW_LABELS, CsvAnalysisTemplate


def _safe_str(value: Any) -> str:
    return str(value if value is not None else "").replace("<", "＜").replace(">", "＞")


def _build_echarts_option(view: str, chart: dict[str, Any], name: str) -> dict[str, Any] | None:
    """将 csv_analyzer 生成的原始图表结构转换为通过 chart_safety 校验的声明式 ECharts 配置。"""
    if not isinstance(chart, dict):
        return None
    title_text = _safe_str(chart.get("title") or f"{name} {VIEW_LABELS.get(view, view)}")

    if view == "line":
        raw_series = chart.get("series") or []
        valid_series = [s for s in raw_series if isinstance(s, dict) and s.get("points")]
        if not valid_series:
            return None
        labels = [_safe_str(pt[0]) for pt in valid_series[0]["points"] if isinstance(pt, (list, tuple)) and len(pt) >= 2]
        if not labels:
            return None
        series_list = []
        for s in valid_series:
            pts = [pt for pt in (s.get("points") or []) if isinstance(pt, (list, tuple)) and len(pt) >= 2]
            series_list.append(
                {
                    "name": _safe_str(s.get("name") or "指标"),
                    "type": "line",
                    "smooth": True,
                    "data": [pt[1] for pt in pts],
                }
            )
        return {
            "color": PALETTE,
            "title": {"text": title_text},
            "tooltip": {"trigger": "axis"},
            "legend": {"top": 28, "type": "scroll"},
            "grid": {"left": 60, "right": 28, "top": 64, "bottom": 44, "containLabel": True},
            "xAxis": {"type": "category", "data": labels, "boundaryGap": False},
            "yAxis": {"type": "value", "scale": True},
            "series": series_list,
        }

    if view in ("bar", "profile_bar"):
        items = [it for it in (chart.get("items") or []) if isinstance(it, dict)][:15]
        if not items:
            return None
        return {
            "color": PALETTE,
            "title": {"text": title_text},
            "tooltip": {"trigger": "axis"},
            "grid": {"left": 16, "right": 48, "top": 48, "bottom": 20, "containLabel": True},
            "xAxis": {"type": "value", "name": _safe_str(chart.get("value_label") or "")},
            "yAxis": {
                "type": "category",
                "inverse": True,
                "data": [_safe_str(it.get("label")) for it in items],
            },
            "series": [
                {
                    "name": _safe_str(chart.get("value_label") or "数值"),
                    "type": "bar",
                    "barMaxWidth": 26,
                    "label": {"show": True, "position": "right"},
                    "data": [
                        {
                            "value": it.get("value", 0),
                            "itemStyle": {"color": PALETTE[idx % len(PALETTE)]},
                        }
                        for idx, it in enumerate(items)
                    ],
                }
            ],
        }

    if view == "pie":
        items = [
            it
            for it in (chart.get("items") or [])
            if isinstance(it, dict) and isinstance(it.get("value"), (int, float)) and it["value"] > 0
        ][:8]
        if len(items) < 2:
            return None
        return {
            "color": PALETTE,
            "title": {"text": title_text},
            "tooltip": {"trigger": "item"},
            "legend": {"orient": "vertical", "right": 8, "top": "middle", "type": "scroll"},
            "series": [
                {
                    "name": _safe_str(chart.get("value_label") or "占比"),
                    "type": "pie",
                    "radius": ["32%", "64%"],
                    "center": ["38%", "56%"],
                    "data": [{"name": _safe_str(it.get("label")), "value": it["value"]} for it in items],
                }
            ],
        }

    if view == "heatmap":
        x_labels = [_safe_str(v) for v in (chart.get("x_labels") or [])]
        y_labels = [_safe_str(v) for v in (chart.get("y_labels") or [])]
        cells = [c for c in (chart.get("cells") or []) if isinstance(c, dict)]
        if not x_labels or not y_labels or len(cells) < 2:
            return None
        x_idx = {label: i for i, label in enumerate(x_labels)}
        y_idx = {label: i for i, label in enumerate(y_labels)}
        data_pts = []
        values = []
        for c in cells:
            xv = x_idx.get(_safe_str(c.get("x")))
            yv = y_idx.get(_safe_str(c.get("y")))
            val = c.get("value")
            if xv is not None and yv is not None and isinstance(val, (int, float)):
                data_pts.append([xv, yv, val])
                values.append(float(val))
        if len(data_pts) < 2:
            return None
        vmin, vmax = min(values), max(values)
        return {
            "title": {"text": title_text},
            "tooltip": {"trigger": "item"},
            "grid": {"left": 84, "right": 28, "top": 52, "bottom": 68, "containLabel": True},
            "xAxis": {"type": "category", "data": x_labels, "splitArea": {"show": True}},
            "yAxis": {"type": "category", "data": y_labels, "splitArea": {"show": True}},
            "visualMap": {
                "min": vmin,
                "max": vmax + 1 if vmin == vmax else vmax,
                "calculable": True,
                "orient": "horizontal",
                "left": "center",
                "bottom": 4,
                "inRange": {"color": ["#f4f9fb", PALETTE[1], PALETTE[0]]},
            },
            "series": [{"type": "heatmap", "data": data_pts, "label": {"show": True}}],
        }

    if view == "scatter":
        pts = [
            [pt[0], pt[1]]
            for pt in (chart.get("points") or [])
            if isinstance(pt, (list, tuple)) and len(pt) >= 2
        ]
        if len(pts) < 3:
            return None
        return {
            "color": [PALETTE[0]],
            "title": {"text": title_text},
            "tooltip": {"trigger": "item"},
            "grid": {"left": 68, "right": 28, "top": 48, "bottom": 48, "containLabel": True},
            "xAxis": {"type": "value", "name": _safe_str(chart.get("x_label") or "")},
            "yAxis": {"type": "value", "name": _safe_str(chart.get("y_label") or "")},
            "series": [{"type": "scatter", "data": pts}],
        }

    return None


def _normalize_delimited_text(text: str) -> str | None:
    """若文本以分号或制表符分隔（而非标准逗号），转换为标准逗号分隔 CSV。"""
    lines = [ln for ln in text.splitlines() if ln.strip()][:5]
    if not lines:
        return None
    header = lines[0]
    for sep in (";", "\t"):
        if sep in header and header.count(sep) > header.count(","):
            buf = io.StringIO()
            writer = csv.writer(buf)
            for row in csv.reader(io.StringIO(text), delimiter=sep):
                writer.writerow(row)
            return buf.getvalue()
    return None


def _analyze_csv_with_fallback(path: Path, work_dir: Path) -> dict[str, Any]:
    """多策略 CSV 解析：原样 UTF-8 -> 多编码转码（utf-8-sig/gb18030/latin-1）-> 分隔符归一化（;/\\t -> ,）。"""
    last_exc: Exception | None = None
    try:
        summary = analyze_csv(path)
        # 若整表仅解析出 1 列且首行明显是分号/制表符分隔，切换分隔符归一化重试
        if int(summary.get("columns") or 0) <= 1:
            normalized = _normalize_delimited_text(path.read_text(encoding="utf-8-sig", errors="replace"))
            if normalized:
                tmp = work_dir / f".delim_{path.name}"
                tmp.write_text(normalized, encoding="utf-8")
                try:
                    alt = analyze_csv(tmp)
                    if int(alt.get("columns") or 0) > 1:
                        return alt
                except Exception:  # noqa: BLE001
                    pass
                finally:
                    tmp.unlink(missing_ok=True)
        return summary
    except Exception as exc:  # noqa: BLE001
        last_exc = exc

    raw = path.read_bytes()
    decoded_texts: list[tuple[str, str]] = []
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            decoded_texts.append((encoding, raw.decode(encoding)))
        except UnicodeDecodeError:
            continue
    decoded_texts.append(("gb18030-replace", raw.decode("gb18030", errors="replace")))
    decoded_texts.append(("latin-1", raw.decode("latin-1", errors="replace")))

    for encoding, text in decoded_texts:
        normalized = _normalize_delimited_text(text)
        candidates = [normalized, text] if normalized else [text]
        for idx, cand in enumerate(candidates):
            tmp = work_dir / f".fallback_{encoding}_{idx}_{path.name}"
            tmp.write_text(cand, encoding="utf-8")
            try:
                return analyze_csv(tmp)
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
            finally:
                tmp.unlink(missing_ok=True)

    if last_exc is not None:
        raise last_exc
    raise RuntimeError("CSV 解析失败")


def run_deterministic_csv_workflow(
    workspace_service: Any,
    ctx: Any,
    *,
    filenames: list[str] | None = None,
    goal: str = "",
) -> dict[str, Any]:
    """在当前工作空间运行中执行完整确定性 CSV 分析，输出原版全量产物与图表。"""
    started = time.monotonic()
    try:
        wanted = {str(n).strip() for n in (filenames or []) if str(n).strip()}
        resources = workspace_service.store.list_resources(ctx.workspace_id)
        csv_targets: list[tuple[Any, Path, str]] = []
        seen_paths: set[str] = set()
        for res in resources:
            if ctx.allowed_resource_ids is not None and res.id not in ctx.allowed_resource_ids:
                continue
            files_dir = workspace_service.resource_dir(ctx.workspace_id, res.id, res.current_revision) / "files"
            if not files_dir.is_dir():
                continue
            for item in sorted(files_dir.iterdir()):
                if not item.is_file() or item.suffix.lower() != ".csv":
                    continue
                if wanted and item.name not in wanted:
                    continue
                key = f"{res.id}:{item.name}"
                if key in seen_paths:
                    continue
                seen_paths.add(key)
                csv_targets.append((res, item, item.name))

        if not csv_targets:
            return {
                "ok": False,
                "error": "工作区未找到对应的 CSV 文件",
                "duration_ms": int((time.monotonic() - started) * 1000),
            }

        work_dir = workspace_service.run_work_dir(ctx.workspace_id, ctx.run_id)
        work_dir.mkdir(parents=True, exist_ok=True)

        datasets: list[dict[str, Any]] = []
        multi = len(csv_targets) > 1

        for res, path, name in csv_targets:
            raw_summary = _analyze_csv_with_fallback(path, work_dir)
            ds = CsvAnalysisTemplate._dataset({"name": name, "artifact": name}, raw_summary)
            datasets.append(ds)
            ctx.evidences.append(
                {
                    "evidence_id": f"ev_{len(ctx.evidences) + 1:02d}",
                    "resource_id": res.id,
                    "revision_id": res.current_revision,
                    "title": res.title,
                    "filename": name,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest()[:16],
                    "locator": f"rows=1-{ds.get('rows', 0)}",
                }
            )

        if multi:
            total_rows = sum(int(item.get("rows") or 0) for item in datasets)
            total_dupes = sum(int(item.get("duplicate_rows") or 0) for item in datasets)
            total_missing = sum(int(item.get("missing_cells") or 0) for item in datasets)
            total_cells = max(
                1,
                sum(int(item.get("rows") or 0) * int(item.get("columns") or 0) for item in datasets),
            )
            completeness = round(((total_cells - total_missing) / total_cells) * 100, 1)
            summary: dict[str, Any] = {
                "version": 3,
                "dataset_count": len(datasets),
                "datasets": datasets,
                "rows": total_rows,
                "columns": datasets[0].get("columns", 0),
                "duplicate_rows": total_dupes,
                "missing_cells": total_missing,
                "completeness": completeness,
                "table_kind": "multi_dataset",
                "recommended_view": "profile_bar",
                "view_options": [
                    {
                        "id": "profile_bar",
                        "label": VIEW_LABELS["profile_bar"],
                        "enabled": True,
                        "score": 1,
                        "reason": "多数据集总览",
                    }
                ],
                "charts": datasets[0].get("charts", {}),
                "insight": f"已对 {len(datasets)} 个数据集完成独立统计，共 {total_rows} 行；未进行跨表连接或口径对齐。",
                "palette": PALETTE,
            }
        else:
            first = datasets[0]
            summary = dict(first)
            summary.update(
                {
                    "version": 3,
                    "dataset_count": 1,
                    "datasets": datasets,
                    "palette": PALETTE,
                }
            )

        report_md = csv_report(datasets, goal=goal)
        report_path = work_dir / "report.md"
        report_path.write_text(report_md + "\n", encoding="utf-8")

        summary_path = work_dir / "summary.json"
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")

        published_ids: list[str] = []
        published_names: list[str] = []

        rep_art = workspace_service.publish_artifact(
            workspace_id=ctx.workspace_id,
            run_id=ctx.run_id,
            owner_id=ctx.owner_id,
            source_path=report_path,
            filename="report.md",
            kind="markdown",
        )
        ctx.artifacts.append(rep_art)
        published_ids.append(rep_art.id)
        published_names.append(rep_art.filename)

        sum_art = workspace_service.publish_artifact(
            workspace_id=ctx.workspace_id,
            run_id=ctx.run_id,
            owner_id=ctx.owner_id,
            source_path=summary_path,
            filename="summary.json",
            kind="file",
        )
        ctx.artifacts.append(sum_art)
        published_ids.append(sum_art.id)
        published_names.append(sum_art.filename)

        total_rows = int(summary.get("rows") or 0)
        table_kind_label = TABLE_LABELS.get(str(summary.get("table_kind") or ""), str(summary.get("table_kind") or "混合表"))
        rec_label = VIEW_LABELS.get(str(summary.get("recommended_view") or ""), "列总览")
        enabled_views = [
            VIEW_LABELS.get(str(v.get("id") or ""), str(v.get("label") or ""))
            for v in (datasets[0].get("view_options") or [])
            if isinstance(v, dict) and v.get("enabled")
        ]
        views_desc = "、".join(dict.fromkeys(v for v in enabled_views if v)) or rec_label
        summary_lines = [
            f"已完成 **{len(datasets)}** 份 CSV 全量分析（共 **{total_rows}** 行，表型：**{table_kind_label}**，完整度 **{summary.get('completeness', 100)}%**，重复行 **{summary.get('duplicate_rows', 0)}**）。",
            "",
            "- **分析报告**：`report.md`（首节含核心数据结论、全量字段统计与异常候选）",
            f"- **交互式图表看板**：`summary.json`（集成 {views_desc} 多视图切换与 SVG/PNG 导出，推荐：**{rec_label}**）",
            "",
            "如需按指定字段分组、筛选或计算业务指标，可直接继续追问。",
        ]

        return {
            "ok": True,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "data": {
                "execution_status": "SUCCESS",
                "artifact_ids": published_ids,
                "artifact_names": published_names,
                "chart_count": len(enabled_views),
                "total_rows": total_rows,
                "table_kind": summary.get("table_kind"),
                "recommended_view": summary.get("recommended_view"),
                "summary_text": "\n".join(summary_lines),
                "report_excerpt": report_md[:3500],
            },
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error": f"CSV 确定性分析失败：{exc}",
            "duration_ms": int((time.monotonic() - started) * 1000),
        }
