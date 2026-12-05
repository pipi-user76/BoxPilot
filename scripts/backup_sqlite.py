"""文件职责：使用 SQLite 官方在线备份 API 安全导出 WAL 数据库一致性快照。

严禁在服务运行期间直接 cp .db 文件（会遗漏 -wal/-shm 中的未合并事务）。
本脚本通过 sqlite3.Connection.backup() 原子快照并执行 PRAGMA integrity_check 校验。
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path


def backup_sqlite(source: Path, destination: Path) -> dict[str, object]:
    if not source.is_file():
        raise FileNotFoundError(f"源数据库不存在：{source}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    tmp_dest = destination.with_suffix(destination.suffix + ".tmp")
    if tmp_dest.exists():
        tmp_dest.unlink()

    src_conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True, timeout=15)
    dst_conn = sqlite3.connect(str(tmp_dest), timeout=15)
    try:
        src_conn.backup(dst_conn, pages=256)
        dst_conn.commit()
        check = dst_conn.execute("PRAGMA integrity_check").fetchone()
        integrity = str(check[0]) if check else "unknown"
        if integrity.lower() != "ok":
            raise RuntimeError(f"备份快照完整性校验失败：{integrity}")
    finally:
        dst_conn.close()
        src_conn.close()

    tmp_dest.replace(destination)
    return {
        "source": str(source),
        "destination": str(destination),
        "size_bytes": destination.stat().st_size,
        "integrity": "ok",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="BoxPilot SQLite WAL 在线安全备份工具")
    parser.add_argument("--source", type=Path, required=True, help="源 SQLite 数据库路径")
    parser.add_argument("--dest", type=Path, required=True, help="目标快照文件路径")
    args = parser.parse_args()
    try:
        info = backup_sqlite(args.source, args.dest)
        print(f"OK: {info['destination']} ({info['size_bytes']} bytes, integrity={info['integrity']})")
        return 0
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
