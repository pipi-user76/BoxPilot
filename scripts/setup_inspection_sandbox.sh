#!/bin/sh
# 在 AIO 容器内执行一次；不改动网页整理使用的浏览器服务与 Python 环境。
set -eu
ENV_DIR=/home/gem/boxpilot-inspection-venv
# 快速路径：venv 可导入 playwright 且 Chromium 可执行文件存在时直接就绪，避免每次任务多启动一次无头浏览器。
fast_probe() {
  "$ENV_DIR/bin/python" -c 'import os,shutil,sys; import playwright.sync_api; exe=os.environ.get("INSPECTION_CHROMIUM") or shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome"); sys.exit(0 if exe and os.path.isfile(exe) and os.access(exe, os.X_OK) else 1)'
}
# 完整探针：验证 playwright 包与浏览器确实可启动（首次安装或非系统 Chromium 路径兜底）。
probe() {
  "$ENV_DIR/bin/python" -c 'import os,shutil; from playwright.sync_api import sync_playwright; p=sync_playwright().start(); b=p.chromium.launch(headless=True,executable_path=os.environ.get("INSPECTION_CHROMIUM") or shutil.which("chromium") or shutil.which("chromium-browser") or shutil.which("google-chrome"),args=["--no-sandbox","--disable-dev-shm-usage"]); b.close(); p.stop()'
}
if [ -x "$ENV_DIR/bin/python" ] && fast_probe >/dev/null 2>&1; then
  echo 'inspection runtime ready'
  exit 0
fi
if [ -x "$ENV_DIR/bin/python" ] && probe >/dev/null 2>&1; then
  echo 'inspection runtime ready'
  exit 0
fi
if [ ! -x "$ENV_DIR/bin/python" ]; then
  uv venv --python /usr/bin/python "$ENV_DIR"
fi
uv pip install --python "$ENV_DIR/bin/python" --index-url "${INSPECTION_INDEX_URL:-https://mirrors.aliyun.com/pypi/simple/}" 'playwright==1.56.0'
probe
echo 'inspection runtime ready'
