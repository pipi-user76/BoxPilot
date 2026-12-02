# BoxPilot 接口与分工契约

版本：v0.4，2026-11-26。曾雨格负责沙箱、调度、公共 API 和四个模板；陈咏忻负责 SQLite 持久化（`tasks`、`steps`、`artifacts` 与登录用的 `users`）。

## 0. 账号与数据隔离

所有任务接口都要求登录，未登录返回 401 `UNAUTHORIZED`；页面请求 303 跳转到 `/ui/login.html`。

- `GET /auth/bootstrap` → `{needs_admin}`：库里没有任何用户时为 `true`。
- `POST /auth/register` → 仅首次开放，201，首个用户为管理员；之后 403 `REGISTRATION_CLOSED`。
- `POST /auth/login` → 200 `{user, expires_at}` 并设置 `boxpilot_session` Cookie；失败 401 `INVALID_CREDENTIALS`。
- `POST /auth/logout`、`GET /auth/me`（未登录 401）。
- `POST /auth/users` → 管理员创建普通账号，201；非管理员 403 `FORBIDDEN`，重名 409 `USERNAME_TAKEN`。

任务记录带 `owner_id`。普通用户只能看到和操作自己的任务；管理员可以看全部。越权访问任务、产物、预览或打包一律返回 404 `TASK_NOT_FOUND` / `ARTIFACT_NOT_FOUND`，不泄露是否存在。

## 1. 状态约定

任务状态统一使用大写：

```text
PENDING -> RUNNING -> SUCCESS / FAILED / TIMEOUT / CANCELLED
```

`CANCELLED` 为新增终态。等待中的任务可立即取消；运行中的任务由调度器每 0.25 秒检查一次取消请求，可以在步骤执行期间生效，不会留下半写产物。每个步骤状态为 `RUNNING`、`SUCCESS` 或 `FAILED`。失败时停止后续步骤，并保留错误码和错误信息。

超时同样有两条兜底：单步超过 `STEP_TIMEOUT_SECONDS`（默认 240 秒）落为 `STEP_TIMEOUT`，任务总时长超过 `TASK_TIMEOUT_SECONDS`（默认 900 秒）落为 `TASK_TIMEOUT`，两种情况任务状态均为 `TIMEOUT`。步骤动作放在守护线程里执行，调度器只等待有限时间，避免沙箱请求卡死拖住全局执行锁。

重试在原任务记录上进行：状态回到 `PENDING`，`attempt` 加 1，清空步骤、产物与上一轮的错误/结论，不新增任务条。只有 `FAILED`、`TIMEOUT`、`CANCELLED` 可重试。

## 2. 数据库契约

陈咏忻提供 SQLite 数据访问实现，替换 `backend/db.py` 中的 `InMemoryTaskStore`。必须保持现有 `TaskStore` 方法可调用。

### tasks

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT/UUID | 主键 |
| `task_type` | TEXT | `CSV_ANALYSIS`、`WEB_DIGEST`、`REPO_CHECK`、`WEB_ACCEPTANCE` 或开发用 `MOCK` |
| `status` | TEXT | 大写任务状态 |
| `params_json` | TEXT | 任务输入参数 JSON |
| `result_json` | TEXT | 任务结果 JSON |
| `error_code` | TEXT | 失败错误码 |
| `error_message` | TEXT | 失败说明 |
| `created_at` | DATETIME | 创建时间 |
| `started_at` | DATETIME | 开始时间 |
| `finished_at` | DATETIME | 完成时间 |
| `attempt` | INTEGER | 第几次尝试，默认 1 |
| `retry_of` | TEXT | 历史重试来源，旧记录为原任务 ID；原地重试后为 null |

