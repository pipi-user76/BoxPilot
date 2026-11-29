# 网页检查与验收 v2

基线为 GitHub main 提交 dfae4a5d00bb466e2a02ca070cb16e7ed18f7b02，原始 150 个文件已与该提交源码 ZIP 逐字节比对一致。模块保留任务类型 WEB_ACCEPTANCE，仅更新该模块的功能与导航名称；旧标题请求和旧产物继续兼容。

## 启动与沙箱依赖

后端仍按原 README 使用 Python 3.13 和 `uv sync --locked` 启动，不增加后端项目依赖，不修改 uv.lock。

新检查器在 AIO 容器内使用独立虚拟环境 `/home/gem/boxpilot-inspection-venv`，不改动 AIO 现有浏览器服务。首次部署需准备该环境：

```powershell
docker cp scripts/setup_inspection_sandbox.sh <容器名>:/home/gem/setup-inspection.sh
docker exec <容器名> sh /home/gem/setup-inspection.sh
```

脚本安装 playwright 1.56.0，默认使用阿里云包源，可用 INSPECTION_INDEX_URL 覆盖。Chromium 使用 AIO 自带可执行文件；如路径特殊，在容器环境设置 INSPECTION_CHROMIUM。脚本依赖容器已有 uv 与 Python，不在每个任务内安装包。

若容器不能联网，可在 Windows 上准备 Linux 包后复制。本机此次使用 Python 3.10 的 AIO 1.11.0：

```powershell
uv pip install --target ..\inspection-runtime-linux --python-version 3.10 --python-platform x86_64-unknown-linux-gnu playwright==1.56.0
docker exec <容器名> uv venv --python /usr/bin/python /home/gem/boxpilot-inspection-venv
docker cp ..\inspection-runtime-linux\. <容器名>:/home/gem/boxpilot-inspection-venv/lib/python3.10/site-packages/
```

离线复制时，Python 小版本与 Linux 架构必须与实际容器一致。容器重建后需要重新准备该独立环境；容器停启或电脑重启会保留它。

本机测试容器为 boxpilot-aio-demo，映射 127.0.0.1:18080；启动后端前使用 `$env:SANDBOX_URL='http://127.0.0.1:18080'`。正式部署沿用原有认证、模型和持久化配置。未配置 LLM 时检查、报告、下载不受影响，提问接口会明确提示模型不可用。

## 使用方式

创建弹窗默认勾选 navigation/content/images，至少选一项。“全部检查”选择七个基础目标；title 需要另外勾选并填写 expected_title。检查参数按目标展开，高级设置提供区域定位、状态码、时间与滚动范围。批量地址共用当前配置，每个地址创建独立任务。标签和任务说明可选。

详情页分总览、检查项、截图和产物，右侧为任务 AI。窄屏通过“检查结果 / AI 问答”切换。AI 使用任务报告、问题编号和相关证据，不会执行网页操作或改变检查结论；截图未传给视觉模型，不声称看过截图。

## API 参数

```json
{
  "task_type": "WEB_ACCEPTANCE",
  "params": {
    "url": "https://example.com",
    "checks": ["navigation", "content", "images", "console", "network", "responsive", "performance", "title"],
    "expected_title": "Example Domain",
    "check_options": {
      "title_mode": "exact",
      "expected_text": "Example Domain",
      "expected_domain": "example.com",
      "critical_request": "",
      "metric": "dom_ms",
      "samples": 3,
      "threshold_ms": 10000
    }
  }
}
```

批量接口 POST /tasks/batch 使用 inspection_params 传递相同的 checks/check_options/expected_title。其他任务类型忽略这一验收专属字段，不改变已有批量行为。旧请求没有 checks 时沿用原标题模板。

check_options：

| 参数 | 含义 |
|---|---|
| expected_domain / expected_path / allow_cross_domain | 最终地址规则 |
| status_codes | 逗号分隔的状态码；供导航与指定关键接口规则使用 |
| expected_text / forbidden_text / selector | 内容规则与关键区域 CSS 定位 |
| first_screen_only / scroll_steps / ignore_images | 图片范围、最多滚动次数与地址忽略规则 |
| forbidden_errors / ignore_errors | 错误文字规则，每行一个包含文字 |
| critical_request / require_request / ignore_requests | 关键接口及必须出现规则、忽略请求 |
| layout_ignore | 忽略溢出元素的 CSS 规则 |
| samples / metric / threshold_ms | 1 或 3 次，response_ms/dom_ms/load_ms/ready_ms；0 阈值仅供观察 |
| wait_seconds / observe_seconds | 等待 1-20 秒，观察 1-10 秒；整体还受执行预算限制 |
| title_mode | exact 或 contains |

## 结果与产物

执行成功仅表示检查已执行，独立的总体结论有 PASS/FAIL/WARN/ERROR/NA。未选目标不计数；失败优先，其次未完成、需关注；全部不适用不算通过。v2 passed 表示所选适用检查整体通过，v1 passed 仍仅表示标题比较；前端按 report_version 区分。

保留 acceptance.json、真实可得的 page.png；新增 inspection-report.md、issues.csv 和按目标生成的 navigation.json/content-check.json/images.json/console.json/network.json/responsive.json/performance.json/title-check.json。手机检查增加 mobile.png。没有问题的 CSV 仍保留表头；无可用截图时不生成假图，并登记未完成或证据缺失。

## 检查边界

网络与脚本异常在导航前监听；图片与请求记录有数量上限，达到上限明确提示。前七项中的内容、图片、控制台、网络与计时主要以桌面观察为依据；responsive 另外比较手机布局。冷浏览器缓存是独立上下文，不代表操作系统或服务器缓存被清空。

未设置业务规则时，跨域跳转、脚本异常和布局疑似问题可标为需关注，避免推测业务影响。手机模拟不代表真机认证；当前不覆盖复杂登录和下单流程。浏览器网络规则拒绝内网目标并检查重定向请求，生产仍沿用原安全文档中的沙箱出网隔离要求。请求正文和 Cookie 不写入报告，记录地址去除查询参数和片段。

## 验证

```powershell
python -m unittest discover -s tests -q
node --check frontend/inspection.js
node --check frontend/task_list.js
```

受控真实浏览器回归在容器内运行，不加入默认无 Docker 测试：将 backend/inspection.py、backend/inspection_worker.py、tests/inspection_browser_fixture.py 复制到 /home/gem/ 同级，执行 `/home/gem/boxpilot-inspection-venv/bin/python /home/gem/inspection_browser_fixture.py`。测试仅在自己的进程内替换测试域名解析，生产没有内网目标放行开关。

已验证重定向、主体文字、图片 404、脚本异常、关键接口 500、手机溢出、三次计时、标题比对、缺失必要文字，以及原有模板回归。浏览器联调覆盖创建复选项、四个详情页签、截图放大下载、窄屏 AI 切换及 CSV 创建页隔离。真实外部模型生成需要部署环境已有有效模型配置；本地可使用模型替身验证上下文和证据引用。
