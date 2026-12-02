"""文件职责：代码仓库确定性静态骨架扫描器（0 Token 生成 repo-map.json）与架构导读引用校验器。"""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re
from typing import Any

IGNORE_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    ".next",
    ".nuxt",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".vitest",
    "coverage",
    "artifacts",
    "logs",
    "runtime",
    ".tmp",
}

LANGUAGE_BY_EXT = {
    ".py": "Python",
    ".ts": "TypeScript",
    ".tsx": "TypeScript (React)",
    ".js": "JavaScript",
    ".jsx": "JavaScript (React)",
    ".go": "Go",
    ".rs": "Rust",
    ".java": "Java",
    ".kt": "Kotlin",
    ".cpp": "C++",
    ".c": "C",
    ".cs": "C#",
    ".rb": "Ruby",
    ".php": "PHP",
    ".vue": "Vue",
    ".sql": "SQL",
    ".sh": "Shell",
    ".md": "Markdown",
    ".json": "JSON",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".toml": "TOML",
}

ENTRYPOINT_NAMES = {
    "main.py",
    "app.py",
    "server.py",
    "wsgi.py",
    "asgi.py",
    "manage.py",
    "cli.py",
    "__main__.py",
    "index.ts",
    "index.tsx",
    "main.ts",
    "main.tsx",
    "app.tsx",
    "app.ts",
    "index.js",
    "server.js",
    "main.go",
    "main.rs",
}

ROUTE_MARKERS = ("route", "router", "api", "endpoint", "controller", "views", "pages")
MODEL_MARKERS = ("model", "schema", "store", "db", "sqlite", "repository", "service", "agent", "graph", "template")
DEP_FILES = ("pyproject.toml", "requirements.txt", "package.json", "go.mod", "Cargo.toml", "pom.xml")
NOISE_FILENAMES = {"__init__.py", "conftest.py", "setup.py"}


def _is_noise_code_file(name: str, rel: str) -> bool:
    ln = name.lower()
    lr = rel.lower()
    if ln in NOISE_FILENAMES:
        return True
    if ln.endswith((".d.ts", ".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx")):
        return True
    if ln.startswith("test_") or ln.endswith("_test.py"):
        return True
    if "/test/" in lr or lr.startswith("tests/") or "/__tests__/" in lr:
        return True
    return False


def _extract_file_summary(text: str, ext: str) -> str:
    """零模型提取单文件首行职责注释（如 Python 模块 docstring 或 TS/JS 顶部注释）。"""
    if not text:
        return ""
    head = text[:1600].lstrip("\ufeff \t\r\n")
    if ext == ".py":
        m = re.match(r'^(?:[rRuU]{0,2})(?:"""(.*?)"""|\'\'\'(.*?)\'\'\')', head, re.S)
        if m:
            raw = (m.group(1) or m.group(2) or "").strip().splitlines()[0].strip()
            raw = re.sub(r"^(?:文件职责|模块职责|职责)[：:]\s*", "", raw)
            return " ".join(raw.split())[:72]
        for line in head.splitlines()[:6]:
            s = line.strip()
            if s.startswith("#") and not s.startswith("#!"):
                cleaned = s.lstrip("#").strip()
                if len(cleaned) >= 4:
                    return cleaned[:72]
    elif ext in {".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".java"}:
        m = re.match(r"^/\*\*?(.*?)\*/", head, re.S)
        if m:
            for ln in m.group(1).splitlines():
                cleaned = ln.strip().lstrip("*").strip()
                if len(cleaned) >= 4:
                    return cleaned[:72]
        for line in head.splitlines()[:5]:
            s = line.strip()
            if s.startswith("//"):
                cleaned = s.lstrip("/").strip()
                if len(cleaned) >= 4 and not cleaned.startswith(("@ts-", "eslint")):
                    return cleaned[:72]
    elif ext == ".md":
        for line in head.splitlines()[:10]:
            s = line.strip()
            if s.startswith("#"):
                return s.lstrip("#").strip()[:72]
    return ""


def _extract_readme_summary(path: Path) -> str:
    """提取 README 中第一段有效项目简介，避免目录/徽章噪音。"""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""
    buf: list[str] = []
    in_code = False
    for raw in text.splitlines():
        s = raw.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not s:
            if buf:
                break
            continue
        if s.startswith(("#", "![", "[![", "<img", "<div", "<p", "---", "===", "|", ">")):
            continue
        buf.append(s)
        if len(" ".join(buf)) >= 200:
            break
    return " ".join(" ".join(buf).split())[:220]


def _extract_readme_headings(path: Path) -> list[str]:
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    headings: list[str] = []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("#"):
            headings.append(s.lstrip("#").strip()[:100])
            if len(headings) >= 20:
                break
    return headings


def _extract_dependencies(root: Path) -> tuple[str, list[str]]:
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        text = pyproject.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r"dependencies\s*=\s*\[(.*?)\]", text, re.S)
        deps = re.findall(r'"([^"]+)"', m.group(1)) if m else []
        return "pyproject.toml", deps[:40]
    req = root / "requirements.txt"
    if req.is_file():
        deps = [
            ln.strip()
            for ln in req.read_text(encoding="utf-8", errors="ignore").splitlines()
            if ln.strip() and not ln.strip().startswith(("#", "-"))
        ]
        return "requirements.txt", deps[:40]
    pkg = root / "package.json"
    if pkg.is_file():
        try:
            data = json.loads(pkg.read_text(encoding="utf-8", errors="ignore"))
        except ValueError:
            data = {}
        deps = []
        if isinstance(data, dict):
            for k in ("dependencies", "devDependencies"):
                if isinstance(data.get(k), dict):
                    deps.extend(str(name) for name in data[k].keys())
        return "package.json", deps[:40]
    return "", []


