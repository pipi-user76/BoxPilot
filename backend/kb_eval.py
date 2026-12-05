"""文件职责：知识库三路检索（FTS5 / 向量 / RRF）效果可证化评测引擎。

支持在给定「文档集 + 问题-必命中文档样本」上对比 fts5、vector、rrf 三种检索路径，
输出 Hit@1 / Hit@3 / Hit@5 / MRR@5 与平均延迟，并生成可入库的 Markdown 评测报告。
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from backend.kb import KnowledgeBaseService


class LocalHashEmbedder:
    """确定性离线特征哈希嵌入器（字符 2/3-gram + 英文词元），用于无外网/CI 可复现评测。"""

    def __init__(self, dim: int = 384) -> None:
        self.dim = dim

    def available(self) -> bool:
        return True

    def _encode_one(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        cleaned = (text or "").strip().lower()
        if not cleaned:
            return vec
        tokens: list[tuple[str, float]] = []
        for word in re.findall(r"[a-z0-9_./:-]{2,}", cleaned):
            tokens.append((f"w:{word}", 2.0))
        for seg in re.findall(r"[\u4e00-\u9fff]+", cleaned):
            if len(seg) == 1:
                tokens.append((f"c1:{seg}", 1.0))
            else:
                for i in range(len(seg) - 1):
                    tokens.append((f"c2:{seg[i:i+2]}", 1.5))
                for i in range(len(seg) - 2):
                    tokens.append((f"c3:{seg[i:i+3]}", 1.2))
        for tok, weight in tokens:
            digest = hashlib.blake2b(tok.encode("utf-8"), digest_size=8).digest()
            raw = int.from_bytes(digest, "little")
            idx = raw % self.dim
            sign = 1.0 if ((raw >> 16) & 1) == 0 else -1.0
            vec[idx] += sign * weight
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]
        return vec

    def embed(self, texts: list[str], **_kwargs: Any) -> list[list[float]]:
        return [self._encode_one(t) for t in texts]


class InMemoryVectorIndex:
    """轻量内存余弦向量索引（与 ChromaIndex.add/query 接口兼容，便于单测或无 Chroma 环境评测）。"""

    def __init__(self) -> None:
        self._items: list[dict[str, Any]] = []

    def add(
        self,
        *,
        kb_id: str,
        document_id: str,
        title: str,
        url: str,
        chunks: list[str],
        embeddings: list[list[float]],
        headings: list[str] | None = None,
        kind: str = "text",
    ) -> int:
        for idx, (text, emb) in enumerate(zip(chunks, embeddings)):
            self._items.append({
                "kb_id": kb_id,
                "document_id": document_id,
                "title": title,
                "url": url,
                "text": text,
                "embedding": emb,
                "heading": headings[idx] if headings and idx < len(headings) else "",
                "kind": kind,
            })
        return len(chunks)

    def delete_document(self, document_id: str) -> None:
        self._items = [it for it in self._items if it["document_id"] != document_id]

    def delete_base(self, kb_id: str) -> None:
        self._items = [it for it in self._items if it["kb_id"] != kb_id]

    def query(
        self,
        *,
        kb_id: str,
        embedding: list[float],
        top_k: int,
        document_ids: list[str] | None = None,
        kinds: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        scored: list[dict[str, Any]] = []
        for it in self._items:
            if it["kb_id"] != kb_id:
                continue
            if document_ids and it["document_id"] not in document_ids:
                continue
            if kinds and it["kind"] not in kinds:
                continue
            dot = sum(a * b for a, b in zip(embedding, it["embedding"]))
            scored.append({
                "text": it["text"],
                "document_id": it["document_id"],
                "title": it["title"],
                "url": it["url"],
                "score": float(dot),
                "heading": it["heading"],
            })
        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:top_k]


@dataclass
class ModeMetrics:
    mode: str
    total: int
    hit_at_1: float
    hit_at_3: float
    hit_at_5: float
    mrr_at_5: float
    avg_latency_ms: float
    by_category: dict[str, dict[str, float]] = field(default_factory=dict)
    misses: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "total": self.total,
            "hit_at_1": round(self.hit_at_1, 4),
            "hit_at_3": round(self.hit_at_3, 4),
            "hit_at_5": round(self.hit_at_5, 4),
            "mrr_at_5": round(self.mrr_at_5, 4),
            "avg_latency_ms": round(self.avg_latency_ms, 2),
            "by_category": self.by_category,
            "miss_count": len(self.misses),
            "misses": self.misses[:10],
        }


def evaluate_retrieval(
    kb_service: KnowledgeBaseService,
    kb_id: str,
    owner_id: str,
    queries: list[dict[str, Any]],
    doc_key_to_id: dict[str, str],
    *,
    modes: tuple[str, ...] = ("fts5", "vector", "rrf"),
    top_k: int = 5,
) -> dict[str, Any]:
    """在指定知识库上运行多路检索对比评测。"""
    id_to_key = {v: k for k, v in doc_key_to_id.items()}
    results: dict[str, dict[str, Any]] = {}

    for mode in modes:
        h1 = h3 = h5 = 0
        mrr_sum = 0.0
        total_ms = 0.0
        cat_stats: dict[str, dict[str, float]] = {}
        misses: list[dict[str, Any]] = []

        for sample in queries:
            q_text = str(sample["query"])
            expected_keys = set(sample["expected_docs"])
            expected_ids = {doc_key_to_id[k] for k in expected_keys if k in doc_key_to_id}
            category = str(sample.get("category") or "general")

            t0 = time.perf_counter()
            hits = kb_service.retrieve(kb_id, owner_id, q_text, top_k=top_k, mode=mode)
            total_ms += (time.perf_counter() - t0) * 1000.0

            ranked_doc_ids: list[str] = []
            for h in hits:
                did = str(h.get("document_id") or "")
                if did and did not in ranked_doc_ids:
                    ranked_doc_ids.append(did)

            first_rank: int | None = None
            for idx, did in enumerate(ranked_doc_ids[:top_k], start=1):
                if did in expected_ids:
                    first_rank = idx
                    break

            c = cat_stats.setdefault(category, {"total": 0, "hit3": 0, "hit5": 0})
            c["total"] += 1
            if first_rank is not None:
                if first_rank <= 1:
                    h1 += 1
                if first_rank <= 3:
                    h3 += 1
                    c["hit3"] += 1
                if first_rank <= 5:
                    h5 += 1
                    c["hit5"] += 1
                    mrr_sum += 1.0 / first_rank
            else:
                misses.append({
                    "id": sample.get("id", ""),
                    "category": category,
                    "query": q_text,
                    "expected": sorted(expected_keys),
                    "got": [id_to_key.get(d, d) for d in ranked_doc_ids[:top_k]],
                })

        n = max(1, len(queries))
        by_cat_summary = {
            cat: {
                "total": int(st["total"]),
                "hit_at_3": round(st["hit3"] / max(1, st["total"]), 4),
                "hit_at_5": round(st["hit5"] / max(1, st["total"]), 4),
            }
            for cat, st in sorted(cat_stats.items())
        }
        metrics = ModeMetrics(
            mode=mode,
            total=len(queries),
            hit_at_1=h1 / n,
            hit_at_3=h3 / n,
            hit_at_5=h5 / n,
            mrr_at_5=mrr_sum / n,
            avg_latency_ms=total_ms / n,
            by_category=by_cat_summary,
            misses=misses,
        )
        results[mode] = metrics.to_dict()

    return {
        "query_count": len(queries),
        "document_count": len(doc_key_to_id),
        "top_k": top_k,
        "modes": results,
    }


def format_eval_markdown(report: dict[str, Any], *, embedder_label: str = "LocalHashEmbedder (离线可复现)") -> str:
    """将评测结果渲染为结构化 Markdown 报告。"""
    lines = [
        "# BoxPilot 知识库三路检索效果评测报告",
        "",
        f"- 样本规模：{report['document_count']} 篇文档 / {report['query_count']} 条「问题 - 必命中文档」评测集",
        f"- 嵌入引擎：{embedder_label}",
        f"- 评测路径：`FTS5`（SQLite 全文词法）、`Vector`（余弦向量检索）、`RRF`（Reciprocal Rank Fusion 混合检索）",
        "",
        "## 总体指标对比",
        "",
        "| 检索模式 | Hit@1 | Hit@3 | Hit@5 | MRR@5 | 未命中数 | 平均延迟 (ms) |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode in ("fts5", "vector", "rrf"):
        m = report["modes"].get(mode)
        if not m:
            continue
        lines.append(
            f"| `{mode.upper()}` | {m['hit_at_1']*100:.1f}% | {m['hit_at_3']*100:.1f}% | "
            f"{m['hit_at_5']*100:.1f}% | {m['mrr_at_5']:.3f} | {m['miss_count']} | {m['avg_latency_ms']:.2f} |"
        )

    rrf = report["modes"].get("rrf")
    if rrf and rrf.get("by_category"):
        lines += [
            "",
            "## RRF 分场景命中率",
            "",
            "| 场景类别 | 样本数 | Hit@3 | Hit@5 |",
            "| --- | ---: | ---: | ---: |",
        ]
        for cat, st in rrf["by_category"].items():
            lines.append(
                f"| `{cat}` | {st['total']} | {st['hit_at_3']*100:.1f}% | {st['hit_at_5']*100:.1f}% |"
            )

    lines += [
        "",
        "## 复现命令",
        "",
        "```powershell",
        "# 离线确定性复现（CI / 无外网环境）",
        "uv run python scripts/eval_kb_retrieval.py --output docs/kb_retrieval_eval.md",
        "",
        "# 使用当前 .env 配置的真实 Embedding API 复现",
        "uv run python scripts/eval_kb_retrieval.py --live-llm --output docs/kb_retrieval_eval.md",
        "```",
        "",
    ]
    return "\n".join(lines)
