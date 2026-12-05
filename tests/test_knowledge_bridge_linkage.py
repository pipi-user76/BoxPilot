"""知识库与工作台双向联动单元测试（反向关联会话、一键拉起会话、归档状态与专题待更新提示）。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.main import create_app
from backend.storage import ArtifactStore
from tests.test_api import FakeSandbox


class KnowledgeBridgeLinkageTests(unittest.TestCase):
    def test_bidirectional_linkage_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            # 本测试聚焦 SQLite 双向联动，屏蔽 Chroma 本地持久化句柄以避免污染仓库目录或跨平台文件锁
            p = patch("backend.main.ChromaIndex", side_effect=RuntimeError("disabled in linkage test"))
            p.start()
            self.addCleanup(p.stop)
            app = create_app(
                database_path=tmp_path / "boxpilot.db",
                artifact_store=ArtifactStore(tmp_path / "artifacts"),
                adapter=FakeSandbox(),
                auth_required=False,
                workspace_root=tmp_path / "workspaces",
            )
            with TestClient(app) as client:
                # 1. 创建知识库并添加一篇文档与一个专题
                kb_resp = client.post("/kb", json={"name": "架构知识库", "note": "核心规范"})
                self.assertEqual(kb_resp.status_code, 201)
                kb_id = kb_resp.json()["id"]

                doc_resp = client.post(
                    f"/kb/{kb_id}/documents",
                    json={"title": "基础文档", "url": "", "content": "# 初始规范\n\n内容 A"},
                )
                self.assertEqual(doc_resp.status_code, 201)
                doc_id = doc_resp.json()["id"]

                prop_wiki = client.post(
                    f"/kb/{kb_id}/wiki-proposals",
                    json={"slug": "arch-guide", "document_ids": [doc_id]},
                )
                self.assertEqual(prop_wiki.status_code, 201)
                wp = prop_wiki.json()
                apply_wiki = client.post(
                    f"/wiki-proposals/{wp['id']}/apply",
                    json={"content": wp["content"], "expected_revision": wp["base_revision"]},
                )
                self.assertEqual(apply_wiki.status_code, 200)

                # 2. 知识库 -> 工作台：一键拉起已绑定该知识库的工作台会话
                open_ws = client.post(f"/kb/{kb_id}/open-workspace")
                self.assertEqual(open_ws.status_code, 201)
                ws = open_ws.json()
                ws_id = ws["id"]
                self.assertIn("架构知识库", ws["name"])

                # 确认绑定已自动生效
                bindings = client.get(f"/workspaces/{ws_id}/knowledge-bindings").json()
                self.assertIn(kb_id, bindings["kb_ids"])
                self.assertEqual(bindings["auto_archive_kb_id"], kb_id)

                # 3. 工作台 -> 知识库：发布一个 Markdown 成果并沉淀到知识库
                ws_svc = app.state.workspace_service
                run = ws_svc.store.create_run(ws_id, "local", "总结一份架构报告", conversation_id="default")
                work_dir = ws_svc.run_work_dir(ws_id, run.id)
                work_dir.mkdir(parents=True, exist_ok=True)
                md_file = work_dir / "report.md"
                md_file.write_text("# 架构复盘\n\n新增优化结论。", encoding="utf-8")
                art = ws_svc.publish_artifact(
                    workspace_id=ws_id, run_id=run.id, owner_id="local", source_path=md_file, filename="架构复盘.md"
                )

                p_res = client.post(
                    f"/workspaces/{ws_id}/archive-proposals",
                    json={"kb_id": kb_id, "artifact_id": art.id},
                )
                self.assertEqual(p_res.status_code, 201)
                proposal = p_res.json()

                c_res = client.post(f"/archive-proposals/{proposal['id']}/commit")
                self.assertEqual(c_res.status_code, 200)
                committed = c_res.json()
                self.assertEqual(committed["status"], "committed")
                # 新增归档文档后，原有专题 arch-guide 应被标记为受影响待更新
                self.assertIn("arch-guide", committed.get("affected_topics", []))

                # 4. 查询工作空间归档记录列表
                archives = client.get(f"/workspaces/{ws_id}/archive-proposals").json()
                self.assertEqual(len(archives), 1)
                self.assertEqual(archives[0]["artifact_id"], art.id)
                self.assertEqual(archives[0]["kb_name"], "架构知识库")

                # 5. 查询工作空间绑定设置时，应反映 bound_kb_summaries 中的待更新专题数
                bindings2 = client.get(f"/workspaces/{ws_id}/knowledge-bindings").json()
                summaries = bindings2.get("bound_kb_summaries") or []
                self.assertEqual(len(summaries), 1)
                self.assertEqual(summaries[0]["stale_topic_count"], 1)

                # 6. 知识库侧反向查询关联工作台会话与归档文档溯源
                linked = client.get(f"/kb/{kb_id}/linked-workspaces").json()
                self.assertEqual(len(linked["workspaces"]), 1)
                self.assertEqual(linked["workspaces"][0]["id"], ws_id)
                doc_source = linked["archived_sources"].get(committed["document_id"])
                self.assertIsNotNone(doc_source)
                self.assertEqual(doc_source["workspace_id"], ws_id)
                self.assertTrue(doc_source["workspace_exists"])


if __name__ == "__main__":
    unittest.main()