def scan_repository_directory(root: Path, *, max_files: int = 800) -> dict[str, Any]:
    """对本地代码仓库目录执行确定性 0-Token 静态骨架扫描，产出结构化 repo-map.json 数据。"""
    root = Path(root).resolve()
    if not root.is_dir():
        return {"root": str(root), "exists": False, "files": [], "total_files": 0}

    lang_counts: Counter[str] = Counter()
    top_dirs: Counter[str] = Counter()
    entrypoints: list[str] = []
    route_files: list[str] = []
    core_files: list[str] = []
    dep_files: list[str] = []
    readme_files: list[dict[str, Any]] = []
    file_index: list[dict[str, Any]] = []
    tree_lines: list[str] = []

    visited = 0
    for path in sorted(root.rglob("*")):
        rel_parts = path.relative_to(root).parts
        if any(part in IGNORE_DIRS or (part.startswith(".") and part not in {".env.example"}) for part in rel_parts):
            continue
        if path.is_symlink():
            continue
        rel = "/".join(rel_parts)
        if len(rel_parts) <= 3 and len(tree_lines) < 120:
            indent = "  " * (len(rel_parts) - 1)
            suffix = "/" if path.is_dir() else ""
            tree_lines.append(f"{indent}{rel_parts[-1]}{suffix}")
        if not path.is_file():
            continue
        visited += 1
        if visited > max_files:
            break

        ext = path.suffix.lower()
        lang = LANGUAGE_BY_EXT.get(ext, ext or "other")
        lang_counts[lang] += 1
        if len(rel_parts) > 1:
            top_dirs[rel_parts[0]] += 1
        size = path.stat().st_size
        line_count = 0
        summary = ""
        if size <= 512 * 1024 and ext not in {".png", ".jpg", ".jpeg", ".webp", ".pdf", ".zip", ".db", ".sqlite3", ".ico"}:
            try:
                content = path.read_text(encoding="utf-8", errors="ignore")
                line_count = len(content.splitlines())
                summary = _extract_file_summary(content, ext)
            except OSError:
                line_count = 0

        file_index.append({"path": rel, "bytes": size, "lines": line_count, "lang": lang, "summary": summary})
        lower_name = path.name.lower()
        lower_rel = rel.lower()
        is_noise = _is_noise_code_file(path.name, rel)

        if lower_name in ENTRYPOINT_NAMES and not is_noise and len(entrypoints) < 20:
            entrypoints.append(rel)
        if path.name in DEP_FILES:
            dep_files.append(rel)
        if lower_name.startswith("readme") and len(readme_files) < 5:
            readme_files.append({
                "path": rel,
                "headings": _extract_readme_headings(path),
                "summary": _extract_readme_summary(path),
            })
        if not is_noise and any(m in lower_rel for m in ROUTE_MARKERS) and ext in {".py", ".ts", ".tsx", ".js", ".jsx", ".go"}:
            if len(route_files) < 30:
                route_files.append(rel)
        if not is_noise and any(m in lower_rel for m in MODEL_MARKERS) and ext in {".py", ".ts", ".tsx", ".js", ".go"}:
            if len(core_files) < 40:
                core_files.append(rel)

    dep_source, deps = _extract_dependencies(root)
    return {
        "schema_version": 1,
        "exists": True,
        "total_files": len(file_index),
        "truncated": visited > max_files,
        "languages": dict(lang_counts.most_common(12)),
        "top_directories": dict(top_dirs.most_common(15)),
        "directory_tree": tree_lines,
        "entrypoints": entrypoints,
        "route_files": route_files,
        "core_files": core_files,
        "dependency_files": dep_files,
        "dependency_source": dep_source,
        "dependencies": deps,
        "readmes": readme_files,
        "files": file_index,
    }


