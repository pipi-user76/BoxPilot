---
name: csv-data-analyst
description: >
  对工作空间内的 CSV 原文件或 CSV_ANALYSIS 任务快照进行全量数据统计、清洗、分组汇总、异常检测及 ECharts/图片可视化分析。
triggers: ["CSV", "csv", "数据分析", "统计", "汇总", "趋势图", "画图", "透视", "异常检测"]
compatibility: BoxPilot Linux sandbox; Python 3 (stdlib csv/json/statistics)
max_steps: 6
---
# CSV 全量数据分析与可视化规范（L1）

## 强制防呆约束
1. **禁止整读大文件**：严禁对 >20 KB 的 CSV 或 `summary.json` 调用整文件 `read_file`；先看 `catalog.jsonl` 或调用 `inspect_outline` 确认列名、编码、分隔符与行数。
2. **禁止口算**：所有计数、求和、均值、同比/环比、分位数与异常值筛选必须编写 Python 脚本在沙箱运行获取真实结果，覆盖第 200 行之后的全量记录。
3. **编码与脏数据容错**：Python 优先尝试 `utf-8-sig` 再回退 `gb18030`，使用标准库 `csv.DictReader` 正确处理引号内换行与空值，并显式统计空值/坏行数量。

## 推荐执行方式
- 简单统计（如行数、某列分布）：写单次 Python 命令直接输出精简结果（<=40 行）即可，无需强行生成多余报告。
- 深度分析与图表交付：
  - 若需要交互图表，在工作目录生成合法的 ECharts 配置 JSON（后缀 `.echarts.json`，只含结构化数据配置，禁止 JS 函数与 HTML 注入），再调用 `publish_artifact` 发布给前端渲染；
  - 若需要导出明细/摘要表，生成 `.csv` 或 `.md` 后调用 `publish_artifact`。
- 输出结论需包含：核心结论（1–2 句）、关键统计表、异常与边界说明（含实际参与计算的总行数与排除的坏行数）。
