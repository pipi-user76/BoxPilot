---
name: web-deep-research
description: >
  针对研究主题开展有界深度研究（规划子问题、安全边界内多源采集、交叉验证、观点级 [来源] 引用与信息缺口披露），严守 SSRF 与预算红线。
triggers: ["深度研究", "深研", "DeepResearch", "deep research", "行业调研", "技术选型", "多源交叉验证", "专题研究"]
compatibility: BoxPilot Linux sandbox; web_fetch_guarded, web_search_optional, kb_search
max_steps: 6
---
# 有界深度研究（Bounded Deep Research）执行规范（L1）

## 核心原则与硬边界
1. **先规划再采集**：先将研究主题拆解为 3–5 个具体、可查证的子问题，明确停止条件。
2. **有界安全采集**：
   - 所有外部 URL 必须通过 `web_fetch_guarded` 获取（100% 强制经过 `url_guard` SSRF 校验）；
   - 单次研究最多 2 跳、最多 8 篇来源；若未配置外部搜索接口（`web_search_optional` 返回 `configured=false`），立即利用种子 URL 或工作空间/知识库已有资料（`kb_search`）推进，绝不死循环重试。
3. **交叉验证与缺口披露**：逐源核对事实、指标与时间口径；若不同来源存在分歧，必须显式列出冲突点；资料未覆盖的问题明确写入「信息缺口与未核实项」，严禁编造。
4. **易懂报告结构**：
   - 顶部「核心结论摘要」（3–5 句结论先行）
   - 按子问题分节论述，关键观点后标注观点级来源角标（如 `[1]`、`[1][2]`）
   - 尾部附「多源分歧点」「信息缺口说明」与「参考文献清单」
