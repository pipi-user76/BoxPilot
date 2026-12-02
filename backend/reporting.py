"""文件职责：将确定性观测转换为可读报告，保留原始证据与计算口径。"""

from __future__ import annotations

from typing import Any
import re


def parse_test_output(output: str) -> dict[str, Any]:
    """仅提取已识别的终结摘要；退出码与任务结论仍由执行器负责。"""
    counts: dict[str, int] = {}
    ran = re.search(r'^Ran (\d+) tests? in ', output, re.M)
    terminal = re.search(r'^(OK|FAILED)(?: \(([^\n]*)\))?\s*$', output, re.M)
    if ran and terminal:
        total = int(ran[1])
        detail = terminal[2] or ''
        values = dict((k, int(v)) for k, v in re.findall(r'(failures|errors|skipped)=(\d+)', detail))
        if terminal[1] == 'OK' or values:
            counts = {'total': total, 'failed': values.get('failures', 0), 'errors': values.get('errors', 0), 'skipped': values.get('skipped', 0)}
            counts['passed'] = max(0, total - counts['failed'] - counts['errors'] - counts['skipped'])
    else:
        for line in reversed(output.splitlines()):
            matches = re.findall(r'\b(\d+) (passed|failed|errors?|skipped)\b', line)
            if matches and (' in ' in line or '=' in line):
                counts = {('errors' if k == 'error' else k): int(v) for v, k in matches}
                break
    failures = [line.strip()[:300] for line in output.splitlines() if re.match(r'^(?:FAIL:|ERROR:|FAILED\s+|FAIL\s+)', line)][:10]
    return {'recognized': bool(counts), 'counts': counts, 'failure_samples': failures, 'scope': '日志解析结果；不替代退出码与执行状态'}


def cell(value: Any) -> str:
    if value is None:
        return '未取得'
    return str(value).replace('\\', '\\\\').replace('|', '\\|').replace('\n', ' ').replace('\r', ' ')


def table(headers: list[str], rows: list[list[Any]]) -> str:
    return '\n'.join(['| ' + ' | '.join(headers) + ' |', '| ' + ' | '.join(['---'] * len(headers)) + ' |'] + ['| ' + ' | '.join(cell(v) for v in row) + ' |' for row in rows])


def inspection_details(check: dict[str, Any]) -> str:
    data = check.get('data') or {}
    goal = check['id']
    if goal == 'navigation':
        return table(['项目', '实际观测'], [[k, data.get(key)] for k, key in [('页面标题', 'title'), ('最终地址', 'final_url'), ('HTTP 状态码', 'status')]])
    if goal == 'title':
        return table(['预期标题', '实际标题', '匹配方式'], [[data.get('expected'), data.get('actual'), data.get('mode')]])
    if goal == 'content':
        return table(['项目', '实际观测'], [[label, data.get(key)] for label, key in [('可见元素数', 'visible_count'), ('正文字数', 'text_length'), ('必要文字出现', 'expected_found'), ('禁止文字出现', 'forbidden_found'), ('关键区域可见', 'selector_visible')]])
    if goal in ('images', 'console', 'network'):
        key = {'images': 'items', 'console': 'events', 'network': 'failed'}[goal]
        items = data.get(key) or []
        if goal == 'images':
            items = [i for i in items if i.get('state') != 'loaded']
        rows = [[i.get('url') or i.get('src') or i.get('message'), i.get('state') or i.get('status') or i.get('type'), i.get('error') or i.get('message') or ''] for i in items[:10]]
        return (table(['资源或信息', '状态', '线索'], rows) if rows else '未记录需要展开的异常明细。') + '\n\n最多展示 10 项，完整记录及采集截断标记见证据文件。'
    if goal == 'performance':
        return table(['指标', '中位耗时 ms', '阈值 ms', '样本数'], [[data.get('metric'), data.get('median_ms'), data.get('threshold_ms') or '未设阈值', len(data.get('samples') or [])]])
    if goal == 'responsive':
        rows = []
        for view, info in data.items():
            layout = info.get('layout') or {}
            rows.append([view, layout.get('overflow'), layout.get('occluded'), layout.get('key_missing'), info.get('error') or ''])
        return table(['视口', '疑似溢出', '疑似遮挡', '关键控件缺失', '采集错误'], rows)
    return '详细观测见关联证据文件。'


def _fmt_num(val: Any) -> str:
    if val is None:
        return '—'
    try:
        num = float(val)
    except (TypeError, ValueError):
        return str(val)
    if num.is_integer():
        return f'{int(num):,}'
    return f'{num:,.2f}'.rstrip('0').rstrip('.')


