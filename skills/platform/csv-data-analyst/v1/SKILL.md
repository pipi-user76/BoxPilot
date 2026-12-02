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
- **优先直连确定性流程（首选）**：当需要全量数据画像、统计报告与标准多视图图表（折线图/柱状图/饼图/热力图/散点图/列总览）时，**第一时间调用 `execute_workflow`**（`task_type="CSV_ANALYSIS"`，`params={"filenames": [...], "goal": "..."}`），一步秒级产出并发布 `report.md`、`summary.json` 与全部可用 `.echarts.json` 图表，**不要从零手写长脚本重复造轮子**。
- **专项自定义计算才用 `exec_python`（<=80 行）**：仅当用户明确提出个性化筛选、跨表关联、自定义业务公式或专项图表需求时，再编写精简 Python 脚本（<=80 行），将结果写入 `$WORKSPACE_WORK` 并调用 `publish_artifact` 发布。
- 简单统计（如某列分布、单一条件过滤）：写单次精简 Python 命令直接输出摘要（<=40 行）即可，无需强行生成多余报告。
- 深度分析与图表交付：
  - 若需要导出明细/摘要表或专项报告，**必须使用清晰、语义化的中文文件名**（如 `门店品类销售汇总.csv`、`异常订单明细.csv`、`门店业绩专项报告.md`），禁止使用 `output.csv` 或 `store_category_sales.csv` 这类英文下划线文件名，再调用 `publish_artifact` 发布；
  - 若用户明确要求额外定制交互图表，在工作目录生成合法的 ECharts 配置 JSON（后缀 `.echarts.json`，中文命名如 `门店销售额对比.echarts.json`，只含结构化数据配置，禁止 JS 函数与 HTML 注入），再调用 `publish_artifact` 发布。
- 输出结论需包含：核心结论（1–2 句）、关键统计表、异常与边界说明（含实际参与计算的总行数与排除的坏行数）。
