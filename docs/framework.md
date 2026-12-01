# BoxPilot 项目框架（V3.1 最新基线）

本文档记录 BoxPilot 截至 **2026-12-02（V3.1 融合架构版）** 的真实目录结构、双模式架构与运行边界。

## 核心架构模式

BoxPilot 采用 **「确定性工作流（轨道 A）+ 受控智能探索（轨道 B）」** 双模式架构，运行在单进程单 Worker（`--workers 1`）FastAPI 服务内：
- **轨道 A（确定性工作流）**：由 `TaskRunner`、`ScheduleRunner` 与五大业务模板承接，确保单页网页整理、多网页对比、CSV 基础画像、代码仓库测试体检、网页检查与验收及定时任务 100% 确定可复现，执行结论与 AI 解读严格解耦。
- **轨道 B（受控智能探索）**：基于 **LangGraph StateGraph + SqliteSaver（复用 `boxpilot.db`）× V2.1 六项 Harness 防线**，承载云端 Agent 工作空间、6 步轻量 DeepWiki 架构导读与有界 Deep Research 多源研究，并沉淀至 L0(`memory.md`) / L1(`catalog.jsonl`) / L2(`wiki/*.md`) / L3(`sources/` & `artifacts/`) 四层统一知识空间。

## 目录结构

```text
BoxPilot/
├── backend/
│   ├── main.py                         FastAPI 应用唯一入口、依赖注入装配与 /ui/ 静态托管
│   ├── config.py                       全局运行配置（支持 .env 覆盖，含 LangGraph/沙箱/搜索配置）
│   ├── sqlite_store.py / db.py         SQLite WAL 持久化（schema v10）与重启中断恢复
│   ├── storage.py                      任务产物持久化存储与路径边界校验
│   ├── scheduler.py / schedules.py     串行步骤调度器与五段 Cron 定时扫描线程
│   ├── sandbox_client.py               AIO Sandbox 1.11.0 统一适配器（回环自动绕过系统代理）
│   ├── llm.py                          OpenAI 兼容 LLM 网关（原生 Tool Calling / 流式 / 嵌入）
│   ├── kb.py / rag.py                  既有知识库（Chroma + SQLite FTS5 混合检索 + 只读桥接）
│   ├── repo_mapper.py                  代码仓库 0-Token 静态骨架扫描器与路径/行号引用校验器
│   ├── web_search.py                   可插拔外部搜索适配器（Tavily / Serper / Brave）
│   ├── inspection.py / inspection_worker.py  新版网页多目标检查规则与独立 Playwright 执行器
│   ├── routes_*.py                     tasks / csv / kb / workspace / schedules / auth / tags / notifications 路由
│   ├── agent/
│   │   ├── service.py                  云端工作空间 AgentService（LangGraph 主运行时 + SSE）
│   │   ├── tools.py                    ToolGateway（11 类受控工具：大纲/读写/搜/Python/发布/Skill/kb_search/repo_scan/web_fetch_guarded/web_search_optional）
│   │   └── graphs/
│   │       ├── checkpointer.py         复用 boxpilot.db 的线程安全 SqliteSaver
│   │       ├── workspace_graph.py      内嵌 6 项 V2.1 Harness 防线的工作空间主状态图
│   │       ├── repo_wiki_graph.py      6 步轻量 DeepWiki 状态图（扫描→有界追踪→导读→引用校验）
│   │       └── deep_research_graph.py  有界 Deep Research 状态图（规划→人工确认→Send 并行→引用核验）
│   ├── workspace/
│   │   ├── models.py / store.py        宿主机持久工作空间、增强 catalog.jsonl、L0 memory.md、L2 wiki/*.md
│   ├── skills/registry.py              平台 Skill 注册表（L0 稳定前缀 / L1 按需加载与哈希校验）
│   ├── chat/                           任务级只读对话服务与各任务类型 Profile
│   └── templates/                      web_collect / web_compare / csv_analysis / repo_check / web_accept / url_guard
├── skills/platform/                    6 个内置平台 Skill（csv/pdf/repo-capability/task-evidence/repo-wiki/web-deep-research）
├── frontend-src/                       React 19 + TypeScript 5.8 + Vite 6 + ECharts 5.6 源码与 Vitest 单测
├── frontend/dist/                      FastAPI 托管的生产构建产物与 version.json 版本清单
├── scripts/                            本地启动、沙箱检查器安装、前端版本生成与线上一致性校验脚本
├── deploy/                             systemd 服务、初始化脚本与反向代理配置示例
├── tests/                              后端单元、接口、安全、LangGraph 状态图与 UI 发布回归测试
├── docs/                               架构说明、优化方案、接口契约、安全边界与部署文档
└── main.py                             兼容入口，指向 backend.main:app
```

## 入口与路径

- 后端入口：`backend.main:app`（必须 `--workers 1`）
- 任务工作台：`/ui/tasks`（兼容 `/ui/task_list.html`）
- 云端 Agent 工作空间：`/ui/agent`（兼容 `/ui/agent.html`）
- 知识库：`/ui/kb`（兼容 `/ui/kb.html`）
- 定时任务：`/ui/schedules`（兼容 `/ui/schedules.html`）
- 登录页：`/ui/login`（兼容 `/ui/login.html`）
- API 文档：`/docs` | 健康检查：`/health`
