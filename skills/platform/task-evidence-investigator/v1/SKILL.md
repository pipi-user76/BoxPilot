---
name: task-evidence-investigator
description: >
  针对从 REPO_CHECK（代码仓库体检）或 WEB_ACCEPTANCE（网页检查与验收）导入的任务证据包，进行故障日志溯源、问题归因与修复工单整理。
triggers: ["报错", "失败日志", "test.log", "验收失败", "问题清单", "修复建议", "排错", "归因"]
compatibility: BoxPilot read-only task evidence snapshot
max_steps: 6
---
# 既有任务证据排查与归因规范（L1）

## 核心红线（严格遵守 BoxPilot 设计边界）
1. **绝不篡改原结论**：`WEB_ACCEPTANCE` 的 `PASS / FAIL / WARN / ERROR / NA` 及 `REPO_CHECK` 的测试结果均由确定性执行生成，分析时只能解读、归因与排优先级，禁止修改或推翻原始结论。
2. **先看摘要报告再查明细日志**：
   - 优先读取短报告（`inspection-report.md`、`check-report.md`、`issues.csv`）；
   - 对大体积日志或 JSON（`test.log`、`acceptance.json`、`network.json`），使用 `search_files` 定位 `FAIL` / `ERROR` / `Traceback` 再按行切片读取上下文。
3. **验证驱动输出**：每条归因必须绑定原始证据文件与定位行号，区分“已证实根因”与“待进一步复现假设”，并给出按 P0 / P1 / P2 排序的可执行修复建议。