# 沙箱内运行的独立 0-Token 静态扫描脚本（与本地 scan_repository_directory 保持同构输出）
SANDBOX_REPO_MAPPER_SCRIPT = r"""import json, re, sys
from collections import Counter
from pathlib import Path

root = Path(sys.argv[1]).resolve()
IGNORE = {".git",".hg",".svn",".venv","venv","__pycache__","node_modules","dist","build",".next",".pytest_cache",".mypy_cache",".ruff_cache",".vitest","coverage","artifacts","logs","runtime",".tmp"}
LANGS = {".py":"Python",".ts":"TypeScript",".tsx":"TypeScript (React)",".js":"JavaScript",".jsx":"JavaScript (React)",".go":"Go",".rs":"Rust",".java":"Java",".md":"Markdown",".json":"JSON",".toml":"TOML",".yaml":"YAML",".yml":"YAML",".sh":"Shell"}
ENTRIES = {"main.py","app.py","server.py","manage.py","cli.py","__main__.py","index.ts","index.tsx","main.ts","main.tsx","app.tsx","app.ts","index.js","server.js","main.go","main.rs"}
ROUTES = ("route","router","api","endpoint","controller","views","pages")
MODELS = ("model","schema","store","db","sqlite","service","agent","graph","template")
DEPS = ("pyproject.toml","requirements.txt","package.json","go.mod","Cargo.toml")
NOISE = {"__init__.py","conftest.py","setup.py"}

def is_noise(name, rel):
    ln, lr = name.lower(), rel.lower()
    return ln in NOISE or ln.endswith((".d.ts",".test.ts",".test.tsx",".spec.ts",".spec.tsx","_test.py")) or ln.startswith("test_") or "/test/" in lr or lr.startswith("tests/") or "/__tests__/" in lr

def extract_summary(text, ext):
    head = (text or "")[:1600].lstrip("\ufeff \t\r\n")
    if ext == ".py":
        m = re.match(r"^(?:[rRuU]{0,2})(?:\x22{3}(.*?)\x22{3}|\x27{3}(.*?)\x27{3})", head, re.S)
        if m:
            raw = (m.group(1) or m.group(2) or "").strip().splitlines()[0].strip()
            return " ".join(re.sub(r"^(?:文件职责|模块职责|职责)[：:]\s*", "", raw).split())[:72]
    elif ext in {".ts",".tsx",".js",".jsx",".go",".rs",".java"}:
        m = re.match(r"^/\*\*?(.*?)\*/", head, re.S)
        if m:
            for ln in m.group(1).splitlines():
                c = ln.strip().lstrip("*").strip()
                if len(c) >= 4:
                    return c[:72]
    elif ext == ".md":
        for ln in head.splitlines()[:10]:
            s = ln.strip()
            if s.startswith("#"):
                return s.lstrip("#").strip()[:72]
    return ""

def extract_readme_summary(text):
    buf, in_code = [], False
    for raw in (text or "").splitlines():
        s = raw.strip()
        if s.startswith("```"):
            in_code = not in_code; continue
        if in_code or not s:
            if buf: break
            continue
        if s.startswith(("#","![","[![","<img","<div","<p","---","===","|",">")):
            continue
        buf.append(s)
        if len(" ".join(buf)) >= 200: break
    return " ".join(" ".join(buf).split())[:220]

lang_counts, top_dirs = Counter(), Counter()
entrypoints, route_files, core_files, dep_files, readmes, files, tree = [], [], [], [], [], [], []
visited = 0
for p in sorted(root.rglob("*")):
    parts = p.relative_to(root).parts
    if any(x in IGNORE or (x.startswith(".") and x != ".env.example") for x in parts):
        continue
    if p.is_symlink():
        continue
    rel = "/".join(parts)
    if len(parts) <= 3 and len(tree) < 120:
        tree.append("  " * (len(parts) - 1) + parts[-1] + ("/" if p.is_dir() else ""))
    if not p.is_file():
        continue
    visited += 1
    if visited > 800:
        break
    ext = p.suffix.lower()
    lang = LANGS.get(ext, ext or "other")
    lang_counts[lang] += 1
    if len(parts) > 1:
        top_dirs[parts[0]] += 1
    sz = p.stat().st_size
    lines, summary, txt = 0, "", ""
    if sz <= 512 * 1024 and ext not in {".png",".jpg",".jpeg",".webp",".pdf",".zip",".db",".sqlite3",".ico"}:
        try:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            lines = len(txt.splitlines())
            summary = extract_summary(txt, ext)
        except OSError:
            pass
    files.append({"path": rel, "bytes": sz, "lines": lines, "lang": lang, "summary": summary})
    ln, lr = p.name.lower(), rel.lower()
    noisy = is_noise(p.name, rel)
    if ln in ENTRIES and not noisy and len(entrypoints) < 20:
        entrypoints.append(rel)
    if p.name in DEPS:
        dep_files.append(rel)
    if ln.startswith("readme") and len(readmes) < 5:
        hs = [l.strip().lstrip("#").strip()[:100] for l in txt.splitlines() if l.strip().startswith("#")][:20]
        readmes.append({"path": rel, "headings": hs, "summary": extract_readme_summary(txt)})
    if not noisy and any(m in lr for m in ROUTES) and ext in {".py",".ts",".tsx",".js",".jsx",".go"} and len(route_files) < 30:
        route_files.append(rel)
    if not noisy and any(m in lr for m in MODELS) and ext in {".py",".ts",".tsx",".js",".go"} and len(core_files) < 40:
        core_files.append(rel)

dep_src, deps = "", []
if (root / "pyproject.toml").is_file():
    dep_src = "pyproject.toml"
    t = (root / "pyproject.toml").read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"dependencies\s*=\s*\[(.*?)\]", t, re.S)
    deps = re.findall(r'"([^"]+)"', m.group(1))[:40] if m else []
elif (root / "requirements.txt").is_file():
    dep_src = "requirements.txt"
    deps = [l.strip() for l in (root / "requirements.txt").read_text(encoding="utf-8", errors="ignore").splitlines() if l.strip() and not l.strip().startswith(("#","-"))][:40]
elif (root / "package.json").is_file():
    dep_src = "package.json"
    try:
        d = json.loads((root / "package.json").read_text(encoding="utf-8", errors="ignore"))
        for k in ("dependencies","devDependencies"):
            if isinstance(d.get(k), dict):
                deps.extend(list(d[k].keys()))
        deps = deps[:40]
    except Exception:
        pass

payload = {
    "schema_version": 1, "exists": True, "total_files": len(files), "truncated": visited > 800,
    "languages": dict(lang_counts.most_common(12)), "top_directories": dict(top_dirs.most_common(15)),
    "directory_tree": tree, "entrypoints": entrypoints, "route_files": route_files, "core_files": core_files,
    "dependency_files": dep_files, "dependency_source": dep_src, "dependencies": deps, "readmes": readmes, "files": files,
}
if len(sys.argv) >= 3 and sys.argv[2]:
    Path(sys.argv[2]).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"written": sys.argv[2], "total_files": len(files)}, ensure_ascii=False))
else:
    print(json.dumps(payload, ensure_ascii=False))
"""


