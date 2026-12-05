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


_SUBPROJECT_PRIORITY = ("backend", "server", "api", "app", "src", "python", "frontend", "frontend-src", "web", "client", "ui")


def _parse_pyproject_deps(text: str) -> list[str]:
    """解析 pyproject.toml 中的依赖清单，兼容含方括号可选扩展如 uvicorn[standard]。"""
    try:
        import tomllib
        data = tomllib.loads(text)
        out: list[str] = []
        if isinstance(data, dict):
            proj = data.get("project")
            if isinstance(proj, dict) and isinstance(proj.get("dependencies"), list):
                out.extend(str(item).strip() for item in proj["dependencies"] if isinstance(item, str) and item.strip())
            poetry = (data.get("tool") or {}).get("poetry") if isinstance(data.get("tool"), dict) else None
            if not out and isinstance(poetry, dict) and isinstance(poetry.get("dependencies"), dict):
                out.extend(str(k).strip() for k in poetry["dependencies"].keys() if str(k).lower() != "python")
        if out:
            return out
    except Exception:  # noqa: BLE001
        pass
    clean_lines = []
    for raw_line in text.splitlines():
        in_q = ""
        chars = []
        for ch in raw_line:
            if in_q:
                chars.append(ch)
                if ch == in_q:
                    in_q = ""
            else:
                if ch in ('"', "'"):
                    in_q = ch
                    chars.append(ch)
                elif ch == "#":
                    break
                else:
                    chars.append(ch)
        clean_lines.append("".join(chars))
    m = re.search(r'dependencies\s*=\s*\[((?:[^\]"\']|"[^"]*"|\'[^\']*\')*)\]', "\n".join(clean_lines), re.S)
    return re.findall(r'["\']([^"\']+)["\']', m.group(1)) if m else []


def _extract_deps_in_dir(target: Path, prefix: str = "") -> tuple[list[str], list[str]]:
    sources: list[str] = []
    deps: list[str] = []
    pyproject = target / "pyproject.toml"
    if pyproject.is_file():
        text = pyproject.read_text(encoding="utf-8", errors="ignore")
        found = _parse_pyproject_deps(text)
        sources.append(f"{prefix}pyproject.toml")
        deps.extend(found)
    req = target / "requirements.txt"
    if req.is_file():
        found = [
            ln.strip()
            for ln in req.read_text(encoding="utf-8", errors="ignore").splitlines()
            if ln.strip() and not ln.strip().startswith(("#", "-"))
        ]
        sources.append(f"{prefix}requirements.txt")
        deps.extend(found)
    pkg = target / "package.json"
    if pkg.is_file():
        try:
            data = json.loads(pkg.read_text(encoding="utf-8", errors="ignore"))
        except ValueError:
            data = {}
        if isinstance(data, dict):
            found = []
            for k in ("dependencies", "devDependencies"):
                if isinstance(data.get(k), dict):
                    found.extend(str(name) for name in data[k].keys())
            sources.append(f"{prefix}package.json")
            deps.extend(found)
    return sources, deps


def _extract_dependencies(root: Path) -> tuple[str, list[str]]:
    all_sources: list[str] = []
    all_deps: list[str] = []
    seen_deps: set[str] = set()

    def _absorb(srcs: list[str], items: list[str]) -> None:
        for s in srcs:
            if s not in all_sources:
                all_sources.append(s)
        for d in items:
            if d and d not in seen_deps:
                seen_deps.add(d)
                all_deps.append(d)

    root_srcs, root_deps = _extract_deps_in_dir(root, "")
    _absorb(root_srcs, root_deps)

    # 兼容前后端分离 / Monorepo：自动探测一级子目录中的依赖清单
    candidates: list[Path] = []
    seen_dirs: set[str] = set()
    for name in _SUBPROJECT_PRIORITY:
        sub = root / name
        if sub.is_dir() and name not in seen_dirs:
            seen_dirs.add(name)
            candidates.append(sub)
    try:
        for child in sorted(root.iterdir()):
            if child.is_dir() and child.name not in seen_dirs and child.name not in IGNORE_DIRS and not child.name.startswith("."):
                seen_dirs.add(child.name)
                candidates.append(child)
    except OSError:
        pass
    for sub in candidates:
        sub_srcs, sub_deps = _extract_deps_in_dir(sub, f"{sub.name}/")
        _absorb(sub_srcs, sub_deps)

    if not all_sources:
        return "", []
    return ", ".join(all_sources[:3]), all_deps[:40]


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

