"""文件职责：可信代码仓库体检模板。

模板限定 HTTPS 且主机在白名单内的仓库，只执行预设的 Python 或 Node 测试命令。
克隆失败属于任务执行失败；测试命令返回非零属于有效检查结果，会写入报告但不使任务失败。
"""

from __future__ import annotations

from backend.reporting import parse_test_output, table

import hashlib
import json
import re
import shlex
import tempfile
import time
import urllib.parse
from pathlib import Path

import httpx

from backend.agent.graphs.repo_wiki_graph import _deterministic_fallback_wiki, run_repo_wiki_graph
from backend.config import settings
from backend.llm import llm_client
from backend.logging_config import get_logger
from backend.repo_knowledge import RepositoryKnowledge
from backend.repo_mapper import SANDBOX_REPO_MAPPER_SCRIPT, verify_wiki_citations
from backend.sandbox_client import SandboxAdapter
from backend.templates.base import StepDefinition, StepExecutionError, StepOutcome, TaskContext
from backend.validation import ValidationFailure, validate_git_url

log = get_logger("repo_check")


# 把 git 的英文报错归并成“发生了什么 + 可以怎么办”，原始输出保留在技术详情里。
_CLONE_ERROR_RULES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (
        ("could not resolve host", "resolving timed out", "failed to connect", "connection refused",
         "connection timed out", "operation timed out", "network is unreachable"),
        "REPO_UNREACHABLE",
        "无法连接代码托管网站。请检查本机网络或代理设置后再试；需要现场演示时，可以先用离线示例 demo://python。",
    ),
    (
        ("repository not found", "not found"),
        "REPO_NOT_FOUND",
        "仓库不存在，或者当前没有访问权限。请确认地址拼写；私有仓库需要换成公开地址后再试。",
    ),
    (
        ("authentication failed", "could not read username", "terminal prompts disabled"),
        "REPO_AUTH_REQUIRED",
        "该仓库需要登录后才能访问。当前版本只支持公开仓库，请换成公开地址。",
    ),
    (
        ("gnutls", "tls connection", "ssl", "certificate", "openssl"),
        "REPO_TLS_FAILED",
        "无法与代码托管网站建立安全连接，可能是网络代理或证书拦截。请检查代理设置后再试；演示时可使用离线示例 demo://python。",
    ),
    (
        ("restricted command policy",),
        "SANDBOX_POLICY_BLOCKED",
        "克隆命令触发了沙箱受限命令策略（非网络或代理故障），请检查沙箱命令模板配置。",
    ),
    (
        ("early eof", "rpc failed", "remote end hung up", "unexpected disconnect"),
        "REPO_TRANSFER_FAILED",
        "代码下载中途断开。网络不稳定时已自动重试；可以稍后再试，或改用体积更小的仓库。",
    ),
)


def classify_clone_failure(raw_message: str) -> tuple[str, str]:
    """根据 git 原始输出返回错误码和面向用户的说明。"""
    text = (raw_message or "").lower()
    for needles, code, message in _CLONE_ERROR_RULES:
        if any(needle in text for needle in needles):
            return code, message
    return "CLONE_FAILED", "代码下载失败，已自动重试仍未成功。请稍后再试，或改用离线示例 demo://python 演示流程。"


# 测试命令因缺依赖直接退出时，结论应是“跑不起来”，不能算“测试未通过”。
_DEPENDENCY_ERROR_MARKERS = ("modulenotfounderror", "no module named", "importerror")

# GB 级重型 AI / GPU / 深度学习依赖：在 2C4G 轻量沙箱中现场下载解压极易超时或 OOM。
# 仅收录会拉取数百 MB~GB 级二进制/CUDA 轮子的包；纯 Python 轻量包（如 spacy、裸 transformers/diffusers/unstructured）不误杀。
_HEAVY_ML_PACKAGES = frozenset({
    "torch", "torchvision", "torchaudio", "tensorflow", "tensorflow-gpu",
    "docling", "vllm", "paddlepaddle", "paddlepaddle-gpu",
    "easyocr", "onnxruntime-gpu", "deepspeed", "bitsandbytes",
    "flash-attn", "triton", "cupy", "jax", "jaxlib", "mxnet", "detectron2",
    "mmdet", "mmcv", "sentence-transformers",
})
_HEAVY_ML_EXTRAS: dict[str, frozenset[str]] = {
    "transformers": frozenset({"torch", "tf", "tf-cpu", "flax", "deepspeed", "accelerate", "all"}),
    "diffusers": frozenset({"torch", "flax", "all"}),
    "unstructured": frozenset({"local-inference", "all-docs", "pdf", "paddleocr"}),
}
_HEAVY_ML_PREFIXES = ("nvidia-", "cuda-", "cudnn-", "cupy-")
_EXTRA_MARKER_RE = re.compile(r"\bextra\s*==", re.I)


def _extract_dep_pkg_and_extras(raw: str) -> tuple[str, set[str], bool]:
    """解析单条 PEP 508 依赖声明，返回 (标准化包名, extras 集合, 是否为可选 extra 条件依赖)。"""
    text = str(raw or "").strip()
    if not text or text.startswith("#") or text.startswith("-"):
        return "", set(), False
    spec, sep, marker = text.partition(";")
    is_optional_extra = bool(sep and _EXTRA_MARKER_RE.search(marker))
    spec = spec.strip()
    if not spec:
        return "", set(), is_optional_extra
    pkg = re.split(r"[\s\[=<>!~@]", spec, maxsplit=1)[0].strip().lower().replace("_", "-")
    extras: set[str] = set()
    m_ext = re.search(r"\[([^\]]+)\]", spec)
    if m_ext:
        for item in m_ext.group(1).split(","):
            norm = item.strip().lower().replace("_", "-")
            if norm:
                extras.add(norm)
    return pkg, extras, is_optional_extra


def _is_heavy_ml_dep(pkg: str, extras: set[str]) -> bool:
    if not pkg:
        return False
    if pkg in _HEAVY_ML_PACKAGES or pkg.startswith(_HEAVY_ML_PREFIXES):
        return True
    heavy_exts = _HEAVY_ML_EXTRAS.get(pkg)
    if heavy_exts and (extras & heavy_exts):
        return True
    return False


def detect_heavy_ml_deps(dependencies: list[str] | tuple[str, ...]) -> list[str]:
    """从依赖声明中识别会导致 2C4G 轻量沙箱超时的重型 AI/GPU 依赖包名（忽略可选 extra 条件项）。"""
    found: list[str] = []
    seen: set[str] = set()
    for raw in dependencies or ():
        pkg, extras, is_optional_extra = _extract_dep_pkg_and_extras(raw)
        if not pkg or is_optional_extra or pkg in seen:
            continue
        if _is_heavy_ml_dep(pkg, extras):
            seen.add(pkg)
            found.append(pkg)
    return found


def partition_heavy_ml_deps(dependencies: list[str] | tuple[str, ...]) -> tuple[list[str], list[str]]:
    """将依赖列表拆分为 (重型 AI/GPU 包名列表, 其余可安全安装的轻量依赖声明列表)。"""
    heavy: list[str] = []
    heavy_seen: set[str] = set()
    light: list[str] = []
    for raw in dependencies or ():
        text = str(raw or "").strip()
        pkg, extras, is_optional_extra = _extract_dep_pkg_and_extras(text)
        if not pkg:
            continue
        if not is_optional_extra and _is_heavy_ml_dep(pkg, extras):
            if pkg not in heavy_seen:
                heavy_seen.add(pkg)
                heavy.append(pkg)
        else:
            light.append(text)
    return heavy, light


# 在沙箱内解析仓库声明：依赖清单和 requires-python，统一输出一行 JSON。
_REPO_INSPECTOR = r"""import json
import os
import re
import sys
from pathlib import Path

root = Path(sys.argv[1])
as_lines = len(sys.argv) > 2 and sys.argv[2] == "--lines"
skip_deps_raw = os.environ.get("BOXPILOT_SKIP_DEPS", "")
skip_deps = {
    x.strip().lower().replace("_", "-")
    for x in re.split(r"[\s,]+", skip_deps_raw)
    if x.strip()
}
requires_python = ""
dependencies = []
python_dependencies = []
python_deps_locked = False
sources = []
name = ""
description = ""
scripts = {}

IGNORED = {".git", "node_modules", ".venv", "venv", "dist", "build", "__pycache__", "docs", ".github"}
PRIO = ("backend", "server", "api", "app", "src", "python", "frontend", "frontend-src", "web", "client", "ui")

def _dep_pkg_name(raw_spec: str) -> str:
    spec = str(raw_spec or "").strip().split(";", 1)[0].strip()
    if not spec or spec.startswith("#") or spec.startswith("-"):
        return ""
    return re.split(r"[\s\[=<>!~@]", spec, maxsplit=1)[0].strip().lower().replace("_", "-")

def scan_dir(target: Path, prefix: str):
    global requires_python, name, description, python_deps_locked
    req = target / "requirements.txt"
    pyp = target / "pyproject.toml"
    pkg = target / "package.json"
    found_py = []
    if req.is_file():
        sources.append(prefix + "requirements.txt")
        for line in req.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and not line.startswith("-"):
                found_py.append(line)
    elif pyp.is_file():
        sources.append(prefix + "pyproject.toml")
        text = pyp.read_text(encoding="utf-8", errors="ignore")
        parsed_ok = False
        try:
            import tomllib
            data = tomllib.loads(text)
            proj = data.get("project") if isinstance(data, dict) else None
            if isinstance(proj, dict):
                if not requires_python and proj.get("requires-python"):
                    requires_python = str(proj.get("requires-python")).strip()
                # 仅以根目录清单作为整体仓库名称，避免子目录包名（如 frontend-web）覆盖整个仓库名
                if not prefix and not name and proj.get("name"):
                    name = str(proj.get("name")).strip()
                if not prefix and not description and proj.get("description"):
                    description = str(proj.get("description")).strip()
                raw_deps = proj.get("dependencies")
                if isinstance(raw_deps, list):
                    for item in raw_deps:
                        if isinstance(item, str) and item.strip():
                            found_py.append(item.strip())
                # 同步纳入测试/开发依赖组（如 pytest、httpx 等），避免仅装运行依赖跑不起测试
                opt = proj.get("optional-dependencies")
                if isinstance(opt, dict):
                    for grp in ("dev", "test", "tests"):
                        if isinstance(opt.get(grp), list):
                            for item in opt[grp]:
                                if isinstance(item, str) and item.strip():
                                    found_py.append(item.strip())
                dep_groups = data.get("dependency-groups")
                if isinstance(dep_groups, dict):
                    for grp in ("dev", "test", "tests"):
                        if isinstance(dep_groups.get(grp), list):
                            for item in dep_groups[grp]:
                                if isinstance(item, str) and item.strip():
                                    found_py.append(item.strip())
                parsed_ok = True
            tool_poetry = (data.get("tool") or {}).get("poetry") if isinstance(data, dict) else None
            if not parsed_ok and isinstance(tool_poetry, dict):
                if not name and tool_poetry.get("name"):
                    name = str(tool_poetry.get("name")).strip()
                if not description and tool_poetry.get("description"):
                    description = str(tool_poetry.get("description")).strip()
                pdeps = tool_poetry.get("dependencies")
                if isinstance(pdeps, dict):
                    for k, v in pdeps.items():
                        if str(k).lower() == "python":
                            if not requires_python and isinstance(v, str):
                                requires_python = v.strip()
                        else:
                            found_py.append(str(k).strip())
                parsed_ok = True
        except Exception:
            parsed_ok = False
        if not parsed_ok:
            if not requires_python:
                m = re.search(r'requires-python\s*=\s*"([^"]+)"', text)
                if m:
                    requires_python = m.group(1)
            if not name:
                m = re.search(r'^\s*name\s*=\s*"([^"]+)"', text, re.M)
                if m:
                    name = m.group(1)
            if not description:
                m = re.search(r'^\s*description\s*=\s*"([^"]*)"', text, re.M)
                if m:
                    description = m.group(1)
            # 剥离非引号内的 # 行内注释，避免注释中的方括号或引号截断 dependencies 列表
            stripped_lines = []
            for raw_line in text.splitlines():
                in_q = ""
                out_chars = []
                for ch in raw_line:
                    if in_q:
                        out_chars.append(ch)
                        if ch == in_q:
                            in_q = ""
                    else:
                        if ch in ('"', "'"):
                            in_q = ch
                            out_chars.append(ch)
                        elif ch == "#":
                            break
                        else:
                            out_chars.append(ch)
                stripped_lines.append("".join(out_chars))
            clean_text = "\n".join(stripped_lines)
            # 括号安全匹配：支持 "uvicorn[standard]>=0.30" 中的方括号，不在引号内的 ] 处截断
            m = re.search(r'dependencies\s*=\s*\[((?:[^\]"\']|"[^"]*"|\'[^\']*\')*)\]', clean_text, re.S)
            if m:
                found_py.extend(re.findall(r'["\']([^"\']+)["\']', m.group(1)))
    if found_py:
        dependencies.extend(found_py)
        # 仅锁定主目标 Python 目录的依赖清单，避免示例/评测等无关子目录触发重型依赖误报
        if not python_deps_locked:
            python_dependencies.extend(found_py)
            python_deps_locked = True
    if not as_lines and pkg.is_file():
        try:
            payload = json.loads(pkg.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, ValueError):
            payload = {}
        if isinstance(payload, dict):
            sources.append(prefix + "package.json")
            if not prefix and not name:
                name = str(payload.get("name") or "")
            if not prefix and not description:
                description = str(payload.get("description") or "")
            for key in ("dependencies", "devDependencies"):
                value = payload.get(key)
                if isinstance(value, dict):
                    dependencies.extend(str(item) for item in value)
            value = payload.get("scripts")
            if isinstance(value, dict) and not scripts:
                scripts.update({str(key): str(item) for key, item in value.items()})

scan_dir(root, "")
# 若根目录缺少清单（或前后端分离架构），继续向下扫描一级常见子目录
if not dependencies or not as_lines:
    cands = []
    seen = set()
    for nm in PRIO:
        sub = root / nm
        if sub.is_dir() and nm not in seen:
            seen.add(nm)
            cands.append(sub)
    try:
        for ch in sorted(root.iterdir()):
            if ch.is_dir() and ch.name not in seen and ch.name not in IGNORED and not ch.name.startswith("."):
                seen.add(ch.name)
                cands.append(ch)
    except OSError:
        pass
    for sub in cands:
        if as_lines and dependencies:
            break
        scan_dir(sub, sub.name + "/")

deduped = list(dict.fromkeys(dependencies))
py_deduped = list(dict.fromkeys(python_dependencies))
if as_lines:
    out_lines = [
        item for item in deduped
        if not (skip_deps and _dep_pkg_name(item) in skip_deps)
    ]
    print("\n".join(out_lines))
else:
    print(json.dumps({
        "requires_python": requires_python,
        "source": ", ".join(dict.fromkeys(sources))[:120],
        "name": name,
        "description": description,
        "dependencies": deduped[:60],
        "python_dependencies": py_deduped[:60],
        "scripts": scripts,
    }))
"""


