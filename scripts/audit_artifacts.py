"""只读核对数据库与产物；仅显式 --apply 时从指定来源补回缺失文件。

python -m scripts.audit_artifacts --database ... --artifact-root ... [--source ...] [--apply]
不修改数据库，不扫描未知目录，不覆盖已存在文件，不从结果摘要伪造报告。
"""
from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile

from backend.storage import ArtifactStore
from backend.validation import safe_relative_path, validate_task_id


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def registered_artifacts(database: Path):
    # mode=ro 防止数据库路径写错时误建空库；不初始化或迁移 schema。
    with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return list(db.execute("SELECT id, task_id, relative_path, payload FROM artifacts ORDER BY task_id, id"))


def destination_path(store: ArtifactStore, task_id: str, relative_path: str) -> Path:
    validate_task_id(task_id)
    relative = safe_relative_path(relative_path)
    task = (store.root / task_id).resolve()
    target = (task / relative).resolve()
    if task != store.root / task_id or task not in target.parents:
        raise ValueError("path escapes artifact root")
    return target


def copy_missing(source: Path, target: Path, expected_size: int, digest: str):
    target.parent.mkdir(parents=True, exist_ok=True)
    # 在目标文件系统内临时写入并核验；硬链接发布保证现有文件绝不被覆盖。
    fd, temp_name = tempfile.mkstemp(prefix=".boxpilot-restore-", dir=target.parent)
    temporary = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as out, source.open("rb") as incoming:
            shutil.copyfileobj(incoming, out)
            out.flush()
            os.fsync(out.fileno())
        if temporary.stat().st_size != expected_size or fingerprint(temporary) != digest:
            raise ValueError("source changed while copying")
        os.chmod(temporary, 0o640)
        os.link(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def audit(database: Path, artifact_root: Path, sources=(), apply=False):
    destination = ArtifactStore(artifact_root)
    source_stores = [ArtifactStore(Path(p)) for p in sources]
    rows = registered_artifacts(database)
    items = []
    for row in rows:
        item = {"artifact_id": row["id"], "task_id": row["task_id"], "relative_path": row["relative_path"]}
        items.append(item)
        try:
            metadata = json.loads(row["payload"])
            expected = metadata["size_bytes"]
            if not isinstance(expected, int) or isinstance(expected, bool) or expected < 0:
                raise ValueError("invalid recorded size")
            target = destination_path(destination, row["task_id"], row["relative_path"])
        except (ValueError, KeyError, TypeError):
            item["status"] = "invalid_record"
            continue
        try:
            existing = destination.resolve(row["task_id"], row["relative_path"])
            with existing.open("rb"):
                pass
            item["status"] = "ok" if existing.stat().st_size == expected else "size_mismatch"
            continue
        except FileNotFoundError:
            # 目录、损坏链接等现存对象都不可覆盖。
            if target.exists() or (destination.root / row["task_id"] / row["relative_path"]).is_symlink():
                item["status"] = "blocked_destination"
                continue
        except ValueError:
            item["status"] = "invalid_record"
            continue
        except OSError:
            item["status"] = "unreadable"
            continue
        candidates = []
        rejected = []
        for source_store in source_stores:
            try:
                path = source_store.resolve(row["task_id"], row["relative_path"])
                if path.stat().st_size != expected:
                    rejected.append({"root": str(source_store.root), "reason": "size_mismatch"})
                    continue
                candidates.append((path, fingerprint(path)))
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                rejected.append({"root": str(source_store.root), "reason": "unreadable_or_unsafe"})
        if rejected:
            item["rejected_sources"] = rejected
        if not candidates:
            item["status"] = "missing"
            continue
        if len({digest for _, digest in candidates}) > 1:
            item["status"] = "source_conflict"
            continue
        source, digest = candidates[0]
        item.update(source=str(source), sha256=digest)
        if not apply:
            item["status"] = "recoverable"
            continue
        try:
            # 再次校验目标边界，避免恢复期间跟随已改变的目录链接。
            target = destination_path(destination, row["task_id"], row["relative_path"])
            copy_missing(source, target, expected, digest)
            item["status"] = "restored"
        except (OSError, ValueError):
            item["status"] = "restore_failed"
    return {"database": str(database.resolve()), "artifact_root": str(destination.root),
            "mode": "apply" if apply else "read_only", "total": len(items),
            "counts": dict(Counter(i["status"] for i in items)), "items": items}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, required=True)
    parser.add_argument("--artifact-root", type=Path, required=True)
    parser.add_argument("--source", type=Path, action="append", default=[], help="可信旧产物根目录，可重复指定")
    parser.add_argument("--apply", action="store_true", help="显式补回缺失文件，绝不覆盖或修改数据库")
    args = parser.parse_args(argv)
    if args.apply and not args.source:
        parser.error("--apply requires at least one --source")
    for source in args.source:
        if not source.is_dir():
            parser.error(f"source directory does not exist: {source}")
    try:
        report = audit(args.database, args.artifact_root, args.source, args.apply)
    except (OSError, sqlite3.Error) as exc:
        parser.exit(2, f"产物核对失败，未修改数据库：{exc}\n")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if any(k not in {"ok", "restored"} for k in report["counts"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
