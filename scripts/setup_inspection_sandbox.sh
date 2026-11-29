#!/bin/sh
# 在 AIO 容器内执行一次；不改动网页整理使用的浏览器服务与 Python 环境。
set -eu
ENV_DIR=/home/gem/boxpilot-inspection-venv
if [ ! -x "$ENV_DIR/bin/python" ]; then
  uv venv --python /usr/bin/python "$ENV_DIR"
fi
uv pip install --python "$ENV_DIR/bin/python" --index-url "${INSPECTION_INDEX_URL:-https://mirrors.aliyun.com/pypi/simple/}" 'playwright==1.56.0'
"$ENV_DIR/bin/python" -c 'from playwright.sync_api import sync_playwright; print("inspection runtime ready")'