def _csv_data_conclusions(datasets: list[dict[str, Any]]) -> list[str]:
    """基于全量确定性统计提炼具体、可核验的 CSV 数据分析结论（置于报告第一点）。"""
    bullets: list[str] = []
    for ds in datasets:
        name = str(ds.get('name') or '数据表')
        prefix = f'**{cell(name)}**：' if len(datasets) > 1 else ''
        rows = int(ds.get('rows') or 0)
        cols = int(ds.get('columns') or 0)
        comp = ds.get('completeness')
        dupes = int(ds.get('duplicate_rows') or 0)
        columns = ds.get('column_summary') or []
        charts = ds.get('charts') or {}

        # 1. 规模、缺失与重复质量结论
        missing_cols = [
            f"`{c.get('name')}` 缺失 {int(c.get('missing') or 0)} 条"
            for c in columns
            if int(c.get('missing') or 0) > 0
        ]
        quality_parts = [f'共 **{rows:,} 行 × {cols} 列**']
        if comp is not None:
            quality_parts[0] += f'，完整度 **{comp}%**'
        if missing_cols:
            quality_parts.append('缺失集中在 ' + '、'.join(missing_cols[:5]))
        else:
            quality_parts.append('所有字段均无缺失值')
        quality_parts.append(f'发现 **{dupes} 行**完全重复记录' if dupes > 0 else '未发现完全重复行')
        bullets.append(f"- {prefix}**数据规模与质量**：{'；'.join(quality_parts)}。")

        # 2. 关键数值指标结论（总计 / 均值 / 中位数 / 区间 / 异常候选）
        numeric_cols = [c for c in columns if c.get('type') in ('integer', 'number')]
        if numeric_cols:
            # 优先展示包含金额/数量/营收/单价/分数等业务语义的数值列，其次按均值降序
            def _num_priority(col: dict[str, Any]) -> tuple[int, float]:
                cname = str(col.get('name') or '')
                key_hit = 0 if re.search(r'金额|销售|营收|收入|利润|数量|单价|成本|评分|总|amount|sales|price|qty|revenue|profit|total', cname, re.I) else 1
                return (key_hit, -abs(float(col.get('mean') or 0)))

            ranked = sorted(numeric_cols, key=_num_priority)[:4]
            metric_bits: list[str] = []
            for c in ranked:
                cname = str(c.get('name') or '')
                total_val = c.get('sum')
                if total_val is None and c.get('mean') is not None and c.get('count') is not None:
                    total_val = round(float(c['mean']) * int(c['count']), 2)
                seg = f"`{cname}` 合计 **{_fmt_num(total_val)}**、均值 {_fmt_num(c.get('mean'))}、中位数 {_fmt_num(c.get('median'))}（区间 {_fmt_num(c.get('min'))}–{_fmt_num(c.get('max'))}）"
                outliers = int(c.get('outlier_candidates') or 0)
                if outliers > 0:
                    seg += f"，含 {outliers} 条异常候选"
                metric_bits.append(seg)
            bullets.append(f"- {prefix}**核心数值表现**：{'；'.join(metric_bits)}。")

        # 3. 分类维度头部与分布结论（来自 bar / pie 分组与高基数分类列 top_values）
        dim_bits: list[str] = []
        bar = charts.get('bar') if isinstance(charts, dict) else None
        if isinstance(bar, dict) and isinstance(bar.get('items'), list) and len(bar['items']) >= 2:
            top_item = bar['items'][0]
            low_item = bar['items'][-1]
            dim_bits.append(
                f"按 `{bar.get('label')}` 统计 `{bar.get('value_label')}`，最高为 **{top_item.get('label')}**（{_fmt_num(top_item.get('value'))}），最低为 **{low_item.get('label')}**（{_fmt_num(low_item.get('value'))}）"
            )
        pie = charts.get('pie') if isinstance(charts, dict) else None
        if isinstance(pie, dict) and isinstance(pie.get('items'), list) and len(pie['items']) >= 2:
            total_pie = sum(float(it.get('value') or 0) for it in pie['items'])
            if total_pie > 0:
                lead = pie['items'][0]
                share = round(float(lead.get('value') or 0) / total_pie * 100, 1)
                dim_bits.append(
                    f"`{pie.get('label')}` 中 **{lead.get('label')}** 贡献最大，占比约 **{share}%**（{_fmt_num(lead.get('value'))}）"
                )
        cat_cols = [
            c for c in columns
            if c.get('type') == 'string' and c.get('role') in ('category', 'enum', 'hierarchy') and c.get('top_values')
        ][:3]
        for c in cat_cols:
            tops = '、'.join(f"{v.get('value')}（{v.get('count')}条）" for v in (c.get('top_values') or [])[:2])
            if tops:
                dim_bits.append(f"`{c.get('name')}` 共 {c.get('unique')} 类，主要分布为 {tops}")
        if dim_bits:
            bullets.append(f"- {prefix}**结构与分布特征**：{'；'.join(dim_bits[:4])}。")

        # 4. 时间趋势结论（若有时间序列折线图）
        line = charts.get('line') if isinstance(charts, dict) else None
        if isinstance(line, dict) and isinstance(line.get('series'), list) and line['series']:
            first_series = line['series'][0]
            pts = [p for p in (first_series.get('points') or []) if isinstance(p, (list, tuple)) and len(p) >= 2]
            if len(pts) >= 2:
                start_x, start_y = pts[0][0], float(pts[0][1])
                end_x, end_y = pts[-1][0], float(pts[-1][1])
                peak = max(pts, key=lambda p: float(p[1]))
                trough = min(pts, key=lambda p: float(p[1]))
                trend = '上升' if end_y > start_y else '下降' if end_y < start_y else '持平'
                bullets.append(
                    f"- {prefix}**时间趋势（`{line.get('x_label')}`）**：覆盖 **{start_x} 至 {end_x}**，核心指标 `{first_series.get('name')}` 整体呈**{trend}**走势（期初 {_fmt_num(start_y)} → 期末 {_fmt_num(end_y)}），峰值出现在 **{peak[0]}**（{_fmt_num(peak[1])}），低谷为 **{trough[0]}**（{_fmt_num(trough[1])}）。"
                )
    return bullets