### steps

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT/UUID | 主键 |
| `task_id` | TEXT | 外键，关联 tasks |
| `step_index` | INTEGER | 从 1 开始 |
| `name` | TEXT | 步骤名称 |
| `status` | TEXT | RUNNING/SUCCESS/FAILED |
| `output` | TEXT | 输出摘要，最多 4000 字符 |
| `error_code` | TEXT | 失败错误码 |
| `error_message` | TEXT | 失败说明 |
| `duration_ms` | INTEGER | 耗时 |
| `started_at` | DATETIME | 开始时间 |
| `finished_at` | DATETIME | 完成时间 |

### artifacts

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | TEXT/UUID | 主键 |
| `task_id` | TEXT | 外键，关联 tasks |
| `filename` | TEXT | 下载文件名 |
| `relative_path` | TEXT | 相对 `ARTIFACT_ROOT/<task_id>` |
| `content_type` | TEXT | MIME 类型 |
| `size_bytes` | INTEGER | 文件大小，必须大于 0 |
| `created_at` | DATETIME | 创建时间 |

### task_events（可选）

用于把关键事件持久化到数据库，便于页面展示时间线；不替代 `logs/boxpilot.jsonl`。

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | INTEGER | 自增主键 |
| `task_id` | TEXT | 外键，关联 tasks |
| `event` | TEXT | 事件名，与结构化日志一致 |
| `level` | TEXT | INFO/WARNING/ERROR |
| `payload_json` | TEXT | 事件附加字段 JSON |
| `created_at` | DATETIME | 发生时间 |

## 3. TaskStore 方法契约

```python
create_task(task_type, params) -> TaskRecord
get_task(task_id) -> TaskRecord | None
list_tasks(query="", statuses=(), task_type=None, page=1, page_size=20) -> tuple[list[TaskRecord], int]
count_tasks() -> dict[str, int]
start_task(task_id) -> TaskRecord
finish_task(task_id, status, result, error_code, error_message) -> TaskRecord
add_step(task_id, step_index, name) -> TaskStep
finish_step(step_id, status, output, error_code, error_message) -> TaskStep
add_artifact(artifact) -> Artifact
get_artifact(artifact_id) -> tuple[Artifact, task_id] | None
delete_task(task_id) -> bool
purge_tasks(statuses, older_than) -> list[str]
```

`list_tasks` 按 `created_at` 倒序返回 `(当页记录, 满足筛选的总数)`；`count_tasks` 返回 `{"total": n, "PENDING": n, ...}`，统计全量、不受筛选影响。`purge_tasks` 返回被清理的任务 ID，调用方负责删除对应产物目录。调度器只依赖这些方法，不直接执行 SQL。数据库实现必须处理事务和线程安全；SQLite 建议启用 WAL。

## 4. 公共 API

### POST /tasks

普通任务使用 JSON：

```json
{
  "task_type": "WEB_ACCEPTANCE",
  "params": {
    "url": "https://example.com",
    "expected_title": "Example Domain"
  }
}
```

返回 `202` 和任务记录。未注册模板返回 `422 TEMPLATE_NOT_AVAILABLE`。

幂等：相同 `task_type` 与相同参数（键顺序无关）在 `DEDUPE_WINDOW_SECONDS`（默认 300 秒）内只创建一次。命中时返回原任务，并置 `deduplicated=true`；失败、超时和已取消的任务不参与去重，允许用户重跑。任务记录新增 `dedupe_key`（内部键）与 `deduplicated`（仅响应标记）两个字段。

限流：`POST /tasks` 与 `POST /tasks/csv` 按来源 IP 限制为 `RATE_LIMIT_PER_MINUTE`（默认 20）次每分钟，超限返回 `429 RATE_LIMITED`，并带 `Retry-After` 秒数。

### POST /tasks/batch

批量订阅，一次最多 20 个地址：

```json
{
  "task_type": "WEB_DIGEST",
  "targets": ["https://books.toscrape.com", "https://quotes.toscrape.com"],
  "batch_name": "每周巡检"
}
```

