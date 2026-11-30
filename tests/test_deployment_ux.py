import unittest
import time
from unittest.mock import patch
from fastapi.testclient import TestClient
from backend.main import create_app
from backend.db import InMemoryTaskStore
from backend.models import TaskType
from backend.storage import ArtifactStore
from backend.sandbox_client import SandboxAdapter
from tests.test_api import FakeSandbox
from tests.support import make_temp_dir, remove_temp_dir

class DeploymentUXTests(unittest.TestCase):
    def setUp(self):
        self.root=make_temp_dir();self.store=InMemoryTaskStore();self.storage=ArtifactStore(self.root)
        self.app=create_app(task_store=self.store,artifact_store=self.storage,adapter=FakeSandbox(),auth_required=False)
        self.client=TestClient(self.app);self.client.__enter__()
    def tearDown(self):
        self.client.__exit__(None,None,None);remove_temp_dir(self.root)
    def source(self,owner='local'):
        source=self.store.create_task(TaskType.CSV_ANALYSIS,{'sources':[{'name':'sales.csv','artifact':'input.csv'}]},owner_id=owner)
        self.storage.write_bytes(source.id,'input.csv',b'a,b\n1,2\n','text/csv')
        return source
    def test_csv_schedule_snapshot_survives_deleted_source(self):
        source=self.source()
        response=self.client.post('/schedules',json={'task_type':'CSV_ANALYSIS','params':{'csv_source_task_id':source.id},'cron':'0 * * * *','name':'CSV'})
        self.assertEqual(response.status_code,201,response.text)
        record=response.json();self.storage.delete_task_dir(source.id);self.store.delete_task(source.id)
        with patch.object(self.app.state.task_runner,'run') as run:
            response=self.client.post('/schedules/'+record['id']+'/run')
            self.assertEqual(response.status_code,202,response.text)
            task=response.json()
            self.assertEqual(self.storage.resolve(task['id'],'input.csv').read_bytes(),b'a,b\n1,2\n')
        edit=self.client.put('/schedules/'+record['id'],json={'task_type':'CSV_ANALYSIS','params':{'csv_source_task_id':source.id},'cron':'0 1 * * *','name':'CSV edited'})
        self.assertEqual(edit.status_code,200,edit.text)
    def test_foreign_and_missing_csv_rejected(self):
        source=self.source('another-user')
        for source_id in (source.id,'nonexistent'):
            r=self.client.post('/schedules',json={'task_type':'CSV_ANALYSIS','params':{'csv_source_task_id':source_id},'cron':'0 * * * *','name':'CSV'})
            self.assertEqual(r.status_code,422)
        self.assertFalse(self.store.list_schedules())
    def test_scheduled_csv_runs_original_analyzer_and_downloads_report(self):
        from tests.test_csv import CsvSandbox
        template=self.app.state.task_runner.templates[TaskType.CSV_ANALYSIS]
        template.sandbox=CsvSandbox();template.llm=None
        source=self.source()
        schedule=self.client.post('/schedules',json={'task_type':'CSV_ANALYSIS','params':{'csv_source_task_id':source.id},'cron':'0 * * * *','name':'CSV'}).json()
        task=self.client.post('/schedules/'+schedule['id']+'/run').json()
        for _ in range(100):
            detail=self.client.get('/tasks/'+task['id']).json()
            if detail['status'] not in ('PENDING','RUNNING'):break
            time.sleep(.02)
        self.assertEqual(detail['status'],'SUCCESS',detail)
        self.assertEqual([a['filename'] for a in detail['artifacts']],['summary.json','report.md'])
        for a in detail['artifacts']:
            self.assertEqual(self.client.get('/artifacts/'+a['id']+'/download').status_code,200)
    def test_runtime_setup_failure_does_not_run_worker_or_fallback(self):
        adapter=object.__new__(SandboxAdapter)
        ok={'success':True,'data':{},'error':None}
        with patch.object(adapter,'upload_file',return_value=ok),patch.object(adapter,'write_text_file',return_value=ok),patch.object(adapter,'exec_shell',return_value={'success':False,'error':{'message':'offline'}}) as run:
            result=adapter.inspect_webpage('test-runtime',{})
            self.assertIn('检查环境未就绪',result['error'])
            self.assertEqual(run.call_count,1)
            self.assertEqual(run.call_args.args[0],'sh setup-inspection.sh')
    def test_four_schedule_options_and_workspace(self):
        for path in ('/ui/schedules.html', '/ui/workspace.html', '/ui/kb.html', '/ui/users.html', '/ui/create_task.html'):
            resp = self.client.get(path)
            self.assertEqual(resp.status_code, 200, path)
            self.assertIn('id="root"', resp.text)
