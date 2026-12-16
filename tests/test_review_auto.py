import json, os, unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from agentic_workplace.backends import ToolCall, Turn
from agentic_workplace.communication import Mail
from agentic_workplace.review_auto import ReviewDispatcher, safe_artifact
from agentic_workplace.validation import WorkplaceError
from agentic_workplace.workspaces import git
from test_workplace import Fixture

class Backend:
    def __init__(self, turns): self.turns=iter(turns)
    def step(self,*args,**kwargs): return next(self.turns)

def call(name,**args): return Turn(calls=[ToolCall('id-'+name,name,args)],stop='tool_calls',input_tokens=10,output_tokens=4)

class ReviewAutoTests(Fixture):
    def setUp(self):
        super().setUp()
        self.repo=Path(self.temp.name)/'repo';self.repo.mkdir();git(self.repo,'init','--initial-branch=main')
        f=self.repo/'planning/TASK-001/plan.md';f.parent.mkdir(parents=True);f.write_text('Independent evidence fixture',encoding='utf-8')
        git(self.repo,'add','--','planning/TASK-001/plan.md');git(self.repo,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','fixture')
        with self.engine.connection(write=True) as db:
            row=db.execute("SELECT definition FROM projects WHERE id='pilot'").fetchone();d=json.loads(row[0]);d['source_repository']=str(self.repo)
            db.execute("UPDATE projects SET definition=? WHERE id='pilot'",(json.dumps(d),))
        self.engine.create_task(self.task(deliverables=['planning/TASK-001/plan.md']))
        self.session=self.claim();self.service=ReviewDispatcher(self.engine)
        self.env={'WORKPLACE_OPENAI_MODEL':'fixture'}
    def submitted(self,bound=True):
        self.engine.submit(self.session,'Actual synthetic evidence',artifact_worktree=str(self.repo) if bound else None)
    def start_job(self):
        token=self.service.start();job=self.service._reserve(token);self.assertIsNotNone(job);return job
    def test_committed_host_submission_reviewed_once_and_no_message_loop(self):
        self.submitted();job=self.start_job()
        fake=Backend([call('read_deliverable',path='planning/TASK-001/plan.md'),call('review_decide',decision='accept',evidence='Read the declared fixture and checked its content; no tests executed.')])
        result=self.service._execute(job,'openai',self.env,backend=fake);self.service._finish(job,*result)
        self.assertEqual('completed',self.engine.inspect_task('pilot','TASK-001')['status'])
        self.assertIsNone(self.service._reserve(job['token']))
        state=self.service.status()['attempts'][0];self.assertEqual(2,state['model_calls']);self.assertEqual(20,state['input_tokens'])
        self.assertEqual('acknowledged', 'acknowledged' if Mail(self.engine).status('emp-0001','review-request-1')['deliveries'][0]['acknowledged_at'] else 'missing')
    def test_unbound_host_fails_closed_before_provider(self):
        self.submitted(False);job=self.start_job()
        with self.assertRaisesRegex(WorkplaceError,'workspace unavailable'): self.service._execute(job,'openai',self.env,backend=Backend([]))
        self.assertEqual('in_review',self.engine.inspect_task('pilot','TASK-001')['status'])
    def test_dirty_host_artifact_rolls_back_submission(self):
        (self.repo/'planning/TASK-001/plan.md').write_text('Changed uncommitted',encoding='utf-8')
        with self.assertRaisesRegex(WorkplaceError,'Commit submitted'):self.submitted()
        self.assertEqual('in_progress',self.engine.inspect_task('pilot','TASK-001')['status'])
        self.assertEqual([],self.engine.inspect_task('pilot','TASK-001')['submissions'])
    def test_git_clean_crlf_worktree_binds_committed_blob(self):
        git(self.repo,'config','core.autocrlf','true')
        path=self.repo/'planning/TASK-001/plan.md';path.write_bytes(b'first\r\nsecond\r\n')
        git(self.repo,'add','--','planning/TASK-001/plan.md');git(self.repo,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','newline fixture')
        self.submitted();job=self.start_job();source=self.service._workspace(job)
        self.assertEqual(b'first\nsecond\n',self.service._artifact(source,'planning/TASK-001/plan.md',['planning/TASK-001/**'],16000))
    def test_staged_host_changes_are_refused(self):
        path=self.repo/'planning/TASK-001/plan.md';path.write_text('Staged but not committed',encoding='utf-8')
        git(self.repo,'add','--','planning/TASK-001/plan.md')
        with self.assertRaisesRegex(WorkplaceError,'Commit submitted'): self.submitted()
    def test_ordinary_message_does_not_trigger_review(self):
        Mail(self.engine).send({'id':'chat','project':'pilot','sender':'emp-0001','recipients':['emp-fixture'],'subject':'Hi','body':'Hello'})
        token=self.service.start();self.assertIsNone(self.service._reserve(token))
    def test_owner_decision_is_never_dispatched(self):
        with self.engine.connection(write=True) as db:
            d=json.loads(db.execute("SELECT definition FROM tasks WHERE project='pilot' AND id='TASK-001'").fetchone()[0]);d['reviewers']=['owner'];db.execute("UPDATE tasks SET definition=? WHERE project='pilot' AND id='TASK-001'",(json.dumps(d),))
        self.submitted();self.assertIsNone(self.service._reserve(self.service.start()))
    def test_one_dispatch_does_not_start_a_conversation_ping_pong(self):
        self.submitted()
        fake=Backend([call('read_deliverable',path='planning/TASK-001/plan.md'),call('review_decide',decision='accept',evidence='Read fixture, no tests run')])
        result=self.service.run(enabled=True,profile='openai',max_seconds=30,max_dispatches=1,poll_seconds=1,backend=fake,environ=self.env)
        self.assertEqual(1,result['attempts']);self.assertEqual('completed',self.engine.inspect_task('pilot','TASK-001')['status'])
        self.assertEqual('completed',self.service.status()['attempts'][0]['status'])
        self.assertEqual(0,self.service.run(enabled=True,profile='openai',max_seconds=1,max_dispatches=1,poll_seconds=1,backend=Backend([]),environ=self.env)['attempts'])
    def test_unbound_backlog_does_not_consume_continuous_provider_quota(self):
        self.submitted(False)
        self.engine.create_task(self.task('TASK-002',allowed_write_paths=['planning/TASK-001/**'],deliverables=['planning/TASK-001/plan.md']))
        second=self.claim('TASK-002')
        self.engine.submit(second,'Actual synthetic evidence',artifact_worktree=str(self.repo))
        fake=Backend([call('read_deliverable',path='planning/TASK-001/plan.md'),call('review_decide',decision='accept',evidence='Read the fixture; no tests executed.')])
        with patch('agentic_workplace.review_auto.time.sleep',side_effect=lambda _:self.service.stop()):
            result=self.service.run(enabled=True,profile='openai',max_seconds=0,max_dispatches=1,poll_seconds=1,backend=fake,environ=self.env)
        self.assertEqual(2,result['attempts'])
        self.assertEqual('in_review',self.engine.inspect_task('pilot','TASK-001')['status'])
        self.assertEqual('completed',self.engine.inspect_task('pilot','TASK-002')['status'])
        self.assertEqual({'blocked','completed'},{a['status'] for a in self.service.status()['attempts']})
    def test_concurrent_reservations_create_one_attempt(self):
        self.submitted();token=self.service.start()
        with ThreadPoolExecutor(max_workers=4) as pool: rows=list(pool.map(lambda _:ReviewDispatcher(self.engine)._reserve(token),range(4)))
        self.assertEqual(1,sum(row is not None for row in rows))
    def test_submitted_source_must_belong_to_the_project_repository(self):
        other=Path(self.temp.name)/'other';other.mkdir();git(other,'init','--initial-branch=main')
        (other/'README.md').write_text('Other',encoding='utf-8');git(other,'add','README.md');git(other,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','fixture')
        with self.assertRaisesRegex(WorkplaceError,'different repository'):self.engine.submit(self.session,'Evidence',artifact_worktree=str(other))
        self.assertEqual('in_progress',self.engine.inspect_task('pilot','TASK-001')['status'])
    def test_manual_review_fences_stale_automatic_attempt(self):
        self.submitted();job=self.start_job()
        self.engine.review('pilot','TASK-001','owner','reject','Synthetic independent review')
        with self.assertRaisesRegex(WorkplaceError,'no longer reviewable'):self.service._execute(job,'openai',self.env,backend=Backend([]))
    def test_missing_key_fails_before_creating_attempt(self):
        self.submitted()
        with self.assertRaisesRegex(WorkplaceError,'OPENAI_API_KEY'):self.service.run(enabled=True,profile='openai',max_seconds=1,max_dispatches=1,environ=self.env)
        self.assertIsNone(self.service.status()['service'])
    def test_decision_requires_read_and_same_submission(self):
        self.submitted();job=self.start_job()
        with self.assertRaisesRegex(WorkplaceError,'inspection of every'):self.service._execute(job,'openai',self.env,backend=Backend([call('review_decide',decision='accept',evidence='No artifact read')]))
        self.assertEqual('in_review',self.engine.inspect_task('pilot','TASK-001')['status'])
    def test_stop_race_fences_review_before_decision(self):
        self.submitted();job=self.start_job();service=self.service
        class Stopping:
            def step(self,*a,**kw):
                service.stop();return call('review_decide',decision='accept',evidence='Unsafe')
        with self.assertRaisesRegex(WorkplaceError,'stopped'):self.service._execute(job,'openai',self.env,backend=Stopping())
        self.assertEqual('in_review',self.engine.inspect_task('pilot','TASK-001')['status'])
    def test_running_review_counts_against_employee_capacity(self):
        self.submitted();job=self.start_job()
        self.engine.create_task(self.task('QA-OTHER',owner='emp-fixture',allowed_write_paths=['quality/**'],deliverables=['quality/out.md'],reviewers=['emp-0001']))
        with self.assertRaisesRegex(WorkplaceError,'capacity'): self.engine.claim('pilot','QA-OTHER','emp-fixture')
        with self.assertRaisesRegex(WorkplaceError,'active review'): from_lifecycle(self.engine,'emp-fixture')
    def test_recovery_requires_dead_service_and_manual_retry(self):
        self.submitted();job=self.start_job()
        with patch('agentic_workplace.review_auto.process_state',return_value='alive'):
            with self.assertRaisesRegex(WorkplaceError,'alive'):self.service.recover()
        with patch('agentic_workplace.review_auto.process_state',return_value='dead'):self.service.recover()
        self.assertEqual('failed',self.service.status()['attempts'][0]['status'])
        self.assertEqual('retry',self.service.retry(1,'emp-fixture','Operator inspected stopped process')['status'])
    def test_symlink_components_rejected(self):
        target=self.repo/'planning/TASK-001/plan.md'; link=self.repo/'planning/TASK-001/link.md'
        try:link.symlink_to(target)
        except (OSError,NotImplementedError):self.skipTest('Symlinks unavailable')
        with self.assertRaisesRegex(WorkplaceError,'Symlink'):safe_artifact(self.repo,'planning/TASK-001/link.md',['planning/**'],16000)

def from_lifecycle(engine,employee):
    from agentic_workplace.lifecycle import Lifecycle
    return Lifecycle(engine).transition(employee,'inactive','fixture')
