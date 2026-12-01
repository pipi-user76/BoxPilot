---
name: repo-wiki-guide
description: >
  以 DeepWiki 方式对已导入代码仓库进行架构解读、启动入口梳理、前后端通信与数据流追踪及二次开发修改指南整理（所有结论严格绑定真实文件路径与行号）。
triggers: ["架构", "怎么运行", "如何运行", "怎么通信", "数据流", "改哪些文件", "DeepWiki", "deepwiki", "代码导读", "源码结构"]
compatibility: BoxPilot Linux sandbox; repo_scan, search_files, read_file
max_steps: 6
---
# 代码仓库 DeepWiki 架构导读与源码追踪规范（L1）

## 核心原则
1. **先看骨架再追源码**：首轮先查看 `catalog.jsonl` 中的 `repo-map.json` 或调用 `repo_scan` 获取目录树、入口文件、路由表与依赖清单，绝不盲目遍历全仓库。
2. **有界 ReAct 追踪（≤6 步）**：围绕用户关心的 5 大核心问题定向调用 `search_files` 与分页 `read_file`：
   - 项目整体如何启动与运行（入口文件、配置装配、生命周期）
   - 前后端或模块间如何通信（API 路由、客户端封装、数据契约）
   - 核心能力在哪里注册与实现（模板、Service、调度器、Agent 图）
   - 数据如何流转与持久化（模型、SQLite、产物与工作空间目录）
   - 若新增一个功能应修改哪些真实文件（注册点与参考样例）
3. **严格证据与引用防幻觉**：每条架构结论必须使用反引号标注真实存在的相对路径与行号（例如 `backend/main.py:L61-L140`），未核实细节明确标注“待核查”。
4. **易懂可视化交付**：优先使用简洁 Mermaid 架构/流程图 + 表格化职责清单，确保新接手开发者 3 分钟看懂项目全貌。
