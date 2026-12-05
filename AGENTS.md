# BoxPilot 项目开发规则 (`AGENTS.md`)

本文件为 `BoxPilot` 仓库的项目级规则，在全局 `AGENTS.md` 基础上补充本项目的架构约束、开发规范与验证命令。

## 项目概述与核心原则

BoxPilot 是基于 **AIO Sandbox** 的轻量任务执行与云端 Agent 协作工作台，采用「确定性工作流 + 受控智能探索」双模式架构，包含以下核心模块：
- 统一对话工作台与云端 Agent 工作空间（V3.5，主入口 `/ui/work`、会话页 `/ui/agent`；旧版独立任务页 `/ui/tasks`、`/ui/create` 已下线并平滑重定向至 `/ui/work`）：基于 **LangGraph StateGraph + SqliteSaver（复用 `boxpilot.db`，支持 `/workspaces/{id}/runs/{run_id}/resume` 断点恢复）× V2.1 六项 Harness 防线**，提供自然语言与 6 类能力卡片入口（非必填项标注选填）、多任务意图识别编排器（`backend/agent/planner.py`，保护显式网页整理意图不被仓库链接劫持）、Skill 确定性快路径（标准 CSV/网页/仓库/验收直连执行器，消除 ReAct 空转与 Token 超额）、编排层统一失败分类与跨策略兜底（含 `TIMEOUT` 止损与自动重试轮次标识）、实时命令行/步骤耗时进度透传与多会话排队提示、事件驱动协作式取消（50ms 级响应）与原地继续执行/重新生成（`replace_run_id`）、L0(`memory.md`) / L1(`catalog.jsonl`) / L2(`wiki/*.md`) / L3(`sources/` & `artifacts/`) 四层知识空间、单会话成果编排（按轮次/类型双视图、主交付物/过程产物分层、多网页清晰可读命名、版本叠放与持久化置顶）、KaTeX LaTeX 数学公式渲染（`MarkdownContent.tsx`）、ECharts 交互式图表与浮动预览、AI 智能会话标题与线性图标会话文件夹分组管理，以及 `ToolGateway`（含 `kb_search`、`repo_scan`、`web_fetch_guarded`、`web_search_optional` 及 `WEB_ACCEPTANCE` 参数别名自动归一化）。
- 确定性任务类型：`WEB_DIGEST`（网页资料整理，支持单页导读/字段提取/有界深度研究三档；32K 段落边界智能切片防腰斩、轻量直连 10s 超时与 25s 截图 + 首屏截图自动回退、GitHub 仓库 API/README 换策略兜底、`digest.md` 模型超时降级结构化摘录，以及有界深研双语精准检索词规划、并发检索、反泛科普相关性门禁与内容安全 400 合规重合成兜底）、`WEB_COMPARE`（多网页对比，支持 4 并发轻量抓取、快模型维度提炼、短文快路径跳卡、多页 4 并发抽卡、引用核验与流式失败自动回退非流式）、`CSV_ANALYSIS`（CSV 数据分析，支持多编码严格回退与 `;`/`\t` 分隔符归一化、核心分析结论置顶与交互式 ECharts 看板）、`REPO_CHECK`（代码仓库体检，支持一级子目录探测、`tomllib` 依赖解析、无测试仓库自动沙箱静态与冒烟体检、全栈国内镜像 `UV_INDEX_URL`/`UV_EXTRA_INDEX_URL`/`NPM_REGISTRY_URL`、持久化 `UV_CACHE_DIR`/`PIP_CACHE_DIR`/`npm` 缓存与 `UV_LINK_MODE=copy`、首轮失败即切宿主机镜像 Tarball 中转、2 小时沙箱克隆缓存、0.1s 无测试预检与重型 AI/GPU 依赖熔断，以及可选轻量 DeepWiki 架构导读与 ECharts SVG 交互式思维导图）、`WEB_ACCEPTANCE`（网页检查与验收，拦截非必要重媒体流、瞬时导航异常自动重试 1 次且严格遵守不伪造结论红线）。
- 平台、调度与知识闭环能力：LLM 长连接网关（`llm.py` 支持 `LLM_TRUST_ENV_PROXY` 与 `chat_complete` 截断自愈续写）；CPU 密集型上传解析通过 `backend/async_offload.py` 有界线程池挪出事件循环；支持 `EXECUTION_MODE=inline`（默认单进程兼容）与 `EXECUTION_MODE=queue`（API 写 SQLite WAL 队列表，独立 `backend.worker` 进程维护租约心跳、崩溃回收与独占 `ScheduleRunner`）；既有知识库（Chroma + SQLite FTS5 + RRF 三路混合检索，配套 60 条评测集 `scripts/eval_kb_retrieval.py` 与 `docs/kb_retrieval_eval.md` 基准报告），与工作台通过 `knowledge_bridge.py` 实现双向联动（默认常驻知识库 `/kb/defaults`、首页零模型意图推荐 `/kb/recommend`、从知识库一键拉起预绑定会话 `/kb/{id}/open-workspace`、反向查询关联会话与归档溯源 `/kb/{id}/linked-workspaces`、置顶定稿一键沉淀入库、知识库专题 Wiki 概览自动注入 Agent 提示词、新增文档自动标记专题待更新与增量 Diff 提案）；定时任务支持自动创建/复用 `【定时】<任务名>` 历史会话并按轮次叠放成果；另含站内通知、用户账号与鉴权、产物持久化与打包下载，以及 `deploy/bootstrap.sh`、`deploy/deploy.sh`（一键发布与失败自动回滚）、`scripts/backup_boxpilot.sh`（SQLite 在线备份 + Chroma + 产物轮转）与 `.github/workflows/sandbox-nightly.yml` 真实沙箱 Nightly CI。