返回 `202` 与 `{batch_id, batch_name, created, deduplicated, items}`。`items` 逐项给出 `target`、`task_id`、`deduplicated`。每个任务参数中写入 `_batch_id` 与 `_batch_name`，这两个键不参与幂等计算；同一地址在窗口内重复提交仍返回原任务。

### POST /tasks/csv

使用 `multipart/form-data` 接收 `file`。当前限制：

- 扩展名必须为 `.csv`。
- 文件不能为空，最大 5 MB。
- 文件保存为任务目录中的 `input.csv`。
- 创建任务后调用统一调度器，不另建执行流程。
- 产物为 `summary.json` 和中文 `report.md`。

通过普通 JSON 接口提交 `CSV_ANALYSIS` 会返回 `422 CSV_UPLOAD_REQUIRED`。

### 查询与清理

| 方法 | 路径 | 返回 |
|---|---|---|
| `GET` | `/tasks?q=&status=&task_type=&page=1&page_size=20` | `{items,total,page,page_size,pages,counts}` |
| `GET` | `/tasks/{task_id}` | 任务、步骤和产物 |
| `POST` | `/tasks/{task_id}/cancel` | 取消任务，202 |
| `POST` | `/tasks/{task_id}/retry` | 创建重试任务，202 |
| `POST` | `/tasks/batch-delete` | `{task_ids}` → `{deleted,skipped}` |
| `POST` | `/tasks/cleanup` | `{statuses,older_than_days}` → `{deleted,skipped}` |
| `GET` | `/tasks/{task_id}/artifacts` | 产物清单 |
| `GET` | `/tasks/{task_id}/artifacts/archive` | 单任务 zip，文件名 `类型_目标_时间_短ID.zip`，包内文件带同一前缀 |
| `GET` | `/tasks/artifacts/archive?task_ids=a,b` | 批量 zip（最多 50 个），按任务规范名分目录；空列表 422，超限 422 |
| `GET` | `/artifacts/{artifact_id}/download` | 文件流，附件名带任务前缀；`?inline=1` 内联显示 |
| `GET` | `/artifacts/{artifact_id}/preview` | `{kind,text,truncated,url,...}` |
| `GET` | `/tasks/{task_id}/chat` | 任务对话；首次访问生成一条基于任务结论的开场消息；返回 `available` 与不可用时的 `degraded_reason` |
| `POST` | `/tasks/{task_id}/chat` | `{question}` → `{messages,reply,available,degraded_reason}`；问题会去掉首尾空格并拒绝空串；模型未配置时返回 503 `LLM_NOT_CONFIGURED` |
| `GET` | `/health` | 应用与沙箱健康状态 |
| `GET` | `/schedules` | 当前用户可见的定时任务列表 |
| `POST` | `/schedules` | `{task_type,params,cron,name}` → `ScheduleRecord`，201 |
| `PATCH` | `/schedules/{id}` | `{enabled}`；重新启用时重算 `next_run_at` |
| `DELETE` | `/schedules/{id}` | 删除定时任务，204 |

定时任务说明：

- `cron` 为标准五段表达式（分 时 日 月 周），支持 `*`、`*/n`、`a,b`、`a-b`；非法表达式返回 `422 INVALID_CRON`。
- 触发时任务参数会带上 `_schedule_id`，该键以 `_` 开头，不参与创建幂等。
- `next_run_at` 在触发前推进，避免长任务导致同一时间点重复触发；进程重启后按数据库中的时间继续。
- 普通用户只能看到和操作自己的定时任务，管理员可见全部。

说明：

- `q` 匹配任务 ID、类型、参数、错误信息和步骤名；`status` 支持逗号分隔多值，未知状态返回 `422 VALIDATION_ERROR`；`page_size` 上限 100。
- 取消已结束任务返回 `409 TASK_NOT_CANCELLABLE`；重试不可重试状态返回 `409 TASK_NOT_RETRYABLE`；CSV 重试缺少 `input.csv` 返回 `409 INPUT_NOT_FOUND`。
- `batch-delete` 与 `cleanup` 跳过或拒绝活动任务（`PENDING`、`RUNNING`），删除记录时同步删除产物目录。
- 预览文本上限 `PREVIEW_TEXT_LIMIT`（默认 200000 字符）；图片返回带 `?inline=1` 的下载地址；其他类型提示下载。
- 命名规则集中在 `backend/naming.py`：`task_stem()` 生成 `类型_目标_时间_短ID`（时间按本地时区），单任务包内文件加该前缀，批量包用它做目录名。

