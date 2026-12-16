from concurrent.futures import ThreadPoolExecutor

from agentic_workplace.lifecycle import Lifecycle
from agentic_workplace.validation import WorkplaceError
from test_workplace import Fixture


class LifecycleTests(Fixture):
    def setUp(self):
        super().setUp()
        self.life = Lifecycle(self.engine)

    def fixture_task(self, task_id='QA-1'):
        return self.task(task_id, owner='emp-fixture', reviewers=['owner'],
                         allowed_write_paths=['quality/**'])

    def test_inactive_cannot_claim_and_reactivation_retains_suspended_work(self):
        self.engine.create_task(self.fixture_task())
        session = self.engine.claim('pilot','QA-1','emp-fixture')['session']
        with self.assertRaisesRegex(WorkplaceError, 'active sessions'):
            self.life.transition('emp-fixture','inactive','Owner requested leave')
        self.engine.checkpoint(session, 'Work preserved')
        self.engine.suspend(session)
        self.life.transition('emp-fixture','inactive','Owner requested leave')
        with self.assertRaisesRegex(WorkplaceError, 'not active'):
            self.engine.resume(session)
        self.life.transition('emp-fixture','active','Return to work')
        resumed = self.engine.resume(session)['session']
        with self.engine.connection() as db:
            self.assertEqual('Work preserved', db.execute('SELECT checkpoint FROM sessions WHERE id=?',(resumed,)).fetchone()[0])
            self.assertEqual(2, db.execute('SELECT count(*) FROM employee_lifecycle_events').fetchone()[0])

    def test_inactive_pending_tasks_do_not_appear_ready(self):
        self.engine.create_task(self.fixture_task())
        self.life.transition('emp-fixture','inactive','Leave')
        self.assertEqual([], self.engine.ready())
        with self.assertRaisesRegex(WorkplaceError, 'not active'):
            self.engine.claim('pilot','QA-1','emp-fixture')
        self.life.transition('emp-fixture','active','Return')
        self.assertEqual('QA-1', self.engine.ready()[0]['task'])

    def test_termination_requires_exact_owner_approval_and_resolved_work(self):
        self.engine.create_task(self.fixture_task())
        approval = {'approved_by':'owner','decision':'approve','employee':'emp-fixture',
                    'evidence':'Synthetic owner approval','credentials_resolved':True}
        with self.assertRaises(WorkplaceError):
            self.life.transition('emp-fixture','terminated','test',dict(approval,employee='wrong'))
        with self.assertRaisesRegex(WorkplaceError, 'unfinished'):
            self.life.transition('emp-fixture','terminated','test',approval)
        transferred = self.life.transfer_component('pilot','quality','emp-fixture','emp-0001','Transfer pending work')
        self.assertEqual(['QA-1'],transferred['transferred_tasks'])
        self.assertEqual('emp-0001',self.engine.inspect_task('pilot','QA-1')['owner'])
        with self.engine.connection() as db:
            import json
            prior = db.execute('SELECT before_definition FROM ownership_transfer_tasks WHERE task=?', ('QA-1',)).fetchone()
            self.assertEqual('emp-fixture', json.loads(prior[0])['owner'])
        self.life.transition('emp-fixture','terminated','Owner approved departure',approval)
        with self.assertRaisesRegex(WorkplaceError, 'cannot be reactivated'):
            self.life.transition('emp-fixture','active','No')
        with self.engine.connection() as db:
            row = db.execute('SELECT status,home FROM employees WHERE id=?',('emp-fixture',)).fetchone()
            self.assertEqual('terminated',row['status'])
            self.assertTrue(row['home'])
            self.assertIn('Synthetic owner approval',db.execute('SELECT approval FROM employee_lifecycle_events').fetchone()[0])

    def test_transfer_rejects_suspended_tasks_without_losing_checkpoint(self):
        self.engine.create_task(self.fixture_task())
        session = self.engine.claim('pilot','QA-1','emp-fixture')['session']
        self.engine.checkpoint(session,'Keep this work')
        self.engine.suspend(session)
        with self.assertRaisesRegex(WorkplaceError, 'Resolve'):
            self.life.transfer_component('pilot','quality','emp-fixture','emp-0001','Transfer')
        self.assertEqual('emp-fixture',self.engine.inspect_task('pilot','QA-1')['owner'])
        resumed = self.engine.resume(session)['session']
        with self.engine.connection() as db:
            self.assertEqual('Keep this work', db.execute('SELECT checkpoint FROM sessions WHERE id=?', (resumed,)).fetchone()[0])

    def test_concurrent_transitions_are_idempotent(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(lambda _: Lifecycle(self.engine).transition('emp-fixture','inactive','Leave'),range(2)))
        self.assertEqual(1,sum(v['changed'] for v in values))
        with self.engine.connection() as db:
            self.assertEqual(1,db.execute('SELECT count(*) FROM employee_lifecycle_events').fetchone()[0])

    def test_inactive_rejects_running_execution_even_if_session_suspended(self):
        self.engine.create_task(self.fixture_task())
        session = self.engine.claim('pilot', 'QA-1', 'emp-fixture')['session']
        self.engine.suspend(session)
        with self.engine.connection(write=True) as db:
            db.execute("""INSERT INTO executions(session,profile,provider,model,repository,status,created_at)
                          VALUES (?, 'test', 'fixture', 'none', 'repo', 'running', 'now')""", (session,))
        with self.assertRaisesRegex(WorkplaceError, 'running executions'):
            self.life.transition('emp-fixture', 'inactive', 'Leave')
        self.assertEqual('active', next(x for x in self.engine.status()['employees'] if x['id']=='emp-fixture')['status'])

    def test_termination_rejects_missing_credentials_attestation_and_remaining_ownership(self):
        approval = {'approved_by':'owner','decision':'approve','employee':'emp-fixture', 'evidence':'Owner approval'}
        with self.assertRaisesRegex(WorkplaceError, 'credentials'):
            self.life.transition('emp-fixture', 'terminated', 'Departure', approval)
        approval['credentials_resolved'] = True
        with self.assertRaisesRegex(WorkplaceError, 'Transfer project ownership'):
            self.life.transition('emp-fixture', 'terminated', 'Departure', approval)

    def test_concurrent_claim_and_inactivation_have_one_valid_winner(self):
        self.engine.create_task(self.fixture_task())
        def attempt_claim():
            try:
                self.engine.claim('pilot','QA-1','emp-fixture')
                return 'claimed'
            except WorkplaceError:
                return 'not claimed'
        def attempt_leave():
            try:
                self.life.transition('emp-fixture','inactive','Leave')
                return 'inactive'
            except WorkplaceError:
                return 'still active'
        with ThreadPoolExecutor(max_workers=2) as pool:
            claim, leave = pool.submit(attempt_claim), pool.submit(attempt_leave)
            outcomes = claim.result(), leave.result()
        self.assertIn(outcomes, [('claimed','still active'),('not claimed','inactive')])
        with self.engine.connection() as db:
            state = db.execute('SELECT status FROM employees WHERE id=?', ('emp-fixture',)).fetchone()[0]
            sessions = db.execute("SELECT count(*) FROM sessions WHERE employee=? AND status='active'", ('emp-fixture',)).fetchone()[0]
            self.assertFalse(state == 'inactive' and sessions)

    def test_transfer_rejects_prior_session_and_preserves_review_history(self):
        self.engine.create_task(self.fixture_task())
        session = self.engine.claim('pilot','QA-1','emp-fixture')['session']
        self.engine.submit(session, 'Initial evidence')
        self.engine.review('pilot','QA-1','owner','reject','Needs revisions')
        with self.assertRaisesRegex(WorkplaceError, 'prior sessions'):
            self.life.transfer_component('pilot','quality','emp-fixture','emp-0001','Transfer')
        task = self.engine.inspect_task('pilot','QA-1')
        self.assertEqual('emp-fixture', task['owner'])
        self.assertEqual('Needs revisions', task['reviews'][0]['evidence'])

    def test_transfer_rejects_new_owner_as_task_reviewer(self):
        task = self.fixture_task()
        task['reviewers'] = ['emp-0001']
        self.engine.create_task(task)
        with self.assertRaisesRegex(WorkplaceError, 'reviewer'):
            self.life.transfer_component('pilot','quality','emp-fixture','emp-0001','Transfer')
        self.assertEqual('emp-fixture', self.engine.inspect_task('pilot','QA-1')['owner'])

    def test_component_transfer_rejects_mixed_scope_task_atomically(self):
        # The planner owns two components; a single pending task spans both.
        self.engine.extend_project('pilot', {'team': [], 'ownership': [
            {'component':'docs', 'owner':'emp-0001', 'paths':['docs/**']}], 'reason':'Add documentation'})
        task = self.task('MULTI', reviewers=['owner'], allowed_write_paths=['planning/**','docs/**'])
        self.engine.create_task(task)
        with self.assertRaisesRegex(WorkplaceError, 'cross-component'):
            self.life.transfer_component('pilot', 'planning', 'emp-0001', 'emp-fixture', 'Transfer')
        self.assertEqual('emp-0001', self.engine.inspect_task('pilot','MULTI')['owner'])
        current = self.engine.project_definition('pilot')['ownership']
        self.assertEqual('emp-0001', next(x for x in current if x['component']=='planning')['owner'])

    def test_cli_status_change_and_termination_record_persist_across_processes(self):
        import json
        import subprocess
        import sys
        import yaml
        self.life.transfer_component('pilot','quality','emp-fixture','emp-0001','Transfer')
        def invoke(*args):
            result = subprocess.run([sys.executable, '-m', 'agentic_workplace', '--root', str(self.root), *args],
                                    capture_output=True, text=True, cwd=self.temp.name)
            self.assertEqual(0, result.returncode, result.stderr)
            return json.loads(result.stdout)
        self.assertEqual('inactive', invoke('employee-status-change','--employee','emp-fixture',
                                          '--status','inactive','--reason','Leave')['status'])
        self.assertEqual('active', invoke('employee-status-change','--employee','emp-fixture',
                                        '--status','active','--reason','Return')['status'])
        approval = self.root / 'approval.yaml'
        approval.write_text(yaml.safe_dump({'employee':'emp-fixture','approved_by':'owner','decision':'approve',
                                             'evidence':'Fixture owner approved', 'credentials_resolved':True}), encoding='utf-8')
        result = invoke('employee-status-change','--employee','emp-fixture','--status','terminated',
                        '--reason','Owner approved','--approval-file',str(approval))
        self.assertEqual('terminated', result['status'])
        self.assertEqual('terminated', next(x for x in invoke('status')['employees'] if x['id']=='emp-fixture')['status'])