def scan_deps_dir(target, prefix=""):
    srcs, out = [], []
    if (target / "pyproject.toml").is_file():
        t = (target / "pyproject.toml").read_text(encoding="utf-8", errors="ignore")
        srcs.append(prefix + "pyproject.toml")
        parsed_d = []
        try:
            import tomllib
            data = tomllib.loads(t)
            proj = data.get("project") if isinstance(data, dict) else None
            if isinstance(proj, dict) and isinstance(proj.get("dependencies"), list):
                parsed_d = [str(x).strip() for x in proj["dependencies"] if isinstance(x, str) and x.strip()]
        except Exception:
            parsed_d = []
        if not parsed_d:
            cl = []
            for rl in t.splitlines():
                iq, oc = "", []
                for c in rl:
                    if iq:
                        oc.append(c)
                        if c == iq: iq = ""
                    elif c in ('"', "'"):
                        iq = c; oc.append(c)
                    elif c == "#":
                        break
                    else:
                        oc.append(c)
                cl.append("".join(oc))
            m = re.search(r'dependencies\s*=\s*\[((?:[^\]"\x27]|"[^"]*"|\x27[^\x27]*\x27)*)\]', "\n".join(cl), re.S)
            parsed_d = re.findall(r'["\x27]([^"\x27]+)["\x27]', m.group(1)) if m else []
        out.extend(parsed_d)
    if (target / "requirements.txt").is_file():
        srcs.append(prefix + "requirements.txt")
        out.extend([l.strip() for l in (target / "requirements.txt").read_text(encoding="utf-8", errors="ignore").splitlines() if l.strip() and not l.strip().startswith(("#","-"))])
    if (target / "package.json").is_file():
        try:
            d = json.loads((target / "package.json").read_text(encoding="utf-8", errors="ignore"))
            if isinstance(d, dict):
                srcs.append(prefix + "package.json")
                for k in ("dependencies","devDependencies"):
                    if isinstance(d.get(k), dict):
                        out.extend(list(d[k].keys()))
        except Exception:
            pass
    return srcs, out

dep_srcs, deps, seen_d = [], [], set()
def absorb(ss, dd):
    for s in ss:
        if s not in dep_srcs: dep_srcs.append(s)
    for d in dd:
        if d and d not in seen_d: seen_d.add(d); deps.append(d)

absorb(*scan_deps_dir(root, ""))
prio = ("backend","server","api","app","src","python","frontend","frontend-src","web","client","ui")
cands, seen_c = [], set()
for nm in prio:
    p = root / nm
    if p.is_dir() and nm not in seen_c: seen_c.add(nm); cands.append(p)
try:
    for ch in sorted(root.iterdir()):
        if ch.is_dir() and ch.name not in seen_c and ch.name not in IGNORE and not ch.name.startswith("."):
            seen_c.add(ch.name); cands.append(ch)
except Exception:
    pass
for sub in cands:
    absorb(*scan_deps_dir(sub, sub.name + "/"))
dep_src, deps = ", ".join(dep_srcs[:3]), deps[:40]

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

# BoxPilot 自身流程产物与占位示例路径不计入“仓库缺失文件”误报
_INTERNAL_ARTIFACT_NAMES = frozenset({
    "repo-map.json",
    "repo-wiki.md",
    "wiki-citations.json",
    "check-report.md",
    "check-report.json",
    "test.log",
    "install.log",
    "clone.log",
    "smoke-check.json",
    "article.md",
    "report.md",
    "summary.json",
    "compare.md",
    "digest.md",
})
_PLACEHOLDER_PATH_RE = re.compile(r"(?:^|/|_|-)(?:xxx|example|sample|custom|your|foo|bar|placeholder)(?:_|-|\.)", re.I)
_NEW_FILE_HINT_RE = re.compile(r"^\s*[（(]?\s*(?:新建|新增|示例|待创建|new)\b", re.I)


def _is_ignored_build_path(rel: str) -> bool:
    parts = [p.lower() for p in rel.split("/") if p]
    return any(p in {"dist", "build", ".next", ".nuxt", "node_modules", ".venv"} for p in parts[:-1])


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
    text = markdown or ""

    for m in _CITATION_RE.finditer(text):
        raw = m.group(0)
        if raw in seen:
            continue
        seen.add(raw)
        rel = m.group(1).replace("\\", "/").lstrip("./")
        base_name = rel.rsplit("/", 1)[-1].lower()
        start_s, end_s = m.group(2), m.group(3)

        # 跳过 BoxPilot 内部产物名、构建输出目录、占位符示例及紧跟“（新建）”标注的扩展建议路径
        if base_name in _INTERNAL_ARTIFACT_NAMES or _is_ignored_build_path(rel):
            continue
        if _PLACEHOLDER_PATH_RE.search(rel):
            continue
        trailing = text[m.end() : m.end() + 18]
        if _NEW_FILE_HINT_RE.match(trailing):
            continue

        matched_paths: list[str]
        if rel in file_lines:
            matched_paths = [rel]
        else:
            matched_paths = [k for k in file_lines if k.endswith("/" + rel) or k == rel]
            if not matched_paths:
                invalid.append({"citation": raw, "path": rel, "reason": "文件在仓库骨架中不存在"})
                continue

        if start_s:
            start_no = int(start_s)
            end_no = int(end_s) if end_s else start_no
            if start_no < 1 or end_no < start_no:
                invalid.append({
                    "citation": raw,
                    "path": matched_paths[0],
                    "reason": f"行号范围非法（L{start_no}-L{end_no}）",
                })
                continue
            ok_path = next(
                (p for p in matched_paths if file_lines[p] == 0 or start_no <= file_lines[p]),
                None,
            )
            if ok_path is None:
                max_lines = max(file_lines[p] for p in matched_paths)
                invalid.append({
                    "citation": raw,
                    "path": matched_paths[0],
                    "reason": f"行号范围越界（文件总行数={max_lines}）",
                })
                continue
            valid.append({"citation": raw, "path": ok_path})
        else:
            valid.append({"citation": raw, "path": matched_paths[0]})

    return {
        "total_checked": len(valid) + len(invalid),
        "valid_count": len(valid),
        "invalid_count": len(invalid),
        "passed": len(invalid) == 0,
        "valid": valid,
        "invalid": invalid,
    }