错误体统一为：

```json
{
  "detail": {
    "code": "TASK_NOT_FOUND",
    "message": "task not found: ..."
  }
}
```

### 知识库

| 方法 | 路径 | 说明 |
|---|---|---|
| `GET` | `/kb` | 当前用户的知识库 |
| `POST` | `/kb` | `{name, note}`，201 |
| `DELETE` | `/kb/{kb_id}` | 删除知识库、文档与向量 |
| `GET/POST` | `/kb/{kb_id}/documents` | 文档列表 / `{task_id}` 或 `{title,url,content}` 入库 |
| `POST` | `/kb/{kb_id}/ingest-task` | `{task_id, include_chat}`，按任务整体入库为单条 `session.md`（结论＋报告＋对话＋产物清单），重复调用覆盖 |
| `POST` | `/kb/{kb_id}/upload` | multipart 上传 PDF/TXT/MD |
| `POST` | `/kb/{kb_id}/documents/batch` | `{task_ids}` 批量入库 |
| `DELETE` | `/kb/{kb_id}/documents/{doc_id}` | 删除单篇并清向量 |
| `POST` | `/kb/{kb_id}/documents/{doc_id}/refresh` | 重新切片、重建向量 |
| `POST` | `/kb/{kb_id}/ask` | `{question, top_k, min_score, document_ids?, kinds?}` → `{answer, citations, message_id}` |
| `POST` | `/kb/{kb_id}/ask/stream` | SSE：`citations` → `delta`… → `done`，可中止 |
| `PATCH` | `/kb/{kb_id}/conversations/{cid}` | `{title}` 重命名 |
| `DELETE` | `/kb/{kb_id}/conversations/{cid}` | 删除会话与消息 |
| `POST` | `/kb/{kb_id}/upload` | multipart `file`，支持 `.pdf/.txt/.md`，返回文档记录 |
| `GET` | `/kb/{kb_id}/messages` | 问答历史，含 citations，可按 conversation_id 过滤 |
| `GET` | `/kb/{kb_id}/conversations` | 会话列表：`{id,title,count,updated_at}` |

- 知识库、文档和问答历史存 SQLite（`user_version=5`）；向量存 Chroma，集合 `kb_chunks`，metadata 含 `kb_id/document_id/title/url`。
- 所有 `/kb` 接口按 `owner_id` 隔离，跨用户访问统一 404；管理员不跨用户。
- 入库优先读任务的 `article.md`，标题取任务结论里的页面标题；正文按 800 字、100 字重叠切片。

## 5. SandboxAdapter 契约

所有沙箱调用必须经过 `backend/sandbox_client.py`，模板中不得直接 import `agent_sandbox`。

```python
health() -> dict
ensure_task_workspace(task_id) -> dict
exec_shell(command, task_id, timeout_s=None, check_exit=True) -> dict
write_text_file(task_id, relative_path, content) -> dict
read_text_file(task_id, relative_path) -> dict
upload_file(task_id, local_path, relative_path) -> dict
download_file(task_id, relative_path, local_path) -> dict
navigate(url, timeout_s=None) -> dict
get_page_text() -> dict
get_page_markdown() -> dict
take_screenshot(save_path, full_page=False) -> dict
```

`get_page_markdown` 复用沙箱自带 Readability，返回 `{"title": ..., "markdown": ..., "extraction": "readability"}`；适配层负责剥掉 `"Title: ...\nContent:\n"` 前缀。模板在正文为空时应回退 `get_page_text`，并把 `extraction` 记为 `text`。

