# BoxPilot

BoxPilot 是基于 AIO Sandbox 的轻量任务执行与云端 Agent 协作工作台，采用「确定性工作流 + 受控智能探索」双模式架构，支持网页资料整理（含三档与有界深度研究）、多网页对比、CSV 数据分析、代码仓库体检（含可选 6 步轻量 DeepWiki 架构导读）、网页检查与验收，以及基于 LangGraph StateGraph 的云端 Agent 工作空间。

适用于重复检查、批量处理、多源调研、代码架构理解与协作留证场景。核心设计坚持**任务执行与 AI 解读解耦**：检查结论与观测证据由确定性规则和实际采集生成，AI 仅用于导读、解读、归因与受控探索，绝不在问答中重新访问外部网页或篡改检查结论。

## 当前进度

更新日期：**2026-12-02**（V3.1 融合架构版）。

近期核心更新：
- **V3.1 云端 Agent 工作空间与 LangGraph 状态图融合**：接入 `LangGraph StateGraph + SqliteSaver`（复用 `boxpilot.db`，零新增数据库容器）并下沉 6 项 Agent Harness 防线（大文件大纲防整读、历史观测滑动压缩、重复调用哈希去重、软/硬双预算优雅收尾、稳定前缀 Prefix Cache、强/快双模型路由）；构建 L0(`memory.md`) / L1(`catalog.jsonl`) / L2(`wiki/*.md`) / L3(`sources/` & `artifacts/`) 四层统一知识空间与 6 个按需渐进披露平台 Skill，新增 `kb_search`、`repo_scan`、`web_fetch_guarded`、`web_search_optional` 工具并支持任务详情「一键转入云端工作空间」自动预选 Skill。
- **代码仓库体检轻量 DeepWiki 化**：`REPO_CHECK` 保留 6 步确定性体检零破坏，新增可选 6 步轻量 DeepWiki 架构理解子图（`repo_mapper.py` 0-Token 静态骨架 `repo-map.json` → 有界 ReAct 源码追踪 ≤6 步 → 5 问架构导读 `repo-wiki.md` 含 Mermaid 图 → 确定性文件路径/行号引用校验与自动回退修正），前端详情新增「架构导读 (DeepWiki)」标签页。
- **网页资料整理有界 Deep Research 与多网页对比增强**：`WEB_DIGEST` 保持单页导读与字段提取的零循环确定性执行，新增第 3 档「有界深度研究」（子问题拆解 + 可选 `interrupt()` 人工计划确认 + `Send` API 并行安全抓取 ≤2 跳/≤8 源 + 100% SSRF 校验 + 观点级 `[1][2]` 引用与信息缺口披露）；`WEB_COMPARE` 新增未填维度自动建议与确定性引用核验。
- **前端 React + TypeScript SPA 重构与运行稳定性加固**：前端基于 **React 19 + TypeScript 5.8 + Vite 6 + React Router 7 + ECharts 5.6** 构建至 `frontend/dist/` 并由 FastAPI `/ui/` 托管；`backend/sandbox_client.py` 对回环沙箱自动绕过系统代理并显式传递超时；修复 `backend/routes_kb.py` 会话异常返回并新增 `scripts/start_local.ps1` 本地启动脚本。