核心设计红线：
- **执行与 AI 解读解耦**：检查结论与观测数据必须由确定性规则和实际采集结果生成；AI 仅用于解读、导读与追问，**不得**在问答中重新访问外部网页或篡改检查结论。
- **执行状态与检查结论分离**：任务“执行完成”不等于验收通过；`WEB_ACCEPTANCE` 结论严格区分 `PASS`、`FAIL`、`WARN`、`ERROR`、`NA`。
- **调度防重复**：默认 `EXECUTION_MODE=inline` 下保持 `--workers 1`；若需多 API 进程或重启自动恢复，切换 `EXECUTION_MODE=queue` 并由单个独立 `backend.worker` 进程独占调度与任务消费。
- **向后兼容与优雅降级**：保留旧版 `WEB_ACCEPTANCE` 请求与旧产物兼容（通过 `acceptance.json` 的 `report_version` 区分）；LLM 未配置或不可用时，不依赖 LLM 的核心能力应正常可用或显式标记 `degraded`，禁止填充无意义占位摘要。

## 技术栈与目录结构

- **后端**：Python 3.13、`uv` + `uv.lock`、FastAPI、Uvicorn、Pydantic / `pydantic-settings`、SQLite（schema v11, WAL）、LangGraph + `langgraph-checkpoint-sqlite`、ChromaDB、APScheduler、trafilatura、pypdf
- **前端**：React 19 + TypeScript 5.8 + Vite 6 + React Router 7 + ECharts 5.6 + KaTeX（`remark-math`/`rehype-katex`）+ Vitest 3 / React Testing Library（源码位于 `frontend-src/`，生产产物构建至 `frontend/dist/`，由 FastAPI `/ui/` 提供 SPA 静态托管）
- **沙箱**：Docker AIO Sandbox 1.11.0；新版网页检查使用容器内独立 Playwright 1.56.0 虚拟环境（`/home/gem/boxpilot-inspection-venv`）

关键目录：
- `backend/`：FastAPI 应用入口（`main.py`）、路由（`routes_*.py`）、存储（`sqlite_store.py` / `storage.py` / `auth_store.py`）、调度（`scheduler.py` / `schedules.py`）、LLM 长连接网关（`llm.py`，支持 `LLM_TRUST_ENV_PROXY`）、轻量静态网页抓取与搜索（`web_fetch.py` / `web_search.py`）、知识库与桥接（`kb.py` / `rag.py` / `knowledge_bridge.py`）、报告与交付（`reporting.py` / `delivery.py` / `task_drafts.py` / `chart_safety.py`）、仓库映射（`repo_mapper.py`）、网页检查（`inspection.py` / `inspection_worker.py`）
  - `backend/agent/`：LangGraph 状态图（`graphs/`：`workspace_graph.py`、`repo_wiki_graph.py`、`deep_research_graph.py`、`checkpointer.py`）、多任务意图编排（`planner.py`）、编排服务与快路径（`service.py`、`csv_workflow.py`、`progress.py`）、`ToolGateway`（`tools.py`）
  - `backend/workspace/`：工作空间/文件夹/产物持久化（`store.py`、`models.py`，含 `schedule_id` 与 `pinned`）、中文化产物命名（`naming.py`）
  - `backend/skills/` 与 `skills/platform/`：内置平台 Skill 注册表与版本锁定 `SKILL.md`
  - `backend/templates/`：各任务类型执行模板及 URL 安全校验（`url_guard.py`）
  - `backend/chat/`：任务对话画像、契约与服务
- `frontend-src/`：React + TypeScript 前端源码（`src/api/`、`src/types/`、`src/components/` 含 `AppShell`/`SplitPane`/`ConversationHistory`/`MarkdownContent`/`MindmapChart`/`ConfirmDialog`/`FloatingPanel`、`src/pages/` 含 `WorkHomePage`/`WorkspacePage`/`KbPage`/`SchedulesPage`/`UsersPage`/`LoginPage`、`src/features/{workspace,tasks,kb,schedules,users}/`、`src/test/`）
- `frontend/dist/`：Vite 生产构建产物及 `version.json` 资源哈希清单（由 FastAPI `/ui/` 直接托管，`/ui/work` 为统一主入口，`/ui/tasks`、`/ui/task_list.html`、`/ui/create` 等旧路径统一重定向至 `/ui/work`）
- `scripts/`：前端版本生成、部署校验、沙箱环境安装、沙箱定期清理（`cleanup_sandbox.sh`）、数据库初始化与产物审计脚本
- `tests/`：基于 `unittest` 的单元与接口测试（默认使用 `FakeSandbox` 与临时目录，不依赖真实 Docker）
- `deploy/`：systemd 服务配置、2C4G60G 限额初始化脚本（`bootstrap.sh`）与反向代理示例
- `docs/`：设计、接口契约、部署与排查文档（**注**：带历史日期的进度报告仅作过程记录，当前实现以 `README.md`、专项文档与源码为准）