# 沙箱内确定性静态与冒烟体检脚本：即使仓库无测试代码，也在隔离沙箱内完成
# Python 语法编译校验、第三方导入探测、package.json 合法性、安全风险与工程规范检查。
_SANDBOX_SMOKE_SCRIPT = r"""import ast
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

repo_root = Path(sys.argv[1])
out_file = Path(sys.argv[2])
venv_ready = len(sys.argv) > 3 and sys.argv[3] == "1"
skip_mods_raw = sys.argv[4] if len(sys.argv) > 4 else ""
skip_mods = set()
for _item in re.split(r"[\s,]+", skip_mods_raw):
    _norm = _item.strip().lower().replace("-", "_")
    if _norm:
        skip_mods.add(_norm)
        skip_mods.add(_norm.split("_", 1)[0])

IGNORED_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__",
    "dist", "build", ".next", ".nuxt", ".pytest_cache", ".mypy_cache",
    ".ruff_cache", ".tox", "coverage", "htmlcov", ".idea", ".vscode",
}
STDLIB = set(getattr(sys, "stdlib_module_names", set())) | {
    "sys", "os", "re", "json", "math", "time", "datetime", "pathlib", "typing",
    "collections", "itertools", "functools", "subprocess", "shutil", "tempfile",
    "unittest", "logging", "asyncio", "urllib", "http", "email", "hashlib",
    "base64", "uuid", "dataclasses", "enum", "abc", "io", "csv", "sqlite3",
    "argparse", "inspect", "importlib", "threading", "multiprocessing", "socket",
    "ssl", "secrets", "random", "string", "copy", "pickle", "struct", "glob",
    "fnmatch", "warnings", "traceback", "contextlib", "decimal", "fractions",
    "statistics", "operator", "heapq", "bisect", "array", "queue", "weakref",
    "types", "signal", "errno", "ctypes", "platform", "shlex", "textwrap",
    "difflib", "pprint", "zlib", "gzip", "zipfile", "tarfile", "html", "xml",
    "configparser", "tomllib", "venv", "site", "pkgutil", "runpy", "ast",
}
SECRET_PATTERNS = (
    ("疑似 API Key", re.compile(r"(?:api[_-]?key|token|secret)\s*[:=]\s*['\x22](?:sk-[A-Za-z0-9_\-]{20,}|ghp_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z\-_]{30,})['\x22]", re.I)),
    ("疑似 OpenAI/Sk 密钥", re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_\-]{24,}\b")),
    ("疑似 GitHub Token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{24,}\b")),
    ("疑似 AWS Access Key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("疑似私钥明文", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
)
PLACEHOLDER_HINTS = ("example", "placeholder", "your_", "your-", "changeme", "dummy", "fake", "xxxx", "****", "test_key", "sample")
DANGER_RE = re.compile(r"\b(eval\s*\(|exec\s*\(|shell\s*=\s*True)\b")

python_files = []
json_errors = []
package_scripts = {}
committed_env_files = []
secret_risks = []
danger_hotspots = []
local_roots = set()

has_readme = False
has_gitignore = False
has_lockfile = False
has_env_example = False
has_tests_dir = False
LOCK_NAMES = {"uv.lock", "poetry.lock", "pdm.lock", "Pipfile.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}

if not repo_root.is_dir():
    out_file.write_text(json.dumps({"available": False}, ensure_ascii=False), encoding="utf-8")
    sys.exit(0)

# 收集本地顶层包名，避免将项目内部模块误判为缺失第三方依赖
for entry in repo_root.iterdir():
    name = entry.name
    low = name.lower()
    if low.startswith("readme"):
        has_readme = True
    if name == ".gitignore":
        has_gitignore = True
    if name in LOCK_NAMES:
        has_lockfile = True
    if low in {".env.example", ".env.sample", ".env.template"}:
        has_env_example = True
    if entry.is_dir() and low in {"tests", "test", "__tests__", "spec"}:
        has_tests_dir = True
    if entry.is_dir() and name not in IGNORED_DIRS and not name.startswith("."):
        local_roots.add(name)
        for sub in entry.iterdir():
            if sub.name in LOCK_NAMES:
                has_lockfile = True
            if sub.name.lower() in {".env.example", ".env.sample", ".env.template"}:
                has_env_example = True
            if sub.is_dir() and sub.name.lower() in {"tests", "test", "__tests__", "spec"}:
                has_tests_dir = True
            if sub.is_dir() and sub.name not in IGNORED_DIRS and not sub.name.startswith("."):
                local_roots.add(sub.name)
            elif sub.is_file() and sub.suffix == ".py":
                local_roots.add(sub.stem)
    elif entry.is_file() and entry.suffix == ".py":
        local_roots.add(entry.stem)

scanned_text_files = 0
for dirpath, dirnames, filenames in os.walk(repo_root):
    dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".git"))
    cur = Path(dirpath)
    rel_dir = cur.relative_to(repo_root)
    depth = len(rel_dir.parts)
    for fn in sorted(filenames):
        fpath = cur / fn
        rel = str(fpath.relative_to(repo_root)).replace("\\", "/")
        low_fn = fn.lower()
        if fn == ".env":
            committed_env_files.append(rel)
        if fn in LOCK_NAMES:
            has_lockfile = True
        if fn == "package.json" and depth <= 2:
            try:
                pkg = json.loads(fpath.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(pkg, dict) and isinstance(pkg.get("scripts"), dict):
                    prefix = (str(rel_dir).replace("\\", "/") + ":") if depth > 0 else ""
                    for sk, sv in pkg["scripts"].items():
                        if len(package_scripts) < 12:
                            package_scripts[f"{prefix}{sk}"] = str(sv)[:80]
            except Exception as exc:
                json_errors.append(f"{rel}: {str(exc)[:120]}")
        if fn.endswith(".py") and len(python_files) < 400:
            python_files.append((fpath, rel))
        # 轻量敏感信息扫描（仅限源码与配置，单文件 < 128KB，最多 300 个文件）
        if scanned_text_files < 300 and fpath.suffix.lower() in {".py", ".ts", ".tsx", ".js", ".jsx", ".vue", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg"}:
            low_rel = rel.lower()
            is_test = low_rel.startswith("tests/") or "/tests/" in low_rel or "/test/" in low_rel or low_fn.startswith("test_")
            try:
                if fpath.stat().st_size <= 131072:
                    scanned_text_files += 1
                    txt = fpath.read_text(encoding="utf-8", errors="ignore")
                    if not is_test and len(secret_risks) < 8:
                        for ln_no, line in enumerate(txt.splitlines()[:400], 1):
                            low_line = line.lower()
                            if any(h in low_line for h in PLACEHOLDER_HINTS):
                                continue
                            for label, pat in SECRET_PATTERNS:
                                if pat.search(line):
                                    secret_risks.append(f"{rel}:L{ln_no} ({label})")
                                    break
                            if len(secret_risks) >= 8:
                                break
                    if not is_test and fn.endswith(".py") and len(danger_hotspots) < 6:
                        for ln_no, line in enumerate(txt.splitlines()[:400], 1):
                            s = line.strip()
                            if s.startswith("#"):
                                continue
                            m = DANGER_RE.search(line)
                            if m:
                                danger_hotspots.append(f"{rel}:L{ln_no} ({m.group(1).strip()})")
                                if len(danger_hotspots) >= 6:
                                    break
            except OSError:
                pass

def _is_type_checking_guard(test_node):
    if isinstance(test_node, ast.Name) and test_node.id == "TYPE_CHECKING":
        return True
    if isinstance(test_node, ast.Attribute) and test_node.attr == "TYPE_CHECKING":
        return True
    return False

def _collect_top_level_imports(stmts):
    # 仅收集模块顶层（非函数内、非 try/except 保护块、非 TYPE_CHECKING 分支）的必需导入，
    # 避免把延迟导入或独立沙箱环境依赖（如 playwright）误报为缺失包。
    mods = []
    for node in stmts:
        if isinstance(node, ast.Import):
            for alias in node.names:
                m = (alias.name or "").split(".")[0]
                if m:
                    mods.append(m)
        elif isinstance(node, ast.ImportFrom):
            if getattr(node, "level", 0) == 0 and node.module:
                m = node.module.split(".")[0]
                if m:
                    mods.append(m)
        elif isinstance(node, ast.If):
            if not _is_type_checking_guard(node.test):
                mods.extend(_collect_top_level_imports(node.body))
            mods.extend(_collect_top_level_imports(node.orelse))
    return mods

syntax_errors = []
third_party_imports = []
seen_imports = set()
for fpath, rel in python_files:
    low_rel = rel.lower()
    is_test = low_rel.startswith("tests/") or "/tests/" in low_rel or "/test/" in low_rel or fpath.name.startswith("test_")
    try:
        src = fpath.read_text(encoding="utf-8-sig", errors="ignore")
        tree = ast.parse(src, filename=rel)
    except SyntaxError as exc:
        if len(syntax_errors) < 10:
            syntax_errors.append(f"{rel}:L{exc.lineno or 0} {exc.msg}")
        continue
    except Exception:
        continue
    if is_test:
        continue
    for mod_name in _collect_top_level_imports(getattr(tree, "body", [])):
        norm_mod = mod_name.lower()
        if (
            mod_name
            and mod_name not in STDLIB
            and mod_name not in local_roots
            and norm_mod not in skip_mods
            and mod_name not in seen_imports
        ):
            seen_imports.add(mod_name)
            third_party_imports.append(mod_name)

missing_imports = []
checked_imports = third_party_imports[:35]
for mod in checked_imports:
    try:
        if importlib.util.find_spec(mod) is None:
            missing_imports.append(mod)
    except Exception:
        pass

if syntax_errors or json_errors:
    smoke_status = "failed"
elif secret_risks or committed_env_files or (venv_ready and missing_imports):
    smoke_status = "warn"
else:
    smoke_status = "passed"

result = {
    "available": True,
    "status": smoke_status,
    "python_files_checked": len(python_files),
    "syntax_errors": syntax_errors,
    "json_errors": json_errors,
    "imports_checked": len(checked_imports),
    "missing_imports": missing_imports[:12],
    "venv_verified": venv_ready,
    "package_scripts": package_scripts,
    "committed_env_files": committed_env_files[:5],
    "secret_risks": secret_risks,
    "danger_hotspots": danger_hotspots,
    "engineering": {
        "has_readme": has_readme,
        "has_gitignore": has_gitignore,
        "has_lockfile": has_lockfile,
        "has_env_example": has_env_example,
        "has_tests_dir": has_tests_dir,
    },
}
out_file.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
"""