| 模块 | 当前实现 |
|---|---|
| 全部任务 | 状态筛选、服务端搜索与分页、批次筛选、标签、取消、重试、批量删除、产物打包下载及一键转入云端工作空间 |
| 网页资料整理 `WEB_DIGEST` | 三档模式：① 标准单页导读（去噪正文、截图、导读/目标精读）；② 结构化字段提取；③ 有界深度研究（子问题拆解、≤2 跳/≤8 源安全抓取、交叉验证与观点级 `[1][2]` 引用报告） |
| 多网页对比 `WEB_COMPARE` | 从网页资料整理入口创建，对 2–10 个地址按维度分析（未填维度可自动建议），报告标注来源并做引用核验，保留各来源正文、截图与结构化条目 |
| CSV 数据分析 `CSV_ANALYSIS` | 上传 1–5 个 CSV，生成表画像、完整度、重复行、列角色、推荐视图与中文报告；支持多数据集切换、多种图表、放大与 SVG/PNG 下载、AI 解读及一键转入工作空间全量计算 |
| 代码仓库体检 `REPO_CHECK` | 对允许的仓库主机执行克隆、环境准备和预设测试命令，保存报告及失败日志；可选生成轻量 DeepWiki 架构导读（`repo-map.json` + `repo-wiki.md` + `wiki-citations.json`），前端提供专属「架构导读」视图；支持离线演示 `demo://python` |
| 网页检查与验收 `WEB_ACCEPTANCE` | 原“网页应用验收”升级，支持七类基础检查及可选标题检查、单选或多选目标、批量检查、证据报告、截图与任务 AI 助手；保留旧请求和旧产物兼容 |
| 云端 Agent 工作空间 | 路由 `/ui/agent.html`（`/ui/agent`）：LangGraph StateGraph + SqliteSaver 持久化、6 项 Harness 防线、L0–L3 四层知识空间（含右侧「专题 Wiki」一键生成与人机共编）、6 个按需平台 Skill、SSE 实时节点与工具轨迹展示 |
| 知识库（归档检索） | 任务与对话归档、PDF/TXT/Markdown 上传、文档管理、Chroma 向量与 SQLite FTS5 混合检索、带引用的流式问答、会话管理及对话导出；并通过 `kb_search` 工具与云端工作空间双轨互通 |
| 定时任务与通知 | 五段 cron 规则、立即执行、执行历史和站内通知，调度记录保存在 SQLite |
| 账号与登录 | 首次创建管理员、账号管理、签名 Cookie、scrypt 密码哈希、任务与工作空间按用户隔离；管理员可查看全部任务 |
| 执行底座 | 固定步骤、状态流转、串行执行、超时、步骤边界取消、失败重试、产物持久化及 JSON Lines 结构化日志 |

### 统一分栏与详情关闭

- 全部任务、网页资料整理、CSV 数据分析、代码仓库体检、网页对比、网页检查与验收共用列表/详情分隔线。拖动可调节两侧宽度，支持详情占满工作区；详情右上角 **×** 返回完整任务列表。
- 分隔线支持键盘左右方向键、Home/End；双击或按 Enter 恢复自动宽度。宽度偏好保存在当前浏览器，随窗口变化限制在可用范围内。
- 知识库提供“会话列表 / 问答区”和“问答区 / 文档栏”分隔线；关闭问答详情返回会话列表，文档栏保留独立关闭入口。
- 定时任务、账号管理保留原有列表和弹窗，增加导航与工作区之间的宽度调节。
- 宽度大于 **860 CSS 像素**时启用拖动分栏；窄屏使用单页详情与关闭返回。浏览器缩放也会影响 CSS 视口宽度。

刷新稳定性由共享 React 分栏组件（`frontend-src/src/components/SplitPane.tsx`）与持久化导航壳（`AppShell`）统一管理，覆盖首次加载、刷新、浏览器返回和窗口变化；关闭详情会清理当前选择，并忽略迟到的详情请求，避免轮询重新打开详情。构建产物通过 `frontend/dist/version.json` 记录内容版本号并配合部署校验。实现范围见 [统一布局与部署一致性](docs/unified_layout.md)。

## 技术栈与架构

| 层级 | 技术与职责 |
|---|---|
| 前端 | React 19、TypeScript 5.8、Vite 6、React Router 7、ECharts 5.6、Vitest 3 / React Testing Library；源码位于 `frontend-src/`，构建产物输出至 `frontend/dist/` 由后端直接托管（运行部署无需 Node，仅开发构建前端时需要 Node.js） |
| 后端 | Python 3.13、FastAPI、Uvicorn、Pydantic / pydantic-settings、LangGraph + `langgraph-checkpoint-sqlite`；`uv` 与 `uv.lock` 管理依赖 |
| 数据与检索 | SQLite schema v10、WAL（同时承载 LangGraph `SqliteSaver` Checkpoint）；Chroma 向量索引与 SQLite FTS5，RRF 融合检索；宿主机 `data/workspaces/` 四层知识空间与 `artifacts/` 产物持久化 |
| 执行环境 | Docker 中的 AIO Sandbox 1.11.0，统一调用 Shell、文件和浏览器能力；新版网页检查使用独立 Playwright 1.56.0 环境 |
| 网页与文档 | trafilatura 正文提取，Readability / 可见文本回退；pypdf 提取上传 PDF 的文字 |
| AI | OpenAI 兼容协议的对话与嵌入网关，支持超时、重试、结构化输出校验及可配置备用模型 |
| 部署 | Ubuntu + systemd 单进程、单 Worker；反向代理提供公网入口；当前协作部署使用 nginx，仓库另保留 Caddy 示例 |

执行链路：浏览器提交参数 → FastAPI 校验并持久化 → 调度器运行任务模板 → AIO Sandbox 执行 → 保存步骤、结论与产物 → 前端展示、下载或继续问答。

