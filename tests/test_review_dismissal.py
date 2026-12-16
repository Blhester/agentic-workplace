import sqlite3
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from agentic_workplace.communication import Mail
from agentic_workplace.dashboard import snapshot
from agentic_workplace.engine import Engine
from agentic_workplace.validation import WorkplaceError
from test_workplace import Fixture


class ReviewDismissalTests(Fixture):
    def setup_submitted(self):
        self.engine.create_task(self.task())
        self.engine.submit(self.claim(), 'real evidence')
        return {'reason':'Owner selected obsolete work', 'submissions':[{'project':'pilot','task':'TASK-001','submission':1}]}

    def test_dry_run_apply_preserve_evidence_and_block_dependency(self):
        scope = self.setup_submitted()
        self.engine.create_task(self.task('DOWNSTREAM', dependencies=['TASK-001']))
        dry = self.engine.dismiss_reviews(scope)
        self.assertTrue(dry['dry_run'])
        self.assertEqual('in_review', self.engine.inspect_task('pilot','TASK-001')['status'])
        self.assertEqual('dismissed',self.engine.dismiss_reviews(scope,apply=True)['items'][0]['status'])
        task = self.engine.inspect_task('pilot','TASK-001')
        self.assertEqual('dismissed',task['status'])
        self.assertEqual('real evidence',task['submissions'][0]['evidence'])
        self.assertEqual([],task['reviews'])
        self.assertEqual('Owner selected obsolete work',task['dismissal']['reason'])
        self.assertEqual('dismissed',next(t for t in self.engine.status()['tasks'] if t['id']=='TASK-001')['status'])
        self.assertEqual('dismissed',next(t for t in snapshot(self.engine.db_path)['tasks'] if t['id']=='TASK-001')['status'])
        self.assertEqual([],self.engine.review_queue())
        self.assertEqual({'outstanding':0,'created':0},self.engine.reconcile_review_requests())
        self.assertNotIn('DOWNSTREAM',[t['task'] for t in self.engine.ready()])
        with self.assertRaises(WorkplaceError): self.engine.review('pilot','TASK-001','emp-fixture','accept','not reviewed')
        self.assertEqual('already_dismissed',self.engine.dismiss_reviews(scope,apply=True)['items'][0]['status'])
        self.assertEqual('dismissed',Engine(self.root).inspect_task('pilot','TASK-001')['status'])

    def test_no_false_receipts_or_review_wakeups(self):
        scope=self.setup_submitted(); mail=Mail(self.engine)
        self.assertEqual(1,len(mail.wakeups('emp-fixture')))
        self.engine.dismiss_reviews(scope,apply=True)
        self.assertEqual([],mail.wakeups('emp-fixture'))
        self.assertEqual([],mail.inbox('emp-fixture','pilot',unread=True))
        self.assertEqual([],self.engine.review_handoffs(unacknowledged=True))
        history=self.engine.review_handoffs()
        self.assertEqual(1,len(history));self.assertIsNone(history[0]['delivered_at']);self.assertIsNone(history[0]['acknowledged_at'])
        with self.engine.connection() as db:
            self.assertEqual(1,db.execute('SELECT COUNT(*) FROM message_wakeups').fetchone()[0])
            self.assertEqual(0,db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0])

    def test_stale_scope_rolls_back_and_new_submission_unaffected(self):
        scope=self.setup_submitted()
        self.engine.create_task(self.task('OTHER'));self.engine.submit(self.claim('OTHER'),'other')
        scope['submissions'].append({'project':'pilot','task':'OTHER','submission':999})
        with self.assertRaises(WorkplaceError): self.engine.dismiss_reviews(scope,apply=True)
        self.assertEqual(2,len(self.engine.review_queue()))
        self.assertEqual('in_review',self.engine.inspect_task('pilot','TASK-001')['status'])
        scope['submissions'].pop(); self.engine.dismiss_reviews(scope,apply=True)
        self.assertEqual(['OTHER'],[t['task'] for t in self.engine.review_queue()])

    def test_concurrent_calls_and_failed_insert_are_atomic(self):
        scope=self.setup_submitted()
        with ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _: Engine(self.root).dismiss_reviews(scope,apply=True),range(4)))
        self.assertEqual(1,sum(r['items'][0]['status']=='dismissed' for r in results))
        self.assertEqual(3,sum(r['items'][0]['status']=='already_dismissed' for r in results))
        with self.engine.connection() as db:
            self.assertEqual('ok',db.execute('PRAGMA integrity_check').fetchone()[0])
            self.assertEqual(1,db.execute('SELECT COUNT(*) FROM review_dismissals').fetchone()[0])

    def test_duplicate_and_changed_reason_fail_closed(self):
        scope=self.setup_submitted(); scope['submissions'].append(dict(scope['submissions'][0]))
        with self.assertRaises(WorkplaceError): self.engine.dismiss_reviews(scope,apply=True)
        scope['submissions'].pop(); self.engine.dismiss_reviews(scope,apply=True);scope['reason']='Different'
        with self.assertRaises(WorkplaceError): self.engine.dismiss_reviews(scope,apply=True)

    def test_crash_rolls_back_entire_batch(self):
        scope=self.setup_submitted()
        self.engine.create_task(self.task('OTHER')); self.engine.submit(self.claim('OTHER'),'other')
        scope['submissions'].append({'project':'pilot','task':'OTHER','submission':2})
        with self.engine.connection(write=True) as db:
            db.execute('CREATE TABLE review_dismissals (submission INTEGER PRIMARY KEY REFERENCES submissions(id), reason TEXT NOT NULL, dismissed_by TEXT NOT NULL, created_at TEXT NOT NULL)')
            db.execute("CREATE TRIGGER synthetic_failure BEFORE INSERT ON review_dismissals WHEN NEW.submission=2 BEGIN SELECT RAISE(ABORT,'injected crash'); END")
        with self.assertRaises(sqlite3.IntegrityError): self.engine.dismiss_reviews(scope,apply=True)
        with self.engine.connection() as db:
            self.assertEqual(0,db.execute('SELECT COUNT(*) FROM review_dismissals').fetchone()[0])
        self.assertEqual(2,len(self.engine.review_queue()))

    def test_active_review_dispatch_blocks_dismissal(self):
        scope=self.setup_submitted()
        with self.engine.connection(write=True) as db:
            db.execute('CREATE TABLE supervised_dispatches (wakeup_message TEXT, status TEXT)')
            db.execute("INSERT INTO supervised_dispatches VALUES ('review-request-1','running')")
        with self.assertRaisesRegex(WorkplaceError,'active dispatch'):
            self.engine.dismiss_reviews(scope,apply=True)
        self.assertEqual('in_review',self.engine.inspect_task('pilot','TASK-001')['status'])

    def test_dismissed_history_does_not_block_component_transfer_or_termination(self):
        from agentic_workplace.lifecycle import Lifecycle
        task = self.task('QA-OLD', owner='emp-fixture', allowed_write_paths=['quality/**'], reviewers=['emp-0001'])
        self.engine.create_task(task)
        session=self.engine.claim('pilot','QA-OLD','emp-fixture')['session']
        self.engine.submit(session,'Retain historical evidence')
        self.engine.dismiss_reviews({'reason':'Owner dismissed obsolete review','submissions':[
            {'project':'pilot','task':'QA-OLD','submission':1}]},apply=True)
        life=Lifecycle(self.engine)
        approval={'approved_by':'owner','decision':'approve','employee':'emp-fixture',
                  'evidence':'Synthetic approval','credentials_resolved':True}
        with self.assertRaisesRegex(WorkplaceError,'Transfer project ownership'):
            life.transition('emp-fixture','terminated','Departure',approval)
        result=life.transfer_component('pilot','quality','emp-fixture','emp-0001','Transfer component')
        self.assertEqual([],result['transferred_tasks'])
        self.assertEqual('emp-fixture',self.engine.inspect_task('pilot','QA-OLD')['owner'])
        self.assertEqual('dismissed',self.engine.inspect_task('pilot','QA-OLD')['status'])
        life.transition('emp-fixture','terminated','Departure',approval)
        self.assertEqual('Retain historical evidence',self.engine.inspect_task('pilot','QA-OLD')['submissions'][0]['evidence'])

    def test_dismissed_planning_history_does_not_block_planner_handoff(self):
        from agentic_workplace.planning import Planning
        from agentic_workplace.lifecycle import Lifecycle
        Planning(self.engine).start({'id':'next-project','name':'Next','objective':'Fixture',
            'requirements':['Fixture'], 'constraints':['Fixture'], 'acceptance_criteria':['Fixture'], 'source_repository':None})
        session=self.engine.claim('next-project','PLAN-001','emp-0001')['session']
        self.engine.submit(session,'Old planning evidence')
        self.engine.dismiss_reviews({'reason':'Obsolete','submissions':[
            {'project':'next-project','task':'PLAN-001','submission':1}]},apply=True)
        self.assertTrue(Lifecycle(self.engine).planner_handoff('emp-fixture','Synthetic owner handoff')['changed'])
        task=self.engine.inspect_task('next-project','PLAN-001')
        self.assertEqual(('emp-0001','dismissed'),(task['owner'],task['status']))
        self.assertEqual('Old planning evidence',task['submissions'][0]['evidence'])
