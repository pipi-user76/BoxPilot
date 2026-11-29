# 产物预览、下载与历史文件恢复

## 本次核对结果

截至 2026-11-29，`dfae4a5` 到 `7594b9f` 没有修改以下路径、预览返回字段或文件寻址方式：

- `GET /artifacts/{id}/preview`
- `GET /artifacts/{id}/download`（包括 `?inline=1`）
- `GET /tasks/{id}/artifacts/archive`
- `GET /tasks/artifacts/archive?task_ids=...`

数据库保存的是产物记录和相对路径，文件来自 `ARTIFACT_ROOT/<完整任务ID>/<relative_path>`。Git 不提交运行时产物；拉取源码不会迁移历史文件。

已复现：数据库存在 `summary.json` 记录但实际文件缺失时，旧接口返回 `404 {"detail":{"code":"ARTIFACT_NOT_FOUND","message":"summary.json"}}`，页面仅显示红色文件名。CSV 图表和部分 AI 上下文仍可能显示，因为这些信息也保存在数据库中。截图与该故障表现一致，但不能仅凭截图断言服务器的具体目录或文件状态。

## 修复内容

- 保留原接口、成功响应字段和 `ARTIFACT_NOT_FOUND` 错误码；文件缺失增加 `reason=FILE_MISSING` 及可操作提示。
- 区分文件不存在、文件不可读及路径无效。权限不足返回明确的 `ARTIFACT_UNREADABLE`，不向用户暴露服务器绝对路径。
- 打包下载不再静默遗漏文件；有部分文件无法读取时，ZIP 内附 `_unavailable-artifacts.json`，响应头 `X-BoxPilot-Archive-Incomplete=true`。所有文件不可读时返回说明，不生成空包。
- 启动日志增加 `storage_configured`：输出当前数据库路径、实际产物根目录及工作目录，不输出密钥。缺失文件请求另记录 `artifact_file_missing`。
- 增加只读核对和显式恢复工具。它不会改数据库、覆盖现有文件、按相同文件名跨任务猜测来源，也不会从数据库摘要伪造历史产物。
- 收紧任务目录链接校验，避免通过目录链接读取其他任务的文件。

## 服务器排查顺序

以下以 `/opt/boxpilot`、`boxpilot.service`、服务用户 `boxpilot` 为例。路径以实际部署为准，不要直接把已有配置改成示例值。

### 1. 确认实际响应

在浏览器 F12 → Network 打开失败的 `preview` 请求，查看 HTTP 状态码和 JSON 响应：

| 表现 | 排查方向 |
|---|---|
| JSON 404，仅文件名；或新版 `reason=FILE_MISSING` | 记录存在但文件缺失，检查根目录和历史迁移 |
| `ARTIFACT_UNREADABLE` | 文件及父目录的服务账号权限 |
| `ARTIFACT_NOT_FOUND`，没有缺失原因 | 产物 ID 不存在或不属于当前用户；不能绕过权限查找其他用户文件 |
| 401 | 登录 Cookie、会话配置或代理传递问题 |
| nginx HTML 404/403，或请求返回网页 HTML | `/artifacts/` 被静态目录、`alias`、SPA fallback 或错误页规则截获，未正确交给后端 |
| 502 | 反向代理上游或后端进程问题 |

只读核对原始文件是否存在，比立即重跑任务更重要；重试可能清理旧任务产物，且不能还原原时刻的网页证据。

### 2. 核对真实运行配置

部署此修复并重启后，查看：

```bash
journalctl -u boxpilot -n 200 --no-pager | grep storage_configured
systemctl show boxpilot -p WorkingDirectory -p User -p EnvironmentFiles
```

`storage_configured` 是进程最终使用的路径，优先于猜测 `.env` 内容。环境变量可能覆盖 `.env`，相对路径还会受工作目录影响。需要同时核对数据库和产物根目录，不能只确认数据库存在。

常见问题包括：数据库迁移到了 `/var/lib/boxpilot/data`，产物仍在旧代码目录；新的 `ARTIFACT_ROOT` 指向空目录；部署重建了代码目录而未保留文件；服务账号失去了历史目录的读取权限。

### 3. 只读检查数据库与文件

进入代码目录，以运行服务的账号执行。将参数替换为上一步日志中确认的实际路径：

```bash
cd /opt/boxpilot
sudo -u boxpilot .venv/bin/python -m scripts.audit_artifacts \
  --database /var/lib/boxpilot/data/boxpilot.db \
  --artifact-root /var/lib/boxpilot/artifacts
```

此命令不创建数据库或产物目录，不迁移 schema，不读取模型密钥。非零退出码表示仍有异常，详细 JSON 会列出每个产物状态。报告可能包含任务 ID 和路径，仅供项目管理员内部排查。