成功结构：

```json
{"success": true, "data": {}, "error": null}
```

失败结构：

```json
{"success": false, "data": null, "error": {"code": "TIMEOUT", "message": "..."}}
```

固定错误码：`VALIDATION_ERROR`、`SANDBOX_UNAVAILABLE`、`TIMEOUT`、`COMMAND_BLOCKED`、`COMMAND_FAILED`、`STEP_KILLED`、`FILE_NOT_FOUND`、`ARTIFACT_EMPTY`、`INTERNAL_ERROR`、`STEP_TIMEOUT`、`TASK_TIMEOUT`、`RATE_LIMITED`，以及仓库克隆相关的 `REPO_UNREACHABLE`、`REPO_NOT_FOUND`、`REPO_AUTH_REQUIRED`、`REPO_TRANSFER_FAILED`、`REPO_TLS_FAILED`、`CLONE_FAILED`。

命令失败或超时时，沙箱错误对象带 `exit_code`、`signal`、`partial_output` 和 `duration_ms`；退出码 137/143 或负数归类为 `STEP_KILLED`（进程被杀），与普通 `COMMAND_FAILED` 区分。网页任务的 URL 会先做语法校验，再解析域名并拒绝回环、内网、链路本地和云元数据地址，端口只允许 80/443。

仓库克隆失败时，`error_message` 只放“发生了什么、可以怎么办”的中文说明；git 原始输出放在失败步骤的 `output` 字段，前端折叠为“技术详情”。

## 6. 模板契约

模板实现 `backend/templates/base.py` 的 `TaskTemplate`：

```python
class TaskTemplate(Protocol):
    name: str
    steps: tuple[StepDefinition, ...]
```

每个步骤接收 `TaskContext(task_id, params, artifact_store, state)`，返回 `StepOutcome(output, artifacts)`。`StepOutcome` 还带可选 `result` 字典，调度器会把它合并进任务 `result.summary`，供前端展示“预期/实际标题”“行数列数”“正文长度”等业务结论。`state` 仅保存本次模板执行的临时中间结果。

正式模板接入后注册：

```python
TaskType.CSV_ANALYSIS: CsvAnalysisTemplate(...)
TaskType.WEB_DIGEST: WebDigestTemplate(...)
TaskType.REPO_CHECK: RepoCheckTemplate(...)
TaskType.WEB_ACCEPTANCE: WebAcceptanceTemplate(...)
```

当前已实现并注册：

- `CSV_ANALYSIS`：必须通过 `POST /tasks/csv` 上传，生成 `summary.json` 和中文 `report.md`；`summary` 含行数、列数、重复行、缺失值、完整度。
- `WEB_DIGEST`：参数 `url`，先做公网地址校验，再打开页面。页面里存在 3 条以上“重复、带链接、带价格”的条目块时进入结构化模式，产出 `article.md`（条目表）、`items.json`、`items.csv`，`web-digest.json` 的 `structured` 记录条目数、选择器和字段；否则用 Readability 提取正文，退化为普通文章模式。两种模式都截整页图，报告含 `crawler`（引擎、抓取时间、最终地址、状态码、加载耗时）与 `content`（字符数、词数、预计阅读分钟、标题数、链接数、图片数），`summary` 含 `words`、`reading_time_minutes`、`extraction`、`full_page`、`screenshot_bytes`、`item_count`。
- `REPO_CHECK`：参数 `repo_url`，必须是 `TRUSTED_GIT_HOSTS` 内的 HTTPS 仓库；`install_deps` 默认 `true`（界面不再暴露开关，传 `false` 可跳过安装，只做浅层检查）。执行“准备测试环境”步骤：用 uv 在任务目录建 `.venv`，按仓库 `requires-python` 从 3.13、3.12、3.11、3.10 中选可用解释器；镜像里没有所需版本时，先用 `uv python install` 补装（解释器源由 `UV_PYTHON_INSTALL_MIRROR` 控制，默认 npmmirror），补装失败再回退到降级策略。随后安装声明依赖，补 pytest，并尝试 `uv pip install --no-deps -e .`。沙箱缺少满足要求的解释器时，`allow_version_mismatch`（默认 `true`）允许降一档试跑并在报告标注 `version_relaxed`，设为 `false` 则直接给出版本不匹配结论。超时由 `REPO_INSTALL_TIMEOUT_SECONDS`、`REPO_PYTHON_INSTALL_TIMEOUT_SECONDS` 控制，包源和解释器源分别由 `UV_INDEX_URL`、`UV_PYTHON_INSTALL_MIRROR` 覆盖。安装结果写入沙箱内的 `install-result.json`；安装失败时才额外保留 `install.log`。离线演示使用 `demo://python`，生成 `check-report.md`、`check-report.json` 与 `test.log`；克隆重试过才有 `clone.log`。报告中的 `test_status` 取 `passed`、`failed`、`not_run`、`error`：版本不满足、依赖装不上、缺 pytest 都记为 `error` 并在 `test_note` 说明；没有可运行用例记为 `not_run`。README 不写入报告或产物，只在任务问答时从沙箱 `repo/` 目录按需读取。
- `WEB_ACCEPTANCE`：参数 `url`、`expected_title`，生成 `acceptance.json` 和 `page.png`。

