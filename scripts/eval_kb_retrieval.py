"""文件职责：命令行运行知识库 FTS5 / 向量 / RRF 三路检索评测并输出报告。"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.kb import ChromaIndex, KnowledgeBaseService
from backend.kb_eval import (
    InMemoryVectorIndex,
    LocalHashEmbedder,
    evaluate_retrieval,
    format_eval_markdown,
)
from backend.llm import llm_client
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore


def main() -> int:
    parser = argparse.ArgumentParser(description="BoxPilot 知识库三路检索评测脚本")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=ROOT / "samples" / "kb_eval_dataset.json",
        help="评测数据集 JSON 路径",
    )
    parser.add_argument("--live-llm", action="store_true", help="使用 .env 中配置的真实 Embedding 模型")
    parser.add_argument("--use-chroma", action="store_true", help="使用 Chroma 持久化索引代替内存余弦索引")
    parser.add_argument("--output", type=Path, default=None, help="将 Markdown 报告写入指定文件")
    parser.add_argument("--json-out", type=Path, default=None, help="将 JSON 原始指标写入指定文件")
    args = parser.parse_args()

    dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
    documents = dataset["documents"]
    queries = dataset["queries"]

    if args.live_llm:
        if not llm_client.available():
            print("错误：未配置 LLM_API_KEY / LLM_BASE_URL，无法运行 --live-llm", file=sys.stderr)
            return 2
        embedder = llm_client
        embedder_label = f"Live Embedding API ({llm_client.embed_model})"
    else:
        embedder = LocalHashEmbedder()
        embedder_label = "LocalHashEmbedder (384d 离线确定性特征哈希)"

    with tempfile.TemporaryDirectory(prefix="boxpilot-kb-eval-") as tmp:
        tmp_path = Path(tmp)
        store = SQLiteTaskStore(tmp_path / "eval.db")
        store.init_db()
        artifacts = ArtifactStore(tmp_path / "artifacts")
        index = ChromaIndex(tmp_path / "chroma") if args.use_chroma else InMemoryVectorIndex()
        kb_service = KnowledgeBaseService(store, artifacts, llm=embedder, index=index)

        owner_id = "eval-user"
        kb = kb_service.create("评测基准库", "三路检索效果评测", owner_id)
        doc_key_to_id: dict[str, str] = {}
        for doc in documents:
            rec = kb_service.add_text(
                kb.id,
                owner_id,
                title=doc["title"],
                url=doc.get("url", ""),
                content=doc["content"],
            )
            doc_key_to_id[doc["key"]] = rec.id

        report = evaluate_retrieval(
            kb_service,
            kb.id,
            owner_id,
            queries,
            doc_key_to_id,
            modes=("fts5", "vector", "rrf"),
            top_k=5,
        )

    md = format_eval_markdown(report, embedder_label=embedder_label)
    print(md)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(md, encoding="utf-8")
    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
