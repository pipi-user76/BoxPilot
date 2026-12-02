"""文件职责：验证对话调用固定执行器、会话隔离及重复请求不重复执行。"""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient

from backend.llm import ChatResult, ToolCall
from backend.main import create_app
from backend.models import TaskType
from backend.sqlite_store import SQLiteTaskStore
from backend.storage import ArtifactStore
from backend.templates.base import StepDefinition, StepOutcome


class ConversationWorkflowTests(unittest.TestCase):
    def test_workflow_delivered_inside_isolated_session_and_deduplicated(self):
        class Template:
            name = 'test-digest'

            def __init__(self):
                self.steps = (StepDefinition('交付确定性报告', self.execute),)
                self.seen = []

            def execute(self, context):
                self.seen.append(dict(context.params))
                artifact = context.artifact_store.write_text(context.task_id, 'digest.md', '# 真实流程结果\n确定性测试证据。')
                return StepOutcome(output='已完成', artifacts=[artifact], result={'conclusion': 'test-result'})

        class Model:
            model = 'test-model'

            def __init__(self):
                self.calls = []

            def available(self):
                return True

            def chat_with_tools(self, messages, **kwargs):
                self.calls.append(messages)
                if len(self.calls) == 1:
                    return ChatResult(text='', tool_calls=[ToolCall(id='workflow1', name='execute_workflow', arguments={'task_type': 'WEB_DIGEST', 'params': {'url': 'https://example.com'}})], usage={})
                return ChatResult(text='已完成并发布报告。', usage={})

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            model = Model()
            template = Template()
            app = create_app(task_store=SQLiteTaskStore(root / 'test.db'), artifact_store=ArtifactStore(root / 'artifacts'), workspace_root=root / 'workspaces', auth_required=False, agent_llm=model, agent_fast_llm=model, templates=[(TaskType.WEB_DIGEST, template)])
            with patch('backend.main.ChromaIndex', return_value=None), TestClient(app) as client:
                self.assertEqual(client.get('/workspaces?create_default=false').json(), [])
                a = client.post('/workspaces', json={'name': '会话甲'}).json()['id']
                b = client.post('/workspaces', json={'name': '会话乙'}).json()['id']
                payload = {'question': '只属于甲的网页整理目标', 'request_id': 'request-1', 'delivery_mode': 'report'}
                first = client.post(f'/workspaces/{a}/runs', json=payload)
                self.assertEqual(first.status_code, 200, first.text)
                run = first.json()
                self.assertEqual(run['status'], 'succeeded')
                self.assertEqual(run['delivery']['status'], 'ready')
                self.assertEqual(len(run['artifacts']), 1)
                self.assertGreater(len(client.get(f'/workspaces/{a}/resources').json()), 0)
                self.assertEqual(client.get(f'/workspaces/{b}/resources').json(), [])
                repeated = client.post(f'/workspaces/{a}/runs', json=payload).json()
                self.assertEqual(repeated['id'], run['id'])
                self.assertEqual(len(model.calls), 2)
                client.post(f'/workspaces/{b}/runs', json={'question': '只属于乙的独立任务'})
                self.assertNotIn('只属于甲', str(model.calls[-1]))

                calls_before = len(model.calls)
                count_before = len(template.seen)
                saved = client.post('/work-drafts', json={'capability': 'WEB_DIGEST', 'workflows': [{'task_type': 'WEB_DIGEST', 'params': {'url': 'https://card.example', 'goal': '精确目标'}}]})
                self.assertEqual(saved.status_code, 201, saved.text)
                self.assertIn('https://card.example', saved.json()['prompt'])
                self.assertEqual(len(template.seen), count_before)
                executed = client.post(f'/workspaces/{a}/runs', json={'question': saved.json()['prompt'], 'draft_id': saved.json()['draft_id'], 'request_id': 'card-request', 'delivery_mode': 'report'})
                self.assertEqual(executed.status_code, 200, executed.text)
                self.assertEqual(executed.json()['status'], 'succeeded')
                self.assertEqual(len(template.seen), count_before + 1)
                self.assertEqual(template.seen[-1], {'url': 'https://card.example', 'goal': '精确目标'})
                self.assertEqual(len(executed.json()['artifacts']), 1, executed.text)
                self.assertEqual(len(model.calls), calls_before)
                self.assertTrue(executed.json()['delivery']['reused_workflow_report'])
                self.assertTrue(any(e['event_type'] == 'execution_progress' for e in executed.json()['events']))


                invalid = client.post('/work-drafts', json={'capability': 'WEB_COMPARE', 'workflows': [{'task_type': 'WEB_DIGEST', 'params': {'url': 'https://example.com'}}]})
                self.assertEqual(invalid.status_code, 422)
                model.available = lambda: False
                fallback = client.post(f'/workspaces/{b}/runs', json={'question': saved.json()['prompt'] + '\n额外解释', 'draft_id': saved.json()['draft_id'], 'delivery_mode': 'report'})
                self.assertEqual(fallback.status_code, 200, fallback.text)
                self.assertEqual(fallback.json()['status'], 'succeeded', fallback.text)
                self.assertEqual(len(fallback.json()['artifacts']), 1)
                self.assertEqual(fallback.json()['delivery']['status'], 'partial')
                with app.state.workspace_service.store._connection(write=True) as db:
                    db.execute('UPDATE work_drafts SET owner_id=? WHERE id=?', ('other-owner', saved.json()['draft_id']))
                forbidden = client.post(f'/workspaces/{a}/runs/stream', json={'question': 'test', 'draft_id': saved.json()['draft_id']})
                self.assertEqual(forbidden.status_code, 404)

    def test_regenerate_replaces_existing_run_and_discards_old_artifacts(self):
        class RotatingTemplate:
            name = 'test-digest'

            def __init__(self):
                self.steps = (StepDefinition('交付版本化报告', self.execute),)
                self.round = 0

            def execute(self, context):
                self.round += 1
                artifact = context.artifact_store.write_text(
                    context.task_id, 'digest.md', f'# 第 {self.round} 版报告\n内容版本 {self.round}。'
                )
                return StepOutcome(output=f'完成第 {self.round} 版', artifacts=[artifact], result={'version': self.round})

        class Model:
            model = 'test-model'

            def __init__(self):
                self.turn = 0

            def available(self):
                return True

            def chat_with_tools(self, messages, **kwargs):
                self.turn += 1
                if self.turn in (1, 3):
                    return ChatResult(
                        text='',
                        tool_calls=[
                            ToolCall(
                                id=f'wf_{self.turn}',
                                name='execute_workflow',
                                arguments={'task_type': 'WEB_DIGEST', 'params': {'url': 'https://example.com'}},
                            )
                        ],
                        usage={},
                    )
                version = 1 if self.turn == 2 else 2
                return ChatResult(text=f'第 {version} 版回答。', usage={})

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            model = Model()
            app = create_app(
                task_store=SQLiteTaskStore(root / 'test.db'),
                artifact_store=ArtifactStore(root / 'artifacts'),
                workspace_root=root / 'workspaces',
                auth_required=False,
                agent_llm=model,
                agent_fast_llm=model,
                templates=[(TaskType.WEB_DIGEST, RotatingTemplate())],
            )
            with patch('backend.main.ChromaIndex', return_value=None), TestClient(app) as client:
                ws_id = client.post('/workspaces', json={'name': '重生成测试'}).json()['id']

                first = client.post(
                    f'/workspaces/{ws_id}/runs',
                    json={'question': '分析目标页面', 'request_id': 'req-v1', 'delivery_mode': 'report'},
                )
                self.assertEqual(first.status_code, 200, first.text)
                run1 = first.json()
                self.assertEqual(run1['status'], 'succeeded')
                self.assertEqual(len(run1['artifacts']), 1)
                old_art = run1['artifacts'][0]
                old_art_file = root / 'workspaces' / ws_id / old_art['relative_path']
                self.assertTrue(old_art_file.is_file())

                regen = client.post(
                    f'/workspaces/{ws_id}/runs',
                    json={
                        'question': '分析目标页面',
                        'request_id': 'req-v2',
                        'replace_run_id': run1['id'],
                        'delivery_mode': 'report',
                    },
                )
                self.assertEqual(regen.status_code, 200, regen.text)
                run2 = regen.json()
                self.assertEqual(run2['id'], run1['id'])
                self.assertEqual(run2['status'], 'succeeded')
                self.assertIn('第 2 版回答', run2['answer'])

                # 不新增对话记录，仍只有 1 条 run
                all_runs = client.get(f'/workspaces/{ws_id}/runs', params={'conversation_id': 'default'}).json()
                self.assertEqual(len(all_runs), 1)
                self.assertEqual(all_runs[0]['id'], run1['id'])

                # 旧产物已从数据库和磁盘彻底舍弃，仅保留新产物
                all_arts = client.get(f'/workspaces/{ws_id}/artifacts').json()
                self.assertEqual(len(all_arts), 1)
                self.assertNotEqual(all_arts[0]['id'], old_art['id'])
                self.assertNotEqual(all_arts[0]['sha256'], old_art['sha256'])
                self.assertEqual(all_arts[0]['run_id'], run1['id'])
                self.assertFalse(old_art_file.exists())
                old_dl = client.get(f'/workspaces/{ws_id}/artifacts/{old_art["id"]}/download')
                self.assertEqual(old_dl.status_code, 404)

                # 不存在的 replace_run_id 返回 404
                missing = client.post(
                    f'/workspaces/{ws_id}/runs/stream',
                    json={'question': '分析目标页面', 'replace_run_id': 'run_missing'},
                )
                self.assertEqual(missing.status_code, 404)

                # 产物置顶持久化与取消置顶
                new_art_id = all_arts[0]['id']
                self.assertFalse(all_arts[0]['pinned'])
                pin_res = client.patch(f'/workspaces/{ws_id}/artifacts/{new_art_id}/pin', json={'pinned': True})
                self.assertEqual(pin_res.status_code, 200, pin_res.text)
                self.assertTrue(pin_res.json()['pinned'])
                listed = client.get(f'/workspaces/{ws_id}/artifacts').json()
                self.assertTrue(listed[0]['pinned'])

                unpin_res = client.patch(f'/workspaces/{ws_id}/artifacts/{new_art_id}/pin', json={'pinned': False})
                self.assertEqual(unpin_res.status_code, 200, unpin_res.text)
                self.assertFalse(unpin_res.json()['pinned'])

                missing_pin = client.patch(f'/workspaces/{ws_id}/artifacts/art_missing/pin', json={'pinned': True})
                self.assertEqual(missing_pin.status_code, 404)

                # 默认知识库自动绑定 + 推荐接口 + 置顶触发自动归档
                kb = client.post('/kb', json={'name': '竞品调研库', 'note': '定价与功能对比'}).json()
                set_def = client.put('/kb/defaults', json={'kb_ids': [kb['id']]})
                self.assertEqual(set_def.status_code, 200)
                self.assertEqual(client.get('/kb/defaults').json()['kb_ids'], [kb['id']])

                auto_ws_id = client.post('/workspaces', json={'name': '继承默认库会话'}).json()['id']
                bindings = client.get(f'/workspaces/{auto_ws_id}/knowledge-bindings').json()
                self.assertEqual(bindings['kb_ids'], [kb['id']])

                recs = client.get('/kb/recommend', params={'q': '帮我做竞品定价对比'}).json()
                self.assertEqual([r['id'] for r in recs], [kb['id']])

                upd = client.put(
                    f'/workspaces/{ws_id}/knowledge-bindings',
                    json={'kb_ids': [kb['id']], 'auto_archive_pinned': True, 'auto_archive_kb_id': kb['id']},
                )
                self.assertEqual(upd.status_code, 200)
                self.assertTrue(upd.json()['auto_archive_pinned'])
                pin_auto = client.patch(f'/workspaces/{ws_id}/artifacts/{new_art_id}/pin', json={'pinned': True})
                self.assertEqual(pin_auto.status_code, 200)
                self.assertIn('竞品调研库', pin_auto.json()['auto_archive_notice'])
                kb_docs = client.get(f'/kb/{kb["id"]}/documents').json()
                self.assertEqual(len(kb_docs), 1)

    def test_smart_session_titles_folders_and_deep_research_diagnostics(self):
        from backend.agent.graphs.deep_research_graph import run_deep_research_graph
        from backend.llm import LLMError

        class TitleModel:
            model = 'fast-title'

            def available(self):
                return True

            def chat_with_tools(self, messages, **kwargs):
                return ChatResult(text='爬虫深研可信度与溯源', usage={})

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app = create_app(
                task_store=SQLiteTaskStore(root / 'test.db'),
                artifact_store=ArtifactStore(root / 'artifacts'),
                workspace_root=root / 'workspaces',
                auth_required=False,
                agent_llm=TitleModel(),
                agent_fast_llm=TitleModel(),
            )
            with patch('backend.main.ChromaIndex', return_value=None), TestClient(app) as client:
                # 1. 创建会话时自动提炼可读标题（去掉原始 URL 与泛化前缀）
                w1 = client.post(
                    '/workspaces',
                    json={
                        'name': '检查仓库 https://github.com/pipi-user76/BoxPilot 并生成架构导读',
                        'initial_prompt': '检查仓库 https://github.com/pipi-user76/BoxPilot 并生成架构导读',
                    },
                ).json()
                self.assertEqual(w1['name'], 'BoxPilot 架构导读')

                w2 = client.post(
                    '/workspaces',
                    json={'name': '深度研究：- 网页爬虫可信度', 'initial_prompt': '深度研究：- 网页爬虫可信度怎么做'},
                ).json()
                auto = client.post(
                    f'/workspaces/{w2["id"]}/auto-title',
                    json={'prompt': '深度研究：网页爬虫 + LLM 摘要怎么控制来源可信度'},
                )
                self.assertEqual(auto.status_code, 200)
                self.assertEqual(auto.json()['name'], '爬虫深研可信度与溯源')

                # 2. 新建文件夹并把已有历史会话直接加入
                folder = client.post(
                    '/workspace-folders',
                    json={'name': '核心研究', 'workspace_ids': [w1['id']]},
                )
                self.assertEqual(folder.status_code, 201)
                fid = folder.json()['id']

                # 3. 重命名会话 & 将另一个会话加入文件夹
                moved = client.patch(f'/workspaces/{w2["id"]}', json={'name': '深研可信度方案', 'folder_id': fid})
                self.assertEqual(moved.status_code, 200)
                self.assertEqual(moved.json()['name'], '深研可信度方案')
                self.assertEqual(moved.json()['folder_id'], fid)

                # 4. 删除文件夹只解散分组，不删除内部对话
                del_res = client.delete(f'/workspace-folders/{fid}')
                self.assertEqual(del_res.status_code, 204)
                ws_list = client.get('/workspaces?create_default=false').json()
                self.assertEqual(len(ws_list), 2)
                self.assertTrue(all(w['folder_id'] is None for w in ws_list))

        # 5. 深度研究：过滤 "Title: Content:" 空壳并展示清晰 LLM 错误码与失败来源明细
        class FailingLLM:
            model = 'broken-llm'

            def available(self):
                return True

            def chat_with_tools(self, messages, **kwargs):
                raise LLMError('LLM_UNAVAILABLE', '无法连接模型服务（TLS 握手被中断）')

        def fake_fetch(url: str):
            if 'stub.example' in url:
                return {'title': url, 'markdown': 'Title: Content:', 'links': [], 'error': ''}
            return {
                'title': '可信度工程实践',
                'markdown': '通过 URL 校验、正文抽取与观点级引用编号可以显著降低模型幻觉并保障来源可追溯。',
                'links': [],
                'error': '',
            }

        with patch('backend.agent.graphs.deep_research_graph.validate_public_url', side_effect=lambda u: u):
            res = run_deep_research_graph(
                research_goal='控制来源可信度',
                seed_urls=['https://stub.example/empty', 'https://good.example/article'],
                fetch_url_fn=fake_fetch,
                strong_llm=FailingLLM(),
                fast_llm=FailingLLM(),
                max_hops=0,
            )
        self.assertTrue(res['degraded'])
        self.assertEqual(len(res['sources']), 1)
        self.assertIn('LLM_UNAVAILABLE', res['report_markdown'])
        self.assertIn('TLS 握手被中断', res['report_markdown'])
        self.assertIn('https://stub.example/empty', res['report_markdown'])
