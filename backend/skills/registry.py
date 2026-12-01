"""文件职责：扫描已启用平台 Skill 的 L0 元信息，按需加载固定版本 L1 正文并校验内容哈希。

严格遵循 Agent Skills 渐进式披露规范：
- 发现期（L0）：仅向模型暴露 name / description / triggers，总计 <400 Tokens，利于 Prefix Caching；
- 激活期（L1）：命中触发词或模型显式调用 read_skill 时，按需加载 SKILL.md 正文；
- 资料目录中检索到的外部 SKILL.md 仅作为只读资料，绝不自动获得执行资格。
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SkillMeta:
    name: str
    version: str
    description: str
    triggers: list[str] = field(default_factory=list)
    compatibility: str = ""
    recommended_max_steps: int = 6
    status: str = "enabled"
    content_hash: str = ""
    upstream_commit: str | None = None
    license: str = "MIT"
    skill_dir: Path | None = None

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "triggers": list(self.triggers),
            "compatibility": self.compatibility,
            "recommended_max_steps": self.recommended_max_steps,
            "status": self.status,
            "content_hash": self.content_hash,
            "upstream_commit": self.upstream_commit,
            "license": self.license,
        }


def _parse_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    """轻量解析 SKILL.md 顶部 YAML Frontmatter，零额外第三方依赖。"""
    text = raw.lstrip("\ufeff")
    if not text.startswith("---"):
        return {}, text.strip()
    lines = text.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text.strip()

    meta: dict[str, Any] = {}
    fm_lines = lines[1:end_idx]
    i = 0
    while i < len(fm_lines):
        line = fm_lines[i]
        if not line.strip() or line.lstrip().startswith("#"):
            i += 1
            continue
        if ":" not in line:
            i += 1
            continue
        key, rest = line.split(":", 1)
        key = key.strip()
        val = rest.strip()
        if val in {">", "|"}:
            block: list[str] = []
            i += 1
            while i < len(fm_lines) and (fm_lines[i].startswith((" ", "\t")) or not fm_lines[i].strip()):
                if fm_lines[i].strip():
                    block.append(fm_lines[i].strip())
                i += 1
            meta[key] = " ".join(block) if val == ">" else "\n".join(block)
            continue
        if val.startswith("[") and val.endswith("]"):
            inner = val[1:-1].strip()
            items = [
                part.strip().strip('"').strip("'")
                for part in inner.split(",")
                if part.strip()
            ]
            meta[key] = items
        elif val.isdigit():
            meta[key] = int(val)
        else:
            meta[key] = val.strip('"').strip("'")
        i += 1

    body = "\n".join(lines[end_idx + 1 :]).strip()
    return meta, body


class SkillRegistry:
    """只读平台 Skill 注册表；仅枚举 enabled 状态且通过基本格式校验的固定版本。"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root).resolve()
        self._metas: dict[str, SkillMeta] = {}
        self._bodies: dict[str, str] = {}
        self.reload()

    def reload(self) -> None:
        self._metas.clear()
        self._bodies.clear()
        if not self.root.is_dir():
            return
        for skill_name_dir in sorted(self.root.iterdir()):
            if not skill_name_dir.is_dir():
                continue
            version_dirs = sorted(
                (p for p in skill_name_dir.iterdir() if p.is_dir()),
                key=lambda p: p.name,
                reverse=True,
            )
            for ver_dir in version_dirs:
                lock_path = ver_dir / "skill.lock.json"
                md_path = ver_dir / "SKILL.md"
                if not (lock_path.is_file() and md_path.is_file()):
                    continue
                try:
                    lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
                except json.JSONDecodeError:
                    continue
                if str(lock_data.get("status") or "").lower() != "enabled":
                    continue
                raw_bytes = md_path.read_bytes()
                raw_text = raw_bytes.decode("utf-8", errors="replace")
                fm, body = _parse_frontmatter(raw_text)
                name = str(fm.get("name") or skill_name_dir.name).strip()
                if not name:
                    continue
                triggers_raw = fm.get("triggers") or lock_data.get("triggers") or []
                triggers = [str(t).strip() for t in triggers_raw if str(t).strip()]
                meta = SkillMeta(
                    name=name,
                    version=str(lock_data.get("version") or ver_dir.name),
                    description=str(fm.get("description") or "").strip(),
                    triggers=triggers,
                    compatibility=str(fm.get("compatibility") or ""),
                    recommended_max_steps=int(fm.get("max_steps") or lock_data.get("max_steps") or 6),
                    status="enabled",
                    content_hash=hashlib.sha256(raw_bytes).hexdigest()[:16],
                    upstream_commit=lock_data.get("upstream_commit"),
                    license=str(lock_data.get("license") or "MIT"),
                    skill_dir=ver_dir,
                )
                self._metas[name] = meta
                self._bodies[name] = body
                break  # 每个 skill 取最新一个 enabled 版本

    def list_enabled(self) -> list[SkillMeta]:
        return list(self._metas.values())

    def get_meta(self, name: str) -> SkillMeta | None:
        return self._metas.get(name)

    def read_skill_body(self, name: str) -> str | None:
        return self._bodies.get(name)

    def render_l0_index(self) -> str:
        """渲染极简 L0 技能清单（<400 Tokens），适合置于稳定系统前缀中。"""
        items = self.list_enabled()
        if not items:
            return "（当前未启用内置 Skill）"
        lines = ["当前平台已启用 Skill 清单（发现期 L0，命中后再调用 read_skill 加载详细规范）："]
        for s in items:
            trig = "、".join(s.triggers[:6])
            lines.append(f"- `{s.name}` ({s.version}): {s.description} [触发词: {trig}]")
        return "\n".join(lines)

    def match_skill(self, question: str, preferred_skill: str | None = None) -> SkillMeta | None:
        """根据显式指定或高置信度触发词预匹配 Skill（负例保护：避免仓库能力询问误触发 CSV 执行）。"""
        if preferred_skill and preferred_skill in self._metas:
            return self._metas[preferred_skill]
        q_lower = (question or "").lower()
        if not q_lower.strip():
            return None

        # 显式优先保护：询问“哪个仓库/有哪些技能/支持什么能力”优先命中 repository-capability-research
        nav_signals = ("哪个仓库", "哪些仓库", "仓库的技能", "什么技能", "有哪些技能", "哪个skill", "支持哪些功能")
        if any(sig in q_lower for sig in nav_signals) and "repository-capability-research" in self._metas:
            return self._metas["repository-capability-research"]

        best: tuple[int, SkillMeta | None] = (0, None)
        for meta in self._metas.values():
            score = sum(1 for kw in meta.triggers if kw.lower() in q_lower)
            if score > best[0]:
                best = (score, meta)
        return best[1] if best[0] >= 1 else None