def csv_report(datasets: list[dict[str, Any]], goal: str = '') -> str:
    lines = ['# CSV 分析报告', '', '## 一、核心数据结论', '']
    conclusions = _csv_data_conclusions(datasets)
    if conclusions:
        lines.extend(conclusions)
    else:
        total = sum(int(d.get('rows') or 0) for d in datasets)
        lines.append(f'已读取全部 {total} 行数据。以下结论来自实际字段统计，字段业务含义仍需结合数据口径确认。')
    if len(datasets) > 1:
        total = sum(int(d.get('rows') or 0) for d in datasets)
        lines += ['', f'> 注：本次对 {len(datasets)} 个数据集完成独立统计，共 {total} 行，多文件尚未进行连接或业务口径对齐。']
    if goal:
        lines += ['', f'**分析目标**：{goal}']
    lines += ['', '## 二、数据依据与字段统计', '']
    lines += [table(['数据集', '行数', '列数', '重复行', '缺失单元格', '完整度 %'], [[d.get('name'), d.get('rows'), d.get('columns'), d.get('duplicate_rows'), d.get('missing_cells'), d.get('completeness')] for d in datasets])]
    for d in datasets:
        lines += ['', f"### {cell(d.get('name'))}", '']
        columns = d.get('column_summary') or d.get('profile', {}).get('columns') or []
        rows = []
        for c in columns:
            if c.get('type') in ('integer', 'number'):
                sum_part = f"合计 {_fmt_num(c.get('sum'))}；" if c.get('sum') is not None else ''
                detail = f"{sum_part}范围 {c.get('min')} 至 {c.get('max')}；均值 {c.get('mean')}；中位数 {c.get('median')}；P95 {c.get('p95')}；异常候选 {c.get('outlier_candidates', '未计算')} 条"
            else:
                detail = '；'.join(f"{v.get('value')}：{v.get('count')} 条" for v in c.get('top_values', [])[:3])
            rows.append([c.get('name'), c.get('count'), c.get('missing'), detail or '当前画像未提供更多统计'])
        lines += [table(['字段', '非空记录', '缺失记录', '确定性统计'], rows)]
    lines += ['', '## 三、数据口径与可信度', '', '重复按整行一致计算；完整度按非空单元格占比计算。重复记录未自动删除，异常候选（IQR 1.5 倍规则）不等于错误数据。数值字段识别属于启发式规则，混合单位、百分比和编码字段需核对；当前画像不替代因果推断。', '', '## 四、建议与进一步分析', '', '1. 优先核对上述缺失字段与重复记录，明确清洗口径后再开展经营对比。', '2. 可结合右侧「交互式图表看板」切换折线图、柱状图、饼图、热力图与散点图查看细粒度分布。', '3. 如需按特定门店、品类或时间段做专项钻取，直接在对话中继续追问即可。', '', '## 五、交付清单', '', '- 主报告：`report.md`（全量数据结论与字段统计）\n- 交互式图表看板：`summary.json`（支持多图表视图切换与 SVG/PNG 导出）']
    return '\n'.join(lines)