## 网页检查与验收

### 检查目标

创建任务时可单选或多选，默认选择“页面状态与最终地址、主体内容展示、图片加载”。“全部检查”选择七类基础目标，标题检查需单独勾选并填写预期标题。

| 目标 | 功能与判定边界 |
|---|---|
| 页面状态与最终地址 | 记录响应状态、重定向与最终地址；支持预期域名、路径、允许状态码等规则 |
| 主体内容展示 | 检查主体内容与错误提示，支持关键区域 CSS 定位、必须出现及禁止出现的文字 |
| 图片加载 | 检查图片加载失败，支持首屏范围、有限滚动和忽略规则；未进入观察范围的懒加载图片单独处理 |
| 浏览器脚本异常 | 导航前开始采集脚本异常，支持指定错误与忽略规则；第三方异常不直接等同于业务失败 |
| 关键资源与接口 | 记录失败请求，支持关键请求匹配、必须出现和允许状态码规则；HTTP 成功不代表业务成功 |
| 桌面与手机展示 | 在桌面与手机视口记录布局、横向溢出等线索并保留截图，疑似遮挡需要人工复核 |
| 加载耗时 | 支持响应、DOM、load、ready 指标，1 次或 3 次采样；可配置阈值，未设置阈值时仅供观察 |
| 页面标题检查（可选） | 按预期标题进行精确或包含匹配；旧版仅标题检查请求继续兼容 |

### 使用流程与结果

1. 进入“网页检查与验收”，点击“创建任务”，填写网页地址；批量检查按每行一个地址填写，可附批次名称、标签与说明。
2. 勾选检查目标，按需设置业务规则和高级参数；批量地址共用当前配置，每个地址创建独立任务。
3. 执行后打开详情，在“总览 / 检查项 / 截图 / 产物”中查看结果、问题编号、证据和检查环境。
4. 右侧 AI 检查助手可解释问题、整理处理顺序或开发问题清单，回答关联任务报告与证据；输入框位于问答区域底部，窄屏可切换检查结果与 AI 问答。
5. 下载报告或全部产物，必要时重跑任务、重跑批次或添加到知识库。

**执行状态与检查结论分别展示。** “执行完成”表示检查流程已执行，不能据此认为网页验收通过。检查结论使用 `PASS`（通过）、`FAIL`（未通过）、`WARN`（需关注）、`ERROR`（未完成）、`NA`（不适用）；未选目标不计入结论，全部不适用也不算通过。

AI 对话不会重新访问网页、执行网页操作或修改检查结论。当前截图未传给视觉模型，AI 依据结构化证据和报告回答。检查不覆盖复杂登录、下单等业务流程，手机视口模拟也不等于真机测试。完整参数、结果语义与边界见 [网页检查与验收说明](docs/web_inspection.md)。

## 产物清单

| 任务 | 主要产物及内容 |
|---|---|
| 网页资料整理 | 单页模式：`article.md`、`digest.md`、`screenshot.png`、`web-digest.json`（按需 `items.json/csv`、`reading.md`、`fields.json/csv`）；有界深度研究模式：`research-report.md`、`research-evidence.json`、`source-N.md`、`web-digest.json` |
| 多网页对比 | `compare.md` / `compare.json`（含 `citation_audit` 引用核验）；各来源 `source-N.md`、`source-N.png`、`source-N.items.json` |
| CSV 数据分析 | `summary.json` 保存行列数、完整度、画像、列角色、可用视图及图表数据；`report.md` 保存中文分析报告；多文件结果包含 `datasets[]` |
| 代码仓库体检 | `check-report.md`、`check-report.json`、`test.log`；开启 DeepWiki 架构导读后新增 `repo-map.json`、`repo-wiki.md`、`wiki-citations.json`；按情况保留 `clone.log`、`install.log`、`clone-failure.json` 等证据 |
| 网页检查与验收 | 保留 `acceptance.json` 及实际可得的 `page.png`；新增 `inspection-report.md`、`issues.csv`；按所选目标生成 `navigation.json`、`content-check.json`、`images.json`、`console.json`、`network.json`、`responsive.json`、`performance.json`、`title-check.json`；手机检查增加实际可得的 `mobile.png` |

网页检查报告含所选目标、各项结论、问题编号、证据与检查环境。没有问题时 `issues.csv` 仍保留表头；无可用截图时记录证据缺失，不生成替代图片。`acceptance.json` 的 `report_version` 区分旧版标题结果和新版多目标结果。

