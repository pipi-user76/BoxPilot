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

    def test_schedule_reusable_workspace_multi_web_naming_queue_and_seedless_deep_research(self):
        import threading
        import time
        from types import SimpleNamespace
        from backend.agent.graphs.deep_research_graph import run_deep_research_graph
        from backend.agent.tools import ToolGateway
        from backend.llm import ChatResult
        from backend.models import Artifact, TaskStatus, TaskType

        # 1. 多网页产物可读来源标签命名（不再输出无语义随机哈希前缀）
        fake_task = SimpleNamespace(
            id='884bb791-aaaa-bbbb-cccc-111111111111',
            params={'url': 'https://blog.csdn.net/demo/article/123'},
            result={'summary': {'title': 'Python+AI智能爬虫实践 - CSDN博客'}},
        )
        tag = ToolGateway._workflow_source_tag(fake_task, 1)
        self.assertIn('Python', tag)
        self.assertIn('智能爬虫实践', tag)
        self.assertEqual(ToolGateway._with_source_tag('digest.md', tag), f'digest--{tag}.md')
        self.assertEqual(ToolGateway._with_source_tag('screenshot.png', tag), f'screenshot--{tag}.png')

        # 2. 定时任务创建专属【定时】会话，且多次执行复用同一会话并叠放为多轮成果
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            app = create_app(
                task_store=SQLiteTaskStore(root / 'sched.db'),
                artifact_store=ArtifactStore(root / 'sched_artifacts'),
                auth_required=False,
                workspace_root=root / 'workspaces',
            )
            with TestClient(app) as client:
                created_sched = client.post(
                    '/schedules',
                    json={
                        'name': '每日官网巡检',
                        'task_type': 'WEB_DIGEST',
                        'params': {'url': 'https://example.com'},
                        'cron': '0 9 * * *',
                    },
                )
                self.assertEqual(created_sched.status_code, 201)
                sched_id = created_sched.json()['id']

                opened = client.post(f'/schedules/{sched_id}/workspace')
                self.assertEqual(opened.status_code, 200)
                ws_id = opened.json()['workspace_id']
                self.assertEqual(opened.json()['name'], '【定时】每日官网巡检')

                store = app.state.task_store
                artifacts = app.state.artifact_store
                ws_service = app.state.workspace_service
                for idx in (1, 2):
                    t = store.create_task(
                        TaskType.WEB_DIGEST,
                        {'url': 'https://example.com', '_schedule_id': sched_id},
                        owner_id='local',
                    )
                    store.finish_task(t.id, TaskStatus.SUCCESS, {'summary': {'conclusion': f'第 {idx} 次巡检正常'}}, None, None)
                    spec = artifacts.write_text(t.id, 'digest.md', f'# 第 {idx} 轮巡检报告\n一切正常\n')
                    store.add_artifact(
                        Artifact(
                            task_id=t.id,
                            filename=spec.filename,
                            relative_path=spec.filename,
                            content_type=spec.content_type,
                            size_bytes=spec.size_bytes,
                        )
                    )
                    synced = ws_service.sync_schedule_run_by_task_id(t.id)
                    self.assertIsNotNone(synced)
                    self.assertEqual(synced.id, ws_id)

                runs = client.get(f'/workspaces/{ws_id}/runs').json()
                self.assertEqual(len(runs), 2)
                arts = client.get(f'/workspaces/{ws_id}/artifacts').json()
                self.assertEqual(len(arts), 2)
                self.assertEqual(len({a['run_id'] for a in arts}), 2)

                # 3. TaskRunner 沙箱排队回调验证
                runner = app.state.task_runner
                queue_events: list[tuple[str, int]] = []
                blocker = threading.Event()
                t_wait = store.create_task(TaskType.MOCK, {}, owner_id='local')
                runner._execution_lock.acquire()
                try:
                    th = threading.Thread(
                        target=runner.run,
                        args=(t_wait.id,),
                        kwargs={
                            'on_queue_wait': lambda ahead: queue_events.append(('wait', ahead)),
                            'on_queue_acquired': lambda: (queue_events.append(('acquired', 0)), blocker.set()),
                        },
                        daemon=True,
                    )
                    th.start()
                    time.sleep(0.15)
                finally:
                    runner._execution_lock.release()
                blocker.wait(timeout=3)
                th.join(timeout=3)
                self.assertTrue(any(ev[0] == 'wait' and ev[1] >= 1 for ev in queue_events))
                self.assertTrue(any(ev[0] == 'acquired' for ev in queue_events))

        # 4. 无种子 URL 时深度研究不报错，联网受限时仍产出完整降级 Markdown 研究报告
        class OfflineFallbackLLM:
            model = 'fake-strong'

            def available(self):
                return True

            def chat_with_tools(self, messages, **kwargs):
                user_msg = str(messages[-1].get('content') or '')
                if 'sub_questions' in str(messages[0].get('content') or ''):
                    return ChatResult(text='{"sub_questions": ["来源可信度控制", "幻觉抑制机制"]}', usage={})
                return ChatResult(
                    text=f'## 一、核心结论摘要\n针对「{user_msg[:20]}」给出分层可信度与引用溯源方案。\n\n## 二、分主题深度分析\n- 白名单与域名评分\n- 原文片段与观点绑定\n',
                    usage={},
                )

        class EmptySearch:
            def available(self):
                return True

            def search(self, query: str, *, max_results: int = 6):
                return []

        res_seedless = run_deep_research_graph(
            research_goal='网页爬虫 + LLM 摘要做深度研究如何控制可信度与溯源',
            seed_urls=[],
            fetch_url_fn=lambda u: {'title': u, 'markdown': '', 'links': [], 'error': 'unreachable'},
            strong_llm=OfflineFallbackLLM(),
            fast_llm=OfflineFallbackLLM(),
            search_provider=EmptySearch(),
            max_hops=0,
        )
        self.assertTrue(res_seedless['degraded'])
        self.assertIn('联网降级说明', res_seedless['report_markdown'])
        self.assertIn('核心结论摘要', res_seedless['report_markdown'])

        # 5. 草稿提示词区分来源域名 + 标题边界截断（不切半个词） + 同用户重名自动去重
        from backend.task_drafts import TaskCardDraftCreate, build_draft
        from backend.workspace.naming import derive_smart_title

        multi_draft = build_draft(
            TaskCardDraftCreate(
                capability='WEB_DIGEST',
                workflows=[
                    {'task_type': 'WEB_DIGEST', 'params': {'url': 'https://blog.csdn.net/a/1'}},
                    {'task_type': 'WEB_DIGEST', 'params': {'url': 'https://zhihu.com/p/2'}},
                ],
            )
        )
        self.assertIn('blog.csdn.net', multi_draft['prompt'])
        self.assertIn('zhihu.com', multi_draft['prompt'])
        clean_title = derive_smart_title('深度研究：网页爬虫 + LLM 摘要做深度研究，怎么控制来源可信度、减少幻觉')
        self.assertNotIn('，怎', clean_title)
        self.assertEqual(clean_title, '网页爬虫 + LLM 摘要做深度研究')

        with tempfile.TemporaryDirectory() as tmp_dup:
            dup_root = Path(tmp_dup)
            dup_app = create_app(
                task_store=SQLiteTaskStore(dup_root / 'dup.db'),
                artifact_store=ArtifactStore(dup_root / 'dup_art'),
                workspace_root=dup_root / 'dup_ws',
                auth_required=False,
            )
            with TestClient(dup_app) as dup_client:
                first_ws = dup_client.post('/workspaces', json={'name': 'normal 数据分析', 'initial_prompt': '分析 normal.csv'}).json()
                second_ws = dup_client.post('/workspaces', json={'name': 'normal 数据分析', 'initial_prompt': '分析 normal.csv'}).json()
                self.assertEqual(first_ws['name'], 'normal 数据分析')
                self.assertEqual(second_ws['name'], 'normal 数据分析 (2)')

        # 6. 2C4G 轻量化静态网页抓取（SSRF 拦截、JS 空壳回退检测、细粒度无锁判定）
        from backend.sandbox_client import SandboxAdapter
        from backend.scheduler import TaskRunner
        from backend.web_fetch import _looks_like_shell, fetch_public_html

        blocked = fetch_public_html('http://127.0.0.1:8080/secret')
        self.assertFalse(blocked['ok'])
        self.assertTrue(blocked.get('ssrf_blocked'))
        self.assertTrue(_looks_like_shell('Just a moment...', 'Please turn on JavaScript to continue.'))
        self.assertFalse(_looks_like_shell('技术文档', '这是一篇结构完整的公网技术文章正文，' * 15))

        with tempfile.TemporaryDirectory() as tmp_lock:
            lroot = Path(tmp_lock)
            lstore = SQLiteTaskStore(lroot / 'lock.db')
            lstore.init_db()
            lrunner = TaskRunner(lstore, ArtifactStore(lroot / 'art'), SandboxAdapter('http://127.0.0.1:8080'))
            t_dr = lstore.create_task(TaskType.WEB_DIGEST, {'mode': 'deep_research', 'research_goal': '测试'}, owner_id='local')
            t_cmp = lstore.create_task(TaskType.WEB_COMPARE, {'urls': ['https://a.com', 'https://b.com']}, owner_id='local')
            t_acc = lstore.create_task(TaskType.WEB_ACCEPTANCE, {'url': 'https://a.com'}, owner_id='local')
            self.assertFalse(lrunner._needs_global_sandbox_lock(t_dr.id))
            self.assertFalse(lrunner._needs_global_sandbox_lock(t_cmp.id))
            self.assertTrue(lrunner._needs_global_sandbox_lock(t_acc.id))

        # 7. 前后端分离仓库子目录依赖探测 + pytest 退出码 5 识别为 not_run + 对话框显式提醒
        from backend.agent.service import AgentService
        from backend.agent.tools import ToolRunContext
        from backend.repo_mapper import scan_repository_directory
        from backend.templates.base import TaskContext
        from backend.templates.repo_check import RepoCheckTemplate

        with tempfile.TemporaryDirectory() as tmp_mono:
            mroot = Path(tmp_mono)
            (mroot / 'backend').mkdir()
            (mroot / 'frontend').mkdir()
            (mroot / 'backend' / 'requirements.txt').write_text('fastapi>=0.115\nuvicorn\n', encoding='utf-8')
            (mroot / 'frontend' / 'package.json').write_text(
                '{"name":"web","dependencies":{"vue":"^3.5.0","axios":"^1.7.0"}}',
                encoding='utf-8',
            )
            rmap = scan_repository_directory(mroot)
            self.assertIn('backend/requirements.txt', rmap['dependency_source'])
            self.assertIn('frontend/package.json', rmap['dependency_source'])
            self.assertIn('fastapi>=0.115', rmap['dependencies'])
            self.assertIn('vue', rmap['dependencies'])

        class SubdirNoTestSandbox:
            def exec_shell(self, command: str, task_id: str, timeout_s: int = 120, check_exit: bool = True):
                if command.startswith('if test'):
                    return {'success': True, 'data': {'output': 'python:backend', 'exit_code': 0}, 'error': None}
                if 'import pytest' in command:
                    return {'success': True, 'data': {'output': '0', 'exit_code': 0}, 'error': None}
                if 'pytest' in command:
                    self.ran_cmd = command
                    return {'success': True, 'data': {'output': 'collected 0 items\nno tests ran in 0.01s', 'exit_code': 5}, 'error': None}
                return {'success': True, 'data': {'output': 'ok', 'exit_code': 0}, 'error': None}

        sub_sb = SubdirNoTestSandbox()
        tpl = RepoCheckTemplate(sub_sb)  # type: ignore[arg-type]
        with tempfile.TemporaryDirectory() as tmp_rc:
            ctx_rc = TaskContext(task_id='t-sub-1', params={'install_deps': False}, artifact_store=ArtifactStore(Path(tmp_rc)))
            det = tpl._detect_toolchain(ctx_rc)
            self.assertEqual(ctx_rc.state['toolchain'], 'python')
            self.assertEqual(ctx_rc.state['project_subdir'], 'backend')
            self.assertIn('backend/', det.output)
            tpl._run_repository_tests(ctx_rc)
            self.assertIn('cd repo/backend', sub_sb.ran_cmd)
            self.assertEqual(ctx_rc.state['test_status'], 'not_run')

        fake_ctx = ToolRunContext(workspace_id='ws1', run_id='r1', owner_id='local')
        chat_reply = AgentService._summarize_workflow_delivery(
            [
                {
                    'ok': True,
                    'data': {
                        'summary': {
                            'summary': {
                                'kind': 'repo_check',
                                'test_status': 'not_run',
                                'test_note': '仓库中未检测到可执行的测试代码（已扫描根目录及子目录）',
                                'smoke_summary': '结论：通过；Python 语法校验 8 个文件（全部通过）',
                            }
                        }
                    },
                }
            ],
            fake_ctx,
        )
        self.assertIn('未检测到可运行的测试代码', chat_reply)
        self.assertIn('已自动完成沙箱静态与冒烟体检', chat_reply)

    def test_sandbox_smoke_check_and_wiki_empty_recovery(self):
        import json
        import subprocess
        import sys
        from backend.agent.graphs.repo_wiki_graph import run_repo_wiki_graph
        from backend.llm import ChatResult
        from backend.repo_mapper import scan_repository_directory
        from backend.templates.repo_check import _SANDBOX_SMOKE_SCRIPT, RepoCheckTemplate

        # 1. 验证沙箱静态与冒烟体检脚本：检出语法错误、.env 误提交与 package.json 合法性
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            repo = root / 'repo'
            (repo / 'backend').mkdir(parents=True)
            (repo / 'frontend').mkdir(parents=True)
            (repo / 'README.md').write_text('# Demo\n', encoding='utf-8')
            (repo / 'backend' / 'good.py').write_text('import json\ndef ok():\n    return json.dumps({})\n', encoding='utf-8')
            (repo / 'backend' / 'broken.py').write_text('def bad(:\n    pass\n', encoding='utf-8')
            (repo / '.env').write_text('DEBUG=1\n', encoding='utf-8')
            (repo / 'frontend' / 'package.json').write_text('{"name":"web","scripts":{"build":"vite build"}}', encoding='utf-8')
            script_file = root / '_smoke.py'
            out_file = root / 'smoke-check.json'
            script_file.write_text(_SANDBOX_SMOKE_SCRIPT, encoding='utf-8')
            proc = subprocess.run([sys.executable, str(script_file), str(repo), str(out_file), '0'], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            smoke = json.loads(out_file.read_text(encoding='utf-8'))
            self.assertTrue(smoke['available'])
            self.assertEqual(smoke['status'], 'failed')
            self.assertEqual(smoke['python_files_checked'], 2)
            self.assertEqual(len(smoke['syntax_errors']), 1)
            self.assertIn('backend/broken.py', smoke['syntax_errors'][0])
            self.assertEqual(smoke['committed_env_files'], ['.env'])
            self.assertIn('frontend:build', smoke['package_scripts'])
            summary_line = RepoCheckTemplate._format_smoke_summary(smoke)
            self.assertIn('1 处错误', summary_line)
            self.assertIn('敏感信息/配置泄露风险', summary_line)

        # 2. 验证 Wiki 主模型返回空响应（推理思考耗尽预算）时，自动精简重试并切换快模型补救成功
        with tempfile.TemporaryDirectory() as tmp_w:
            rdir = Path(tmp_w) / 'sample'
            (rdir / 'backend').mkdir(parents=True)
            (rdir / 'backend' / 'main.py').write_text('"""主入口服务。"""\nprint("hi")\n', encoding='utf-8')
            rmap = scan_repository_directory(rdir)

            class EmptyThinkingLLM:
                model = 'thinking-model'

                def available(self):
                    return True

                def chat_with_tools(self, messages, **kwargs):
                    return ChatResult(
                        text='',
                        finish_reason='length',
                        raw={'choices': [{'message': {'content': '', 'reasoning_content': 'long thought...'}, 'finish_reason': 'length'}]},
                    )

            class RecoveryFastLLM:
                model = 'fast-recovery'
                calls = 0

                def available(self):
                    return True

                def chat_with_tools(self, messages, **kwargs):
                    self.calls += 1
                    if kwargs.get('tools'):
                        return ChatResult(text='已核实入口为 backend/main.py。')
                    return ChatResult(text='# 架构导读\n## 一、项目定位\n入口为 `backend/main.py:L1-L2`。')

            fast_ok = RecoveryFastLLM()
            out_ok = run_repo_wiki_graph(
                repo_url='https://github.com/example/sample',
                project_name='sample',
                test_status='not_run',
                test_message='未检测到测试代码',
                repo_map=rmap,
                read_file_fn=lambda p, s, e: '1: print("hi")',
                search_repo_fn=lambda q: [],
                strong_llm=EmptyThinkingLLM(),
                fast_llm=fast_ok,
                thread_id='wiki-recover-1',
            )
            self.assertEqual(out_ok['wiki_status'], 'ready')
            self.assertIn('backend/main.py', out_ok['wiki_markdown'])
            self.assertIn('mindmap', out_ok['wiki_markdown'])
            self.assertIn('flowchart', out_ok['wiki_markdown'])

            # 3. 若主备模型均因思考链耗尽输出预算返回空，需透出精确诊断原因
            out_fail = run_repo_wiki_graph(
                repo_url='https://github.com/example/sample',
                project_name='sample',
                test_status='not_run',
                test_message='未检测到测试代码',
                repo_map=rmap,
                read_file_fn=lambda p, s, e: '',
                search_repo_fn=lambda q: [],
                strong_llm=EmptyThinkingLLM(),
                fast_llm=EmptyThinkingLLM(),
                thread_id='wiki-recover-2',
            )
            self.assertEqual(out_fail['wiki_status'], 'degraded')
            self.assertIn('推理模型思考链耗尽输出预算', out_fail['wiki_error'])
            self.assertIn('finish_reason=length', out_fail['wiki_error'])

    def test_pyproject_extras_deps_and_deep_research_hardening(self):
        import json
        import subprocess
        import sys
        from backend.agent.graphs.deep_research_graph import (
            _detect_blocked_or_shell_page,
            _unwrap_markdown_fence,
            run_deep_research_graph,
        )
        from backend.llm import ChatResult
        from backend.repo_mapper import scan_repository_directory
        from backend.templates.repo_check import _REPO_INSPECTOR
        from backend.web_search import PluggableSearchProvider, SearchResultItem

        # 1. pyproject.toml 含方括号可选扩展（如 uvicorn[standard]）不得截断后续依赖
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'backend').mkdir()
            (root / 'backend' / 'pyproject.toml').write_text(
                '[project]\n'
                'name = "bababoi"\n'
                'requires-python = ">=3.11"\n'
                'dependencies = [\n'
                '  "fastapi>=0.115",\n'
                '  "uvicorn[standard]>=0.30",\n'
                '  "sqlalchemy>=2.0",\n'
                '  "httpx>=0.27",\n'
                '  "pydantic[email]>=2.8",\n'
                '  "openai>=1.50",\n'
                ']\n'
                '[project.optional-dependencies]\n'
                'dev = ["pytest>=8.0"]\n',
                encoding='utf-8',
            )
            rmap = scan_repository_directory(root)
            for dep_prefix in ('fastapi', 'uvicorn[standard]', 'sqlalchemy', 'httpx', 'pydantic[email]', 'openai'):
                self.assertTrue(any(d.startswith(dep_prefix) for d in rmap['dependencies']), f'missing {dep_prefix}: {rmap["dependencies"]}')

            insp = root / 'read_repo.py'
            insp.write_text(_REPO_INSPECTOR, encoding='utf-8')
            proc_lines = subprocess.run([sys.executable, str(insp), str(root), '--lines'], capture_output=True, text=True, check=False)
            self.assertEqual(proc_lines.returncode, 0, proc_lines.stderr)
            lines = [ln.strip() for ln in proc_lines.stdout.splitlines() if ln.strip()]
            self.assertTrue(any('sqlalchemy' in ln for ln in lines), lines)
            self.assertTrue(any('openai' in ln for ln in lines), lines)
            self.assertTrue(any('pytest' in ln for ln in lines), lines)

        # 2. 深度研究：剥离外层 ```markdown 围栏，避免整篇报告渲染成灰色代码块
        fenced = '```markdown\n# 研究报告\n\n## 一、核心结论\n结论内容 [1]。\n```'
        unwrapped = _unwrap_markdown_fence(fenced)
        self.assertTrue(unwrapped.startswith('# 研究报告'))
        self.assertNotIn('```markdown', unwrapped)
        self.assertFalse(unwrapped.endswith('```'))

        # 3. 深度研究：拦截知乎安全验证/登录墙壳页，并在免种子公网搜索中跳过强登录墙域名
        self.assertTrue(bool(_detect_blocked_or_shell_page('安全验证 - 知乎', '系统监测到您的网络环境存在异常，请完成安全验证后继续访问')))
        self.assertEqual(_detect_blocked_or_shell_page('Crawl4AI 实践指南', 'Crawl4AI 是一款面向大模型的开源网页抓取与正文提取框架，支持结构化抽取与引用溯源。'), '')

        provider = PluggableSearchProvider(provider='', api_key='')
        with patch.object(
            provider,
            '_search_public_fallback',
            return_value=[
                SearchResultItem(title='安全验证 - 知乎', url='https://zhuanlan.zhihu.com/p/718050175', snippet=''),
                SearchResultItem(title='Crawl4AI 实践', url='https://cloud.tencent.com/developer/article/25248', snippet='ok'),
            ],
        ), patch('backend.web_search.validate_public_url', side_effect=lambda u: u):
            found = provider.search_public('爬虫 LLM', max_results=4)
        self.assertEqual([f.url for f in found], ['https://cloud.tencent.com/developer/article/25248'])

        # 4. 深度研究：过滤安全验证页 + 主模型空包时快模型自动补救 + 剥离外层围栏 + 自动补齐参考文献
        class EmptyMainLLM:
            model = 'empty-main'

            def available(self):
                return True

            def chat_with_tools(self, messages, **kwargs):
                return ChatResult(text='', finish_reason='length')

        class FencedRecoveryLLM:
            model = 'fenced-fast'

            def available(self):
                return True

            def chat_with_tools(self, messages, **kwargs):
                if 'sub_questions' in str(messages):
                    return ChatResult(text='{"sub_questions": ["如何控制来源可信度"]}')
                return ChatResult(
                    text='```markdown\n# 深度研究报告\n\n## 一、核心结论摘要\n通过正文抽取与引用校验控制可信度 [1]。\n```'
                )

        def _fake_fetch(url: str):
            if 'zhihu.com' in url:
                return {'title': '安全验证 - 知乎', 'markdown': '系统监测到您的网络环境存在异常，请完成安全验证。', 'links': [], 'error': ''}
            return {
                'title': 'Crawl4AI 实践指南',
                'markdown': 'Crawl4AI 通过浏览器渲染与正文抽取提升大模型输入可信度，并支持块级引用溯源。',
                'links': [],
                'error': '',
            }

        with patch('backend.agent.graphs.deep_research_graph.validate_public_url', side_effect=lambda u: u):
            dr = run_deep_research_graph(
                research_goal='爬虫+LLM 可信度控制',
                seed_urls=['https://zhuanlan.zhihu.com/p/718050175', 'https://cloud.tencent.com/developer/article/25248'],
                fetch_url_fn=_fake_fetch,
                strong_llm=EmptyMainLLM(),
                fast_llm=FencedRecoveryLLM(),
                max_hops=0,
            )
        self.assertFalse(dr['degraded'])
        self.assertEqual(len(dr['sources']), 1)
        self.assertEqual(dr['sources'][0]['url'], 'https://cloud.tencent.com/developer/article/25248')
        self.assertTrue(dr['report_markdown'].startswith('# 深度研究报告'))
        self.assertNotIn('```markdown', dr['report_markdown'])
        self.assertIn('## 五、参考文献清单', dr['report_markdown'])
        self.assertIn('采集失败或被拦截来源明细', dr['report_markdown'])

        # 5. 验证仓库克隆（第 1 次缓存/git clone、第 2 次 Tarball 加速兜底）全量命令均不触发沙箱受限策略
        from backend.sandbox_client import SandboxAdapter
        from backend.templates.base import TaskContext
        from backend.templates.repo_check import RepoCheckTemplate, classify_clone_failure

        captured_clone_cmds: list[str] = []

        class PolicyCheckedSandbox:
            def exec_shell(self, command: str, task_id: str, timeout_s: int = 120, check_exit: bool = True):
                if SandboxAdapter._is_blocked(command):
                    return {'success': False, 'data': None, 'error': {'code': 'FORBIDDEN', 'message': 'command matches the restricted command policy'}}
                captured_clone_cmds.append(command)
                if len(captured_clone_cmds) == 1:
                    return {'success': False, 'data': None, 'error': {'code': 'TIMEOUT', 'message': 'simulated timeout'}}
                return {'success': True, 'data': {'output': 'BOXPILOT_CLONE_TARBALL_OK', 'exit_code': 0}, 'error': None}

        tpl_clone = RepoCheckTemplate(PolicyCheckedSandbox())  # type: ignore[arg-type]
        with tempfile.TemporaryDirectory() as tmp_c:
            ctx_c = TaskContext(task_id='t-clone-policy', params={}, artifact_store=ArtifactStore(Path(tmp_c)))
            ctx_c.state['repo_url'] = 'https://github.com/c3502419401-chen/genai-mindmap'
            ctx_c.state['demo_repo'] = False
            out_c = tpl_clone._clone_repository(ctx_c)
            self.assertEqual(len(captured_clone_cmds), 2)
            self.assertIn('GitHub 压缩包加速通道', out_c.output)
            for cmd in captured_clone_cmds:
                self.assertFalse(SandboxAdapter._is_blocked(cmd), f'blocked command: {cmd}')
        code_pol, msg_pol = classify_clone_failure('command matches the restricted command policy')
        self.assertEqual(code_pol, 'SANDBOX_POLICY_BLOCKED')
        self.assertIn('受限命令策略', msg_pol)

    def test_repo_check_stabilization_mirrors_heavy_deps_and_llm_pool(self):
        import json
        import subprocess
        import sys
        from backend.config import settings
        from backend.llm import LLMClient
        from backend.templates.base import TaskContext
        from backend.templates.repo_check import _REPO_INSPECTOR, RepoCheckTemplate, detect_heavy_ml_deps

        # 1. 重型 AI/GPU 依赖检测与普通 Web 依赖区分
        self.assertEqual(
            detect_heavy_ml_deps(['fastapi>=0.115', 'docling>=2.145,<3', 'torch==2.5.1', 'nvidia-cublas-cu12']),
            ['docling', 'torch', 'nvidia-cublas-cu12'],
        )
        self.assertEqual(detect_heavy_ml_deps(['fastapi>=0.115', 'sqlalchemy>=2.0', 'httpx']), [])

        # 2. 前后端分离仓库不让 frontend/package.json 的子包名覆盖整个仓库名称
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'backend').mkdir()
            (root / 'frontend').mkdir()
            (root / 'backend' / 'requirements.txt').write_text('fastapi>=0.115\ndocling>=2.145\n', encoding='utf-8')
            (root / 'frontend' / 'package.json').write_text('{"name":"genai-mindmap-frontend","dependencies":{"vue":"^3.5"}}', encoding='utf-8')
            insp = root / 'read_repo.py'
            insp.write_text(_REPO_INSPECTOR, encoding='utf-8')
            proc = subprocess.run([sys.executable, str(insp), str(root)], capture_output=True, text=True, check=False)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            meta = json.loads(proc.stdout.strip())
            self.assertEqual(meta['name'], '')

        # 3. 纯重型依赖时自动熔断跳过安装（不调用 sandbox_install.sh）；混合依赖时仅剥离重型包并安装其余轻量依赖
        class HeavySandbox:
            def __init__(self, deps):
                self.deps = deps
                self.cmds: list[str] = []

            def write_text_file(self, task_id, rel, content):
                return {'success': True, 'data': {'path': rel}, 'error': None}

            def read_text_file(self, task_id, rel):
                if rel == 'install-result.json':
                    return {'success': True, 'data': {'content': json.dumps({'status': 'ok', 'python': '3.13.6', 'cached': False})}, 'error': None}
                return {'success': True, 'data': {'content': ''}, 'error': None}

            def exec_shell(self, command, task_id, timeout_s=120, check_exit=True):
                self.cmds.append(command)
                if 'read_repo.py' in command:
                    return {
                        'success': True,
                        'data': {'output': json.dumps({'name': '', 'source': 'backend/requirements.txt', 'dependencies': self.deps, 'python_dependencies': self.deps, 'requires_python': ''}), 'exit_code': 0},
                        'error': None,
                    }
                if 'uv python find' in command:
                    return {'success': True, 'data': {'output': '3.13', 'exit_code': 0}, 'error': None}
                if 'BOXPILOT_HAS_TESTS' in command:
                    return {'success': True, 'data': {'output': 'BOXPILOT_HAS_TESTS', 'exit_code': 0}, 'error': None}
                return {'success': True, 'data': {'output': 'ok', 'exit_code': 0}, 'error': None}

        # 3a. 纯重型 AI 依赖：直接熔断跳过 sandbox_install.sh
        hsb_only = HeavySandbox(['docling>=2.145', 'torch==2.5.1'])
        tpl = RepoCheckTemplate(hsb_only)  # type: ignore[arg-type]
        uv_env = tpl._uv_env()
        self.assertIn('UV_INDEX_URL=', uv_env)
        self.assertIn('BOXPILOT_PYPI_INDICES=', uv_env)
        self.assertNotIn('UV_EXTRA_INDEX_URL=', uv_env)
        with tempfile.TemporaryDirectory() as tmp2:
            ctx = TaskContext(task_id='t-heavy', params={'install_deps': True}, artifact_store=ArtifactStore(Path(tmp2)))
            ctx.state['toolchain'] = 'python'
            ctx.state['project_subdir'] = 'backend'
            out = tpl._prepare_environment(ctx)
            self.assertEqual(ctx.state['install_state'], 'skipped_heavy')
            self.assertEqual(ctx.state['test_status'], 'not_run')
            self.assertIn('docling', out.output)
            self.assertFalse(any('sandbox_install.sh' in c for c in hsb_only.cmds))

            # 3b. 混合依赖（常规 Web 依赖 + 单个重型包）：仅剔除 docling 后安装其余轻量依赖
            hsb_mixed = HeavySandbox(['fastapi>=0.115', 'docling>=2.145'])
            tpl_mixed = RepoCheckTemplate(hsb_mixed)  # type: ignore[arg-type]
            ctx_m = TaskContext(task_id='t-heavy-mixed', params={'install_deps': True}, artifact_store=ArtifactStore(Path(tmp2)))
            ctx_m.state['toolchain'] = 'python'
            ctx_m.state['project_subdir'] = 'backend'
            out_m = tpl_mixed._prepare_environment(ctx_m)
            self.assertEqual(ctx_m.state['install_state'], 'installed')
            self.assertEqual(ctx_m.state['skipped_heavy_deps'], ['docling'])
            self.assertIn('docling', out_m.output)
            self.assertTrue(any('BOXPILOT_SKIP_DEPS=docling' in c and 'sandbox_install.sh' in c for c in hsb_mixed.cmds))

            # Node 依赖安装注入国内镜像与缓存目录
            ctx_node = TaskContext(task_id='t-node', params={'install_deps': True}, artifact_store=ArtifactStore(Path(tmp2)))
            ctx_node.state['toolchain'] = 'node'
            ctx_node.state['project_subdir'] = 'frontend'
            tpl._install_node_dependencies(ctx_node)
            self.assertTrue(any('registry.npmmirror.com' in c and '--cache /home/gem/.cache/npm' in c for c in hsb_only.cmds))

        # 4. LLMClient 复用长连接池并响应 LLM_TRUST_ENV_PROXY 切换
        cli = LLMClient(base_url='https://example.invalid/v1', api_key='k', model='m')
        try:
            with patch.object(settings, 'LLM_TRUST_ENV_PROXY', True):
                c1 = cli._get_http_client()
                c2 = cli._get_http_client()
                self.assertIs(c1, c2)
            with patch.object(settings, 'LLM_TRUST_ENV_PROXY', False):
                c3 = cli._get_http_client()
                self.assertIsNot(c1, c3)
        finally:
            if cli._http_client is not None:
                cli._http_client.close()