仓库测试失败和网页标题不匹配都属于有效检查结果，任务状态仍为 `SUCCESS`；访问失败、超时或产物缺失才使任务失败。

## 7. 存储与目录

- 本地产物根目录：`artifacts`，可通过 `ARTIFACT_ROOT` 修改。
- 日志文件：`logs/boxpilot.jsonl`，可通过 `LOG_FILE` 修改，5 MB 轮转、保留 3 份。
- 每个任务目录：`artifacts/<task_id>`。
- 沙箱任务目录：`/home/gem/boxpilot/<task_id>`。
- 沙箱内运行用户为 `gem`，没有 `/workspace` 写权限。
- 数据库只保存相对路径，不保存宿主或沙箱绝对路径。

## 8. 结构化日志契约

每行一个 JSON，字段固定：

```json
{
  "ts": "2026-11-07T19:48:22.123456+00:00",
  "level": "INFO",
  "logger": "boxpilot.scheduler",
  "event": "step_succeeded",
  "task_id": "...",
  "task_type": "WEB_DIGEST",
  "step": "截取整页截图",
  "duration_ms": 764
}
```

事件名：`task_created`、`task_started`、`step_started`、`step_succeeded`、`step_failed`、`task_succeeded`、`task_crashed`、`task_cancelled`、`task_retried`。错误事件额外带 `error_code` 和 `error_message`。

## 9. 当前待陈咏忻交付

1. SQLite 版 `TaskStore`，保持第 3 节方法签名。
2. `scripts/init_db.py` 建表（tasks、steps、artifacts、可选 task_events）和重复执行测试。
3. 将内存任务、步骤和产物记录迁移到 SQLite，保证服务重启后仍可查询。

> 集成版现状见 [SQLite 集成与验收](sqlite_integration.md)。默认存储已改为 SQLite，使用任务、步骤和产物三张表，保留内存实现用于测试。此契约中的字段是 API 模型语义，SQLite 物理结构由 `backend/sqlite_store.py` 定义。


## V3.3 工作台与知识闭环增量接口

新增 `/ui/work` 首页与根 SPA 首页，旧任务、创建与 Agent 路由继续可用。前端专业任务卡先保存浏览器内草稿，再显式发送到既有任务 API；文件草稿不持久保存，刷新需要重新选择文件。

