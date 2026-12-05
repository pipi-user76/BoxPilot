#!/usr/bin/env bash
# BoxPilot 生产全量备份脚本：SQLite 在线快照 + Chroma 向量 + 产物 + 工作空间 + 多份留存轮转
# 用法：
#   sudo bash scripts/backup_boxpilot.sh
# 可选环境变量：
#   APP_DIR=/opt/boxpilot
#   DATA_ROOT=/var/lib/boxpilot
#   BACKUP_ROOT=/var/backups/boxpilot
#   KEEP_COUNT=7
#   ENV_FILE=/etc/boxpilot.env

set -euo pipefail

APP_DIR="${APP_DIR:-/opt/boxpilot}"
DATA_ROOT="${DATA_ROOT:-/var/lib/boxpilot}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/boxpilot}"
KEEP_COUNT="${KEEP_COUNT:-7}"
ENV_FILE="${ENV_FILE:-/etc/boxpilot.env}"

_read_env() {
  local key="$1"
  [[ -f "${ENV_FILE}" ]] || return 0
  local line
  line="$(grep -E "^[[:space:]]*${key}=" "${ENV_FILE}" | tail -n 1 || true)"
  [[ -n "${line}" ]] || return 0
  local val="${line#*=}"
  val="${val%$'\r'}"
  val="${val#\"}"
  val="${val%\"}"
  val="${val#\'}"
  val="${val%\'}"
  printf '%s' "${val}"
}

DB_PATH="${DATABASE_PATH:-$(_read_env DATABASE_PATH)}"
DB_PATH="${DB_PATH:-${DATA_ROOT}/data/boxpilot.db}"
CHROMA_DIR="${CHROMA_PATH:-$(_read_env CHROMA_PATH)}"
CHROMA_DIR="${CHROMA_DIR:-${DATA_ROOT}/data/chroma}"
ARTIFACT_DIR="${ARTIFACT_ROOT:-$(_read_env ARTIFACT_ROOT)}"
ARTIFACT_DIR="${ARTIFACT_DIR:-${DATA_ROOT}/artifacts}"
WORKSPACE_DIR="${WORKSPACE_ROOT:-$(_read_env WORKSPACE_ROOT)}"
WORKSPACE_DIR="${WORKSPACE_DIR:-${DATA_ROOT}/data/workspaces}"
PYTHON_BIN="${APP_DIR}/.venv/bin/python"
if [[ ! -x "${PYTHON_BIN}" ]]; then
  PYTHON_BIN="$(command -v python3)"
fi

TS="$(date +%Y%m%d-%H%M%S)"
SNAP_DIR="${BACKUP_ROOT}/snapshot-${TS}"
mkdir -p "${SNAP_DIR}"

echo "[backup] 开始备份 BoxPilot -> ${SNAP_DIR}"

# 1. SQLite 在线备份（含 WAL 事务一致性校验）
if [[ -f "${DB_PATH}" ]]; then
  "${PYTHON_BIN}" "${APP_DIR}/scripts/backup_sqlite.py" \
    --source "${DB_PATH}" \
    --dest "${SNAP_DIR}/boxpilot.db"
else
  echo "[backup] 跳过 SQLite（未找到 ${DB_PATH}）"
fi

# 2. Chroma 向量索引打包
if [[ -d "${CHROMA_DIR}" ]]; then
  tar -czf "${SNAP_DIR}/chroma.tar.gz" -C "$(dirname "${CHROMA_DIR}")" "$(basename "${CHROMA_DIR}")"
  echo "[backup] 已备份 Chroma 向量索引：${SNAP_DIR}/chroma.tar.gz"
fi

# 3. 任务产物打包
if [[ -d "${ARTIFACT_DIR}" ]]; then
  tar -czf "${SNAP_DIR}/artifacts.tar.gz" -C "$(dirname "${ARTIFACT_DIR}")" "$(basename "${ARTIFACT_DIR}")"
  echo "[backup] 已备份产物目录：${SNAP_DIR}/artifacts.tar.gz"
fi

# 4. 云端工作空间目录打包
if [[ -d "${WORKSPACE_DIR}" ]]; then
  tar -czf "${SNAP_DIR}/workspaces.tar.gz" -C "$(dirname "${WORKSPACE_DIR}")" "$(basename "${WORKSPACE_DIR}")"
  echo "[backup] 已备份工作空间：${SNAP_DIR}/workspaces.tar.gz"
fi

# 5. 生成校验清单
(
  cd "${SNAP_DIR}"
  sha256sum * > SHA256SUMS 2>/dev/null || true
)

# 6. 多份留存轮转清理（按时间倒序保留最新 KEEP_COUNT 份）
mapfile -t ALL_SNAPS < <(find "${BACKUP_ROOT}" -mindepth 1 -maxdepth 1 -type d -name 'snapshot-*' | sort -r)
if (( ${#ALL_SNAPS[@]} > KEEP_COUNT )); then
  for old in "${ALL_SNAPS[@]:KEEP_COUNT}"; do
    echo "[backup] 清理过期备份：${old}"
    rm -rf "${old}"
  done
fi

echo "[backup] 备份完成：${SNAP_DIR}（当前保留策略：最近 ${KEEP_COUNT} 份）"
