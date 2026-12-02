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


def csv_report(datasets: list[dict[str, Any]], goal: str = '') -> str:
    lines = ['# CSV 分析报告', '', '## 核心结论', '']
    total = sum(int(d.get('rows') or 0) for d in datasets)
    lines += [f'本次对 {len(datasets)} 个数据集完成独立画像，共读取 {total} 行。多文件尚未进行连接或业务口径对齐，不能据此断言优化有效或业务表现更好。' if len(datasets) > 1 else f'已读取全部 {total} 行数据。以下结论来自实际字段统计，字段业务含义仍需结合数据口径确认。']
    if goal:
        lines += ['', f'分析目标：{goal}', '若目标需要跨表匹配、业务单位或时间基准，须先确认这些口径再开展专项计算。']
    lines += ['', '## 数据依据与解释', '']
    lines += [table(['数据集', '行数', '列数', '重复行', '缺失单元格', '完整度 %'], [[d.get('name'), d.get('rows'), d.get('columns'), d.get('duplicate_rows'), d.get('missing_cells'), d.get('completeness')] for d in datasets])]
    for d in datasets:
        lines += ['', f"### {cell(d.get('name'))}", '']
        columns = d.get('column_summary') or d.get('profile', {}).get('columns') or []
        rows = []
        for c in columns:
            detail = f"范围 {c.get('min')} 至 {c.get('max')}；均值 {c.get('mean')}；中位数 {c.get('median')}；P95 {c.get('p95')}；异常候选 {c.get('outlier_candidates', '未计算')} 条" if c.get('type') in ('integer', 'number') else '；'.join(f"{v.get('value')}：{v.get('count')} 条" for v in c.get('top_values', [])[:3])
            rows.append([c.get('name'), c.get('count'), c.get('missing'), detail or '当前画像未提供更多统计'])
        lines += [table(['字段', '非空记录', '缺失记录', '确定性统计'], rows)]
    lines += ['', '## 数据口径与可信度', '', '重复按整行一致计算；完整度按非空单元格占比计算。重复记录未自动删除，异常候选不等于错误数据。数值字段识别属于启发式规则，混合单位、百分比和编码字段需核对；当前画像不能证明因果关系。', '', '## 建议与进一步分析', '', '1. 优先核对缺失、重复及字段单位，明确它们是否影响用户问题。', '2. 多文件先选择独立分析、纵向追加、横向连接或前后对比，并检查匹配键及时间范围。', '3. 在确认业务指标后继续进行分组、趋势或对比分析；图表按适用性选择。', '', '## 交付与总结', '', '主报告：report.md；完整字段画像与可用图表数据：summary.json。原 CSV 保持不变。当前交付为全量描述统计，不替代尚未执行的业务专项分析。']
    return '\n'.join(lines)