单任务及批量下载采用 `类型_目标_时间_短ID` 命名，避免同名报告覆盖。任务失败时也会尽量保留能够解释失败原因的产物。

## 本地启动

以下命令在 Windows PowerShell 中执行。准备 Git、Python 3.13、[uv](https://docs.astral.sh/uv/) 和已启动的 Docker Desktop。后端使用单进程、单 Worker。

### 1. 获取代码与安装依赖

```powershell
git clone https://github.com/pipi-user76/BoxPilot.git
cd BoxPilot
uv sync --locked
```

已有仓库先检查 `git status`，确认本地改动已妥善处理，再使用 `git pull --ff-only origin main` 更新。

### 2. 准备配置

首次启动且没有 `.env` 时执行：

```powershell
Copy-Item .env.example .env
notepad .env
```

已有配置继续沿用。默认沙箱地址为 `http://127.0.0.1:8080`，数据库为 `data/boxpilot.db`，产物目录为 `artifacts`，向量目录为 `data/chroma`。模型配置见下文。首次登录可创建管理员，默认启用认证。

### 3. 启动沙箱

以下命令创建名为 `boxpilot-sandbox` 的持久容器，端口仅绑定本机。已有同名容器时使用 `docker start boxpilot-sandbox`。

```powershell
docker run -d --name boxpilot-sandbox --restart unless-stopped --shm-size=1g --security-opt seccomp=unconfined -p 127.0.0.1:8080:8080 ghcr.io/agent-infra/sandbox:1.11.0
```

若沿用其他容器名或端口，将下面的容器名及 `.env` 中的 `SANDBOX_URL` 改为实际值。沙箱使用 `/home/gem/boxpilot/<task_id>` 保存任务工作文件。

### 4. 安装新版网页检查运行环境

**首次使用新版网页检查，或沙箱容器重建后，必须执行此步骤。** 后端依赖安装不会自动准备容器内的检查环境。

```powershell
docker cp scripts/setup_inspection_sandbox.sh boxpilot-sandbox:/home/gem/setup-inspection.sh
docker exec boxpilot-sandbox sh /home/gem/setup-inspection.sh
```

脚本在容器内创建 `/home/gem/boxpilot-inspection-venv`，安装 Playwright 1.56.0，使用 AIO 自带 Chromium，不改动网页资料整理使用的浏览器服务。成功时输出 `inspection runtime ready`。容器停启保留环境，删除重建容器后需重新安装。特殊 Chromium 路径、镜像源和离线准备方式见 [检查器安装说明](docs/web_inspection.md)。

### 5. 启动后端

```powershell
uv run uvicorn backend.main:app --host 127.0.0.1 --port 8000 --workers 1
```

- 工作台：[http://127.0.0.1:8000/ui/tasks](http://127.0.0.1:8000/ui/tasks)（兼容旧路径 `/ui/task_list.html`）
- 登录页：[http://127.0.0.1:8000/ui/login](http://127.0.0.1:8000/ui/login)（兼容旧路径 `/ui/login.html`）
- API 文档：[http://127.0.0.1:8000/docs](http://127.0.0.1:8000/docs)
- 健康检查：[http://127.0.0.1:8000/health](http://127.0.0.1:8000/health)

单个功能页使用 `/ui/tasks?type=WEB_DIGEST`（兼容 `/ui/task_list.html?type=WEB_DIGEST`），类型可换成 `CSV_ANALYSIS`、`REPO_CHECK` 或 `WEB_ACCEPTANCE`。仓库已附带最新构建产物 `frontend/dist/`，由后端直接提供托管，日常运行无需额外启动前端服务。

### 6. 前端开发与构建（仅修改 `frontend-src/` 时需要）

如需修改前端源码，先准备 Node.js 与 npm：

```powershell
Set-Location frontend-src
npm.cmd install
# 开发调试（默认 5173 端口，自动代理 API 至 http://127.0.0.1:8000）
npm.cmd run dev
```

修改完成后，按以下顺序运行前端测试、生产构建并更新资源版本清单（将 `frontend/dist/` 一并提交）：

```powershell
Set-Location frontend-src
npm.cmd test
npm.cmd run build
Set-Location ..
uv run python scripts/version_frontend.py
```

## AI 与知识库配置

对话、目标精读、语义对比和知识库问答依赖有效的外部模型配置。网页基础检查、报告和下载不依赖 LLM；AI 配置缺失或不可用时，提问会明确提示错误。

网页资料整理在模型导读失败时，会从正文前 1–2 句提取简短摘要，仍保留正文、截图和统计产物；不会把“正文信息”等占位文本当作摘要。模型不可用时任务可以成功，但结果会标记降级，提问会提示导读不可用。

| 配置 | 用途 |
|---|---|
| `LLM_BASE_URL` | 服务商提供的 OpenAI 兼容 API 地址 |
| `LLM_API_KEY` | 对应服务商的有效密钥，仅保存在运行环境 |
| `LLM_MODEL` | 任务分析与对话使用的模型 |
| `LLM_FALLBACK_MODEL` | 备用对话模型，需同一服务商支持；空字符串关闭，代码默认 `qwen-plus` |
| `LLM_EMBEDDING_MODEL` | 知识库嵌入模型，必须由当前接口支持 |
| `KB_LLM_MODEL` | 知识库回答模型，代码默认 `qwen-plus`；使用其他服务商时需改为可用模型或留空复用主模型 |
| `LLM_TIMEOUT_SECONDS` / `LLM_MAX_RETRIES` | 网关超时与重试；具体功能可能设置更短的请求预算 |
| `LLM_TEMPERATURE` | 可选，留空时不携带；部分推理模型不接受此参数 |
| `CHROMA_PATH` | 知识库向量持久化目录 |
| `WORKSPACE_ROOT` / `SKILL_ROOT` | 云端 Agent 工作空间持久化目录（生产建议使用 `/var/lib/boxpilot/data/workspaces`）与内置平台 Skill 目录（默认 `skills/platform`） |
| `AGENT_USE_LANGGRAPH` / `AGENT_USE_SANDBOX` | 是否启用 LangGraph StateGraph 编排（默认 `true`）及是否将 Agent `exec_python` 切至 AIO Sandbox 容器执行（生产建议 `true`） |
| `AGENT_LLM_BASE_URL` / `AGENT_LLM_API_KEY` / `AGENT_LLM_MODEL` / `AGENT_FAST_MODEL` | 可选，云端 Agent 独立大小模型路由配置（留空自动复用主 `LLM_*`） |
| `SEARCH_PROVIDER` / `SEARCH_API_KEY` | 可选，有界深度研究外接搜索适配器（`tavily` / `serper` / `brave`；留空则使用种子 URL 拓展） |

修改 `.env` 或服务器环境文件后重启后端。不要把本机密钥提交到 GitHub；队友部署时需要单独配置同等可用的对话、嵌入模型及权限。

知识库默认手动归档：任务详情选择“添加到知识库”，可连同对话保存为一份 `session.md`。支持上传 PDF/TXT/Markdown（默认单文件 10 MB）、多选文档、搜索与删除、索引刷新、流式回答与引用、停止及重生成、导出对话。删除来源任务不会自动删除归档文档。

多网页对比在未配置 LLM 时不能正常执行语义分析；模型请求失败时可能只保留来源摘要并标记 `degraded=true`，不代表已经生成完整对比结论。

## 服务器部署与版本一致性

Ubuntu 初始化与 systemd 示例见 [部署文档](docs/deployment.md) 和 [快速部署](docs/deploy_quickstart.md)。其中保留 Caddy 示例；已有 nginx 部署应沿用实际反向代理配置。初始化脚本尚未自动安装新版检查器，仍需执行上文容器内安装步骤。

持久化配置建议写入 `/etc/boxpilot.env`，由 systemd 的 `EnvironmentFile` 加载：

```dotenv
DATABASE_PATH=/var/lib/boxpilot/data/boxpilot.db
ARTIFACT_ROOT=/var/lib/boxpilot/artifacts
CHROMA_PATH=/var/lib/boxpilot/data/chroma
WORKSPACE_ROOT=/var/lib/boxpilot/data/workspaces
LOG_FILE=/var/lib/boxpilot/logs/boxpilot.jsonl
SANDBOX_URL=http://127.0.0.1:8080
AGENT_USE_SANDBOX=true
AUTH_REQUIRED=true
TRUST_PROXY_DNS=false
```

另设置固定的随机长字符串 `SESSION_SECRET`；启用 HTTPS 后将 `SESSION_COOKIE_SECURE=true`。上述目录须允许服务账号写入，模型配置也写入服务器环境文件。源码更新不包含运行数据、账号、模型密钥或浏览器宽度偏好；升级前备份持久化目录和环境配置。

### 已有服务器更新

当前协作服务器使用手动 tar 包更新，不依赖服务器上的 Git 仓库。升级前必须备份数据库和代码，不要删除 `/var/lib/boxpilot`，也不要执行任何数据库初始化。

本地打包（Windows PowerShell，在项目根目录执行）：

```powershell
$stamp = "20261201-1200"
$tar = "$env:TEMP\boxpilot-$stamp.tar.gz"

tar --exclude=.venv --exclude=.git --exclude=runtime --exclude=data `
    --exclude=artifacts --exclude=logs --exclude=.tmp `
    --exclude=.env --exclude=__pycache__ --exclude="*.pyc" `
    --exclude=node_modules --exclude=.vitest `
    -czf $tar .

scp -i .\runtime\deploy_key $tar "admin@服务器地址:/tmp/boxpilot-$stamp.tar.gz"
```

服务器解压与重启（`STAMP` 改成实际上传文件名中的时间戳）：

```bash
STAMP=20261201-1200
TAR=/tmp/boxpilot-$STAMP.tar.gz

sudo mkdir -p /var/lib/boxpilot/backups
sudo systemctl stop boxpilot
sudo /opt/boxpilot/.venv/bin/python -c "import sqlite3; src=sqlite3.connect('file:/var/lib/boxpilot/data/boxpilot.db?mode=ro',uri=True); dst=sqlite3.connect('/var/lib/boxpilot/backups/boxpilot-$STAMP.db'); src.backup(dst); dst.close(); src.close()"
sudo tar -czf /var/lib/boxpilot/backups/code-$STAMP.tar.gz -C /opt/boxpilot .
# 将路径替换为实际 ARTIFACT_ROOT；数据库与历史产物必须一同备份
sudo tar -czf /var/lib/boxpilot/backups/artifacts-$STAMP.tar.gz -C /var/lib/boxpilot artifacts

# 保留已有数据库路径；缺失时只追加，不覆盖现有值
sudo grep -q '^DATABASE_PATH=' /etc/boxpilot.env || \
  echo 'DATABASE_PATH=/var/lib/boxpilot/data/boxpilot.db' | sudo tee -a /etc/boxpilot.env

cd /opt/boxpilot
sudo rm -rf backend frontend deploy docs tests scripts skills
sudo tar -xzf "$TAR" -C /opt/boxpilot
sudo chown -R boxpilot:boxpilot /opt/boxpilot
sudo -u boxpilot bash -lc 'cd /opt/boxpilot && uv sync --locked'

sudo systemctl daemon-reload
sudo systemctl start boxpilot
sleep 2
curl -fsS http://127.0.0.1:8000/health
```

`.env` 不随代码包传输，服务器继续使用 `/etc/boxpilot.env`。首次升级到新版网页检查或重建沙箱时，还要为实际运行的容器执行检查器安装步骤；部署失败时用 `sudo journalctl -u boxpilot -n 80 --no-pager` 查看日志。

打包时排除 `artifacts` 和运行数据，避免把本机文件混入服务器。升级前确认进程实际使用的 `DATABASE_PATH` 与 `ARTIFACT_ROOT`，不要将原产物目录改成空目录；若旧文件在另一目录，先按 [产物恢复说明](docs/artifact_recovery.md) 核对和迁移。SQLite 使用在线备份 API，避免仅复制主文件而遗漏 WAL 中的数据。

### 前端资源与刷新稳定性

前端由 Vite 构建至 `frontend/dist/`，静态 JS/CSS 资源带内容哈希版本；后端 `/ui/` 响应设置 `Cache-Control: no-store`，并提供 `X-BoxPilot-UI-Version`。服务器需完整部署同一提交中的 `frontend/dist/` 并重启后端，不能只上传部分 JS 或 CSS。

- nginx 的 `/ui/` 应指向当前版本后端；自行托管静态文件时，必须同步同版本完整 `frontend/dist/` 资源，保证 `index.html` 和 `version.json` 不被旧缓存覆盖。
- 修改 `frontend-src/` 后，先在 `frontend-src/` 执行 `npm.cmd test` 与 `npm.cmd run build`，再在根目录运行 `uv run python scripts/version_frontend.py`，将 `frontend/dist/`（含 `frontend/dist/version.json`）与源码一起提交。
- 部署后在**持有目标版本代码**的本机或服务器运行：

```powershell
uv run python scripts/check_frontend_release.py https://你的公网域名
```

成功时输出“前端版本和全部静态资源一致”。脚本逐一核对版本及 JS/CSS 内容，兼容 Windows/Linux 换行差异；若不一致，检查旧后端进程、旧发布目录、反向代理和 CDN 缓存。

资源校验确认前端代码一致。完整体验还取决于数据库、产物与向量目录、模型服务、沙箱运行环境及浏览器视口；模型回答本身也不是固定文本。详细排查见 [统一布局与部署一致性](docs/unified_layout.md)。

## 测试与验证

后端默认测试套件：

```powershell
uv run python -m unittest discover -s tests -q
```

前端单元测试（Vitest + React Testing Library）：

```powershell
Set-Location frontend-src
npm.cmd test
```

2026-12-02 最新回归记录：
- **后端**：**217 项测试，216 项通过、1 项真实沙箱集成测试默认跳过**（涵盖 LangGraph `SqliteSaver` 持久化、6 步 DeepWiki 追踪与引用校验、有界 Deep Research `interrupt()` 与 `Send` 并行抓取、L0–L3 工作空间与 `kb_search`、前端资源版本与缓存回归）。默认套件以替身验证业务与接口，不等同于所有外部网站、模型及公网部署均已验证。
- **前端**：**16 个测试文件、67 项测试全部通过**，覆盖路由与鉴权守卫、登录与管理员引导、任务工作台、创建表单（含 DeepWiki 开关与有界深研档）、CSV/网页验收/架构导读详情视图、云端工作空间（含 L2 专题 Wiki）、知识库双分栏与 SSE 引用、定时任务、账号管理、通知中心及错误边界。

真实沙箱冒烟检查：

```powershell
uv run python scripts/test_sandbox.py
```

显式启用沙箱集成测试：

```powershell
$env:BOXPILOT_RUN_SANDBOX_TESTS='1'
uv run python -m unittest tests.test_sandbox_integration -v
Remove-Item Env:BOXPILOT_RUN_SANDBOX_TESTS
```

新版检查器已使用受控浏览器页面验证重定向、主体文字、图片 404、脚本异常、关键接口 500、手机溢出、三次计时及标题规则；运行方式见 [网页检查验证](docs/web_inspection.md)。分栏交互的浏览器回归覆盖各任务类型、刷新、重复初始化、受限存储、迟到响应、窄屏关闭、知识库双分栏及管理页分隔线。

样例位于 `samples/`：`normal.csv` 为 99 行商品明细，含 3 条重复行及缺失单元格；另有基础、缺失重复及空文件样例。仓库体检离线演示使用 `demo://python`。

## API 摘要

| 方法与路径 | 说明 |
|---|---|
| `GET /health` | 应用与沙箱状态 |
| `POST /tasks` | 创建 JSON 任务 |
| `POST /tasks/batch` | 批量创建网页任务，单次最多 20 个目标；网页检查参数放在 `inspection_params` |
| `POST /tasks/csv` | multipart 上传 CSV，字段 `files`，兼容 `file`；1–5 个，单文件最多 5 MB，总计最多 20 MB |
| `GET /tasks` / `GET /tasks/{id}` | 分页筛选任务列表、任务步骤与产物详情 |
| `POST /tasks/{id}/cancel` / `retry` | 取消或在原任务记录上重试，重试递增 `attempt` |
| `GET/POST /tasks/{id}/chat` | 读取任务对话或围绕任务产物继续提问 |
| `GET /tasks/{id}/artifacts/archive` | 单任务产物打包下载 |
| `GET /tasks/artifacts/archive` | 按 `task_ids` 批量打包，最多 50 个任务 |
| `GET /artifacts/{id}/preview` / `download` | 产物预览与下载 |
| `/kb`、`/kb/{id}/documents`、`/kb/{id}/ask` | 知识库、文档管理与检索问答 |
| `/workspaces`、`/workspaces/{id}/resources`、`/wiki`、`/memory`、`/runs/stream` | 云端 Agent 工作空间、资料导入、L0 记忆、L2 专题 Wiki 与 LangGraph SSE 运行 |
| `/schedules`、`/notifications` | 定时任务与站内通知 |

新版网页检查请求示例：

```json
{
  "task_type": "WEB_ACCEPTANCE",
  "params": {
    "url": "https://example.com",
    "checks": ["navigation", "content", "images", "title"],
    "expected_title": "Example Domain",
    "check_options": {
      "expected_domain": "example.com",
      "expected_text": "Example Domain",
      "title_mode": "exact"
    }
  }
}
```

完整路由以运行服务的 `/docs` 和代码为准。通用约定见 [接口契约](docs/interface_contract.md)，新版检查字段见 [网页检查参数](docs/web_inspection.md)。

## 目录与文档

```text
backend/                 FastAPI、配置、存储、任务调度、AI 与 RAG
  agent/                 LangGraph StateGraph 编排器（graphs/）、V2.1 Harness 与 ToolGateway
  workspace/             宿主机持久工作空间存储、增强 catalog.jsonl、L0 memory 与 L2 wiki
  skills/                平台 Skill L0/L1 渐进披露注册表
  templates/             网页整理（含深研）/对比、CSV、仓库体检（含 DeepWiki）、网页验收模板
  chat/                  任务对话画像、契约与服务
  repo_mapper.py         代码仓库 0-Token 静态骨架扫描器与引用校验器
  web_search.py          可插拔外部搜索适配器（Tavily / Serper / Brave）
  inspection.py          检查配置、规则判定与报告生成
  inspection_worker.py   沙箱内浏览器观测执行器
skills/platform/         6 个内置平台 Skill（版本锁定 + SKILL.md）
frontend-src/            React + TypeScript + Vite 前端源码
  src/api/               类型化后端 API 客户端
  src/components/        持久化导航壳 AppShell、分栏 SplitPane、通知与错误边界
  src/features/          tasks / workspace / kb / schedules / users 业务功能组件
  src/pages/             页面容器与路由入口
  src/test/              Vitest 前端单元测试
frontend/                后端托管的前端构建产物目录
  dist/                  Vite 生产构建产物（含 index.html、assets/ 与 version.json）
scripts/                 初始化、账号、沙箱验证与发布辅助脚本
  setup_inspection_sandbox.sh  新版网页检查运行环境安装
  version_frontend.py         生成 frontend/dist/version.json 资源版本
  check_frontend_release.py   校验已部署前端资源一致性
deploy/                  systemd、初始化脚本与反向代理示例
tests/                   业务、接口、安全、检查规则及资源版本测试
samples/                 演示输入
docs/                    设计、接口、部署与阶段记录
data/ artifacts/ logs/   运行数据、产物和日志，部署时使用独立持久化目录
```

- [网页检查与验收](docs/web_inspection.md)
- [统一布局、刷新稳定性与版本一致性](docs/unified_layout.md)
- [产物打不开：排查、核对与历史文件恢复](docs/artifact_recovery.md)
- [CSV 图表交互](docs/csv_chart_ux.md)
- [知识库升级说明](docs/kb_upgrade_plan.md)
- [SQLite 持久化与集成](docs/sqlite_integration.md)
- [人工测试步骤](docs/manual_testing.md)
- [部署与运维](docs/deployment.md)
- [安全边界](docs/security.md)

`docs/` 中带历史日期的报告和早期设计文档保留作过程记录；当前功能以本 README、上述专项说明及代码为准。

## 已知限制与排查

- 使用单进程、单 Worker，避免多个进程重复调度。重启中断的任务会标记失败，可手动重试；取消在步骤边界生效，当前动作不会立即终止。
- 网页检查是有限时间、有限范围的观测，不能替代完整业务端到端测试、真机测试或人工视觉复核。页面反爬、登录要求和网络波动会影响结果，应结合证据判断。
- 沙箱网络出口可能导致仓库克隆、解释器或依赖安装失败；报告会保留原因，仓库体检应仅用于可信仓库及预设命令。
- URL 检查限制内网目标与危险地址，文件与下载校验路径和产物登记；生产仍需沙箱隔离及网络访问控制，具体见安全文档。
- 出现“对话模型暂时不可用 / 未配置”时，核对实际运行进程的模型地址、密钥、主模型、备用模型和知识库模型配置，重启后再试；提交代码不会同步私人密钥。
- 网页资料整理的单页导读优先使用 LLM；模型不可用时回退正文前 1–2 句，结果仍成功但会标记降级。教程页等非商品列表页如果没有足够的 `price/stock/rating` 条目，会回退正文提取，不再把侧栏重复链接当成商品表格；旧任务结果不会因代码更新自动回填，需要新建任务或重试后查看。
- 刷新后界面不一致时，先运行前端资源校验，再检查视口、浏览器缩放、保存的布局偏好及旧缓存。前端资源生成步骤应与部署一起执行。
- 产物预览只显示文件名或提示文件缺失时，先核对实际 `ARTIFACT_ROOT` 与历史文件迁移；数据库有记录不代表文件仍在。使用 `python -m scripts.audit_artifacts --database <数据库路径> --artifact-root <产物根目录>` 只读检查，恢复步骤见 [产物恢复说明](docs/artifact_recovery.md)。
- 应用日志默认写入 `logs/boxpilot.jsonl`（5 MB × 3 轮转）；生产示例使用 `/var/lib/boxpilot/logs/boxpilot.jsonl`，也可用 `journalctl -u boxpilot -f` 查看服务日志。
