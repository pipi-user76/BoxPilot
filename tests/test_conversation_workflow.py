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