| 状态 | 含义 |
|---|---|
| `ok` | 文件可读且大小与登记值一致；不是历史内容的完整性证明 |
| `missing` | 目标文件缺失，指定来源中也未发现可用文件 |
| `unreadable` | 当前账号无法访问 |
| `size_mismatch` | 当前文件大小与记录不同，不自动替换 |
| `recoverable` | 指定来源中存在可恢复文件，尚未写入 |
| `source_conflict` | 多个来源同一任务路径内容不同，停止自动选择 |
| `invalid_record` / `blocked_destination` | 路径异常或目标对象不可替换，需要人工核查 |
| `restored` / `restore_failed` | 显式恢复成功 / 恢复失败 |

如果新建任务的产物正常、历史任务全部缺失，优先排查历史迁移；新旧任务都异常则优先排查进程实际路径、权限与代理。

### 4. 指定可信旧目录进行恢复预演

先找到旧的 `artifacts` 根目录或备份。`--source` 必须指向含“完整任务 ID 子目录”的根目录，不是某个单独任务目录。工具只读取明确指定的目录，不会遍历整台服务器。

```bash
sudo -u boxpilot .venv/bin/python -m scripts.audit_artifacts \
  --database /var/lib/boxpilot/data/boxpilot.db \
  --artifact-root /var/lib/boxpilot/artifacts \
  --source /实际旧发布目录/artifacts
```

看到 `recoverable` 才表示找到了文件。可以重复 `--source` 指定多个备份；内容冲突不会自动恢复。大小必须与登记值一致，多个候选用 SHA-256 比较；旧数据库未保存原始内容哈希，因此仍需管理员确认来源可信。

### 5. 备份后显式恢复

先备份数据库、当前产物目录和配置。在维护窗口停止服务，避免任务重试、删除与恢复同时执行。确认目标目录已存在且服务账号有写权限，源目录可读，再执行：

```bash
sudo systemctl stop boxpilot
sudo -u boxpilot .venv/bin/python -m scripts.audit_artifacts \
  --database /var/lib/boxpilot/data/boxpilot.db \
  --artifact-root /var/lib/boxpilot/artifacts \
  --source /实际旧发布目录/artifacts \
  --apply
sudo systemctl start boxpilot
```

`--apply` 仅补回数据库已登记、当前缺失且校验通过的文件。先写临时文件、核对大小与 SHA-256，再以不覆盖已有对象的方式发布。重复执行不会覆盖已恢复文件。工具不更改 `ARTIFACT_ROOT`，也不重建数据库。返回非零时检查报告，勿反复盲目覆盖目录。

若历史文件确实在同一个原目录且适合长期保存，也可直接将 `ARTIFACT_ROOT` 配置为该绝对路径，确认权限后重启；不要把数据库换成不相关的空库。

源文件或备份均不存在时，更新源码无法恢复原始文件。应明确记录缺失；必要时用原始 CSV 另建任务或重新检查网页，但新结果不能冒充历史证据。

### 6. 核对反向代理和实际页面

nginx 不应把 API 路径 `/artifacts/` 当成本地静态目录。下面示例展示路由原则，需要与现有域名、证书和部署配置合并，不能直接覆盖整个站点：

```nginx
location ^~ /artifacts/ {
    proxy_pass http://127.0.0.1:8000;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_intercept_errors off;
}
```

`proxy_pass` 此处没有结尾 `/`，用于保留 `/artifacts/...` 路径；保留 Cookie 传递和后端鉴权。若原有 `location /` 已正确代理所有路径，就不必额外添加规则。具体上游端口以实际服务为准。

最后检查同一登录账号下历史与新任务的 JSON、Markdown、图片预览、单文件下载和 ZIP。再次只读核对，确认 `missing/unreadable` 已清零，或剩余缺失已明确记录；完整 ZIP 响应头应为 `X-BoxPilot-Archive-Incomplete=false`。

本次未改前端业务逻辑。合并队友最新单页优化时，发现该提交修改了 `kb_ingest.js`、`styles.css` 和 `task_list.js`，但未更新资源版本清单；已重新生成内容哈希和 HTML 引用，并增加已提交版本清单与实际文件一致性的测试，防止混合版本发布。

## 本地验证记录

- 完整套件：186 项，185 项通过，1 项真实沙箱集成测试按默认配置跳过。
- 新增 12 项回归覆盖文件缺失、权限、JSON/Markdown/图片预览下载、不完整 ZIP、未知产物、只读预演、重复恢复、禁止覆盖、大小不符、来源冲突、路径校验和实际 SQLite 历史任务原地址恢复。
- 本机当前评审数据的只读核对：63 个登记产物均可读且大小一致。这不代表公网服务器已经完成恢复。
