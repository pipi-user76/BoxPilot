#!/usr/bin/env bash
# 清理 AIO Sandbox 内过期任务工作目录（默认保留 7 天），保留 Playwright 检查环境与 uv 缓存。
# 用法：bash scripts/cleanup_sandbox.sh
# 可选环境变量：SANDBOX_NAME=boxpilot-sandbox  SANDBOX_WORK_ROOT=/home/gem/boxpilot  RETENTION_DAYS=7
set -euo pipefail

SANDBOX_NAME="${SANDBOX_NAME:-boxpilot-sandbox}"
SANDBOX_WORK_ROOT="${SANDBOX_WORK_ROOT:-/home/gem/boxpilot}"
RETENTION_DAYS="${RETENTION_DAYS:-7}"

if ! command -v docker >/dev/null 2>&1; then
  echo "[cleanup_sandbox] docker 未安装，跳过。" >&2
  exit 0
fi

if ! docker inspect -f '{{.State.Running}}' "$SANDBOX_NAME" 2>/dev/null | grep -q true; then
  echo "[cleanup_sandbox] 容器 $SANDBOX_NAME 未运行，跳过。"
  exit 0
fi

echo "[cleanup_sandbox] $(date -Iseconds) 清理 $SANDBOX_NAME:$SANDBOX_WORK_ROOT 下超过 ${RETENTION_DAYS} 天的任务目录..."
docker exec "$SANDBOX_NAME" sh -lc "
  if [ -d '$SANDBOX_WORK_ROOT' ]; then
    find '$SANDBOX_WORK_ROOT' -mindepth 1 -maxdepth 1 -type d -mtime +'$RETENTION_DAYS' -exec rm -rf {} +
    du -sh '$SANDBOX_WORK_ROOT' 2>/dev/null || true
  fi
"
echo "[cleanup_sandbox] 清理完成。"