# 沙箱内安装依赖：先建独立虚拟环境，再装依赖；每一步都写 install-result.json。
# 退出码约定：0 成功，10 仓库没有声明依赖，11 版本不满足，12 解析失败，
# 13 网络失败，14 超时，15 其他失败。脚本被强杀时文件里仍留有 running 状态。
_INSTALL_SCRIPT = r"""#!/bin/sh
set -u
python_spec="$1"
repo_dir="$2"

result_file=install-result.json
log_file=install.log
: > "$log_file"
printf '%s\n' '{"status":"running"}' > "$result_file"

fail() {
    code="$1"
    message="$2"
    printf '{"status":"error","code":%s,"message":"%s"}\n' "$code" "$message" > "$result_file"
    printf '%s\n' "$message" >> "$log_file"
    exit "$code"
}

if ! command -v uv >/dev/null 2>&1; then
    fail 15 "uv is not available in the sandbox"
fi

# 优先使用内置 tomllib 的 Python 3.11+ 解析 pyproject.toml（含 dependency-groups/optional-dependencies）
inspector_py="python"
for cand_py in python3.13 python3.12 python3.11 python3 python; do
    if command -v "$cand_py" >/dev/null 2>&1; then
        inspector_py="$cand_py"
        break
    fi
done

if ! "$inspector_py" read_repo.py "$repo_dir" --lines > deps.txt 2>>"$log_file"; then
    fail 12 "unable to read dependency declarations"
fi

if ! grep -q '[^[:space:]]' deps.txt 2>/dev/null; then
    if ! uv venv -q --python "$python_spec" .venv >>"$log_file" 2>&1; then
        fail 11 "unable to create a virtual environment with Python $python_spec"
    fi
    printf '%s\n' '{"status":"no_deps"}' > "$result_file"
    exit 10
fi

# 复用沙箱持久化依赖环境缓存：相同 Python 版本与依赖清单直接秒级复用 .venv，避免重复下载安装
cache_root="${BOXPILOT_ENV_CACHE:-/home/gem/boxpilot-env-cache}"
use_cache=0
cache_venv=""
if mkdir -p "$cache_root" 2>/dev/null && [ -w "$cache_root" ]; then
    env_key=$( (printf '%s\n' "$python_spec"; LC_ALL=C sort deps.txt) | sha256sum | awk '{print substr($1,1,20)}' )
    cache_venv="$cache_root/py-${python_spec}-${env_key}"
    if [ -f "$cache_venv/.ready" ] && [ -x "$cache_venv/bin/python" ]; then
        rm -rf .venv
        ln -sfn "$cache_venv" .venv
        version=$(.venv/bin/python -c 'import sys;print("%d.%d.%d"%sys.version_info[:3])' 2>/dev/null || echo unknown)
        printf '{"status":"ok","python":"%s","cached":true}\n' "$version" > "$result_file"
        exit 0
    fi
    use_cache=1
fi

target_venv=".venv"
if [ "$use_cache" -eq 1 ]; then
    target_venv="${cache_venv}.tmp.$$"
    rm -rf "$target_venv"
fi

if ! uv venv -q --python "$python_spec" "$target_venv" >>"$log_file" 2>&1; then
    rm -rf "$target_venv"
    fail 11 "unable to create a virtual environment with Python $python_spec"
fi

# 逐源 Fallback 顺序安装：避免 UV_EXTRA_INDEX_URL 强查单个异常镜像导致整体失败，
# 同时绝不传入 uv 不支持的 --prefer-binary 参数，完整日志写入 install.log 便于排查。
indices="${BOXPILOT_PYPI_INDICES:-}"
if [ -z "$indices" ]; then
    if [ -n "${UV_INDEX_URL:-}" ]; then
        indices="${UV_INDEX_URL} https://pypi.org/simple/"
    else
        indices="https://pypi.org/simple/"
    fi
fi

install_with_fallback() {
    mode="$1"
    for idx in $indices; do
        printf '[BoxPilot] uv pip install (%s) via %s\n' "$mode" "$idx" >>"$log_file"
        if [ "$mode" = "with-pytest" ]; then
            if env -u UV_INDEX_URL -u UV_DEFAULT_INDEX -u UV_EXTRA_INDEX_URL \
                uv pip install --index-url "$idx" --python "$target_venv/bin/python" -r deps.txt pytest >>"$log_file" 2>&1; then
                return 0
            fi
        else
            if env -u UV_INDEX_URL -u UV_DEFAULT_INDEX -u UV_EXTRA_INDEX_URL \
                uv pip install --index-url "$idx" --python "$target_venv/bin/python" -r deps.txt >>"$log_file" 2>&1; then
                return 0
            fi
        fi
        printf '[BoxPilot] index %s failed (%s), trying next fallback...\n' "$idx" "$mode" >>"$log_file"
    done
    return 1
}

if ! install_with_fallback "with-pytest"; then
    if ! install_with_fallback "deps-only"; then
        rm -rf "$target_venv"
        if grep -Eqi 'could not find a version|no matching distribution|unsatisfiable|because there are no versions' "$log_file"; then
            fail 11 "no compatible distribution for the selected Python version"
        fi
        if grep -Eqi 'ssl|tls|handshake|eof|connection|connect|timed out|network|temporary failure|request failed|dns|resolve' "$log_file"; then
            fail 13 "network error while downloading dependencies"
        fi
        fail 15 "dependency installation failed"
    fi
fi

if [ "$use_cache" -eq 1 ]; then
    touch "$target_venv/.ready"
    if [ ! -d "$cache_venv" ] && mv "$target_venv" "$cache_venv" 2>/dev/null; then
        rm -rf .venv
        ln -sfn "$cache_venv" .venv
    else
        rm -rf .venv
        mv "$target_venv" .venv
    fi
fi

version=$(.venv/bin/python -c 'import sys;print("%d.%d.%d"%sys.version_info[:3])' 2>/dev/null || echo unknown)
printf '{"status":"ok","python":"%s","cached":false}\n' "$version" > "$result_file"
exit 0
"""


# 解释器优先级：优先高版本，但只使用沙箱里已经存在的，绝不触发下载。
_PYTHON_PREFERENCE = ("3.13", "3.12", "3.11", "3.10")


