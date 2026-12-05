#!/usr/bin/env bash
# BoxPilot 一键发布脚本：备份 -> 停服 -> 覆盖更新 -> 依赖同步 -> 健康与前端版本校验 -> 失败自动回滚
# 用法：
#   sudo bash deploy/deploy.sh --tarball /tmp/boxpilot-release.tar.gz
#   sudo bash deploy/deploy.sh --git-ref main
# 可选环境变量：
#   APP_DIR=/opt/boxpilot
#   SERVICE_NAME=boxpilot.service
#   WORKER_SERVICE=boxpilot-worker.service
#   HEALTH_URL=http://127.0.0.1:8000
#   BACKUP_ROOT=/var/backups/boxpilot
#   SKIP_DATA_BACKUP=0

set -euo pipefail

APP_DIR="${APP_DIR:-/opt/boxpilot}"
SERVICE_NAME="${SERVICE_NAME:-boxpilot.service}"
WORKER_SERVICE="${WORKER_SERVICE:-boxpilot-worker.service}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:8000}"
BACKUP_ROOT="${BACKUP_ROOT:-/var/backups/boxpilot}"
SKIP_DATA_BACKUP="${SKIP_DATA_BACKUP:-0}"
TARBALL=""
GIT_REF=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --tarball)
      TARBALL="$2"
      shift 2
      ;;
    --git-ref)
      GIT_REF="$2"
      shift 2
      ;;
    --skip-data-backup)
      SKIP_DATA_BACKUP="1"
      shift
      ;;
    *)
      echo "未知参数：$1" >&2
      echo "用法：deploy.sh [--tarball <path.tar.gz> | --git-ref <branch|tag>] [--skip-data-backup]" >&2
      exit 2
      ;;
  esac
done

if [[ -z "${TARBALL}" && -z "${GIT_REF}" ]]; then
  GIT_REF="main"
fi
if [[ -n "${TARBALL}" && ! -f "${TARBALL}" ]]; then
  echo "[deploy] 错误：发布包不存在：${TARBALL}" >&2
  exit 1
fi
if [[ ! -d "${APP_DIR}" ]]; then
  echo "[deploy] 错误：应用目录不存在：${APP_DIR}（请先运行 deploy/bootstrap.sh）" >&2
  exit 1
fi

TS="$(date +%Y%m%d-%H%M%S)"
CODE_BACKUP="${BACKUP_ROOT}/code-${TS}.tar.gz"
mkdir -p "${BACKUP_ROOT}"

WORKER_WAS_ACTIVE="0"
if systemctl is-active --quiet "${WORKER_SERVICE}" 2>/dev/null; then
  WORKER_WAS_ACTIVE="1"
fi

rollback() {
  echo "[deploy] 触发自动回滚，正在恢复代码快照：${CODE_BACKUP}" >&2
  systemctl stop "${SERVICE_NAME}" || true
  if [[ "${WORKER_WAS_ACTIVE}" == "1" ]]; then
    systemctl stop "${WORKER_SERVICE}" || true
  fi
  if [[ -f "${CODE_BACKUP}" ]]; then
    tar -xzf "${CODE_BACKUP}" -C "$(dirname "${APP_DIR}")"
  fi
  systemctl start "${SERVICE_NAME}" || true
  if [[ "${WORKER_WAS_ACTIVE}" == "1" ]]; then
    systemctl start "${WORKER_SERVICE}" || true
  fi
  echo "[deploy] 已回滚至发布前版本，请排查日志：journalctl -u ${SERVICE_NAME} -n 100" >&2
}

# 1. 备份数据（SQLite 在线快照 + Chroma + 产物）
if [[ "${SKIP_DATA_BACKUP}" != "1" && -f "${APP_DIR}/scripts/backup_boxpilot.sh" ]]; then
  echo "[deploy] 步骤 1/5：执行数据在线备份..."
  bash "${APP_DIR}/scripts/backup_boxpilot.sh"
fi

# 2. 备份当前代码（排除 .venv 和运行期临时目录）
echo "[deploy] 步骤 2/5：创建代码回滚快照 -> ${CODE_BACKUP}"
tar -czf "${CODE_BACKUP}" \
  --exclude="$(basename "${APP_DIR}")/.venv" \
  --exclude="$(basename "${APP_DIR}")/.git" \
  --exclude="$(basename "${APP_DIR}")/frontend-src/node_modules" \
  -C "$(dirname "${APP_DIR}")" "$(basename "${APP_DIR}")"

# 从此处起若发生任何失败则自动回滚
trap 'rollback; exit 1' ERR

# 3. 停止服务
echo "[deploy] 步骤 3/5：停止服务..."
systemctl stop "${SERVICE_NAME}"
if [[ "${WORKER_WAS_ACTIVE}" == "1" ]]; then
  systemctl stop "${WORKER_SERVICE}"
fi

# 4. 覆盖代码并同步依赖
echo "[deploy] 步骤 4/5：更新代码并同步 Python 依赖..."
if [[ -n "${TARBALL}" ]]; then
  tar -xzf "${TARBALL}" -C "${APP_DIR}"
else
  sudo -u boxpilot git -C "${APP_DIR}" fetch --depth 1 origin "${GIT_REF}"
  sudo -u boxpilot git -C "${APP_DIR}" reset --hard FETCH_HEAD
fi

chown -R boxpilot:boxpilot "${APP_DIR}"
sudo -u boxpilot env \
  UV_INDEX_URL="${UV_INDEX_URL:-https://mirrors.aliyun.com/pypi/simple/}" \
  bash -lc "cd '${APP_DIR}' && (uv sync --locked || uv sync)"

# 5. 启动服务并执行健康检查 + 前端静态资源一致性校验
echo "[deploy] 步骤 5/5：启动服务并验证健康检查..."
systemctl start "${SERVICE_NAME}"
if [[ "${WORKER_WAS_ACTIVE}" == "1" ]]; then
  systemctl start "${WORKER_SERVICE}"
fi

HEALTH_OK="0"
for i in $(seq 1 30); do
  if curl -fsS "${HEALTH_URL}/health" >/dev/null 2>&1; then
    HEALTH_OK="1"
    echo "[deploy] 健康检查通过（第 ${i} 次尝试）"
    break
  fi
  sleep 1
done

if [[ "${HEALTH_OK}" != "1" ]]; then
  echo "[deploy] 错误：服务健康检查超时（${HEALTH_URL}/health）" >&2
  false
fi

if [[ -f "${APP_DIR}/scripts/check_frontend_release.py" ]]; then
  "${APP_DIR}/.venv/bin/python" "${APP_DIR}/scripts/check_frontend_release.py" "${HEALTH_URL}"
fi

# 清除错误回滚钩子并清理过期代码快照（保留最近 5 份）
trap - ERR
mapfile -t OLD_CODES < <(find "${BACKUP_ROOT}" -maxdepth 1 -type f -name 'code-*.tar.gz' | sort -r)
if (( ${#OLD_CODES[@]} > 5 )); then
  for old in "${OLD_CODES[@]:5}"; do
    rm -f "${old}"
  done
fi

echo "[deploy] 发布成功！服务运行正常。"
