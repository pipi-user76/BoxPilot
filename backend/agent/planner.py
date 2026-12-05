"""文件职责：多任务卡片合并、残余提示词抽取与自然语言多任务意图识别编排器。

职责边界：
- 当用户通过 1~N 张快捷任务卡片定义任务，或在卡片提示词之外手动补充新要求，
  或完全不通过卡片直接用自然语言提出单个/多个复合任务时，统一拆解为：
  1) 可直接确定性执行的有序子任务清单（去重、不重复跑已覆盖目标）；
  2) 是否需要单轮解读，或需要进入 ReAct 状态图继续调用工具/跨任务综合。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any


URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
REPO_URL_RE = re.compile(
    r"https?://(?:www\.)?(?:github\.com|gitee\.com|gitlab\.com)/[^/\s]+/[^/\s]+",
    re.I,
)
CUSTOM_CODE_RE = re.compile(r"python|写脚本|脚本|写代码|exec_python", re.I)
COMPARE_RE = re.compile(r"对比|比较|差异|\bvs\b", re.I)
REPO_INTENT_RE = re.compile(r"仓库检查|检查仓库|仓库体检|代码体检|架构导读|deepwiki|wiki|检查代码|体检仓库|测一下仓库|跑一下测试", re.I)
WIKI_INTENT_RE = re.compile(r"导读|wiki|deepwiki|架构", re.I)
ACCEPT_INTENT_RE = re.compile(r"网页验收|验收网页|网页检查|检查网页|页面验收|巡检|验收", re.I)
DEEP_RESEARCH_RE = re.compile(r"深度研究|深研|deep\s*research|专题调研|系统调研|行业调研|技术选型|专题研究|多源交叉验证", re.I)
EXPLICIT_WEB_DIGEST_RE = re.compile(r"整理网页|网页整理|总结网页|提取网页|抓取网页|网页摘要|网页导读|分析网页|阅读网页", re.I)
DIGEST_INTENT_RE = re.compile(r"整理网页|网页整理|总结网页|提取网页|抓取网页|网页摘要|网页导读|整理|总结|提取|抓取|导读|阅读|看看|分析网页", re.I)
CSV_INTENT_RE = re.compile(r"csv|数据分析|数据画像|统计分析|分析数据|画图|图表|趋势图|柱状图|饼图|表格分析", re.I)
CSV_EXPLICIT_FULL_RE = re.compile(r"(?:重新)?分析\s+[^\n]{1,120}|请完成\s*csv|重新生成.*报告|重新分析", re.I)

# 定制内容/定制产物需求信号：只要用户额外提示词包含以下具体提取、统计、分析或产物要求，
# 就不能只交付固定模板产物或做纯聊天解读，必须保留基础产物后进入 ReAct 产出用户定制内容/产物。
CUSTOM_DELIVERABLE_SIGNAL_RE = re.compile(
    r"提取|抽取|统计|词频|高频|关键词|频次|计数|占比|排名|分布|均值|中位数|趋势|异常|复购|留存|"
    r"作者|标签|价格|参数|套餐|条款|明细|清单|表格|矩阵|大纲|对比表|整改|建议清单|决策|"
    r"输出.*(?:报告|文档|表|清单|图|csv|json|markdown|md)|"
    r"生成.*(?:报告|文档|表|清单|图|csv|json|markdown|md|摘要|方案|手册)|"
    r"整理成|汇总成|做成|转成|导出|筛选|过滤|分组|聚合|按.*(?:对比|统计|汇总|分类|排序)",
    re.I,
)

# 强工具/跨任务编排信号：出现时不能被单轮无工具解读拦截，必须进入 ReAct 编排器
REACT_TOOL_SIGNAL_RE = re.compile(
    r"知识库|历史归档|对照知识库|查一下资料|检索资料|"
    r"结合.*(?:对比|分析|评估|汇总|生成|输出|整理|建议|报告)|"
    r"汇总成一份|综合(?:对比|分析|评估|报告|总结)|交叉(?:对比|验证|分析)|"
    r"导出.*(?:csv|表格|明细)|筛选.*(?:导出|清单)|"
    r"生成.*(?:定制|新)?图表|画一张|绘制|"
    r"根据.*(?:pdf|文档|手册|合同|资料)|读取.*(?:pdf|文档|文件)",
    re.I,
)

# 独立可执行动作词（用于识别残余文本里是否包含“未覆盖的新任务”而非纯简单追问）
NEW_TASK_ACTION_RE = re.compile(
    r"检查|验收|巡检|整理|抓取|提取|对比|比较|深研|深度研究|调研|检索|搜索|查询|"
    r"筛选|统计|计算|核对|排查|分析|生成.*报告|写一份|制作|导出|汇总成",
    re.I,
)

# 轻量单轮解读追问信号（无需额外工具，直接基于已有确定性产物回答）
LIGHT_INTERPRET_RE = re.compile(
    r"^(?:并|并且|同时|另外|顺便|请|麻烦|再)?(?:帮我)?(?:重点|主要|顺便|额外|简单|简要)?(?:总结|解释|说明|补充|关注|提炼|看看|分析一下|概括|点评|梳理)",
    re.I,
)

CSV_SPECIFIC_FOLLOWUP_RE = re.compile(
    r"为什么|对比.*原因|哪个门店|哪些品类|预测|同比|环比|帮我算一下|找出.*最高|排名前",
    re.I,
)

# 多任务子句切分连接词（仅用于切分独立子任务，不破坏 URL 内部）
_CONNECTOR_SPLIT_RE = re.compile(
    r"(?:\s*[；;。！？!?]\s*|"
    r"[，,]?\s*(?:同时(?:帮我|请)?|另外(?:帮我|请)?|此外(?:帮我|请)?|顺便(?:帮我|请)?|"
    r"然后再(?:帮我|请)?|并且再(?:帮我|请)?|接着(?:帮我|请)?|再帮我|再顺便|最后再(?:帮我|请)?))",
    re.I,
)
_LIST_PREFIX_RE = re.compile(r"^\s*(?:\d+[.、)）]|[(（]\d+[)）]|[-•*]|[一二三四五六七八九十]+[、.．])\s*")


@dataclass
class PlannedWorkflow:
    task_type: str
    params: dict[str, Any]
    skill: str | None = None
    source: str = "skill_fast_path"

    def to_tool_args(self) -> dict[str, Any]:
        return {"task_type": self.task_type, "params": dict(self.params)}


@dataclass
class OrchestrationPlan:
    workflows: list[PlannedWorkflow] = field(default_factory=list)
    residual_prompt: str = ""
    custom_requirements: str = ""
    direct_deliver: bool = False
    needs_react: bool = False
    needs_interpretation: bool = False
    react_guidance: str = ""
    card_count: int = 0
    natural_added_count: int = 0


def _clean_url(raw: str) -> str:
    return raw.strip().rstrip(".,;:!?)】）》\"'`")


def _extract_urls(text: str) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for m in URL_RE.findall(text or ""):
        u = _clean_url(m)
        key = u.lower()
        if u and key not in seen:
            seen.add(key)
            found.append(u)
    return found


def _workflow_target_keys(task_type: str, params: dict[str, Any]) -> list[tuple[str, str]]:
    """提取工作流的核心目标键，用于跨卡片/自然语言去重，避免同一目标重复执行。"""
    tt = (task_type or "").upper()
    if tt == "REPO_CHECK":
        repo = _clean_url(str(params.get("repo_url") or "")).lower().removesuffix(".git")
        return [(tt, repo)] if repo else []
    if tt == "WEB_COMPARE":
        urls = sorted(_clean_url(str(u)).lower() for u in (params.get("urls") or []) if str(u).strip())
        return [(tt, "|".join(urls))] if urls else []
    if tt == "WEB_ACCEPTANCE":
        u = _clean_url(str(params.get("url") or "")).lower()
        return [(tt, u)] if u else []
    if tt == "WEB_DIGEST":
        if params.get("mode") == "deep_research":
            goal = re.sub(r"\s+", " ", str(params.get("research_goal") or "")).strip().lower()[:120]
            return [("DEEP_RESEARCH", goal)] if goal else []
        u = _clean_url(str(params.get("url") or "")).lower()
        return [(tt, u)] if u else []
    if tt == "CSV_ANALYSIS":
        files = sorted(str(f).strip().lower() for f in (params.get("filenames") or []) if str(f).strip())
        return [(tt, "|".join(files) or "*")]
    return []


def _collect_covered_urls(workflows: list[PlannedWorkflow]) -> set[str]:
    covered: set[str] = set()
    for wf in workflows:
        p = wf.params or {}
        for key in ("url", "repo_url"):
            val = _clean_url(str(p.get(key) or "")).lower().removesuffix(".git")
            if val:
                covered.add(val)
        urls = p.get("urls")
        if isinstance(urls, list):
            for u in urls:
                val = _clean_url(str(u)).lower().removesuffix(".git")
                if val:
                    covered.add(val)
    return covered


def extract_residual_prompt(question: str, card_prompts: list[str]) -> str:
    """从完整提示词中剥离已绑定卡片生成的标准提示词，提取用户手动补充/新增的内容。"""
    remaining = (question or "").strip()
    if not remaining or not card_prompts:
        return remaining
    for cp in card_prompts:
        base = (cp or "").strip()
        if not base:
            continue
        if base in remaining:
            remaining = remaining.replace(base, "\n", 1)
            continue
        # 兼容用户把句末标点改掉（如“比较两个网页。”改成“比较两个网页，并重点补充...”）
        trimmed_base = base.rstrip("。！？!?;；，, ")
        if trimmed_base and len(trimmed_base) >= 4 and trimmed_base in remaining:
            remaining = remaining.replace(trimmed_base, "\n", 1)
    lines = [
        re.sub(r"^[，,、；;。:：\s]+", "", line).strip()
        for line in remaining.splitlines()
    ]
    lines = [line for line in lines if line]
    return "\n".join(lines).strip()


def split_task_clauses(text: str) -> list[str]:
    """将用户输入拆分为有序子任务分段，同时保护 URL 内部字符不被误切。"""
    raw = (text or "").strip()
    if not raw:
        return []
    # 先用占位符保护 URL，避免句号/分号/连接词规则切坏 URL
    url_placeholders: dict[str, str] = {}

    def _mask_url(match: re.Match[str]) -> str:
        token = f"__URL_TOKEN_{len(url_placeholders)}__"
        url_placeholders[token] = match.group(0)
        return token

    masked = URL_RE.sub(_mask_url, raw)

    clauses: list[str] = []
    for raw_line in masked.splitlines():
        line = _LIST_PREFIX_RE.sub("", raw_line.strip()).strip()
        if not line:
            continue
        for piece in _CONNECTOR_SPLIT_RE.split(line):
            cleaned = _LIST_PREFIX_RE.sub("", piece.strip()).strip("，,；;。 ")
            if not cleaned:
                continue
            for tok, orig in url_placeholders.items():
                cleaned = cleaned.replace(tok, orig)
            clauses.append(cleaned)
    return clauses


def _is_light_interpretation(text: str) -> bool:
    """判断残余文本是否仅是极简轻量解读/追问（不需要提取/统计/生成定制产物，无需调用新工具）。"""
    clean = (text or "").strip()
    if not clean:
        return False
    if _extract_urls(clean):
        return False
    if CUSTOM_CODE_RE.search(clean) or REACT_TOOL_SIGNAL_RE.search(clean) or CUSTOM_DELIVERABLE_SIGNAL_RE.search(clean):
        return False
    if DEEP_RESEARCH_RE.search(clean):
        return False
    # 明确是简短追问或解释请求（如“额外解释”、“重点总结门店表现”、“并重点补充价格差异”）
    if len(clean) <= 24 and not re.search(r"检查|验收|巡检|抓取|爬取|深研|调研|检索|搜索|导出|写代码|脚本", clean, re.I):
        return True
    if len(clean) <= 36 and LIGHT_INTERPRET_RE.search(clean) and not re.search(
        r"检查|验收|巡检|抓取|深研|调研|检索|搜索|导出|写脚本|知识库", clean, re.I
    ):
        return True
    return False


_STANDARD_TRIGGER_STRIP_RE = re.compile(
    r"(?:请帮我|帮我|请|麻烦)?(?:"
    r"页面\s*\d+\s*[:：]?|网页\s*\d+\s*[:：]?|链接\s*\d+\s*[:：]?|网址\s*\d*\s*[:：]?|来源\s*\d+\s*[:：]?|"
    r"并生成(?:代码)?架构导读|生成(?:代码)?架构导读|架构导读|deepwiki|wiki|"
    r"检查仓库|仓库检查|仓库体检|代码体检|"
    r"网页验收|验收网页|网页检查|检查网页|页面验收|巡检|"
    r"整理网页|网页整理|总结网页|抓取网页|网页导读|"
    r"多网页对比|多页对比|网页对比|横向对比|对比以下(?:两个|多个)?(?:网页|页面|链接)?|比较以下(?:两个|多个)?(?:网页|页面|链接)?|"
    r"请完成\s*csv\s*数据分析|csv\s*数据分析|数据分析|分析数据|核对缺失、?重复与指标并交付报告和图表|使用资料[:：]\s*\S+|"
    r"同时|另外|顺便|并且|以及|和|与|两个|多个|网页|页面|链接|对比|比较|整理|分析"
    r")",
    re.I,
)


def extract_custom_requirements(text: str, workflows: list[PlannedWorkflow]) -> str:
    """从自然语言输入中剥离 URL 与通用触发词，判断用户是否主动提出了具体的定制内容/产物要求。"""
    raw = (text or "").strip()
    if not raw or not workflows:
        return ""
    # 深度研究本身已把研究目标完整传给 deep_research_graph；仅在显式要求额外定制产物/脚本/知识库时进入 ReAct
    if all(w.task_type == "WEB_DIGEST" and (w.params or {}).get("mode") == "deep_research" for w in workflows):
        if CUSTOM_CODE_RE.search(raw) or REACT_TOOL_SIGNAL_RE.search(raw):
            return raw
        return ""

    kept_lines: list[str] = []
    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        # 去掉 URL 后的剩余内容
        without_urls = URL_RE.sub(" ", line)
        # 去掉纯标准触发骨架词与标点，检查是否还有真实业务定制诉求
        skeleton_stripped = _STANDARD_TRIGGER_STRIP_RE.sub(" ", without_urls)
        skeleton_stripped = re.sub(r"[\s,，。、；;:：()（）【】\[\]\"'`·\-—_!?！？]+", "", skeleton_stripped)
        if not skeleton_stripped:
            continue
        # 若该行只剩下文件名（如 "normal.csv"）也视为标准参数而非定制要求
        if re.fullmatch(r"[A-Za-z0-9_.\-]+\.csv", skeleton_stripped, re.I):
            continue
        # 保留原始可读行（去掉 URL 与“页面1：”等定位前缀）给 LLM 作为清晰要求
        cleaned_line = re.sub(r"^(?:页面|网页|链接|网址|来源)\s*\d+\s*[:：]\s*", "", without_urls).strip(" ，,；;。")
        if cleaned_line and (
            CUSTOM_DELIVERABLE_SIGNAL_RE.search(cleaned_line)
            or REACT_TOOL_SIGNAL_RE.search(cleaned_line)
            or CUSTOM_CODE_RE.search(cleaned_line)
            or len(skeleton_stripped) >= 6
        ):
            kept_lines.append(cleaned_line)
    return "\n".join(kept_lines).strip()


def _detect_clause_workflows(
    clause: str,
    *,
    csv_names: list[str],
    supported_types: set[str],
    already_profiled_csv: bool,
    csv_already_planned: bool,
    covered_targets: set[tuple[str, str]],
    covered_urls: set[str],
    full_question: str,
) -> tuple[list[PlannedWorkflow], bool]:
    """解析单个任务分段，返回 (命中的确定性工作流列表, 该分段是否已被完全覆盖)。"""
    # 明确要求写自定义 Python 代码/脚本的分段保留给 ReAct
    if CUSTOM_CODE_RE.search(clause):
        return [], False

    planned: list[PlannedWorkflow] = []
    urls = _extract_urls(clause)

    def _add(wf: PlannedWorkflow) -> bool:
        keys = _workflow_target_keys(wf.task_type, wf.params)
        if keys and all(k in covered_targets for k in keys):
            return False
        for k in keys:
            covered_targets.add(k)
        for u in _collect_covered_urls([wf]):
            covered_urls.add(u)
        planned.append(wf)
        return True

    # 1) 含 URL 的分段（支持单段混合多个 URL 或不同类型目标）
    if urls:
        repo_urls = [u for u in urls if REPO_URL_RE.match(u)]
        web_urls = [u for u in urls if not REPO_URL_RE.match(u)]

        # 1a) 代码仓库检查 / 架构导读（若用户明确要求“整理网页/抓取网页”且未提仓库体检，则交由 WEB_DIGEST，不劫持）
        if repo_urls and "REPO_CHECK" in supported_types:
            is_repo_explicit = bool(REPO_INTENT_RE.search(clause))
            is_web_accept_only = bool(ACCEPT_INTENT_RE.search(clause)) and not is_repo_explicit
            is_web_compare_only = len(urls) >= 2 and bool(COMPARE_RE.search(clause)) and not is_repo_explicit
            is_web_digest_only = bool(EXPLICIT_WEB_DIGEST_RE.search(clause)) and not is_repo_explicit
            if is_repo_explicit or (not is_web_accept_only and not is_web_compare_only and not is_web_digest_only and not web_urls):
                want_wiki = bool(WIKI_INTENT_RE.search(clause))
                for repo_u in repo_urls:
                    if repo_u.lower().removesuffix(".git") in covered_urls and ("REPO_CHECK", repo_u.lower().removesuffix(".git")) in covered_targets:
                        continue
                    _add(
                        PlannedWorkflow(
                            task_type="REPO_CHECK",
                            skill="repo-wiki-guide" if want_wiki else None,
                            params={
                                "repo_url": repo_u,
                                "install_deps": True,
                                "allow_version_mismatch": True,
                                "generate_wiki": want_wiki,
                            },
                        )
                    )
            else:
                # 明确把 GitHub 页面当作网页对比/验收对象
                web_urls = urls

        # 1b) 非仓库网页 URL：深度研究优先（避免带“对比”+多链接的深研被误劫持为普通对比）-> 对比 -> 验收 -> 单页整理
        if web_urls:
            if "WEB_DIGEST" in supported_types and DEEP_RESEARCH_RE.search(clause):
                _add(
                    PlannedWorkflow(
                        task_type="WEB_DIGEST",
                        skill="web-deep-research",
                        params={
                            "mode": "deep_research",
                            "research_goal": clause[:240],
                            "urls": web_urls[:5],
                        },
                    )
                )
            elif len(web_urls) >= 2 and "WEB_COMPARE" in supported_types and COMPARE_RE.search(clause):
                _add(
                    PlannedWorkflow(
                        task_type="WEB_COMPARE",
                        params={"urls": web_urls[:5]},
                    )
                )
            elif "WEB_ACCEPTANCE" in supported_types and ACCEPT_INTENT_RE.search(clause):
                for u in web_urls[:5]:
                    _add(
                        PlannedWorkflow(
                            task_type="WEB_ACCEPTANCE",
                            params={"url": u, "checks": ["navigation", "content", "images", "console", "network"]},
                        )
                    )
            elif "WEB_DIGEST" in supported_types and (
                DIGEST_INTENT_RE.search(clause) or len(web_urls) >= 1
            ):
                # 仅在明确带有整理/阅读/提取/分析网页意图，或者纯粹粘贴了 URL 时才自动触发 WEB_DIGEST，
                # 避免用户问“这个链接里是否提到了某法规并查知识库核对”时误吞复杂意图。
                if DIGEST_INTENT_RE.search(clause) or re.fullmatch(r"[\s,，、]*(?:https?://\S+[\s,，、]*)+", clause):
                    for u in web_urls[:5]:
                        _add(
                            PlannedWorkflow(
                                task_type="WEB_DIGEST",
                                params={"url": u},
                            )
                        )

    # 2) 无 URL 的深度研究分段
    if not urls and "WEB_DIGEST" in supported_types and DEEP_RESEARCH_RE.search(clause):
        _add(
            PlannedWorkflow(
                task_type="WEB_DIGEST",
                skill="web-deep-research",
                params={
                    "mode": "deep_research",
                    "research_goal": clause[:240],
                    "urls": [],
                },
            )
        )

    # 3) CSV 数据分析分段
    if csv_names and not csv_already_planned:
        mentioned = [name for name in csv_names if name.lower() in clause.lower()]
        csv_intent = bool(mentioned) or bool(CSV_INTENT_RE.search(clause))
        explicit_full = bool(CSV_EXPLICIT_FULL_RE.search(clause)) or bool(CSV_EXPLICIT_FULL_RE.search(full_question))
        if csv_intent and (not already_profiled_csv or explicit_full):
            _add(
                PlannedWorkflow(
                    task_type="CSV_ANALYSIS",
                    skill="csv-data-analyst",
                    params={"filenames": mentioned or csv_names, "goal": clause[:400]},
                )
            )

    if not planned:
        return [], False

    # 如果这一分段同时夹带了强 ReAct 工具诉求（如“并对照知识库给出整改建议”），标记为未完全覆盖
    fully_covered = not bool(REACT_TOOL_SIGNAL_RE.search(clause))
    return planned, fully_covered


def _is_csv_boilerplate_clause(clause: str, csv_names: list[str]) -> bool:
    """识别属于已规划 CSV_ANALYSIS 的附属说明行（如“使用资料：a.csv”或通用指标交付描述），避免误触发额外解读。"""
    clean = (clause or "").strip()
    if not clean:
        return True
    if _extract_urls(clean) or CUSTOM_CODE_RE.search(clean) or REACT_TOOL_SIGNAL_RE.search(clean):
        return False
    if re.match(r"^(?:使用资料|数据文件|源文件|附件)[:：]", clean):
        return True
    if any(name.lower() in clean.lower() for name in csv_names) and len(clean) <= 60:
        return True
    if re.search(r"核对缺失|重复与指标|交付报告和图表|输出报告和图表|生成报告和图表", clean):
        return True
    return False


def build_execution_plan(
    *,
    question: str,
    cards: list[dict[str, Any]],
    csv_names: list[str],
    supported_types: set[str],
    already_profiled_csv: bool,
    matched_skill_name: str | None,
) -> OrchestrationPlan:
    """统一编排入口：整合多张任务卡片 + 用户手动补充内容 + 纯自然语言多任务识别。"""
    q = (question or "").strip()
    plan = OrchestrationPlan(card_count=len(cards))
    covered_targets: set[tuple[str, str]] = set()

    # 1) 汇总所有已绑定任务卡片的确定性工作流（按用户添加顺序保留，不再互相顶替）
    card_prompts: list[str] = []
    for card in cards:
        cp = str(card.get("prompt") or "").strip()
        if cp:
            card_prompts.append(cp)
        cap = str(card.get("capability") or "")
        wfs = list(card.get("workflows") or [])
        if cap == "CSV_ANALYSIS" and not wfs:
            wf = PlannedWorkflow(
                task_type="CSV_ANALYSIS",
                skill="csv-data-analyst",
                params={"filenames": list(card.get("filenames") or []), "goal": q[:400]},
                source="task_card",
            )
            plan.workflows.append(wf)
            for k in _workflow_target_keys(wf.task_type, wf.params):
                covered_targets.add(k)
        else:
            for item in wfs:
                if not isinstance(item, dict):
                    continue
                wf = PlannedWorkflow(
                    task_type=str(item.get("task_type") or ""),
                    params=dict(item.get("params") or {}),
                    source="task_card",
                )
                plan.workflows.append(wf)
                for k in _workflow_target_keys(wf.task_type, wf.params):
                    covered_targets.add(k)

    covered_urls = _collect_covered_urls(plan.workflows)

    # 2) 提取用户手动补充/纯自然语言文本
    residual = extract_residual_prompt(q, card_prompts) if cards else q
    plan.residual_prompt = residual

    # 2a) 纯卡片且用户未添加额外内容 -> 直接 0-Token 执行并交付
    if cards and not residual:
        plan.direct_deliver = True
        plan.needs_react = False
        plan.needs_interpretation = False
        return plan

    # 2b) 仓库能力调研元问题（且未绑定卡片）保持走既有 Skill 检索
    if not cards and matched_skill_name == "repository-capability-research":
        plan.needs_react = True
        return plan

    # 3) 对残余/自然语言文本按子句拆分并识别所有可确定性执行的子任务
    # 先判断全局是否包含整句多 URL 对比（例如分两行写了 URL 再说对比）
    clauses = split_task_clauses(residual)
    unhandled_clauses: list[str] = []
    natural_added: list[PlannedWorkflow] = []
    csv_already_planned = any(w.task_type == "CSV_ANALYSIS" for w in plan.workflows)

    # 若整个 residual 是单一多网页对比意图（所有 URL 都用于对比，且无仓库/验收/深研/自定义代码）
    all_residual_urls = _extract_urls(residual)
    non_repo_residual_urls = [u for u in all_residual_urls if not REPO_URL_RE.match(u)]
    if (
        len(non_repo_residual_urls) >= 2
        and len(non_repo_residual_urls) == len(all_residual_urls)
        and "WEB_COMPARE" in supported_types
        and COMPARE_RE.search(residual)
        and not CUSTOM_CODE_RE.search(residual)
        and not REPO_INTENT_RE.search(residual)
        and not ACCEPT_INTENT_RE.search(residual)
        and not DEEP_RESEARCH_RE.search(residual)
        and not CSV_INTENT_RE.search(residual)
    ):
        compare_params: dict[str, Any] = {"urls": non_repo_residual_urls[:5]}
        prelim_custom = extract_custom_requirements(residual, [PlannedWorkflow(task_type="WEB_COMPARE", params=compare_params)])
        if prelim_custom:
            compare_params["focus"] = prelim_custom[:300]
        compare_wf = PlannedWorkflow(
            task_type="WEB_COMPARE",
            params=compare_params,
            source="skill_fast_path",
        )
        keys = _workflow_target_keys(compare_wf.task_type, compare_wf.params)
        if not (keys and all(k in covered_targets for k in keys)):
            for k in keys:
                covered_targets.add(k)
            natural_added.append(compare_wf)
        if prelim_custom:
            unhandled_clauses.append(prelim_custom)
        elif REACT_TOOL_SIGNAL_RE.search(residual):
            unhandled_clauses.append(residual)
    else:
        for clause in clauses:
            wfs, fully_covered = _detect_clause_workflows(
                clause,
                csv_names=csv_names,
                supported_types=supported_types,
                already_profiled_csv=already_profiled_csv,
                csv_already_planned=csv_already_planned,
                covered_targets=covered_targets,
                covered_urls=covered_urls,
                full_question=residual,
            )
            if wfs:
                for wf in wfs:
                    if len(plan.workflows) + len(natural_added) >= 10:
                        break
                    natural_added.append(wf)
                    if wf.task_type == "CSV_ANALYSIS":
                        csv_already_planned = True
                if not fully_covered:
                    unhandled_clauses.append(clause)
            else:
                # 若属于已规划 CSV 任务的附属说明行，直接归并，不视为未覆盖新任务
                if csv_already_planned and _is_csv_boilerplate_clause(clause, csv_names):
                    mentioned = [name for name in csv_names if name.lower() in clause.lower()]
                    if mentioned:
                        for wf in natural_added:
                            if wf.task_type == "CSV_ANALYSIS":
                                wf.params["filenames"] = mentioned
                                break
                    continue
                unhandled_clauses.append(clause)

    plan.workflows.extend(natural_added)
    plan.natural_added_count = len(natural_added)

    # 4) 决策执行路径：direct_deliver / 单轮解读 / ReAct 编排
    if not plan.workflows:
        # 未命中任何确定性工作流 -> 完整交给 ReAct（附多任务拆解指引）
        plan.needs_react = True
        if len(clauses) >= 2:
            plan.react_guidance = (
                "检测到用户请求包含多个子句/复合目标，请先在内部拆解为独立子任务清单，按顺序调用合适工具"
                "（标准网页/仓库/对比/验收/CSV 任务优先调用 execute_workflow，资料检索用 search_files/kb_search，"
                "定制统计用 exec_python），全部完成后统一汇总结论并列出产物。"
            )
        return plan

    # 存在已规划的确定性工作流（来自卡片和/或自然语言拆解）
    # 识别用户主动填入的额外定制提示词（无论是卡片外补充，还是自然语言附带的具体提取/统计/对比/产物要求）
    custom_req = residual if cards else extract_custom_requirements(residual, plan.workflows)
    if custom_req and _is_light_interpretation(custom_req) and not CUSTOM_DELIVERABLE_SIGNAL_RE.search(custom_req):
        custom_req = ""
    plan.custom_requirements = custom_req

    has_custom_code = bool(CUSTOM_CODE_RE.search(residual))
    has_react_tool_signal = bool(REACT_TOOL_SIGNAL_RE.search(residual))
    has_custom_deliverable = bool(custom_req) and (
        bool(CUSTOM_DELIVERABLE_SIGNAL_RE.search(custom_req))
        or len(custom_req) >= 16
        or any(w.task_type == "WEB_COMPARE" for w in plan.workflows)
    )
    non_light_unhandled = [c for c in unhandled_clauses if not _is_light_interpretation(c)]

    # 什么情况下必须进入 ReAct（在保留基础确定性产物不变的基础上，按用户定制要求深度加工并追加发布定制产物）：
    # 1) 用户明确要求写自定义 Python/脚本；
    # 2) 用户要求查知识库、读上传文档、跨任务综合对比/汇总报告或导出定制文件/图表；
    # 3) 用户主动提供了实质性定制提示词（如提取指定字段/标签、统计词频/指标、按特定要求输出定制内容与产物）；
    # 4) 存在未覆盖的独立可执行任务子句（含 URL、或含明确任务动词）。
    has_actionable_unhandled = any(
        bool(_extract_urls(c)) or bool(NEW_TASK_ACTION_RE.search(c)) or bool(CUSTOM_DELIVERABLE_SIGNAL_RE.search(c))
        for c in non_light_unhandled
    )

    if has_custom_code or has_react_tool_signal or has_custom_deliverable or has_actionable_unhandled:
        plan.needs_react = True
        plan.direct_deliver = False
        plan.needs_interpretation = False
        remaining_text = custom_req or ("；".join(unhandled_clauses) if unhandled_clauses else residual)
        plan.react_guidance = (
            f"系统已按确定性流程执行完 {len(plan.workflows)} 项基础任务，原版基础产物已完整保留并交付（请勿重复调用 execute_workflow 执行已完成目标，也不要覆盖基础产物）。\n"
            f"用户额外提出了以下定制要求：{remaining_text[:800]}\n"
            "请你严格按以下步骤通过 ReAct 完成用户定制需求：\n"
            "1. 先查看本次已导入工作空间的完整原始资料（重点关注 `source-*.raw.txt`、`source-*.md`、`page-raw.txt`、`article.md`、CSV 源文件等，包含完整条目与标签，切勿只看被截断的摘要）；\n"
            "2. 涉及条目提取、词频/高频关键词统计、数值汇总或筛选时，必须使用 `exec_python` 在沙箱中对原始资料做精确计算，严禁口算或遗漏；\n"
            "3. 在保证基础产物不变的前提下，将按用户要求生成的定制成果通过 `write_work_file` + `publish_artifact` 发布为清晰语义化的中文独立产物（如定制报告 `.md`、明细表 `.csv`、定制图表 `.echarts.json`），切勿复用 `compare.md`/`report.md`/`digest.md` 等基础产物文件名；\n"
            "4. 最后在对话中给出简洁、结构化的核心结论与定制产物指引。"
        )
        return plan

    # 没有需要 ReAct 工具的未覆盖任务：区分 0-Token 直接交付 vs 单轮无工具解读
    has_light_followup = bool(unhandled_clauses) or (
        not cards
        and any(w.task_type == "CSV_ANALYSIS" for w in plan.workflows)
        and bool(CSV_SPECIFIC_FOLLOWUP_RE.search(residual))
        and not bool(re.search(r"请完成\s*csv|使用资料[:：]", residual, re.I))
    )
    if has_light_followup:
        plan.direct_deliver = False
        plan.needs_react = False
        plan.needs_interpretation = True
    else:
        plan.direct_deliver = True
        plan.needs_react = False
        plan.needs_interpretation = False
    return plan
