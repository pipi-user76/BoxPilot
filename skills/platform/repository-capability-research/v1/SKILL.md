---
name: repository-capability-research
description: >
  根据工作空间已导入仓库的 README、docs 与技能文档比较或查找仓库功能，适用于“哪个仓库具备某功能/技能”类调研问题。不用于直接执行 CSV 数值分析。
triggers: ["哪个仓库", "哪些仓库", "仓库的技能", "有哪些技能", "仓库能力", "技能比较", "支持什么功能"]
compatibility: BoxPilot Linux sandbox; rg and Python
max_steps: 4
---
# 仓库能力与技能调研规范（L1）

## 核心原则
1. **先看目录再查证**：首轮先核对已注入的 `catalog.jsonl` 和「平台已启用 Skill 清单」，明确区分：
   - **平台内置 Skill**（属于 BoxPilot 自身提供的分析技能）；
   - **已导入仓库资源**（`kind == "repository"` 或包含 README / docs / skills 目录的资源）。
2. **禁止张冠李戴**：绝不能把 `CSV_ANALYSIS` 任务产物或助手历史回答当成“某个代码仓库具备的技能”来证明仓库功能。
3. **精准检索、快速早停**：
   - 仅针对 `repository` 类资源调用 `search_files`（同时兼顾中英文关键词，如 `csv|tabular|dataframe`）或读取 `README.md`；
   - 若所有已导入仓库的 README/文档均未检索到目标能力，**立即停止继续搜索**，如实告知“当前已导入仓库中未发现支持该能力的说明/技能”，并列出已核查的仓库与文件清单，同时提示用户是否需要直接使用平台内置 Skill（如 `csv-data-analyst`）。
4. **输出要求**：直接给出结论、区分“已导入仓库”与“平台内置技能”、附上真实文件定位依据（资源名 + 文件名 + 行号）。