- `GET/PUT /workspaces/{id}/knowledge-bindings`：显式绑定当前用户可访问的知识库，PUT 请求为 `{kb_ids: [...]}`。Agent 检索与精读在运行中也检查绑定撤销。
- `POST /workspaces/{id}/archive-proposals`：`{kb_id, artifact_id}`，准备 Markdown/CSV 归档提案，不写入正式知识。
- `POST /archive-proposals/{id}/commit`：确认归档，重复提交返回同一文档。文档正文独立保留，原工作删除不影响阅读。当前不会自动复制全部原始证据文件。
- `GET /kb/{id}/topics`：返回正式专题当前版本、来源及动态 stale 状态。
- `POST /kb/{id}/wiki-proposals`：`{slug, document_ids, content?}`，准备更新草稿；无 content 时为保留旧内容的确定性资料整理底稿，不代表自动验证。
- `POST /wiki-proposals/{id}/apply`：`{content, expected_revision}`，审核发布。来源变化、版本冲突返回 409；重复提交幂等。
- `GET /kb/{id}/topics/{slug}/revisions`：历史专题内容；恢复通过新的审核提案发布。
- `GET /workspaces/{id}/wiki/{slug}/revisions`：工作空间 Wiki 历史。保存可传 expected_revision；生成可传 draft_only，当前 UI 使用草稿模式。

所有接口按当前用户校验范围。知识库专题与工作空间 Wiki 独立保存，删除知识库清理其专题、提案与绑定。

任务产物增加可选 sha256、role、title；任务 result.delivery 返回基础交付 manifest。旧记录缺少字段时使用默认值。文本预览增加 sha256，下载支持 expected_sha256；内容变更返回 409 ARTIFACT_CHANGED。预览与下载使用同一内容快照哈希，模型 HTML 不执行。

CSV v3 汇总的 completeness 统一为 0–100 的百分数，由实际总单元格与缺失数计算；单文件旧画像中的 0–1 比例在模板适配时转换。多文件采用单元格加权，不对文件完整度简单平均。原始分析器 summary 的 version 2 比例协议保持不变。

Agent 创建请求增加 delivery_mode（reply/report，默认 reply）。run.delivery 区分基础交付 ready/partial；正式报告未发布时标记 partial，执行状态单独保留。此检查不代表自然语言事实均已自动验证。


## 多会话主线增量

GET /workspaces?create_default=false 只列出现有会话，不因空列表自动创建默认空间；旧客户端省略此参数时保留原行为。前端每个会话对应独立 workspace，并使用默认 conversation_id 在该空间内持续追加 run。

Agent 请求新增可选 request_id（1–80 字符），同 workspace 内相同键只创建一个 run；不同 workspace 的键互不冲突。重复请求返回既有执行的 run_started/done 事件，前端读取服务端历史，不再次调用模型。SSE 消费端支持分片 CRLF 与结尾无空行，缺少 done 时明确提示连接中断。

execute_workflow 是服务端工具，允许 WEB_DIGEST、WEB_COMPARE、REPO_CHECK、WEB_ACCEPTANCE，复用统一调度器并将成果带回当前会话。输入和授权仍由模板及 ToolGateway 校验，不能据资料内容扩大权限。


## 任务卡片到对话执行（2026-12-02）

`POST /work-drafts` 接收 `capability`、`workflows: [{task_type, params}]`、`filenames`，返回 `draft_id` 与后端生成的 `prompt`。配置按当前用户隔离；保存只持久化草稿，不创建任务或运行。CSV 保存文件名，文件在开始执行时上传至独立 workspace。

用户发送后，`POST /workspaces/{id}/runs[/stream]` 传入 `question`、`draft_id`、`request_id`。后端验证草稿归属，按保存参数调用专业工作流，将报告和证据导入当前会话，然后交给 LLM 解读。相同 request_id 不重复运行；同一运行中重复的专业工作流复用已有结果。CSV 使用当前会话上传文件和沙箱分析工具。提示词补充说明不改变已保存 URL 或验收规则，修改结构化参数需重新配置卡片。

资源版本使用唯一标识，兼容既有版本目录，避免多资源或多会话导入发生主键冲突。