## 编码与变更约定

1. **后端可测试性与依赖注入**
   - `backend/main.py` 的 `create_app(...)` 支持注入 `task_store`、`artifact_store`、`adapter`（如 `FakeSandbox`）、`auth_required` 等依赖。新增服务或配置时延续该模式，避免模块级硬编码不可替换的全局状态。
   - Python 模块顶部延续 `"""文件职责：..."""` 的中文文档字符串约定，使用 `from __future__ import annotations` 及类型注解；接口保持 `UTF8JSONResponse`。
2. **前端开发与资源版本化（强制）**
   - 前端源码位于 `frontend-src/`，复用 `src/api/` 类型化接口客户端、`src/components/SplitPane.tsx` 统一分栏交互与 `src/components/AppShell.tsx` 持久化导航壳。
   - **修改 `frontend-src/` 后，必须依次执行前端构建与版本清单生成**：
     1. 在 `frontend-src/` 下运行 `npm.cmd test` 与 `npm.cmd run build`（产物输出至 `frontend/dist/`）；
     2. 在仓库根目录运行 `uv run python scripts/version_frontend.py` 更新 `frontend/dist/version.json`，并将 `frontend/dist/` 一并纳入提交，否则 `tests/test_ui_release.py` 会失败。
3. **安全与数据隔离**
   - 外部 URL 请求必须经过 `backend/templates/url_guard.py` 的安全校验，防止 SSRF 与内网探测。
   - 产物预览、下载与任务/知识库接口必须严格校验用户权限与路径边界。
   - 严禁将 `.env`、`data/boxpilot.db*`、`data/chroma/`、`data/workspaces/`、`artifacts/*`、`logs/`、`runtime/` 提交到仓库或打入发布包；涉及 SQLite 备份时使用在线备份 API（避免遗漏 WAL 数据）。

## 常用命令（Windows PowerShell）

- **同步依赖**：
  ```powershell
  uv sync --locked
  ```
- **启动本地后端**（单 Worker）：
  ```powershell
  uv run uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
  ```
- **运行默认测试套件**（每次改动后优先运行）：
  ```powershell
  uv run python -m unittest discover -s tests -q
  ```
- **运行前端单元测试（Vitest）与生产构建**（修改 `frontend-src/` 后必跑）：
  ```powershell
  Set-Location frontend-src
  npm.cmd test
  npm.cmd run build
  ```
- **更新前端资源版本哈希**（构建 `frontend/dist/` 后必跑）：
  ```powershell
  uv run python scripts/version_frontend.py
  ```
- **校验线上/目标环境前端资源一致性**：
  ```powershell
  uv run python scripts/check_frontend_release.py <target_url>
  ```
- **真实沙箱冒烟与集成测试**（需本地 `boxpilot-sandbox` 容器运行中）：
  ```powershell
  uv run python scripts/test_sandbox.py
  $env:BOXPILOT_RUN_SANDBOX_TESTS='1'; uv run python -m unittest tests.test_sandbox_integration -v; Remove-Item Env:BOXPILOT_RUN_SANDBOX_TESTS
  ```
- **启动独立任务队列 Worker**（配合 `EXECUTION_MODE=queue`）：
  ```powershell
  uv run python -m backend.worker
  ```
- **运行知识库三路检索评测（FTS5 / Vector / RRF）**：
  ```powershell
  uv run python scripts/eval_kb_retrieval.py --output docs/kb_retrieval_eval.md
  ```
- **SQLite WAL 在线安全备份**：
  ```powershell
  uv run python scripts/backup_sqlite.py --source data/boxpilot.db --dest .tmp/boxpilot-backup.db
  ```
- **产物目录只读审计**：
  ```powershell
  uv run python -m scripts.audit_artifacts --database <db_path> --artifact-root <artifact_root>
  ```

## 重点参考文档

修改相关模块前优先查阅对应专项文档：
- 接口契约：`docs/interface_contract.md`
- 网页检查与验收：`docs/web_inspection.md`
- 统一布局与版本一致性：`docs/unified_layout.md`
- 执行器、模块切换与定时 CSV：`docs/runtime_navigation_schedules.md`
- 安全边界：`docs/security.md`
- SQLite 持久化：`docs/sqlite_integration.md`
- 产物恢复与排查：`docs/artifact_recovery.md`
- 服务器部署：`docs/deployment.md`
