"""知识库三路检索（FTS5 / Vector / RRF）评测引擎单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from backend.kb import KnowledgeBaseService
from backend.kb_eval import (
    InMemoryVectorIndex,
    LocalHashEmbedder,
    evaluate_retrieval,
    format_eval_markdown,
)
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore


class KbRetrievalEvalTests(unittest.TestCase):
    def test_three_way_eval_on_benchmark_dataset(self) -> None:
        dataset_path = Path(__file__).resolve().parents[1] / "samples" / "kb_eval_dataset.json"
        dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(dataset["queries"]), 50)

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            store = SQLiteTaskStore(tmp_path / "eval.db")
            store.init_db()
            kb_service = KnowledgeBaseService(
                store,
                ArtifactStore(tmp_path / "artifacts"),
                llm=LocalHashEmbedder(),
                index=InMemoryVectorIndex(),
            )
            kb = kb_service.create("评测库", "unittest", "u1")
            doc_key_to_id: dict[str, str] = {}
            for doc in dataset["documents"]:
                rec = kb_service.add_text(
                    kb.id, "u1", title=doc["title"], url=doc.get("url", ""), content=doc["content"]
                )
                doc_key_to_id[doc["key"]] = rec.id

            report = evaluate_retrieval(
                kb_service, kb.id, "u1", dataset["queries"], doc_key_to_id, modes=("fts5", "vector", "rrf")
            )
            for mode in ("fts5", "vector", "rrf"):
                self.assertIn(mode, report["modes"])
                m = report["modes"][mode]
                self.assertEqual(m["total"], len(dataset["queries"]))
                self.assertGreaterEqual(m["hit_at_5"], m["hit_at_3"])
                self.assertGreaterEqual(m["hit_at_3"], m["hit_at_1"])

            # RRF 混合检索在 60 条基准集上应具备高召回率
            self.assertGreaterEqual(report["modes"]["rrf"]["hit_at_5"], 0.85)
            self.assertGreaterEqual(report["modes"]["rrf"]["hit_at_3"], 0.75)

            md = format_eval_markdown(report)
            self.assertIn("Hit@3", md)
            self.assertIn("`RRF`", md)


if __name__ == "__main__":
    unittest.main()
