"""文件职责：6 步轻量 DeepWiki LangGraph 状态图（静态骨架 → 有界 ReAct 源码追踪 → 5 问架构导读 → 确定性引用校验）。"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.config import settings
from backend.llm import ChatResult, LLMClient, LLMError
from backend.repo_mapper import verify_wiki_citations

TRACE_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "read_repo_file",
            "description": "按行号范围读取仓库内指定源码文件（单次最多 120 行），用于核实启动入口、路由、核心服务与数据持久化实现。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "repo-map.json 中的相对文件路径，如 backend/main.py"},
                    "start_line": {"type": "integer", "default": 1},
                    "end_line": {"type": "integer", "default": 100},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_repo",
            "description": "在仓库源码中按关键词搜索函数、路由、模型或类定义位置。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词"},
                },
                "required": ["query"],
            },
        },
    },
]


class RepoWikiState(TypedDict, total=False):
    repo_url: str
    project_name: str
    test_status: str
    test_message: str
    repo_map: dict[str, Any]
    trace_messages: list[dict[str, Any]]
    trace_steps: int
    seen_sigs: dict[str, int]
    trace_notes: list[dict[str, Any]]
    pending_calls: list[dict[str, Any]]
    wiki_markdown: str
    citation_report: dict[str, Any]
    verify_retries: int
    wiki_status: str
    wiki_error: str
    token_usage: dict[str, int]


def _merge_usage(acc: dict[str, int], delta: dict[str, int]) -> dict[str, int]:
    out = dict(acc)
    for k in ("prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens"):
        v = delta.get(k)
        if isinstance(v, int):
            out[k] = out.get(k, 0) + v
    return out


def _compact_repo_map_prompt(repo_map: dict[str, Any], *, max_chars: int = 6200) -> str:
    fmap = _file_info_map(repo_map)
    key_paths: list[str] = []
    for bucket in ("entrypoints", "route_files", "core_files"):
        for p in repo_map.get(bucket) or []:
            if p not in key_paths and not _is_noise_path(p):
                key_paths.append(p)
    file_summaries = []
    for p in key_paths[:24]:
        info = fmap.get(p) or {}
        summary = str(info.get("summary") or "").strip()
        lines = int(info.get("lines") or 0)
        entry = {"path": p, "lines": lines}
        if summary:
            entry["summary"] = summary[:90]
        file_summaries.append(entry)
    compact = {
        "total_files": repo_map.get("total_files", 0),
        "languages": repo_map.get("languages", {}),
        "top_directories": repo_map.get("top_directories", {}),
        "entrypoints": (repo_map.get("entrypoints") or [])[:12],
        "route_files": (repo_map.get("route_files") or [])[:15],
        "core_files": (repo_map.get("core_files") or [])[:20],
        "file_summaries": file_summaries,
        "dependency_source": repo_map.get("dependency_source", ""),
        "dependencies": (repo_map.get("dependencies") or [])[:24],
        "readmes": (repo_map.get("readmes") or [])[:2],
        "directory_tree": (repo_map.get("directory_tree") or [])[:55],
    }
    return json.dumps(compact, ensure_ascii=False, indent=2)[:max_chars]


def _unwrap_markdown_fence(text: str) -> str:
    """剥离大模型误包在整篇报告外层的 ```markdown ... ``` 代码围栏，避免整篇文档被渲染成代码块。"""
    s = (text or "").strip()
    if not s:
        return ""
    m_open = re.match(r"^```(?:markdown|md)?[ \t]*\r?\n", s, re.I)
    if m_open:
        inner = s[m_open.end():]
        m_close = re.search(r"\r?\n```[ \t]*$", inner)
        if m_close:
            candidate = inner[:m_close.start()].strip()
            # 确认内部像完整 Markdown 文档，而不是普通单段代码片段
            if re.search(r"(?m)^#{1,3}\s+", candidate) or len(candidate) >= 200:
                return candidate
        elif re.match(r"^```(?:markdown|md)[ \t]*\r?\n", s, re.I):
            return inner.strip()
    return s


def _describe_empty_llm_reason(res: ChatResult | None) -> str:
    """将空内容响应翻译为可排查的中文原因，避免只看到笼统的 EMPTY_WIKI。"""
    if res is None:
        return "模型未返回响应"
    finish = str(getattr(res, "finish_reason", "") or "").strip().lower()
    raw = getattr(res, "raw", None)
    has_reasoning = False
    if isinstance(raw, dict):
        choices = raw.get("choices")
        if isinstance(choices, list) and choices and isinstance(choices[0], dict):
            msg = choices[0].get("message") or {}
            if isinstance(msg, dict):
                has_reasoning = bool(str(msg.get("reasoning_content") or msg.get("reasoning") or "").strip())
            if not finish:
                finish = str(choices[0].get("finish_reason") or "").strip().lower()
    if finish == "length" and has_reasoning:
        return "推理模型思考链耗尽输出预算（finish_reason=length），建议调大 AGENT_MAX_OUTPUT_TOKENS 或改用非推理模型"
    if finish == "length":
        return "模型输出触及长度上限被截断（finish_reason=length）"
    if finish in {"content_filter", "safety", "recitation"}:
        return f"模型响应被安全策略拦截（finish_reason={finish}）"
    if finish:
        return f"模型返回空导读（finish_reason={finish}）"
    return "模型返回空导读（网关返回空正文）"


def _mm_label(text: str, limit: int = 36) -> str:
    """清理 Mermaid 节点文本，避免括号/引号/尖括号破坏渲染。"""
    cleaned = (
        str(text or "")
        .replace('"', "")
        .replace("'", "")
        .replace("(", " ")
        .replace(")", " ")
        .replace("[", " ")
        .replace("]", " ")
        .replace("{", " ")
        .replace("}", " ")
        .replace("<", "")
        .replace(">", "")
        .replace("`", "")
        .strip()
    )
    cleaned = " ".join(cleaned.split())
    return cleaned[:limit] or "item"


_DIR_ROLE_MAP: dict[str, str] = {
    "backend": "后端服务与接口",
    "server": "后端服务",
    "api": "接口服务",
    "app": "应用主代码",
    "src": "核心源码",
    "frontend": "前端构建与静态资源",
    "frontend-src": "前端源码（SPA）",
    "web": "Web 前端",
    "client": "客户端",
    "ui": "界面层",
    "tests": "自动化测试套件",
    "test": "自动化测试",
    "docs": "设计与架构文档",
    "scripts": "运维与工具脚本",
    "deploy": "部署与环境配置",
    "skills": "平台 Skill 规范",
    "config": "配置目录",
    "pkg": "公共基础包",
    "internal": "内部领域模块",
    "cmd": "命令行入口",
}

_NOISE_FILES = {"__init__.py", "conftest.py", "setup.py"}


def _is_noise_path(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    low = path.lower()
    return (
        name in _NOISE_FILES
        or name.endswith((".d.ts", ".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx", "_test.py"))
        or name.startswith("test_")
        or "/test/" in low
        or low.startswith("tests/")
    )


def _dir_role(dirname: str) -> str:
    return _DIR_ROLE_MAP.get(dirname.lower(), "业务/功能目录")


def _file_info_map(repo_map: dict[str, Any]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for item in repo_map.get("files") or []:
        if isinstance(item, dict) and item.get("path"):
            out[str(item["path"])] = item
    return out


def _infer_file_role(path: str, summary: str = "") -> str:
    if summary and summary.strip():
        return summary.strip()[:64]
    name = path.rsplit("/", 1)[-1].lower()
    stem = name.rsplit(".", 1)[0]
    hints = (
        ("main", "应用启动与装配入口"),
        ("app", "前端根应用与路由容器"),
        ("auth", "用户认证与权限校验"),
        ("kb", "知识库管理与检索"),
        ("workspace", "云端工作空间与会话管理"),
        ("agent", "Agent 编排与工具执行"),
        ("graph", "状态图工作流编排"),
        ("schedule", "定时任务调度"),
        ("notification", "站内通知服务"),
        ("task", "任务生命周期管理"),
        ("csv", "CSV 数据分析与图表生成"),
        ("repo", "代码仓库体检与架构导读"),
        ("inspect", "网页检查与验收引擎"),
        ("store", "数据持久化存储层"),
        ("sqlite", "SQLite 数据库读写层"),
        ("model", "数据模型与接口契约"),
        ("config", "运行配置与环境变量管理"),
        ("llm", "大模型网关调用封装"),
        ("rag", "文本切分与混合检索"),
        ("sandbox", "沙箱环境适配客户端"),
        ("route", "HTTP 接口路由层"),
        ("api", "前端接口请求封装"),
        ("page", "页面视图组件"),
    )
    for key, label in hints:
        if key in stem or key in path.lower():
            return label
    return "模块实现文件"


def _short_module_node(path: str, summary: str = "") -> str:
    base = path.rsplit("/", 1)[-1]
    role = _infer_file_role(path, summary)
    short_role = role.split("，")[0].split("。")[0].split("（")[0][:12]
    return _mm_label(f"{short_role} · {base}", 28)


def _clean_dep_name(dep: str) -> str:
    return dep.split(">=")[0].split("==")[0].split("<")[0].split("[")[0].strip()


def _build_repo_mindmap(project_name: str, repo_map: dict[str, Any]) -> str:
    """基于 repo-map 确定性生成精简业务级 Mermaid 思维导图（避免长路径堆砌）。"""
    root_name = _mm_label(project_name or "代码仓库", 24)
    fmap = _file_info_map(repo_map)
    lines = ["```mermaid", "mindmap", f"  root(({root_name}))"]

    langs = list((repo_map.get("languages") or {}).items())[:4]
    if langs:
        lines.append("    技术栈与规模")
        lines.append(f"      共 {repo_map.get('total_files', 0)} 个文件")
        for lang, cnt in langs[:3]:
            lines.append(f"      {_mm_label(f'{lang} {cnt} 文件', 24)}")

    top_dirs = list((repo_map.get("top_directories") or {}).items())[:5]
    if top_dirs:
        lines.append("    目录分层")
        for d, cnt in top_dirs:
            lines.append(f"      {_mm_label(f'{_dir_role(d)} {d} {cnt}', 26)}")

    entries = [p for p in (repo_map.get("entrypoints") or []) if not _is_noise_path(p)][:3]
    routes = [p for p in (repo_map.get("route_files") or []) if not _is_noise_path(p)][:3]
    cores = [p for p in (repo_map.get("core_files") or []) if not _is_noise_path(p) and p not in entries and p not in routes][:4]
    if entries or routes or cores:
        lines.append("    核心模块")
        for p in entries[:2]:
            lines.append(f"      {_short_module_node(p, (fmap.get(p) or {}).get('summary', ''))}")
        for p in routes[:2]:
            lines.append(f"      {_short_module_node(p, (fmap.get(p) or {}).get('summary', ''))}")
        for p in cores[:3]:
            lines.append(f"      {_short_module_node(p, (fmap.get(p) or {}).get('summary', ''))}")

    deps = [_clean_dep_name(d) for d in (repo_map.get("dependencies") or [])[:5] if _clean_dep_name(d)]
    if deps:
        lines.append("    核心依赖")
        for dep_name in deps:
            lines.append(f"      {_mm_label(dep_name, 22)}")

    lines.append("```")
    return "\n".join(lines)


def _build_repo_flowchart(project_name: str, repo_map: dict[str, Any]) -> str:
    """基于 repo-map 确定性生成带 subgraph 分层的系统架构图（flowchart TD）。"""
    fmap = _file_info_map(repo_map)
    entries = [p for p in (repo_map.get("entrypoints") or []) if not _is_noise_path(p)][:3]
    routes = [p for p in (repo_map.get("route_files") or []) if not _is_noise_path(p)][:6]
    cores = [p for p in (repo_map.get("core_files") or []) if not _is_noise_path(p) and p not in entries and p not in routes][:6]
    deps = [_clean_dep_name(d) for d in (repo_map.get("dependencies") or [])[:5] if _clean_dep_name(d)]

    lines = ["```mermaid", "flowchart TD"]
    lines.append(f'  subgraph L0["{_mm_label(project_name or "代码仓库", 24)} · 入口与交互层"]')
    if entries:
        for idx, p in enumerate(entries[:2], 1):
            label = _short_module_node(p, (fmap.get(p) or {}).get("summary", ""))
            lines.append(f'    E{idx}["{label}"]')
    else:
        lines.append(f'    E1["{_mm_label(project_name or "应用入口", 24)}"]')
    lines.append("  end")

    prev_layer = "L0"
    if routes:
        lines.append('  subgraph L1["接口路由与页面层"]')
        sample_routes = ", ".join(p.rsplit("/", 1)[-1] for p in routes[:3])
        lines.append(f'    R1["接口与页面路由 共 {len(routes)} 个核心文件"]')
        lines.append(f'    R2["代表文件: {_mm_label(sample_routes, 34)}"]')
        lines.append("  end")
        lines.append(f"  {prev_layer} --> L1")
        prev_layer = "L1"

    if cores:
        lines.append('  subgraph L2["核心服务与数据编排层"]')
        for idx, p in enumerate(cores[:3], 1):
            label = _short_module_node(p, (fmap.get(p) or {}).get("summary", ""))
            lines.append(f'    C{idx}["{label}"]')
        lines.append("  end")
        lines.append(f"  {prev_layer} --> L2")
        prev_layer = "L2"

    if deps:
        lines.append('  subgraph L3["基础设施与关键依赖"]')
        lines.append(f'    D1["{_mm_label(" · ".join(deps), 42)}"]')
        lines.append("  end")
        lines.append(f"  {prev_layer} --> L3")

    lines.append("```")
    return "\n".join(lines)


def _deterministic_fallback_wiki(
    repo_url: str,
    project_name: str,
    test_status: str,
    test_message: str,
    repo_map: dict[str, Any],
    reason: str,
) -> str:
    fmap = _file_info_map(repo_map)
    langs = "、".join(f"{k} ({v})" for k, v in list((repo_map.get("languages") or {}).items())[:5]) or "未识别"
    deps_clean = [_clean_dep_name(d) for d in (repo_map.get("dependencies") or [])[:12] if _clean_dep_name(d)]
    deps_text = "、".join(f"`{d}`" for d in deps_clean) or "未识别"

    readme_summary = ""
    for rd in repo_map.get("readmes") or []:
        if isinstance(rd, dict) and rd.get("summary"):
            readme_summary = str(rd["summary"]).strip()
            break

    # 目录分层表（聚合至顶层目录，避免 40+ 行裸文件名堆砌）
    top_dir_rows = [
        f"| `{d}/` | {_dir_role(d)} | {cnt} |"
        for d, cnt in list((repo_map.get("top_directories") or {}).items())[:10]
    ]
    dir_table = (
        "\n".join(["| 顶层目录 | 角色定位 | 文件数 |", "| --- | --- | ---: |", *top_dir_rows])
        if top_dir_rows
        else "（单层平铺目录结构）"
    )

    # 核心模块职责表（过滤 __init__.py 等噪音，附真实中文职责说明与行数）
    seen_paths: set[str] = set()
    module_rows: list[str] = []

    def _add_rows(layer_name: str, paths: list[str], limit: int) -> None:
        added = 0
        for p in paths:
            if p in seen_paths or _is_noise_path(p):
                continue
            seen_paths.add(p)
            info = fmap.get(p) or {}
            role = _infer_file_role(p, str(info.get("summary") or ""))
            lines_cnt = int(info.get("lines") or 0)
            lines_label = f"{lines_cnt} 行" if lines_cnt > 0 else "-"
            module_rows.append(f"| {layer_name} | `{p}` | {role} | {lines_label} |")
            added += 1
            if added >= limit:
                break

    _add_rows("启动入口", list(repo_map.get("entrypoints") or []), 3)
    _add_rows("接口与页面", list(repo_map.get("route_files") or []), 5)
    _add_rows("核心服务", list(repo_map.get("core_files") or []), 6)

    module_table = (
        "\n".join(["| 所属层次 | 关键文件 | 职责说明 | 体量 |", "| --- | --- | --- | ---: |", *module_rows])
        if module_rows
        else "（未检测到显著分层源码文件）"
    )

    mindmap_block = _build_repo_mindmap(project_name, repo_map)
    flowchart_block = _build_repo_flowchart(project_name, repo_map)
    intro_line = f"{readme_summary}\n" if readme_summary else ""
    return "\n".join(
        [
            f"# {project_name or '代码仓库'} 架构导读",
            "",
            f"> 说明：{reason}。以下内容由源码职责注释与结构扫描自动聚合生成，所有路径均来自仓库真实文件。",
            "",
            "## 一、项目定位与全景思维导图",
            "",
            *( [intro_line] if intro_line else [] ),
            "| 维度 | 概览 |",
            "| --- | --- |",
            f"| 仓库地址 | {repo_url} |",
            f"| 代码规模 | 共 {repo_map.get('total_files', 0)} 个文件（{langs}） |",
            f"| 核心依赖（{repo_map.get('dependency_source') or '自动探测'}） | {deps_text} |",
            f"| 本次体检结论 | `{test_status}` — {test_message} |",
            "",
            mindmap_block,
            "",
            "## 二、系统分层架构图",
            "",
            flowchart_block,
            "",
            "## 三、目录分层概览",
            "",
            dir_table,
            "",
            "## 四、关键入口与核心模块职责",
            "",
            module_table,
            "",
            "## 五、本次体检联动（确定性结论）",
            f"- 体检状态：`{test_status}` — {test_message}",
            "",
        ]
    )


def run_repo_wiki_graph(
    *,
    repo_url: str,
    project_name: str,
    test_status: str,
    test_message: str,
    repo_map: dict[str, Any],
    read_file_fn: Callable[[str, int, int], str],
    search_repo_fn: Callable[[str], list[dict[str, Any]]],
    strong_llm: LLMClient | None = None,
    fast_llm: LLMClient | None = None,
    max_trace_steps: int | None = None,
    checkpointer=None,
    thread_id: str | None = None,
) -> dict[str, Any]:
    """运行 6 步轻量 DeepWiki 状态图，返回 repo_wiki.md、引用校验报告与状态元数据。"""
    trace_limit = max(1, min(8, int(max_trace_steps or settings.REPO_WIKI_MAX_TRACE_STEPS)))
    llm_strong = strong_llm
    llm_fast = fast_llm or strong_llm
    llm_ready = bool(llm_strong is not None and getattr(llm_strong, "available", lambda: False)())

    if not llm_ready:
        md = _deterministic_fallback_wiki(
            repo_url, project_name, test_status, test_message, repo_map, "未配置大模型密钥，已降级输出静态骨架导读"
        )
        cite = verify_wiki_citations(md, repo_map)
        return {
            "wiki_markdown": md,
            "citation_report": cite,
            "wiki_status": "degraded",
            "wiki_error": "LLM_NOT_CONFIGURED",
            "trace_steps": 0,
            "token_usage": {},
        }

    assert llm_strong is not None
    assert llm_fast is not None

    def _call_tools_llm(client: LLMClient, msgs: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> ChatResult:
        if tools:
            max_out = 1600
            req_timeout = min(60, max(30, int(getattr(settings, "LLM_TIMEOUT_SECONDS", 120))))
        else:
            max_out = max(4096, int(getattr(settings, "AGENT_MAX_OUTPUT_TOKENS", 8192)))
            req_timeout = max(90, min(180, int(getattr(settings, "LLM_TIMEOUT_SECONDS", 180))))
        if hasattr(client, "chat_with_tools"):
            return client.chat_with_tools(msgs, tools=tools, max_tokens=max_out, timeout=req_timeout)
        return client.chat(msgs, max_tokens=max_out, timeout=req_timeout)

    def init_trace_node(state: RepoWikiState) -> RepoWikiState:
        map_text = _compact_repo_map_prompt(state["repo_map"])
        sys_prompt = (
            "你是资深架构师，正在为 BoxPilot 代码仓库体检执行「有界 ReAct 源码追踪」（最多 "
            f"{trace_limit} 步工具调用）。\n"
            "请以 repo-map.json 为地图，重点追踪并核实以下 5 个问题的真实实现：\n"
            "1) 项目整体如何启动与运行（入口/配置/主流程）；\n"
            "2) 前后端或模块间如何通信（API 路由/接口契约）；\n"
            "3) 核心能力在哪些模块注册与实现；\n"
            "4) 数据如何流转与持久化（模型/存储）；\n"
            "5) 新增功能时应该修改哪些文件。\n"
            "约束：禁止凭文件名猜测；只读最关键的 3-6 个核心文件切片；收集足够证据后立刻输出简明追踪笔记（不再调工具）。"
        )
        user_prompt = (
            f"仓库：{state['repo_url']}（项目名：{state.get('project_name') or '未识别'}）\n"
            f"确定性体检结论：{state.get('test_status')} - {state.get('test_message')}\n\n"
            f"确定性静态骨架 repo-map.json：\n{map_text}"
        )
        return {
            "trace_messages": [
                {"role": "system", "content": sys_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "trace_steps": 0,
            "seen_sigs": {},
            "trace_notes": [],
            "pending_calls": [],
            "verify_retries": 0,
            "token_usage": {},
        }

    def trace_agent_node(state: RepoWikiState) -> RepoWikiState:
        steps = int(state.get("trace_steps") or 0)
        if steps >= trace_limit:
            return {"pending_calls": []}
        msgs = list(state.get("trace_messages") or [])
        try:
            res = _call_tools_llm(llm_fast, msgs, TRACE_TOOL_SCHEMAS)
        except (LLMError, Exception) as exc:  # noqa: BLE001
            return {"pending_calls": [], "wiki_error": str(exc)[:200]}

        usage = _merge_usage(state.get("token_usage") or {}, res.usage)
        if not res.tool_calls:
            notes = list(state.get("trace_notes") or [])
            if (res.text or "").strip():
                notes.append({"type": "trace_summary", "content": res.text.strip()[:4000]})
            return {"token_usage": usage, "trace_notes": notes, "pending_calls": []}

        calls = [
            {
                "id": tc.id,
                "name": tc.name,
                "arguments": tc.arguments,
                "raw_arguments": tc.raw_arguments or json.dumps(tc.arguments, ensure_ascii=False),
            }
            for tc in res.tool_calls[:2]
        ]
        assistant_msg = {
            "role": "assistant",
            "content": res.text or "",
            "tool_calls": [
                {"id": c["id"], "type": "function", "function": {"name": c["name"], "arguments": c["raw_arguments"]}}
                for c in calls
            ],
        }
        return {"trace_messages": msgs + [assistant_msg], "token_usage": usage, "pending_calls": calls}

    def trace_tools_node(state: RepoWikiState) -> RepoWikiState:
        msgs = list(state.get("trace_messages") or [])
        notes = list(state.get("trace_notes") or [])
        seen = dict(state.get("seen_sigs") or {})
        steps = int(state.get("trace_steps") or 0)

        for tc in state.get("pending_calls") or []:
            steps += 1
            tname = str(tc["name"])
            targs = tc.get("arguments") if isinstance(tc.get("arguments"), dict) else {}
            sig = hashlib.sha256(f"{tname}:{json.dumps(targs, sort_keys=True, ensure_ascii=False)}".encode()).hexdigest()[:16]
            seen[sig] = seen.get(sig, 0) + 1
            if seen[sig] >= 2:
                out_obj: dict[str, Any] = {"ok": False, "error": "重复调用已拦截，请阅读其他核心文件或直接总结。"}
            elif tname == "read_repo_file":
                rel = str(targs.get("path") or "").strip()
                s_ln = max(1, int(targs.get("start_line") or 1))
                e_ln = min(s_ln + 119, max(s_ln, int(targs.get("end_line") or (s_ln + 99))))
                content = read_file_fn(rel, s_ln, e_ln)[:4500]
                out_obj = {"ok": bool(content), "path": rel, "start_line": s_ln, "end_line": e_ln, "content": content or "文件为空或不存在"}
                if content:
                    notes.append({"type": "file_slice", "path": rel, "range": f"L{s_ln}-L{e_ln}", "snippet": content[:1800]})
            elif tname == "search_repo":
                q = str(targs.get("query") or "").strip()
                hits = search_repo_fn(q)[:12]
                out_obj = {"ok": True, "query": q, "hits": hits}
                if hits:
                    notes.append({"type": "search", "query": q, "hits": hits[:8]})
            else:
                out_obj = {"ok": False, "error": f"未知追踪工具：{tname}"}

            msgs.append({"role": "tool", "tool_call_id": str(tc["id"]), "name": tname, "content": json.dumps(out_obj, ensure_ascii=False)})
            if steps >= trace_limit:
                break

        return {"trace_messages": msgs, "trace_notes": notes, "seen_sigs": seen, "trace_steps": steps, "pending_calls": []}

    def write_wiki_node(state: RepoWikiState) -> RepoWikiState:
        map_text = _compact_repo_map_prompt(state["repo_map"])
        notes_text = json.dumps(state.get("trace_notes") or [], ensure_ascii=False, indent=2)[:6000]
        retry_note = ""
        prev_cite = state.get("citation_report") or {}
        if prev_cite.get("invalid"):
            bad_list = json.dumps(prev_cite["invalid"], ensure_ascii=False)
            retry_note = (
                f"\n\n【重要修正要求】上一稿存在以下不存在或越界的文件/行号引用，必须删除或修正为 repo-map.json 中的真实路径与有效行号：\n{bad_list}"
            )

        prompt = (
            "请基于以下「确定性静态骨架」和「有界 ReAct 真实源码追踪笔记」，"
            "撰写一份通俗易懂、高信息密度且可视化的中文项目架构导读（DeepWiki 风格，Markdown 格式）。\n"
            "必须严格包含以下 5 个章节：\n"
            "## 一、项目全景思维导图与核心定位（用 2-3 句话讲清项目定位；附 1 张精简的 ```mermaid mindmap``` 思维导图——仅 3-4 个一级分支、总数不超过 18 个简短中文节点，禁止把长文件路径堆进思维导图；再附 1 张使用 `subgraph` 分层的 ```mermaid flowchart TD``` 模块架构图）\n"
            "## 二、整体如何启动与运行（从入口到核心请求/任务主链路）\n"
            "## 三、核心模块职责、通信与数据流转（按业务领域用 Markdown 表格聚合说明，严禁机械堆砌文件名清单或罗列 `__init__.py`、大段原始目录树）\n"
            "## 四、二次开发与新增功能修改指南（按常见扩展场景明确列出应修改的 2-4 个真实文件）\n"
            "## 五、本次体检联动与风险提示（严格引用原始体检结论，绝不篡改）\n\n"
            "强约束：所有代码文件路径与行号必须用反引号包裹（例如 `backend/main.py:L1-L40`），且必须真实存在于静态骨架中；未核实细节请明示“待核查”。不要把 repo-map.json 放进反引号。\n"
            f"{retry_note}\n\n"
            f"### 确定性体检结论\n- 仓库：{state['repo_url']}\n- 状态：{state['test_status']}（{state['test_message']}）\n\n"
            f"### 静态骨架\n{map_text}\n\n"
            f"### 真实源码追踪笔记\n{notes_text}"
        )

        concise_map = _compact_repo_map_prompt(state["repo_map"], max_chars=3200)
        concise_notes = notes_text[:2400]
        concise_prompt = (
            "请直接输出一份简洁清晰的中文项目架构导读（Markdown 格式，不要输出额外开场白），"
            "严格基于下方仓库骨架与追踪笔记写作，包含以下 5 个二级标题：\n"
            "## 一、项目定位与核心技术栈\n"
            "## 二、启动入口与主运行链路\n"
            "## 三、核心模块职责与数据流转（使用 Markdown 表格）\n"
            "## 四、二次开发修改指南\n"
            "## 五、本次体检结论与风险提示\n\n"
            "约束：所有文件路径用反引号包裹且必须来自下方静态骨架；无法确认的细节写“待核查”。\n"
            f"{retry_note}\n\n"
            f"仓库：{state['repo_url']} | 体检结论：{state['test_status']}（{state['test_message']}）\n"
            f"静态骨架：\n{concise_map}\n\n"
            f"源码追踪笔记：\n{concise_notes}"
        )

        sys_msg = {"role": "system", "content": "你是严谨的中文技术文档与代码架构导读专家，严格基于真实源码证据写作，零编造。"}
        usage = dict(state.get("token_usage") or {})
        md = ""
        first_err: Exception | None = None
        last_res: ChatResult | None = None

        try:
            res = _call_tools_llm(llm_strong, [sys_msg, {"role": "user", "content": prompt}], None)
            last_res = res
            usage = _merge_usage(usage, res.usage)
            md = (res.text or "").strip()
        except (LLMError, Exception) as exc:  # noqa: BLE001
            first_err = exc

        # 首次调用失败或返回空正文（常见于推理模型思考链耗尽 max_tokens 或长提示词触发网关空包）：
        # 使用精简提示词自动补救一次（优先切换备用/快模型，否则原地精简重试一次）。
        if not md and getattr(first_err, "code", None) != "LLM_NOT_CONFIGURED":
            recovery_client = (
                llm_fast
                if (llm_fast is not llm_strong and getattr(llm_fast, "available", lambda: True)())
                else llm_strong
            )
            try:
                res2 = _call_tools_llm(recovery_client, [sys_msg, {"role": "user", "content": concise_prompt}], None)
                last_res = res2
                usage = _merge_usage(usage, res2.usage)
                md = (res2.text or "").strip()
            except (LLMError, Exception) as exc2:  # noqa: BLE001
                if first_err is None:
                    first_err = exc2

        try:
            md = _unwrap_markdown_fence(md)
            if not md:
                if first_err is not None:
                    raise first_err
                raise LLMError("EMPTY_WIKI", _describe_empty_llm_reason(last_res))
            # 确保 Wiki 始终包含可渲染的全景思维导图与分层架构图（若模型漏写则自动注入确定性图表）
            if (state.get("repo_map") or {}).get("total_files", 0) > 0:
                if "mindmap" not in md:
                    mm = _build_repo_mindmap(state.get("project_name") or "", state["repo_map"])
                    md = f"{md}\n\n## 附：项目全景思维导图\n\n{mm}\n"
                if "flowchart" not in md and "graph " not in md:
                    fc = _build_repo_flowchart(state.get("project_name") or "", state["repo_map"])
                    md = f"{md}\n\n## 附：系统分层架构图\n\n{fc}\n"
            return {"wiki_markdown": md, "token_usage": usage, "wiki_status": "ready", "wiki_error": ""}
        except (LLMError, Exception) as exc:  # noqa: BLE001
            err_code = getattr(exc, "code", None) or type(exc).__name__
            err_msg = str(getattr(exc, "message", None) or exc).strip()[:220]
            fallback = _deterministic_fallback_wiki(
                state["repo_url"],
                state.get("project_name") or "",
                state.get("test_status") or "",
                state.get("test_message") or "",
                state["repo_map"],
                f"模型导读生成失败（{err_code}：{err_msg}），已降级为静态骨架导读",
            )
            return {"wiki_markdown": fallback, "wiki_status": "degraded", "wiki_error": f"{err_code}: {err_msg}"[:240]}

    def citation_verify_node(state: RepoWikiState) -> RepoWikiState:
        md = state.get("wiki_markdown") or ""
        report = verify_wiki_citations(md, state["repo_map"])
        retries = int(state.get("verify_retries") or 0)
        if not report["passed"] and retries >= 1:
            # 超过重试上限时，在文末透明披露未核实引用，绝不隐瞒
            bad_lines = "\n".join(
                f"- {item['citation']}：{item['reason']}（待人工核查）"
                for item in report["invalid"][:10]
            )
            md = md.rstrip() + "\n\n---\n### 引用自动核验说明\n以下路径未能与静态骨架精确匹配，请以仓库实际文件为准：\n" + bad_lines + "\n"
        return {"wiki_markdown": md, "citation_report": report, "verify_retries": retries + (0 if report["passed"] else 1)}

    def route_after_trace_agent(state: RepoWikiState) -> str:
        if state.get("pending_calls") and int(state.get("trace_steps") or 0) < trace_limit:
            return "trace_tools_node"
        return "write_wiki_node"

    def route_after_trace_tools(state: RepoWikiState) -> str:
        if int(state.get("trace_steps") or 0) >= trace_limit:
            return "write_wiki_node"
        return "trace_agent_node"

    def route_after_verify(state: RepoWikiState) -> str:
        report = state.get("citation_report") or {}
        if not report.get("passed") and int(state.get("verify_retries") or 0) <= 1 and state.get("wiki_status") == "ready":
            return "write_wiki_node"
        return END

    builder = StateGraph(RepoWikiState)
    builder.add_node("init_trace_node", init_trace_node)
    builder.add_node("trace_agent_node", trace_agent_node)
    builder.add_node("trace_tools_node", trace_tools_node)
    builder.add_node("write_wiki_node", write_wiki_node)
    builder.add_node("citation_verify_node", citation_verify_node)

    builder.add_edge(START, "init_trace_node")
    builder.add_edge("init_trace_node", "trace_agent_node")
    builder.add_conditional_edges(
        "trace_agent_node",
        route_after_trace_agent,
        {"trace_tools_node": "trace_tools_node", "write_wiki_node": "write_wiki_node"},
    )
    builder.add_conditional_edges(
        "trace_tools_node",
        route_after_trace_tools,
        {"trace_agent_node": "trace_agent_node", "write_wiki_node": "write_wiki_node"},
    )
    builder.add_edge("write_wiki_node", "citation_verify_node")
    builder.add_conditional_edges(
        "citation_verify_node",
        route_after_verify,
        {"write_wiki_node": "write_wiki_node", END: END},
    )

    graph = builder.compile(checkpointer=checkpointer)
    config = {"configurable": {"thread_id": thread_id or f"wiki-{hashlib.sha256(repo_url.encode()).hexdigest()[:10]}"}}
    final_state = graph.invoke(
        {
            "repo_url": repo_url,
            "project_name": project_name,
            "test_status": test_status,
            "test_message": test_message,
            "repo_map": repo_map,
        },
        config=config,
    )
    return {
        "wiki_markdown": final_state.get("wiki_markdown") or "",
        "citation_report": final_state.get("citation_report") or {},
        "wiki_status": final_state.get("wiki_status") or "ready",
        "wiki_error": final_state.get("wiki_error") or "",
        "trace_steps": int(final_state.get("trace_steps") or 0),
        "token_usage": final_state.get("token_usage") or {},
    }
