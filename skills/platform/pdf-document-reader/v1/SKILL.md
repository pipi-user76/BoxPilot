---
name: pdf-document-reader
description: >
  对工作空间已导入的 PDF 文档执行按页定位、关键词检索、精确引用精读与结构化要点提炼；显式识别无文本扫描件。
triggers: ["PDF", "pdf", "文档第", "哪一页", "合同", "论文", "手册"]
compatibility: BoxPilot workspace pypdf extractor
max_steps: 5
---
# PDF 按页定位与精读规范（L1）

## 核心原则
1. **检查提取状态**：先在 `catalog.jsonl` 确认该 PDF 的 `pages` 与 `hint`；若提示“无可读文字（可能为扫描件）”，**立刻告知用户当前 PDF 为无文本扫描件且未启用 OCR，绝不根据文件名猜测内容**。
2. **先搜后读，按页取证**：
   - 使用 `search_files` 在该资源的提取文本（`text/<filename>.txt` 或 `text/<filename>.pages.jsonl`）中定位目标页码；
   - 再用 `read_file` 按行范围精读命中页及其前后上下文，禁止无脑从第 1 页顺序翻读整本长 PDF。
3. **强制页码引用**：每条关键结论均须标注来源文档名与具体页码（如 `Page 12`），确保用户可核验。