_CITATION_RE = re.compile(
    r"`([A-Za-z0-9_.\-/]+\.(?:py|ts|tsx|js|jsx|md|json|toml|yaml|yml|sh|go|rs|java|sql|css|html))(?::L?(\d+)(?:-L?(\d+))?)?`"
)


def verify_wiki_citations(markdown: str, repo_map: dict[str, Any]) -> dict[str, Any]:
    """确定性校验 repo-wiki.md 中全部反引号代码路径与行号是否真实存在于 repo-map.json 中。"""
    file_lines: dict[str, int] = {}
    for item in repo_map.get("files") or []:
        if isinstance(item, dict) and item.get("path"):
            p = str(item["path"]).replace("\\", "/").lstrip("./")
            file_lines[p] = int(item.get("lines") or 0)

    seen: set[str] = set()
    valid: list[dict[str, Any]] = []
    invalid: list[dict[str, Any]] = []

    for m in _CITATION_RE.finditer(markdown or ""):
        raw = m.group(0)
        if raw in seen:
            continue
        seen.add(raw)
        rel = m.group(1).replace("\\", "/").lstrip("./")
        start_s, end_s = m.group(2), m.group(3)
        if rel not in file_lines:
            # 容忍仅写文件名且唯一命中
            suffix_matches = [k for k in file_lines if k.endswith("/" + rel) or k == rel]
            if len(suffix_matches) == 1:
                rel = suffix_matches[0]
            else:
                invalid.append({"citation": raw, "path": rel, "reason": "文件在仓库骨架中不存在"})
                continue
        total_lines = file_lines[rel]
        if start_s:
            start_no = int(start_s)
            end_no = int(end_s) if end_s else start_no
            if start_no < 1 or end_no < start_no or (total_lines > 0 and start_no > total_lines):
                invalid.append({
                    "citation": raw,
                    "path": rel,
                    "reason": f"行号范围越界（文件总行数={total_lines}）",
                })
                continue
        valid.append({"citation": raw, "path": rel})

    return {
        "total_checked": len(valid) + len(invalid),
        "valid_count": len(valid),
        "invalid_count": len(invalid),
        "passed": len(invalid) == 0,
        "valid": valid,
        "invalid": invalid,
    }