def _version_tuple(value: str) -> tuple[int, ...]:
    """把 3.12.1 这类版本号转成可比较的整数元组。"""
    parts: list[int] = []
    for item in (value or "").split("."):
        digits = "".join(ch for ch in item if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _satisfies(version: str, spec: str) -> bool:
    """判断版本是否满足 requires-python；无法识别的约束按“不拦截”处理。"""
    current = _version_tuple(version)
    if not current or not (spec or "").strip():
        return True
    for clause in spec.split(","):
        clause = clause.strip()
        if not clause:
            continue
        match = re.match(r"(>=|<=|==|~=|!=|>|<)\s*(\d+(?:\.\d+)*)\*?", clause)
        if not match:
            continue
        operator, raw = match.group(1), match.group(2)
        target = _version_tuple(raw)
        width = max(len(current), len(target))
        left = current + (0,) * (width - len(current))
        right = target + (0,) * (width - len(target))
        if operator == ">=" and left < right:
            return False
        if operator == ">" and left <= right:
            return False
        if operator == "<=" and left > right:
            return False
        if operator == "<" and left >= right:
            return False
        if operator == "!=" and left == right:
            return False
        if operator == "==" and current[: len(target)] != target:
            return False
        if operator == "~=":
            bound = target[:1] if len(target) == 1 else target[:2]
            upper = (bound[0] + 1,) if len(bound) == 1 else (bound[0], bound[1] + 1)
            padded_upper = upper + (0,) * (width - len(upper))
            if left < right or left[: len(upper)] >= padded_upper[: len(upper)]:
                return False
    return True



def missing_dependency(output: str) -> bool:
    """判断测试输出是否属于依赖缺失导致的导入失败。"""
    text = (output or "").lower()
    return any(marker in text for marker in _DEPENDENCY_ERROR_MARKERS)


class RepoCheckTemplate:
    """克隆可信仓库、识别技术栈并运行固定测试命令。"""

    name = "REPO_CHECK"

    def __init__(
        self,
        sandbox: SandboxAdapter,
        trusted_hosts: set[str] | None = None,
        timeout_s: int | None = None,
        llm=None,
        fast_llm=None,
    ) -> None:
        self.sandbox = sandbox
        self.trusted_hosts = trusted_hosts or settings.trusted_git_hosts()
        self.timeout_s = timeout_s or settings.REPO_TEST_TIMEOUT_SECONDS
        self.llm = llm if llm is not None else llm_client
        self.fast_llm = fast_llm if fast_llm is not None else self.llm
        self.steps = (
            StepDefinition("校验仓库地址", self._validate_repository),
            # 缓存秒级复用 + 强制 IPv4 Tarball/Git 双通道 + 宿主机中转兜底。
            StepDefinition("获取仓库代码", self._clone_repository, timeout_seconds=180),
            StepDefinition("识别项目类型", self._detect_toolchain),
            # 只装依赖、不跑测试；超时上限比安装本身略宽，留给上传脚本和收尾。
            StepDefinition(
                "准备测试环境",
                self._prepare_environment,
                timeout_seconds=settings.REPO_INSTALL_TIMEOUT_SECONDS + 30,
            ),
            StepDefinition("运行项目测试", self._run_repository_tests, timeout_seconds=self.timeout_s + 30),
            StepDefinition("生成检查报告", self._write_check_report),
            StepDefinition("生成架构导读", self._write_repo_wiki, timeout_seconds=240),
        )

    def _validate_repository(self, context: TaskContext) -> StepOutcome:
        """只接受白名单主机上的公开 HTTPS 仓库。"""
        repo_url = str(context.params.get("repo_url", "")).strip()
        if repo_url == "demo://python" and settings.ENABLE_DEMO_TASKS:
            context.state.update(repo_url=repo_url, demo_repo=True)
            return StepOutcome(output="已选择内置的离线 Python 示例仓库")
        try:
            validate_git_url(repo_url, self.trusted_hosts)
        except ValidationFailure as exc:
            raise StepExecutionError("VALIDATION_ERROR", str(exc)) from exc
        context.state.update(repo_url=repo_url, demo_repo=False)
        return StepOutcome(output=f"可信仓库地址校验通过：{repo_url}")

    @staticmethod
    def _github_tarball_url(repo_url: str) -> str:
        """为 github.com 仓库构造 codeload Tarball 加速地址（仅在 git clone 卡顿或失败时作为快速兜底）。"""
        parsed = urllib.parse.urlparse(repo_url)
        if (parsed.hostname or "").lower() != "github.com":
            return ""
        parts = [p for p in parsed.path.strip("/").split("/") if p]
        if len(parts) < 2:
            return ""
        owner = parts[0]
        repo = parts[1][:-4] if parts[1].endswith(".git") else parts[1]
        if not owner or not repo:
            return ""
        return f"https://codeload.github.com/{owner}/{repo}/tar.gz/HEAD"

    def _download_tarball_via_host(self, context: TaskContext, tarball_url: str, cache_dir: str) -> tuple[bool, str]:
        """宿主机加速中转（仅真实沙箱）：支持镜像/直连多源下载 GitHub Tarball 并经本地回环上传至沙箱解压，彻底免疫容器 DNS/代理抖动。"""
        if not tarball_url or not isinstance(self.sandbox, SandboxAdapter):
            return False, ""
        max_bytes = 80 * 1024 * 1024
        tmp_path: Path | None = None
        mirror_prefix = (getattr(settings, "REPO_GITHUB_MIRROR_PREFIX", "") or "").strip().rstrip("/")
        candidates = [tarball_url]
        if mirror_prefix:
            candidates.insert(0, f"{mirror_prefix}/{tarball_url}")
        try:
            downloaded = 0
            last_err = ""
            with httpx.Client(follow_redirects=True, timeout=httpx.Timeout(35.0, connect=8.0)) as client:
                for cand in candidates:
                    if tmp_path is not None:
                        try:
                            tmp_path.unlink(missing_ok=True)
                        except OSError:
                            pass
                        tmp_path = None
                    downloaded = 0
                    try:
                        with tempfile.NamedTemporaryFile(prefix="boxpilot-repo-", suffix=".tar.gz", delete=False) as tf:
                            tmp_path = Path(tf.name)
                            with client.stream("GET", cand, headers={"User-Agent": "BoxPilot/3.3"}) as resp:
                                resp.raise_for_status()
                                for chunk in resp.iter_bytes(chunk_size=65536):
                                    if not chunk:
                                        continue
                                    downloaded += len(chunk)
                                    if downloaded > max_bytes:
                                        return False, "repository tarball exceeds 80MB safety limit"
                                    tf.write(chunk)
                        if downloaded > 0:
                            break
                    except Exception as exc:  # noqa: BLE001
                        last_err = f"{type(exc).__name__}: {str(exc)[:180]}"
                        continue
            if downloaded <= 0 or tmp_path is None:
                return False, last_err or "empty tarball downloaded on host"
            up = self.sandbox.upload_file(context.task_id, tmp_path, "_host_repo.tar.gz")
            if not up.get("success"):
                return False, str((up.get("error") or {}).get("message") or "upload failed")
            extract_script = (
                'cache="$1"; '
                'mkdir -p tar-host && tar -xzf _host_repo.tar.gz --strip-components=1 -C tar-host '
                '&& test -n "$(ls -A tar-host 2>/dev/null)" '
                '&& mv tar-host repo && test -d repo '
                '&& (if [ ! -d "$cache" ]; then mkdir -p "$(dirname "$cache")" '
                '&& cp -a repo "$cache.tmp.$$" && mv "$cache.tmp.$$" "$cache"; fi >/dev/null 2>&1 || true)'
            )
            ext = self.sandbox.exec_shell(
                f"sh -c {shlex.quote(extract_script)} _ {shlex.quote(cache_dir)}",
                task_id=context.task_id,
                timeout_s=45,
            )
            if ext.get("success"):
                return True, f"downloaded {downloaded} bytes via host"
            return False, str((ext.get("error") or {}).get("message") or "extract failed")
        except Exception as exc:  # noqa: BLE001
            return False, f"{type(exc).__name__}: {str(exc)[:240]}"
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass

    def _clone_repository(self, context: TaskContext) -> StepOutcome:
        """获取仓库代码：优先命中沙箱 2 小时缓存；GitHub 优先走 IPv4 压缩包加速通道，失败自动切换 git clone、宿主机中转与历史缓存兜底。"""
        repo_url = context.state["repo_url"]
        if context.state.get("demo_repo"):
            return self._prepare_demo_repository(context)

        attempts = max(1, settings.REPO_CLONE_ATTEMPTS)
        attempt_timeout = max(75, min(self.timeout_s, max(settings.REPO_CLONE_TIMEOUT_SECONDS, 75)))
        cache_key = hashlib.sha256(repo_url.encode("utf-8")).hexdigest()[:16]
        # 按 2 小时时间分片隔离缓存目录，避免命令中使用受限策略禁止的 rm
        cache_bucket = int(time.time() // 7200)
        cache_root = f"{settings.SANDBOX_WORK_ROOT.rstrip('/')}/.repo-cache"
        cache_dir = f"{cache_root}/{cache_key}-{cache_bucket}"
        mirror_prefix = (getattr(settings, "REPO_GITHUB_MIRROR_PREFIX", "") or "").strip()
        clone_url = (
            f"{mirror_prefix.rstrip('/')}/{repo_url}"
            if (mirror_prefix and "github.com" in repo_url.lower())
            else repo_url
        )
        tarball_url = self._github_tarball_url(repo_url)
        prefer_tarball = bool(tarball_url) and not bool(mirror_prefix)
        last_message = ""

        # 公共子命令片段（curl 强制 IPv4 + 重试规避 Docker DNS 超时；git 保留充足传输窗口防止大仓库被中途砍断）
        save_cache_fn = (
            'save_cache() { '
            'if [ ! -d "$cache" ] && [ -d repo ]; then '
            'mkdir -p "$(dirname "$cache")" && '
            'cp -a repo "$cache.tmp.$$" && mv "$cache.tmp.$$" "$cache"; '
            'fi >/dev/null 2>&1 || true; }; '
        )
        timeout_fn = (
            'run_to() { '
            'secs="$1"; shift; '
            'if command -v timeout >/dev/null 2>&1; then timeout -k 5 "$secs" "$@"; else "$@"; fi; '
            '}; '
        )
        tarball_fn = (
            'fetch_tarball() { '
            '[ -n "$tarball" ] && command -v curl >/dev/null 2>&1 && command -v tar >/dev/null 2>&1 || return 1; '
            'mkdir -p "$tar_target"; '
            'if curl -4 -fsSL --retry 1 --retry-delay 1 --connect-timeout 8 --max-time 25 --speed-time 10 --speed-limit 2048 "$tarball" '
            '| tar -xz --strip-components=1 -C "$tar_target" 2>/dev/null; then '
            'if [ -n "$(ls -A "$tar_target" 2>/dev/null)" ]; then '
            'mv "$tar_target" repo && test -d repo && save_cache && echo BOXPILOT_CLONE_TARBALL_OK && return 0; '
            'fi; fi; return 1; }; '
        )
        git_fn = (
            'fetch_git() { '
            'run_to 35 git -c http.lowSpeedLimit=1024 -c http.lowSpeedTime=12 -c http.postBuffer=524288000 '
            'clone --depth 1 --single-branch --no-tags -- "$url" "$target" '
            '&& mv "$target" repo && test -d repo && save_cache && return 0; '
            'return $?; }; '
        )

        for attempt in range(1, attempts + 1):
            target = f"repo-{attempt}"
            tar_target = f"tar-{attempt}"
            if attempt == 1:
                primary_chain = (
                    'if fetch_tarball; then exit 0; fi; fetch_git || exit $?;'
                    if prefer_tarball
                    else 'if fetch_git; then exit 0; fi; if fetch_tarball; then exit 0; fi; exit 1;'
                )
                script = (
                    'cache="$1"; url="$2"; target="$3"; tarball="$4"; tar_target="$5"; '
                    f'{save_cache_fn}{timeout_fn}{tarball_fn}{git_fn}'
                    'if [ -d "$cache" ] && [ -n "$(ls -A "$cache" 2>/dev/null)" ] && [ ! -e repo ]; then '
                    'cp -a "$cache" repo && test -d repo && echo BOXPILOT_CLONE_CACHE_HIT && exit 0; fi; '
                    f'{primary_chain}'
                )
                command = (
                    "GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/false sh -c "
                    f"{shlex.quote(script)} _ {shlex.quote(cache_dir)} {shlex.quote(clone_url)} "
                    f"{shlex.quote(target)} {shlex.quote(tarball_url)} {shlex.quote(tar_target)}"
                )
            else:
                # 第 2 次及之后：反序互补尝试（git + IPv4 tarball），仍失败则降级复用沙箱中同一仓库的最近缓存快照
                fallback_chain = (
                    'if fetch_git; then exit 0; fi; if fetch_tarball; then exit 0; fi; '
                    if prefer_tarball
                    else 'if fetch_tarball; then exit 0; fi; if fetch_git; then exit 0; fi; '
                )
                script = (
                    'cache="$1"; url="$2"; target="$3"; tarball="$4"; tar_target="$5"; cache_root="$6"; cache_key="$7"; '
                    f'{save_cache_fn}{timeout_fn}{tarball_fn}{git_fn}'
                    f'{fallback_chain}'
                    'stale=$(ls -dt "$cache_root"/"$cache_key"-* 2>/dev/null | head -n 1); '
                    'if [ -n "$stale" ] && [ -d "$stale" ] && [ -n "$(ls -A "$stale" 2>/dev/null)" ] && [ ! -e repo ]; then '
                    'cp -a "$stale" repo && test -d repo && echo BOXPILOT_CLONE_STALE_CACHE_HIT && exit 0; fi; '
                    'exit 1'
                )
                command = (
                    "GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/bin/false sh -c "
                    f"{shlex.quote(script)} _ {shlex.quote(cache_dir)} {shlex.quote(clone_url)} "
                    f"{shlex.quote(target)} {shlex.quote(tarball_url)} {shlex.quote(tar_target)} "
                    f"{shlex.quote(cache_root)} {shlex.quote(cache_key)}"
                )

            result = self.sandbox.exec_shell(command, task_id=context.task_id, timeout_s=attempt_timeout)
            if result["success"]:
                out_text = result["data"]["output"] or ""
                context.state["clone_attempts"] = attempt
                context.state["clone_output"] = out_text
                if "BOXPILOT_CLONE_CACHE_HIT" in out_text:
                    return StepOutcome(output="仓库代码获取成功（命中沙箱本地缓存，秒级复用）")
                if "BOXPILOT_CLONE_STALE_CACHE_HIT" in out_text:
                    return StepOutcome(output="联网拉取波动，已降级复用沙箱内最近一次仓库缓存快照继续体检")
                if "BOXPILOT_CLONE_TARBALL_OK" in out_text:
                    return StepOutcome(output="仓库代码获取成功（GitHub 压缩包加速通道）")
                suffix = "" if attempt == 1 else f"（第 {attempt} 次尝试）"
                return StepOutcome(output=f"仓库代码获取成功{suffix}")
            last_message = result["error"]["message"] or "git clone failed"
            if result["error"].get("code") == "SANDBOX_UNAVAILABLE":
                raise StepExecutionError(
                    "SANDBOX_UNAVAILABLE",
                    f"执行沙箱不可用（请确认 Docker 与 boxpilot-sandbox 容器已启动）：{last_message}",
                    detail=last_message[-4000:],
                )
            # 第 1 次沙箱拉取失败后立即尝试宿主机加速中转，不必苦等沙箱第 2 轮重复超时
            if attempt == 1 and tarball_url and isinstance(self.sandbox, SandboxAdapter):
                host_ok, host_detail = self._download_tarball_via_host(context, tarball_url, cache_dir)
                if host_ok:
                    context.state["clone_attempts"] = attempt + 1
                    context.state["clone_output"] = host_detail
                    return StepOutcome(output="仓库代码获取成功（已自动切换宿主机加速通道传入沙箱）")
                if host_detail:
                    last_message = f"{last_message}\nhost tarball fallback failed: {host_detail}"
            if attempt < attempts:
                time.sleep(1)

        code, message = classify_clone_failure(last_message)
        # 失败也要留下可下载的说明，前端能直接看到原因、尝试次数和原始输出。
        failure_report = context.artifact_store.write_text(
            context.task_id,
            "clone-failure.json",
            json.dumps(
                {
                    "repo_url": repo_url,
                    "error_code": code,
                    "error_message": message,
                    "attempts": attempts,
                    "last_output": last_message[-2000:],
                    "suggestion": "检查网络或代理设置后点击重试；现场演示可改用 demo://python。",
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
        )
        raise StepExecutionError(code, message, detail=last_message[-4000:], artifacts=(failure_report,))

    def _prepare_demo_repository(self, context: TaskContext) -> StepOutcome:
        """上传 samples/repo_check_demo，并在沙箱内创建 Git 提交。"""
        sample_root = Path(__file__).resolve().parents[2] / "samples" / "repo_check_demo"
        if not sample_root.is_dir():
            raise StepExecutionError("FILE_NOT_FOUND", f"demo repository not found: {sample_root}")
        for source in sorted(path for path in sample_root.rglob("*") if path.is_file()):
            relative = source.relative_to(sample_root).as_posix()
            result = self.sandbox.upload_file(context.task_id, source, f"repo/{relative}")
            if not result["success"]:
                error = result["error"]
                raise StepExecutionError(error["code"], error["message"])
        command = (
            "git init -q repo && git -C repo config user.email boxpilot@example.local && "
            "git -C repo config user.name BoxPilot && git -C repo add . && "
            "git -C repo commit -q -m 'offline demo repository'"
        )
        result = self.sandbox.exec_shell(command, task_id=context.task_id, timeout_s=self.timeout_s)
        if not result["success"]:
            error = result["error"]
            raise StepExecutionError(error["code"], error["message"])
        context.state["clone_output"] = result["data"]["output"]
        context.state["clone_attempts"] = 0
        return StepOutcome(output="内置示例仓库准备完成")

    @staticmethod
    def _repo_target_dir(context: TaskContext) -> str:
        subdir = str(context.state.get("project_subdir") or "").strip("/")
        return f"repo/{subdir}" if subdir else "repo"

    @staticmethod
    def _venv_python_rel(context: TaskContext) -> str:
        subdir = str(context.state.get("project_subdir") or "").strip("/")
        return "../../.venv/bin/python" if subdir else "../.venv/bin/python"

    def _detect_toolchain(self, context: TaskContext) -> StepOutcome:
        """优先识别根目录 Python/Node 清单；若根目录无清单（如仅有 tests/fixtures），优先探测一级常见子目录。"""
        command = (
            "if test -f repo/boxpilot-unittest; then printf python-unittest; "
            "elif test -f repo/pyproject.toml || test -f repo/setup.py || "
            "test -f repo/pytest.ini || test -f repo/requirements.txt; then printf python; "
            "elif test -f repo/package.json; then printf node; "
            "else "
            "found=''; "
            "for d in backend server api app src python; do "
            "if test -d \"repo/$d\" && (test -f \"repo/$d/pyproject.toml\" || test -f \"repo/$d/requirements.txt\" || test -f \"repo/$d/pytest.ini\" || test -d \"repo/$d/tests\"); then "
            "found=\"python:$d\"; break; fi; "
            "done; "
            "if test -z \"$found\"; then "
            "for d in frontend frontend-src web client ui; do "
            "if test -f \"repo/$d/package.json\"; then found=\"node:$d\"; break; fi; "
            "done; fi; "
            "if test -z \"$found\"; then "
            "for p in repo/*; do "
            "if test -d \"$p\"; then bn=$(basename \"$p\"); "
            "if test -f \"$p/pyproject.toml\" || test -f \"$p/requirements.txt\" || test -d \"$p/tests\"; then found=\"python:$bn\"; break; "
            "elif test -f \"$p/package.json\"; then found=\"node:$bn\"; break; fi; "
            "fi; done; fi; "
            "if test -z \"$found\" && test -d repo/tests; then found='python'; fi; "
            "printf '%s' \"${found:-unknown}\"; "
            "fi"
        )
        result = self.sandbox.exec_shell(command, task_id=context.task_id, timeout_s=30)
        if not result["success"]:
            error = result["error"]
            raise StepExecutionError(error["code"], error["message"])
        raw_out = result["data"]["output"].strip()
        project_subdir = ""
        if ":" in raw_out:
            tc_part, sub_part = raw_out.split(":", 1)
            toolchain = tc_part.strip().lower()
            clean_sub = sub_part.strip().strip("/")
            if clean_sub and "/" not in clean_sub and clean_sub not in {".", ".."}:
                project_subdir = clean_sub
        else:
            toolchain = raw_out.lower()
        if toolchain not in {"python", "python-unittest", "node", "unknown"}:
            toolchain = "unknown"
            project_subdir = ""
        context.state["toolchain"] = toolchain
        context.state["project_subdir"] = project_subdir
        labels = {
            "python": "Python 测试项目",
            "python-unittest": "Python 标准库测试项目",
            "node": "Node.js 测试项目",
            "unknown": "未识别到支持的项目类型",
        }
        loc = f"（子目录 {project_subdir}/）" if project_subdir else ""
        return StepOutcome(output=f"项目类型：{labels[toolchain]}{loc}")

    def _has_python_module(self, task_id: str, module: str) -> bool:
        """探测沙箱解释器是否装了某个包，避免把“缺工具”误判成“测试失败”。"""
        result = self.sandbox.exec_shell(
            f'python -c "import {module}" >/dev/null 2>&1; echo $?',
            task_id=task_id,
            timeout_s=20,
            check_exit=False,
        )
        if not result["success"]:
            return False
        return result["data"]["output"].strip().endswith("0")

    def _probe_pythons(self, task_id: str) -> list[str]:
        """探测沙箱已有的解释器；uv python find 不会触发下载。"""
        command = (
            'for version in 3.13 3.12 3.11 3.10; do '
            'if uv python find "$version" >/dev/null 2>&1; then printf "%s\\n" "$version"; fi; '
            "done"
        )
        result = self.sandbox.exec_shell(command, task_id=task_id, timeout_s=30, check_exit=False)
        found: list[str] = []
        if result["success"]:
            for line in (result["data"].get("output") or "").splitlines():
                value = line.strip()
                if value and value not in found:
                    found.append(value)
        if found:
            return found
        # uv 不可用时退回系统 python，至少能报告一个可用版本。
        fallback = self.sandbox.exec_shell(
            "python -c \"import sys;print('%d.%d'%sys.version_info[:2])\"",
            task_id=task_id,
            timeout_s=15,
            check_exit=False,
        )
        if fallback["success"]:
            value = (fallback["data"].get("output") or "").strip()
            if value:
                return [value]
        return []

    def _inspect_repository(self, context: TaskContext) -> dict:
        """读取仓库声明的依赖清单和 requires-python。"""
        uploaded = self.sandbox.write_text_file(context.task_id, "read_repo.py", _REPO_INSPECTOR)
        if not uploaded["success"]:
            return {}
        result = self.sandbox.exec_shell(
            "sh -c 'for p in python3.13 python3.12 python3.11 python3 python; do "
            "if command -v \"$p\" >/dev/null 2>&1; then exec \"$p\" read_repo.py repo; fi; done'",
            task_id=context.task_id,
            timeout_s=30,
            check_exit=False,
        )
        if not result["success"] or "{" not in (result["data"].get("output") or ""):
            result = self.sandbox.exec_shell(
                "python read_repo.py repo",
                task_id=context.task_id,
                timeout_s=30,
                check_exit=False,
            )
        if not result["success"]:
            return {}
        for line in reversed((result["data"].get("output") or "").strip().splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict):
                return payload
        return {}

    @staticmethod
    def _choose_python(available: list[str], requires: str) -> tuple[str, bool, str]:
        """选一个满足仓库要求的已有解释器；不满足时明确报告，而不是硬跑。"""
        if not available:
            return "", False, "沙箱里没有可用的 Python 解释器"
        if not requires:
            return available[0], True, ""
        for version in available:
            if _satisfies(version, requires):
                return version, True, ""
        joined = "、".join(available)
        return available[0], False, f"仓库要求 Python {requires}，沙箱可用 {joined}"

    def _install_python(self, task_id: str, requires: str) -> tuple[bool, str]:
        """按仓库要求补装解释器；uv 默认走 GitHub，国内网络需要镜像。"""
        match = re.search(r"(\d+\.\d+)", requires or "")
        if not match:
            return False, ""
        spec = match.group(1)
        parts: list[str] = []
        if settings.UV_PYTHON_INSTALL_MIRROR:
            parts.append(
                f"UV_PYTHON_INSTALL_MIRROR={shlex.quote(settings.UV_PYTHON_INSTALL_MIRROR)}"
            )
        parts.append(f"uv python install {spec}")
        result = self.sandbox.exec_shell(
            " ".join(parts),
            task_id=task_id,
            timeout_s=settings.REPO_PYTHON_INSTALL_TIMEOUT_SECONDS,
            check_exit=False,
        )
        if not result["success"]:
            return False, ""
        data = result["data"]
        output = (data.get("output") or "").strip()
        return data.get("exit_code") == 0, output

    def _remember_project_info(self, context: TaskContext, info: dict) -> None:
        """把仓库声明的名称、说明和依赖留到状态里，供报告与问答使用。"""
        payload = info if isinstance(info, dict) else {}
        dependencies = payload.get("dependencies") or []
        if not isinstance(dependencies, (list, tuple)):
            dependencies = []
        names = [str(item).strip() for item in dependencies if str(item).strip()]
        scripts = payload.get("scripts")
        context.state.update(
            project_name=str(payload.get("name") or ""),
            project_description=str(payload.get("description") or ""),
            declared_dependency_names=names[:50],
            dependency_source=str(payload.get("source") or ""),
            dependency_scripts=scripts if isinstance(scripts, dict) else {},
        )

    def _prepare_environment(self, context: TaskContext) -> StepOutcome:
        """识别版本要求，按需用 uv 建虚拟环境并安装依赖。"""
        if context.state["toolchain"] == "node":
            info = self._inspect_repository(context)
            self._remember_project_info(context, info)
            dependencies = context.state.get("declared_dependency_names") or []
            context.state.update(
                declared_dependencies=len(dependencies),
                install_state="not_requested",
            )
            return StepOutcome(output="Node 项目在测试前用 npm 安装依赖")

        info = self._inspect_repository(context)
        self._remember_project_info(context, info)
        requires = str(info.get("requires_python") or "").strip()
        available = self._probe_pythons(context.task_id)
        chosen, ready, note = self._choose_python(available, requires)
        installed_python = False
        if not ready and requires and context.params.get("install_deps", True):
            # 镜像里没有所需版本时补装一次；国内网络下这一步通常只要几秒。
            installed_python, _ = self._install_python(context.task_id, requires)
            if installed_python:
                available = self._probe_pythons(context.task_id)
                chosen, ready, note = self._choose_python(available, requires)
        relaxed = False
        if not ready and available and context.params.get("allow_version_mismatch", True):
            # 沙箱没有 3.13 时允许降一档试跑，但必须在报告里说明，避免把结果当成严格结论。
            relaxed = True
            ready = True
            chosen = available[0]
            note = (
                f"仓库要求 Python {requires}，沙箱最高只有 {chosen}，本次按 {chosen} 尝试运行；"
                "结果仅供参考，严格验收需要在 3.13 环境重跑。"
            )
        context.state.update(
            requires_python=requires,
            available_pythons=available,
            python_spec=chosen,
            python_ready=ready,
            python_note=note,
            python_installed=installed_python,
            version_relaxed=relaxed,
            declared_dependencies=len(info.get("dependencies") or []),
            dependency_source=info.get("source", ""),
        )
        if not ready:
            context.state.update(
                install_state="version_mismatch",
                test_status="error",
                test_command=None,
                test_exit_code=None,
                test_output=note,
                test_note=f"{note}。请改用允许 3.12 及以下版本的仓库，或先在镜像里预装所需解释器。",
            )
            return StepOutcome(output="没有满足仓库要求的 Python 解释器")

        if not context.params.get("install_deps", True):
            context.state["install_state"] = "not_requested"
            return StepOutcome(output=f"将使用 Python {chosen} 运行测试；未开启依赖安装")

        # 预检 1：若目标项目目录下压根没有测试文件，直接跳过耗时装包，秒级进入静态冒烟与架构导读
        if context.state["toolchain"] in {"python", "python-unittest"} and not self._has_runnable_python_tests(context):
            note = "仓库中未检测到测试文件，已跳过依赖安装，直接执行沙箱静态与冒烟体检"
            context.state.update(
                install_state="no_tests",
                test_status="not_run",
                test_command=None,
                test_exit_code=None,
                test_output="No Python test files detected.",
                test_note=note,
            )
            return StepOutcome(output=note)

        # 预检 2：识别目标 Python 项目的 GB 级重型 AI/GPU 依赖（仅检 python_dependencies，不误杀无关子目录与前端包）。
        # 若同时存在常规轻量依赖，则仅剥离重型包后安装其余轻量依赖并尝试跑测；全为重型依赖时才整包跳过。
        py_dep_source = (
            info.get("python_dependencies")
            if "python_dependencies" in info
            else (info.get("dependencies") or [])
        )
        heavy_deps, light_deps = partition_heavy_ml_deps(py_dep_source)
        if heavy_deps and not context.params.get("allow_heavy_deps", False):
            listed = "、".join(heavy_deps[:4])
            context.state["skipped_heavy_deps"] = heavy_deps
            if not light_deps:
                note = (
                    f"检测到重型 AI/GPU 依赖（{listed}），在轻量沙箱现场安装极易超时或内存不足，"
                    "已自动跳过依赖安装并转为沙箱静态与冒烟体检"
                )
                context.state.update(
                    install_state="skipped_heavy",
                    test_status="not_run",
                    test_command=None,
                    test_exit_code=None,
                    test_output=f"Skipped heavy ML/GPU dependencies: {', '.join(heavy_deps)}",
                    test_note=note,
                )
                return StepOutcome(output=note)
            # 混合依赖仓库：仅剔除重型包，继续快速安装其余轻量依赖与 pytest，保留可运行测试与导入校验能力
            return self._install_with_uv(context, requires, skip_deps=heavy_deps)

        return self._install_with_uv(context, requires)

    def _has_runnable_python_tests(self, context: TaskContext) -> bool:
        """0.1 秒快速预检目标目录是否存在 Python 测试目录或测试文件，避免无测试仓库白装依赖。"""
        repo_target = self._repo_target_dir(context)
        quoted = shlex.quote(repo_target)
        cmd = (
            f"if [ -d {quoted}/tests ] || [ -d {quoted}/test ] || "
            f"find {quoted} -maxdepth 4 \\( -name 'test_*.py' -o -name '*_test.py' \\) -print -quit 2>/dev/null | grep -q .; "
            "then echo BOXPILOT_HAS_TESTS; else echo BOXPILOT_NO_TESTS; fi"
        )
        res = self.sandbox.exec_shell(cmd, task_id=context.task_id, timeout_s=15, check_exit=False)
        if not res.get("success"):
            return True
        out = str((res.get("data") or {}).get("output") or "")
        return "BOXPILOT_NO_TESTS" not in out

    def _install_with_uv(
        self,
        context: TaskContext,
        requires: str,
        *,
        skip_deps: list[str] | None = None,
    ) -> StepOutcome:
        """上传安装脚本，在任务目录内建 .venv 并安装依赖（支持按需剥离重型 AI/GPU 包）。"""
        task_id = context.task_id
        for name, content in (
            ("read_repo.py", _REPO_INSPECTOR),
            ("sandbox_install.sh", _INSTALL_SCRIPT),
        ):
            uploaded = self.sandbox.write_text_file(task_id, name, content)
            if not uploaded["success"]:
                raise StepExecutionError(uploaded["error"]["code"], uploaded["error"]["message"])

        repo_target = self._repo_target_dir(context)
        skip_env = f"BOXPILOT_SKIP_DEPS={shlex.quote(','.join(skip_deps))} " if skip_deps else ""
        command = (
            f"{self._uv_env()}{skip_env}sh sandbox_install.sh "
            f"{shlex.quote(context.state['python_spec'])} {shlex.quote(repo_target)}"
        )

        context.state["install_attempted"] = True
        result = self.sandbox.exec_shell(
            command,
            task_id=task_id,
            timeout_s=settings.REPO_INSTALL_TIMEOUT_SECONDS,
            check_exit=False,
        )
        payload = self._read_install_result(context)
        log_text = self._read_install_log(context)
        context.state["install_output"] = log_text
        context.state["install_exit_code"] = payload.get("code")

        if not result["success"]:
            code = result["error"]["code"]
            note = (
                "依赖安装超时，测试没有执行"
                if code == "TIMEOUT"
                else f"依赖安装失败：{result['error']['message']}"
            )
            return self._mark_install_failed(context, note)

        status = payload.get("status")
        if status == "ok":
            cached = bool(payload.get("cached"))
            context.state.update(
                install_state="cached" if cached else "installed",
                python_used=payload.get("python", ""),
            )
            tooling = self._install_test_tooling(context)
            prefix = "命中沙箱预存依赖环境缓存" if cached else "依赖已安装并缓存到沙箱环境"
            skip_tail = f"；已跳过重型 AI/GPU 依赖（{'、'.join(skip_deps[:4])}）" if skip_deps else ""
            return StepOutcome(
                output=(
                    f"{prefix}（Python {payload.get('python') or context.state['python_spec']}）"
                    + skip_tail
                    + (f"；{tooling}" if tooling else "")
                )
            )
        if status == "no_deps":
            context.state["install_state"] = "no_deps"
            tooling = self._install_test_tooling(context)
            return StepOutcome(
                output="仓库未声明可安装的依赖，跳过安装" + (f"；{tooling}" if tooling else "")
            )
        if status is None:
            exit_code = result["data"].get("exit_code")
            if exit_code == 0:
                context.state["install_state"] = "installed"
                return StepOutcome(output="依赖安装完成，但未读取到结果文件")
            payload = {"code": exit_code, "message": f"exit code {exit_code}"}

        err_code = payload.get("code")
        note = {
            11: "沙箱没有与仓库要求匹配的依赖版本，通常是 Python 版本或包约束不兼容",
            12: "无法解析仓库的依赖声明",
            13: "下载依赖时网络或镜像连接失败（已尝试全部备用源）",
            14: "依赖安装超时",
        }.get(err_code, "依赖安装失败")
        if requires and (err_code == 11 or context.state.get("version_relaxed")):
            note = f"{note}（仓库要求 Python {requires}）"
        return self._mark_install_failed(context, note, str(payload.get("message") or ""))

    def _pypi_fallback_indices(self) -> list[str]:
        """按优先级构造去重后的 PyPI 候选镜像列表（主源 -> 备用源 -> 官方源兜底）。"""
        raw: list[str] = []
        primary = (settings.UV_INDEX_URL or "").strip()
        extra = (getattr(settings, "UV_EXTRA_INDEX_URL", "") or "").strip()
        if primary:
            raw.append(primary)
        if extra:
            raw.append(extra)
        raw.append("https://pypi.org/simple/")
        indices: list[str] = []
        seen: set[str] = set()
        for item in raw:
            norm = item.rstrip("/")
            if norm and norm not in seen:
                seen.add(norm)
                indices.append(item)
        return indices

    def _uv_env(self) -> str:
        """uv 命令的缓存、短 HTTP 超时、低并发防 OOM 与多源 Fallback 清单；不传 UV_EXTRA_INDEX_URL 防止单镜像异常拖死安装。"""
        parts: list[str] = [
            "UV_CACHE_DIR=/home/gem/.cache/uv",
            "PIP_CACHE_DIR=/home/gem/.cache/pip",
            "UV_LINK_MODE=copy",
            "UV_HTTP_TIMEOUT=20",
            "UV_CONCURRENT_DOWNLOADS=4",
        ]
        if settings.UV_INDEX_URL:
            parts.append(f"UV_INDEX_URL={shlex.quote(settings.UV_INDEX_URL)}")
        indices = self._pypi_fallback_indices()
        if indices:
            parts.append(f"BOXPILOT_PYPI_INDICES={shlex.quote(' '.join(indices))}")
        if settings.UV_PYTHON_INSTALL_MIRROR:
            parts.append(
                f"UV_PYTHON_INSTALL_MIRROR={shlex.quote(settings.UV_PYTHON_INSTALL_MIRROR)}"
            )
        return (" ".join(parts) + " ") if parts else ""

    def _install_test_tooling(self, context: TaskContext) -> str:
        """校验测试工具可用性；避免向共享缓存 .venv 写入临时任务的 editable 路径造成跨任务污染。"""
        toolchain = context.state.get("toolchain")
        if toolchain not in {"python", "python-unittest"}:
            return ""
        notes: list[str] = []
        if toolchain == "python":
            probe = self.sandbox.exec_shell(
                ".venv/bin/python -m pytest --version >/dev/null 2>&1",
                task_id=context.task_id,
                check_exit=False,
            )
            exit_code = (probe.get("data") or {}).get("exit_code") if probe["success"] else None
            if exit_code != 0:
                installed = self.sandbox.exec_shell(
                    f"{self._uv_env()}sh -c 'for idx in $BOXPILOT_PYPI_INDICES; do "
                    "env -u UV_INDEX_URL -u UV_DEFAULT_INDEX -u UV_EXTRA_INDEX_URL "
                    "uv pip install --index-url \"$idx\" --python .venv/bin/python pytest && exit 0; done; exit 1'",
                    task_id=context.task_id,
                    timeout_s=60,
                    check_exit=False,
                )
                ok = installed["success"] and (installed.get("data") or {}).get("exit_code") == 0
                notes.append("已补装 pytest" if ok else "pytest 未装好，测试可能跑不起来")
            else:
                notes.append("pytest 已可用")
        # 仅非共享缓存软链（! -L .venv）的独占 venv 才执行 editable 安装，彻底杜绝跨任务污染
        if context.state.get("install_state") != "cached":
            repo_target = self._repo_target_dir(context)
            quoted_target = shlex.quote(repo_target)
            editable = self.sandbox.exec_shell(
                f"{self._uv_env()}if [ ! -L .venv ] && ([ -f {quoted_target}/pyproject.toml ] || [ -f {quoted_target}/setup.py ]); then "
                f"uv pip install -q --python .venv/bin/python --no-deps -e {quoted_target}; fi",
                task_id=context.task_id,
                timeout_s=90,
                check_exit=False,
            )
            if editable["success"] and (editable.get("data") or {}).get("exit_code") == 0:
                notes.append("项目已安装为可编辑包")
        return "，".join(notes)

    def _mark_install_failed(self, context: TaskContext, note: str, detail: str = "") -> StepOutcome:
        """安装失败时直接给测试步骤留下结论，避免再去跑必然失败的测试。"""
        context.state.update(
            install_state="failed",
            test_status="error",
            test_command=None,
            test_exit_code=context.state.get("install_exit_code"),
            test_output=detail or context.state.get("install_output") or note,
            test_note=note,
        )
        return StepOutcome(output=note)

    def _read_install_result(self, context: TaskContext) -> dict:
        result = self.sandbox.read_text_file(context.task_id, "install-result.json")
        if not result["success"]:
            return {}
        try:
            payload = json.loads(result["data"]["content"])
        except (json.JSONDecodeError, KeyError, TypeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def _read_install_log(self, context: TaskContext) -> str:
        result = self.sandbox.read_text_file(context.task_id, "install.log")
        if not result["success"]:
            return ""
        return str(result["data"].get("content") or "")[-4000:]

    def _install_node_dependencies(self, context: TaskContext) -> StepOutcome | None:
        """Node 项目使用国内镜像源与沙箱持久化缓存安装依赖；失败时留下可读结论。"""
        repo_target = self._repo_target_dir(context)
        npm_registry = (getattr(settings, "NPM_REGISTRY_URL", "") or "").strip()
        reg_flag = f" --registry={shlex.quote(npm_registry)}" if npm_registry else ""
        cache_flag = " --cache /home/gem/.cache/npm"
        command = (
            f"cd {shlex.quote(repo_target)} && if test -f package-lock.json; then "
            f"npm ci --no-audit --no-fund{reg_flag}{cache_flag}; "
            f"else npm install --no-audit --no-fund{reg_flag}{cache_flag}; fi"
        )
        context.state["install_attempted"] = True
        result = self.sandbox.exec_shell(
            command,
            task_id=context.task_id,
            timeout_s=settings.REPO_INSTALL_TIMEOUT_SECONDS,
            check_exit=False,
        )
        if not result["success"]:
            return self._mark_install_failed(context, f"依赖安装失败：{result['error']['message']}")
        exit_code = result["data"].get("exit_code")
        context.state["install_output"] = result["data"].get("output") or ""
        context.state["install_exit_code"] = exit_code
        if exit_code != 0:
            return self._mark_install_failed(context, "npm 安装依赖失败")
        context.state["install_state"] = "installed"
        return None

    def _run_repository_tests(self, context: TaskContext) -> StepOutcome:
        """执行固定命令；非零退出码保存为检查结果，而不是抛出系统异常。"""
        if context.state.get("test_status") in {"error", "not_run"}:
            # 准备阶段已判定无法运行或已熔断跳过（如无测试文件、重型 AI 依赖），不再重复执行。
            return StepOutcome(output=context.state.get("test_note") or "测试未执行")

        toolchain = context.state["toolchain"]
        scripts = context.state.get("dependency_scripts") or context.state.get("package_scripts") or {}
        if toolchain == "node":
            test_script = str(scripts.get("test") or "").strip().lower() if isinstance(scripts, dict) else ""
            if scripts and (not test_script or "no test specified" in test_script):
                note = "仓库 package.json 未配置可运行的测试脚本，已跳过 npm 安装"
                context.state.update(
                    install_state="no_tests",
                    test_command=None,
                    test_exit_code=None,
                    test_output="No runnable npm test script configured.",
                    test_status="not_run",
                    test_note=note,
                )
                return StepOutcome(output=note)
            if context.params.get("install_deps", True):
                install_failure = self._install_node_dependencies(context)
                if install_failure is not None:
                    return install_failure

        repo_target = self._repo_target_dir(context)
        venv_py = self._venv_python_rel(context)
        venv_ready = context.state.get("install_state") in {"installed", "cached", "no_deps"}
        inner_timeout = max(20, int(self.timeout_s) - 10)
        timeout_prefix = f"CI=true PYTHONUNBUFFERED=1 timeout -k 5 {inner_timeout} "
        if toolchain == "python":
            if venv_ready:
                test_command = f"cd {shlex.quote(repo_target)} && PYTHONPATH=. {timeout_prefix}{venv_py} -m pytest -q"
            else:
                if not self._has_python_module(context.task_id, "pytest"):
                    # 沙箱镜像没有 pytest，但仓库可能是标准库 unittest 风格；先降级，再决定是否“未运行”。
                    return self._run_unittest_fallback(context)
                test_command = f"cd {shlex.quote(repo_target)} && PYTHONPATH=. {timeout_prefix}python -m pytest -q"
        elif toolchain == "python-unittest":
            runner = venv_py if venv_ready else "python"
            test_command = f"cd {shlex.quote(repo_target)} && PYTHONPATH=. {timeout_prefix}{runner} -m unittest discover -q"
        elif toolchain == "node":
            test_command = f"cd {shlex.quote(repo_target)} && {timeout_prefix}npm test -- --runInBand"
        else:
            test_command = None

        if test_command is None:
            note = (
                "仓库 package.json 未配置可运行的测试脚本"
                if toolchain == "node"
                else "未检测到可运行的测试命令"
            )
            context.state.update(
                test_command=None,
                test_exit_code=None,
                test_output="No supported test runner detected.",
                test_status="not_run",
                test_note=note,
            )
            return StepOutcome(output=note)

        result = self.sandbox.exec_shell(
            test_command,
            task_id=context.task_id,
            timeout_s=self.timeout_s,
            check_exit=False,
        )
        if not result["success"]:
            error = result["error"]
            context.state.update(
                test_command=test_command,
                test_exit_code=None,
                test_output=error["message"],
                test_status="error",
            )
            return StepOutcome(output=f"测试执行异常：{error['message']}")

        exit_code = result["data"].get("exit_code")
        test_output = result["data"].get("output") or "(no test output)"
        lower_out = test_output.lower()
        if exit_code == 124:
            note = (
                f"测试运行超过 {inner_timeout} 秒上限（可能存在等待外部数据库或网络服务的用例），"
                "已中断并保留超时前的测试输出至 test.log"
            )
            context.state.update(
                test_command=test_command,
                test_exit_code=exit_code,
                test_output=test_output,
                test_status="error",
                test_note=note,
            )
            return StepOutcome(output=note)
        if exit_code != 0 and "no module named 'pytest'" in lower_out:
            # 依赖装上了但测试工具没就位，不能算仓库测试失败。
            context.state.update(
                test_command=test_command,
                test_exit_code=exit_code,
                test_output=test_output,
                test_status="error",
                test_note="任务虚拟环境里没有 pytest，测试工具没有装好；可以重试一次，或在镜像里预装 pytest",
            )
            return StepOutcome(output="任务虚拟环境里没有 pytest，测试工具没有装好")
        # pytest 退出码 5 或明确提示 collected 0 items / no test specified：说明仓库没有测试代码，不能误判为“测试失败”
        if (
            (toolchain == "python" and (exit_code == 5 or "collected 0 items" in lower_out or "no tests ran" in lower_out))
            or (toolchain == "node" and ("no test specified" in lower_out or "missing script: \"test\"" in lower_out or "missing script: test" in lower_out))
        ):
            note = "仓库中未检测到可执行的测试代码（已扫描根目录及子目录）"
            context.state.update(
                test_command=test_command,
                test_exit_code=exit_code,
                test_output=test_output,
                test_status="not_run",
                test_note=note,
            )
            return StepOutcome(output=note)
        if exit_code != 0 and missing_dependency(test_output):
            skipped_heavy = context.state.get("skipped_heavy_deps") or []
            if skipped_heavy:
                listed = "、".join(skipped_heavy[:4])
                note = (
                    f"已自动跳过重型 AI/GPU 依赖（{listed}）并安装其余轻量依赖，"
                    "但测试用例直接导入了被跳过的重型依赖，已自动转为沙箱静态与冒烟体检"
                )
                context.state.update(
                    test_command=test_command,
                    test_exit_code=exit_code,
                    test_output=test_output,
                    test_status="not_run",
                    test_note=note,
                )
                return StepOutcome(output=note)
            context.state.update(
                test_command=test_command,
                test_exit_code=exit_code,
                test_output=test_output,
                test_status="error",
                test_note="沙箱环境未安装该仓库的依赖，测试无法运行",
            )
            return StepOutcome(output="沙箱环境未安装该仓库的依赖，测试无法运行")
        skipped_heavy = context.state.get("skipped_heavy_deps") or []
        passed_note = (
            f"已跳过重型 AI/GPU 依赖（{'、'.join(skipped_heavy[:4])}）并安装其余轻量依赖，仓库测试通过"
            if (exit_code == 0 and skipped_heavy)
            else context.state.get("test_note", "")
        )
        context.state.update(
            test_command=test_command,
            test_exit_code=exit_code,
            test_output=test_output,
            test_status="passed" if exit_code == 0 else "failed",
            test_note=passed_note,
        )
        status_label = "测试通过" if context.state["test_status"] == "passed" else "测试未通过"
        return StepOutcome(output=f"{status_label}，退出码：{exit_code}")

    def _run_unittest_fallback(self, context: TaskContext) -> StepOutcome:
        """沙箱没有 pytest 时改用标准库 unittest，并区分“没跑”与“没通过”。"""
        repo_target = self._repo_target_dir(context)
        command = f"cd {shlex.quote(repo_target)} && python -m unittest discover -q"
        result = self.sandbox.exec_shell(
            command,
            task_id=context.task_id,
            timeout_s=self.timeout_s,
            check_exit=False,
        )
        output = result["data"].get("output", "") if result["success"] else result["error"]["message"]
        exit_code = result["data"].get("exit_code") if result["success"] else None
        ran_nothing = "ran 0 tests" in (output or "").lower() or not output
        if ran_nothing:
            note = "沙箱未安装 pytest，仓库里也没有 unittest 用例，本次没有执行测试"
            context.state.update(
                test_command=None,
                test_exit_code=None,
                test_output=output or "No tests were executed.",
                test_status="not_run",
                test_note=note,
            )
            return StepOutcome(output=note)
        if exit_code != 0 and missing_dependency(output):
            context.state.update(
                test_command=command,
                test_exit_code=exit_code,
                test_output=output,
                test_status="error",
                test_note="沙箱环境未安装该仓库的依赖，测试无法运行",
            )
            return StepOutcome(output="沙箱环境未安装该仓库的依赖，测试无法运行")
        context.state.update(
            test_command=command,
            test_exit_code=exit_code,
            test_output=output,
            test_status="passed" if exit_code == 0 else "failed",
            test_note="沙箱未安装 pytest，已改用标准库 unittest 运行",
        )
        status_label = "测试通过" if exit_code == 0 else "测试未通过"
        return StepOutcome(output=f"{status_label}（unittest 回退），退出码：{exit_code}")

    def _sandbox_python_version(self, task_id: str) -> str:
        """记录沙箱解释器版本，便于解释“依赖或版本不匹配”。"""
        result = self.sandbox.exec_shell(
            "python --version 2>&1",
            task_id=task_id,
            timeout_s=15,
            check_exit=False,
        )
        if not result["success"]:
            return ""
        return (result["data"].get("output") or "").strip().replace("Python ", "")

    def _collect_repository_knowledge(self, context: TaskContext) -> RepositoryKnowledge:
        """整理仓库元数据；README 只在问答时按需读取，不写入产物。"""
        try:
            return RepositoryKnowledge.from_state(context.state)
        except Exception as exc:  # noqa: BLE001 - 资料异常不能毁掉体检
            log.warning(
                "repo_knowledge_collect_failed",
                extra={"task_id": context.task_id, "error": str(exc)[:300]},
            )
            return RepositoryKnowledge.empty(
                repo_url=str(context.state.get("repo_url") or ""),
            )

    def _run_sandbox_smoke_check(self, context: TaskContext) -> dict:
        """在沙箱内执行零测试仓库静态与冒烟体检（语法编译、依赖导入探测、配置校验与安全规范）。"""
        script_path = "_boxpilot_smoke_check.py"
        out_path = "smoke-check.json"
        venv_ready = context.state.get("install_state") in {"installed", "cached"}
        venv_flag = "1" if venv_ready else "0"
        skipped_heavy = context.state.get("skipped_heavy_deps") or []
        skip_arg = shlex.quote(",".join(skipped_heavy)) if skipped_heavy else "''"
        try:
            self.sandbox.write_text_file(context.task_id, script_path, _SANDBOX_SMOKE_SCRIPT)
            py_cmd = (
                f"[ -x .venv/bin/python ] && .venv/bin/python {script_path} repo {out_path} {venv_flag} {skip_arg} "
                f"|| python3 {script_path} repo {out_path} 0 {skip_arg}"
            )
            self.sandbox.exec_shell(
                py_cmd,
                task_id=context.task_id,
                timeout_s=45,
                check_exit=False,
            )
            file_res = self.sandbox.read_text_file(context.task_id, out_path)
            if file_res.get("success"):
                content = str((file_res.get("data") or {}).get("content") or "").strip()
                if content:
                    parsed = json.loads(content)
                    if isinstance(parsed, dict) and parsed.get("available"):
                        return parsed
        except Exception as exc:  # noqa: BLE001
            log.warning(
                "repo_smoke_check_failed",
                extra={"task_id": context.task_id, "error": str(exc)[:200]},
            )
        return {}

    @staticmethod
    def _format_smoke_summary(smoke: dict) -> str:
        """生成一行简明沙箱静态与冒烟体检摘要，供报告总览与对话回复复用。"""
        if not smoke or not smoke.get("available"):
            return ""
        status_map = {"passed": "通过", "warn": "通过（含提醒项）", "failed": "发现错误"}
        parts = [f"结论：{status_map.get(str(smoke.get('status') or ''), '已完成')}"]
        py_cnt = int(smoke.get("python_files_checked") or 0)
        syn_errs = smoke.get("syntax_errors") or []
        if py_cnt > 0:
            parts.append(f"Python 语法校验 {py_cnt} 个文件" + (f"（{len(syn_errs)} 处错误）" if syn_errs else "（全部通过）"))
        json_errs = smoke.get("json_errors") or []
        if json_errs:
            parts.append(f"package.json 解析异常 {len(json_errs)} 处")
        if smoke.get("venv_verified") and int(smoke.get("imports_checked") or 0) > 0:
            miss = smoke.get("missing_imports") or []
            if miss:
                parts.append(f"虚拟环境缺少 {len(miss)} 个导入包（{', '.join(miss[:4])}）")
            else:
                parts.append(f"核心第三方导入探测 {smoke['imports_checked']} 项全部就位")
        sec_cnt = len(smoke.get("secret_risks") or []) + len(smoke.get("committed_env_files") or [])
        if sec_cnt > 0:
            parts.append(f"发现 {sec_cnt} 项敏感信息/配置泄露风险")
        return "；".join(parts)

    def _write_check_report(self, context: TaskContext) -> StepOutcome:
        """同时产出机器可读的 JSON 和面向人的 Markdown 报告。"""
        python_version = (
            context.state.get("python_used")
            or context.state.get("python_spec")
            or self._sandbox_python_version(context.task_id)
        )
        status_messages = {
            "passed": "仓库测试通过",
            "failed": "仓库测试未通过",
            "not_run": context.state.get("test_note") or "未检测到可运行的测试",
            "error": context.state.get("test_note") or "测试执行异常",
        }
        message = status_messages[context.state["test_status"]]
        test_output = context.state["test_output"]
        clone_output = context.state.get("clone_output", "")
        install_state = context.state.get("install_state", "not_requested")
        knowledge = self._collect_repository_knowledge(context)
        smoke_check = self._run_sandbox_smoke_check(context)
        smoke_summary = self._format_smoke_summary(smoke_check)

        # JSON 只保留结论字段；原始输出放在日志文件里，避免预览时满屏堆栈。
        report = {
            "schema_version": 2,
            "repo_url": context.state["repo_url"],
            "project_name": knowledge.name,
            "project_description": knowledge.description,
            "toolchain": context.state["toolchain"],
            "test_command": context.state["test_command"],
            "exit_code": context.state["test_exit_code"],
            "test_status": context.state["test_status"],
            "test_note": context.state.get("test_note", ""),
            "clone_attempts": context.state.get("clone_attempts", 1),
            "requires_python": context.state.get("requires_python", ""),
            "python": python_version,
            "version_relaxed": bool(context.state.get("version_relaxed")),
            "dependencies": install_state,
            "declared_dependencies": list(knowledge.dependencies),
            "dependency_source": knowledge.dependency_source,
            "install_state": install_state,
        }
        if smoke_check:
            report["smoke_check"] = smoke_check
        report["log_summary"] = parse_test_output(test_output)
        report_text = json.dumps(report, ensure_ascii=False, indent=2)

        guidance = {
            "passed": "仓库自带的测试可以在沙箱里跑通。",
            "failed": "测试确实执行了，但有用例失败，请看 test.log 里的失败用例。",
            "not_run": (
                "仓库里没有找到能直接运行的测试代码；已自动调用沙箱完成静态语法、依赖与安全冒烟体检，详见下方报告。"
                if smoke_check
                else "仓库里没有找到能直接运行的测试，本次没有得出通过或失败的结论。"
            ),
            "error": "测试命令没有真正跑起来。通常是沙箱环境缺少仓库声明的依赖，或 Python 版本低于仓库要求；这不是“测试失败”，也不代表仓库代码有问题。",
        }[context.state["test_status"]]
        toolchain_labels = {
            "python": "Python 项目（pytest）",
            "python-unittest": "Python 项目（标准库测试）",
            "node": "Node 项目",
        }
        clone_attempts = context.state.get("clone_attempts", 1)
        raw_sources = ["- 测试输出：`test.log`"]
        if clone_output and clone_attempts > 1:
            raw_sources.append("- 克隆输出：`clone.log`")
        if install_state == "failed":
            raw_sources.append("- 依赖安装输出：`install.log`")
        install_labels = {
            "not_requested": "未安装（本次未开启依赖安装）",
            "installed": "已用 uv（国内双镜像源）安装并写入沙箱复用缓存",
            "cached": "已命中沙箱预存依赖环境缓存（秒级复用）",
            "no_deps": "仓库未声明依赖（已跳过）",
            "no_tests": "未检测到测试文件（已跳过依赖安装）",
            "skipped_heavy": "含重型 AI/GPU 依赖（为防轻量沙箱超时已自动跳过）",
            "version_mismatch": "沙箱没有满足要求的 Python 解释器",
            "failed": "安装失败（详见 install.log）",
            "skipped": "仓库未声明可安装的依赖（已跳过）",
        }
        requires_python = context.state.get("requires_python") or "未声明"
        parsed = report["log_summary"]
        counts = parsed["counts"]
        skipped_heavy = context.state.get("skipped_heavy_deps") or []
        install_display = install_labels.get(install_state, install_state)
        if skipped_heavy and install_state in {"installed", "cached"}:
            install_display = f"{install_display}（已跳过重型 AI/GPU 依赖：{'、'.join(skipped_heavy[:4])}）"
        meta_rows = [
            ["仓库地址", context.state["repo_url"]],
            ["项目名称 / 类型", f"{knowledge.name or '未识别'} · {toolchain_labels.get(context.state['toolchain'], context.state['toolchain'])}"],
            ["Python 要求 / 实际", f"{requires_python} / {python_version or '未知'}"],
            ["依赖准备", install_display],
            ["测试命令 / 退出码", f"`{context.state['test_command'] or '未执行'}` / {context.state['test_exit_code'] if context.state['test_exit_code'] is not None else '无'}"],
        ]
        if smoke_summary:
            meta_rows.append(["沙箱静态与冒烟体检", smoke_summary])
        if context.state.get("python_installed"):
            meta_rows.append(["解释器准备", "解释器准备：按仓库要求现场安装"])
        if context.state.get("version_relaxed"):
            meta_rows.append(["版本说明", "沙箱缺少满足要求的解释器，本次降级试跑，结果仅供参考"])
        if knowledge.description:
            meta_rows.insert(2, ["项目说明", knowledge.description])

        sections = [
            "# 代码仓库体检报告",
            "",
            "## 一、核心结论",
            "",
            f"**结论：{message}** — {guidance}",
            "",
            table(["检查项", "结果"], meta_rows),
        ]
        if smoke_check:
            eng = smoke_check.get("engineering") or {}
            syn_errs = smoke_check.get("syntax_errors") or []
            json_errs = smoke_check.get("json_errors") or []
            miss_imps = smoke_check.get("missing_imports") or []
            sec_risks = smoke_check.get("secret_risks") or []
            env_files = smoke_check.get("committed_env_files") or []
            hotspots = smoke_check.get("danger_hotspots") or []
            smoke_rows = [
                [
                    "Python 语法与编译校验",
                    f"已校验 {smoke_check.get('python_files_checked', 0)} 个文件，"
                    + (f"发现 {len(syn_errs)} 处语法错误" if syn_errs else "全部通过"),
                ],
                [
                    "前端/配置文件校验",
                    f"发现 {len(json_errs)} 处 JSON 解析错误" if json_errs else "package.json 解析正常（或无前端清单）",
                ],
                [
                    "第三方依赖导入探测",
                    (
                        f"已核验 {smoke_check.get('imports_checked', 0)} 个导入包，"
                        + (f"缺失 {len(miss_imps)} 项：{', '.join(miss_imps[:8])}" if miss_imps else "全部就位")
                    )
                    if smoke_check.get("venv_verified")
                    else f"共识别 {smoke_check.get('imports_checked', 0)} 个第三方导入（未安装虚拟环境，仅静态记录）",
                ],
                [
                    "敏感信息与配置风险",
                    (
                        f"发现 {len(sec_risks) + len(env_files)} 处风险"
                        if (sec_risks or env_files)
                        else "未检出明显硬编码密钥或误提交 .env 文件"
                    ),
                ],
                [
                    "工程完备度",
                    "、".join(
                        [
                            f"README({'有' if eng.get('has_readme') else '无'})",
                            f".gitignore({'有' if eng.get('has_gitignore') else '无'})",
                            f"依赖锁文件({'有' if eng.get('has_lockfile') else '无'})",
                            f".env.example({'有' if eng.get('has_env_example') else '无'})",
                            f"测试目录({'有' if eng.get('has_tests_dir') else '无'})",
                        ]
                    ),
                ],
            ]
            sections += [
                "",
                "## 沙箱静态与冒烟体检（独立于单元测试）",
                "",
                table(["体检维度", "沙箱核验结果"], smoke_rows),
            ]
            if syn_errs:
                sections += ["", "**Python 语法错误明细：**", *[f"- `{e}`" for e in syn_errs[:10]]]
            if json_errs:
                sections += ["", "**配置文件错误明细：**", *[f"- `{e}`" for e in json_errs[:6]]]
            if env_files or sec_risks:
                sections += [
                    "",
                    "**安全风险提示（请人工复核）：**",
                    *[f"- 仓库中存在疑似环境密钥文件：`{f}`" for f in env_files],
                    *[f"- 源码疑似包含敏感凭证：`{r}`" for r in sec_risks[:8]],
                ]
            if hotspots:
                sections += ["", "**高危动态执行调用热点（仅供参考）：**", *[f"- `{h}`" for h in hotspots[:6]]]
        if counts or parsed["failure_samples"]:
            sections += ["", "## 二、测试统计与失败线索", ""]
            if counts:
                sections.append(table(["日志项目", "数量"], [[key, value] for key, value in counts.items()]))
            if parsed["failure_samples"]:
                sections += ["", table(["失败线索（最多 10 项）"], [[line] for line in parsed["failure_samples"]])]
            sections += ["", "> 日志解析仅用于排查，最终结论以执行状态与退出码为准。"]
        sections += [
            "",
            "## 三、依赖声明与原始日志",
            "",
            f"- 依赖来源：{knowledge.dependency_source or '未识别'}",
            "- 声明依赖：" + ("、".join(knowledge.dependencies[:12]) or "未读取到"),
            *raw_sources,
            "",
        ]
        markdown = "\n".join(sections)
        artifacts = [
            context.artifact_store.write_text(context.task_id, "check-report.md", markdown),
            context.artifact_store.write_text(context.task_id, "check-report.json", report_text),
            context.artifact_store.write_text(context.task_id, "test.log", test_output + "\n"),
        ]
        if clone_output and clone_attempts > 1:
            artifacts.append(
                context.artifact_store.write_text(context.task_id, "clone.log", clone_output + "\n")
            )
        if install_state == "failed":
            artifacts.append(
                context.artifact_store.write_text(
                    context.task_id,
                    "install.log",
                    (context.state.get("install_output") or "") + "\n",
                )
            )
        base_result = {
            "kind": "repo_check",
            "message": message,
            "test_status": context.state["test_status"],
            "toolchain": context.state["toolchain"],
            "exit_code": context.state["test_exit_code"],
            "knowledge": knowledge.summary(),
        }
        if smoke_check:
            base_result["smoke_check"] = smoke_check
            base_result["smoke_summary"] = smoke_summary
        context.state["repo_check_result"] = base_result
        context.state["project_name"] = knowledge.name or ""
        return StepOutcome(
            output=f"检查完成：{message}",
            artifacts=artifacts,
            result=base_result,
        )

    def _scan_sandbox_repo_map(self, context: TaskContext) -> dict:
        """阶段 2.1：在沙箱内执行确定性 0-Token 静态骨架扫描并写文件读取（避免 stdout 截断导致 0 文件）。"""
        script_path = "_boxpilot_repo_mapper.py"
        out_path = "repo-map.json"
        try:
            self.sandbox.write_text_file(context.task_id, script_path, SANDBOX_REPO_MAPPER_SCRIPT)
            res = self.sandbox.exec_shell(
                f"sh -c 'for p in python3.13 python3.12 python3.11 python3 python; do "
                f"if command -v \"$p\" >/dev/null 2>&1; then exec \"$p\" {script_path} repo {out_path}; fi; done'",
                task_id=context.task_id,
                timeout_s=45,
                check_exit=False,
            )
            file_res = self.sandbox.read_text_file(context.task_id, out_path)
            if file_res.get("success"):
                content = str((file_res.get("data") or {}).get("content") or "").strip()
                if content:
                    parsed = json.loads(content)
                    if isinstance(parsed, dict) and parsed.get("exists"):
                        return parsed
            if res.get("success"):
                raw = str((res.get("data") or {}).get("output") or "").strip()
                if raw:
                    idx = raw.find("{")
                    if idx >= 0:
                        parsed = json.loads(raw[idx:])
                        if isinstance(parsed, dict) and parsed.get("exists"):
                            return parsed
        except Exception:  # noqa: BLE001
            pass
        knowledge = context.state.get("repo_check_result", {}).get("knowledge") or {}
        return {
            "schema_version": 1,
            "exists": False,
            "total_files": 0,
            "languages": {},
            "top_directories": {},
            "directory_tree": [],
            "entrypoints": [],
            "route_files": [],
            "core_files": [],
            "dependency_files": [],
            "dependency_source": knowledge.get("dependency_source", ""),
            "dependencies": knowledge.get("dependencies", []),
            "readmes": [],
            "files": [],
        }

    def _write_repo_wiki(self, context: TaskContext) -> StepOutcome:
        """阶段 2（可选）：基于确定性骨架 + 有界 ReAct 追踪 + 引用校验生成轻量 DeepWiki，绝不篡改阶段 1 体检结论。"""
        base_result = dict(context.state.get("repo_check_result") or {})
        enabled = context.params.get("generate_wiki")
        if enabled is None:
            enabled = settings.REPO_WIKI_ENABLED_DEFAULT
        if not bool(enabled):
            base_result["wiki_status"] = "skipped"
            return StepOutcome(output="已按配置跳过代码架构导读", result=base_result)

        repo_map = self._scan_sandbox_repo_map(context)
        map_spec = context.artifact_store.write_text(
            context.task_id,
            "repo-map.json",
            json.dumps(repo_map, ensure_ascii=False, indent=2),
        )

        def _read_repo_slice(rel_path: str, start_line: int, end_line: int) -> str:
            cleaned = (rel_path or "").replace("\\", "/").lstrip("/")
            if not cleaned or ".." in Path(cleaned).parts:
                return ""
            res = self.sandbox.read_text_file(context.task_id, f"repo/{cleaned}")
            if not res.get("success"):
                return ""
            text = str((res.get("data") or {}).get("content") or "")
            lines = text.splitlines()
            s = max(1, start_line)
            e = min(len(lines), max(s, end_line))
            return "\n".join(f"{i}: {lines[i - 1]}" for i in range(s, e + 1))

        def _search_repo(query: str) -> list[dict]:
            q = (query or "").strip()
            if not q:
                return []
            cmd = f"grep -rnI --exclude-dir=.git --exclude-dir=node_modules --exclude-dir=.venv -- {shlex.quote(q)} repo | head -n 20"
            res = self.sandbox.exec_shell(cmd, task_id=context.task_id, timeout_s=15, check_exit=False)
            if not res.get("success"):
                return []
            hits: list[dict] = []
            for line in str((res.get("data") or {}).get("output") or "").splitlines():
                parts = line.split(":", 2)
                if len(parts) == 3:
                    hits.append({
                        "path": parts[0].removeprefix("repo/"),
                        "line": parts[1],
                        "snippet": parts[2].strip()[:180],
                    })
            return hits

        try:
            wiki_out = run_repo_wiki_graph(
                repo_url=context.state["repo_url"],
                project_name=context.state.get("project_name") or "",
                test_status=context.state["test_status"],
                test_message=str(base_result.get("message") or ""),
                repo_map=repo_map,
                read_file_fn=_read_repo_slice,
                search_repo_fn=_search_repo,
                strong_llm=self.llm,
                fast_llm=self.fast_llm,
                thread_id=f"repo-wiki-{context.task_id}",
            )
        except Exception as exc:  # noqa: BLE001 - 任何模型/图异常都必须降级交付静态骨架导读，绝不丢失 repo-wiki.md
            err_msg = f"{type(exc).__name__}: {str(exc)[:200]}"
            fallback_md = _deterministic_fallback_wiki(
                context.state["repo_url"],
                context.state.get("project_name") or "",
                context.state["test_status"],
                str(base_result.get("message") or ""),
                repo_map,
                f"架构导读状态图异常（{err_msg}），已自动降级为静态骨架导读",
            )
            wiki_out = {
                "wiki_markdown": fallback_md,
                "citation_report": verify_wiki_citations(fallback_md, repo_map),
                "wiki_status": "degraded",
                "wiki_error": err_msg,
                "trace_steps": 0,
            }
        wiki_md = wiki_out["wiki_markdown"]
        cite_report = wiki_out["citation_report"]
        wiki_spec = context.artifact_store.write_text(context.task_id, "repo-wiki.md", wiki_md)
        cite_spec = context.artifact_store.write_text(
            context.task_id,
            "wiki-citations.json",
            json.dumps(cite_report, ensure_ascii=False, indent=2),
        )

        base_result.update(
            wiki_status=wiki_out["wiki_status"],
            wiki_error=wiki_out.get("wiki_error") or "",
            wiki_trace_steps=wiki_out["trace_steps"],
            wiki_citation_passed=bool(cite_report.get("passed", True)),
            wiki_total_files=int(repo_map.get("total_files") or 0),
        )
        status_note = "已生成 DeepWiki 架构导读" if wiki_out["wiki_status"] == "ready" else "已输出静态骨架导读（模型降级）"
        return StepOutcome(
            output=f"{status_note}（扫描 {repo_map.get('total_files', 0)} 文件，追踪 {wiki_out['trace_steps']} 步）",
            artifacts=[map_spec, wiki_spec, cite_spec],
            result=base_result,
        )
