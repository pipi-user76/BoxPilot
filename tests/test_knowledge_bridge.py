"""文件职责：验证知识绑定、归档幂等、独立副本及 Wiki 版本冲突。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from backend.db import InMemoryTaskStore
from backend.kb import KnowledgeBaseService
from backend.knowledge_bridge import KnowledgeBridge
from backend.storage import ArtifactStore
from backend.workspace.store import SQLiteWorkspaceStore, WorkspaceService, WorkspaceError
from backend.agent.service import AgentService
from backend.agent.tools import ToolGateway, ToolRunContext
from backend.skills.registry import SkillRegistry
from backend.llm import ChatResult


class KnowledgeBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        store = SQLiteWorkspaceStore(root / 'test.db')
        store.init_db()
        self.ws = WorkspaceService(store, root / 'workspaces')
        self.kb = KnowledgeBaseService(InMemoryTaskStore(), ArtifactStore(root / 'artifacts'))
        self.bridge = KnowledgeBridge(self.ws, self.kb)
        self.workspace = self.ws.create_workspace('u1', 'project')
        self.base = self.kb.create('long-term', '', 'u1')

    def test_binding_authorization_and_idempotent_archive(self):
        wid = self.workspace.id
        self.assertEqual(self.bridge.bindings(wid, 'u1'), [])
        self.bridge.bind(wid, 'u1', [self.base.id])
        self.assertEqual(self.bridge.bindings(wid, 'u1'), [self.base.id])
        with self.assertRaises(Exception):
            self.bridge.bind(wid, 'other-user', [self.base.id])
        run = self.ws.store.create_run(wid, 'u1', 'report')
        path = self.ws.run_work_dir(wid, run.id) / 'report.md'
        path.write_text('# 结论\n已核对真实数据。', encoding='utf-8')
        art = self.ws.publish_artifact(workspace_id=wid, owner_id='u1', run_id=run.id, source_path=path)
        p = self.bridge.propose(wid, 'u1', self.base.id, art.id)
        self.assertEqual(p['status'], 'pending')
        self.assertEqual(self.kb.list_documents(self.base.id, 'u1'), [])
        first = self.bridge.commit(p['id'], 'u1')
        second = self.bridge.commit(p['id'], 'u1')
        self.assertEqual(first['document_id'], second['document_id'])
        self.assertEqual(len(self.kb.list_documents(self.base.id, 'u1')), 1)
        self.ws.store.delete_workspace(wid, 'u1')
        self.assertIn('真实数据', self.kb.list_documents(self.base.id, 'u1')[0].content)

    def test_wiki_draft_and_conflicting_edit(self):
        wid = self.workspace.id
        original = self.ws.save_wiki_page(wid, 'u1', 'overview', '# 初版', expected_revision='')
        draft = self.ws.generate_or_update_wiki(wid, 'u1', draft_only=True)
        self.assertTrue(draft.is_draft)
        self.assertEqual(self.ws.get_wiki_page(wid, 'u1', 'overview').content.strip(), '# 初版')
        self.ws.save_wiki_page(wid, 'u1', 'overview', '# 第二版', expected_revision=original.revision)
        with self.assertRaises(WorkspaceError) as conflict:
            self.ws.save_wiki_page(wid, 'u1', 'overview', '# 过期修改', expected_revision=original.revision)
        self.assertEqual(conflict.exception.code, 'WIKI_REVISION_CONFLICT')
        self.assertEqual(self.ws.list_wiki_pages(wid, 'u1')[0].revision, self.ws.get_wiki_page(wid, 'u1', 'overview').revision)

    def test_report_mode_detects_missing_deliverable_and_revocation(self):
        class ReplyOnlyLLM:
            model = 'fake'

            def available(self):
                return True

            def chat_with_tools(self, *args, **kwargs):
                return ChatResult(text='仅回答，尚未发布报告。', model=self.model, usage={})

        wid = self.workspace.id
        skills = SkillRegistry(Path(self.tmp.name) / 'skills')
        tools = ToolGateway(self.ws, skills, kb_service=self.kb)
        service = AgentService(self.ws, skills, tools, strong_llm=ReplyOnlyLLM())
        run = service.run_sync(wid, 'u1', '生成正式报告', delivery_mode='report')
        self.assertEqual(run.delivery['status'], 'partial')
        self.assertIn('正式报告未发布', run.delivery['missing'])
        self.kb.add_text(self.base.id, 'u1', title='标准', url='', content='性能验收标准')
        self.bridge.bind(wid, 'u1', [self.base.id])
        ctx = ToolRunContext(workspace_id=wid, run_id=run.id, owner_id='u1', allowed_kb_ids={self.base.id})
        self.assertTrue(tools._kb_search({'query': '性能'}, ctx)['matched'])
        self.bridge.bind(wid, 'u1', [])
        self.assertFalse(tools._kb_search({'query': '性能'}, ctx)['matched'])

    def test_duplicate_request_does_not_create_another_run(self):
        first = self.ws.store.create_run(self.workspace.id, 'u1', '分析一次', request_id='same-request')
        repeated = self.ws.store.create_run(self.workspace.id, 'u1', '分析一次', request_id='same-request')
        self.assertEqual(first.id, repeated.id)
        self.assertTrue(repeated.deduplicated)
        another = self.ws.create_workspace('u1', '另一个会话')
        other = self.ws.store.create_run(another.id, 'u1', '独立任务', request_id='same-request')
        self.assertNotEqual(first.id, other.id)
        self.assertEqual(len(self.ws.store.list_runs(self.workspace.id)), 1)

    def test_long_term_topic_versions_conflicts_and_stale_sources(self):
        doc = self.kb.add_text(self.base.id, 'u1', title='数据规则', url='', content='性能必须以毫秒计算。')
        first = self.bridge.propose_topic(self.base.id, 'u1', 'performance', [doc.id])
        concurrent = self.bridge.propose_topic(self.base.id, 'u1', 'performance', [doc.id])
        self.assertEqual(self.bridge.topics(self.base.id, 'u1'), [])
        applied = self.bridge.apply_topic(first['id'], 'u1', '# 性能口径\n以毫秒计算。', '')
        self.assertEqual(self.bridge.apply_topic(first['id'], 'u1', '# 重复提交', ''), applied)
        with self.assertRaises(WorkspaceError) as conflict:
            self.bridge.apply_topic(concurrent['id'], 'u1', '# 过期更新', '')
        self.assertEqual(conflict.exception.code, 'WIKI_REVISION_CONFLICT')
        second = self.bridge.propose_topic(self.base.id, 'u1', 'performance', [doc.id], '# 性能口径第二版')
        self.bridge.apply_topic(second['id'], 'u1', second['content'], applied['revision'])
        self.assertEqual(len(self.bridge.topic_history(self.base.id, 'u1', 'performance')), 2)
        self.assertFalse(self.bridge.topics(self.base.id, 'u1')[0]['stale'])
        self.kb.delete_document(self.base.id, 'u1', doc.id)
        self.assertTrue(self.bridge.topics(self.base.id, 'u1')[0]['stale'])

    def test_defaults_recommend_auto_archive_on_pin_and_topic_wiki_injection(self):
        # 1. 默认常驻知识库自动绑定到新建会话
        self.assertEqual(self.bridge.default_kbs('u1'), [])
        self.bridge.set_default_kbs('u1', [self.base.id])
        self.assertEqual(self.bridge.default_kbs('u1'), [self.base.id])
        new_ws = self.ws.create_workspace('u1', '自动绑定测试')
        self.bridge.apply_defaults_to_workspace(new_ws.id, 'u1')
        self.assertEqual(self.bridge.bindings(new_ws.id, 'u1'), [self.base.id])

        # 2. 专题 Wiki 新增未纳入资料检测 & 注入工作台 Agent 上下文
        doc1 = self.kb.add_text(self.base.id, 'u1', title='华东区 Q3 销售报告', url='', content='华东区客单价提升 15%。')
        prop = self.bridge.propose_topic(self.base.id, 'u1', 'sales_east', [doc1.id], '# 华东销售总纲\n核心结论：Q3 增长 15%。')
        self.bridge.apply_topic(prop['id'], 'u1', prop['content'], '')
        topics_before = self.bridge.topics(self.base.id, 'u1')
        self.assertFalse(topics_before[0]['needs_update'])
        self.assertEqual(topics_before[0]['new_sources'], [])

        # 新增一篇未纳入专题的新文档 -> needs_update=True, new_sources 包含新文档
        doc2 = self.kb.add_text(self.base.id, 'u1', title='华东区 Q4 预测', url='', content='预计 Q4 增长 20%。')
        topics_after = self.bridge.topics(self.base.id, 'u1')
        self.assertTrue(topics_after[0]['needs_update'])
        self.assertEqual([s['document_id'] for s in topics_after[0]['new_sources']], [doc2.id])

        # 专题 Wiki 注入 Agent 初始系统消息
        skills = SkillRegistry(Path(self.tmp.name) / 'skills')
        tools = ToolGateway(self.ws, skills, kb_service=self.kb)
        service = AgentService(self.ws, skills, tools)
        msgs = service._build_initial_messages(new_ws.id, 'u1', 'default', '汇总华东销售趋势', None, None)
        sys_text = '\n'.join(m['content'] for m in msgs if m['role'] == 'system')
        self.assertIn('已绑定知识库专题 Wiki 总纲', sys_text)
        self.assertIn('华东销售总纲', sys_text)

        # 3. 提问意图零模型推荐知识库
        recs = self.bridge.recommend_kbs('u1', '帮我分析华东区 Q3 销售报告的数据趋势')
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]['id'], self.base.id)

        # 4. 置顶定稿自动归档至知识库
        cfg = self.bridge.update_binding_settings(
            new_ws.id, 'u1', auto_archive_pinned=True, auto_archive_kb_id=self.base.id
        )
        self.assertTrue(cfg['auto_archive_pinned'])
        run = self.ws.store.create_run(new_ws.id, 'u1', '生成汇总')
        md_path = self.ws.run_work_dir(new_ws.id, run.id) / 'final.md'
        md_path.write_text('# 最终定稿\n自动归档内容。', encoding='utf-8')
        art = self.ws.publish_artifact(workspace_id=new_ws.id, owner_id='u1', run_id=run.id, source_path=md_path)
        res1 = self.bridge.auto_archive_if_enabled(new_ws.id, 'u1', art.id)
        self.assertTrue(res1 and res1['archived'])
        self.assertFalse(res1['already'])
        res2 = self.bridge.auto_archive_if_enabled(new_ws.id, 'u1', art.id)
        self.assertTrue(res2 and res2['archived'] and res2['already'])
        self.assertEqual(len(self.kb.list_documents(self.base.id, 'u1')), 3)


if __name__ == '__main__':
    unittest.main()
