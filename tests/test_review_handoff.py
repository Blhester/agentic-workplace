import sqlite3
from unittest.mock import patch
from agentic_workplace.communication import Mail
from agentic_workplace.validation import WorkplaceError
from test_workplace import Fixture

class ReviewHandoffTests(Fixture):
    def test_submission_review_and_rejection_notifications(self):
        self.engine.create_task(self.task())
        session = self.claim()
        self.engine.submit(session, 'Evidence')
        queue = self.engine.review_queue('emp-fixture')
        self.assertEqual(['TASK-001'], [item['task'] for item in queue])
        self.assertEqual([], self.engine.review_queue('emp-0001'))
        mail = Mail(self.engine)
        request = mail.inbox('emp-fixture', 'pilot', unread=True)[0]
        self.assertIn('submission 1', request['body'])
        self.assertEqual(1, len(self.engine.review_handoffs(unacknowledged=True)))
        mail.receipt('emp-fixture', request['id'])
        mail.acknowledge('emp-fixture', request['id'])
        self.assertEqual([], self.engine.review_handoffs(unacknowledged=True))
        self.engine.review('pilot', 'TASK-001', 'emp-fixture', 'reject', 'Needs repair')
        self.assertEqual([], self.engine.review_queue())
        result = mail.inbox('emp-0001', 'pilot', unread=True)[0]
        self.assertIn('reject', result['body'])
        self.assertEqual('pending', self.engine.inspect_task('pilot', 'TASK-001')['status'])
        self.engine.submit(self.claim(), 'Revised evidence')
        self.assertEqual(1, len(mail.inbox('emp-fixture', 'pilot', unread=True)))
        self.engine.review('pilot', 'TASK-001', 'emp-fixture', 'accept', 'Checked revision')
        self.assertEqual('completed', self.engine.inspect_task('pilot', 'TASK-001')['status'])
        self.assertEqual(2, len(mail.inbox('emp-0001', 'pilot', unread=True)))

    def test_reconcile_backlog_is_idempotent(self):
        self.engine.create_task(self.task())
        self.engine.submit(self.claim(), 'Evidence')
        self.assertEqual({'outstanding': 1, 'created': 0}, self.engine.reconcile_review_requests())
        self.assertEqual({'outstanding': 1, 'created': 0}, self.engine.reconcile_review_requests())
        with self.engine.connection(write=True) as db:
            db.execute('DROP TRIGGER messages_immutable_delete')
            db.execute('DELETE FROM message_wakeups')
            db.execute('DELETE FROM message_deliveries')
            db.execute('DELETE FROM messages')
        self.assertEqual({'outstanding': 1, 'created': 1}, self.engine.reconcile_review_requests())
        self.assertEqual(1, len(Mail(self.engine).wakeups('emp-fixture')))

    def test_concurrent_reconciliation_does_not_duplicate_backlog_notices(self):
        from concurrent.futures import ThreadPoolExecutor
        from agentic_workplace.engine import Engine
        self.engine.create_task(self.task())
        self.engine.submit(self.claim(), 'Evidence')
        with self.engine.connection(write=True) as db:
            db.execute('DROP TRIGGER messages_immutable_delete')
            db.execute('DELETE FROM message_wakeups')
            db.execute('DELETE FROM message_deliveries')
            db.execute('DELETE FROM messages')
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: Engine(self.root).reconcile_review_requests(), range(4)))
        self.assertEqual(1, sum(item['created'] for item in results))
        self.assertEqual(1, len(Mail(self.engine).wakeups('emp-fixture')))

    def test_notice_failure_rolls_back_transition(self):
        self.engine.create_task(self.task())
        session = self.claim()
        with patch.object(self.engine, '_review_notice', side_effect=sqlite3.IntegrityError('failure')):
            with self.assertRaises(sqlite3.IntegrityError):
                self.engine.submit(session, 'Evidence')
        self.assertEqual('in_progress', self.engine.inspect_task('pilot', 'TASK-001')['status'])
        self.engine.submit(session, 'Evidence')
        with patch.object(self.engine, '_review_notice', side_effect=sqlite3.IntegrityError('failure')):
            with self.assertRaises(sqlite3.IntegrityError):
                self.engine.review('pilot', 'TASK-001', 'emp-fixture', 'accept', 'Checked')
        task = self.engine.inspect_task('pilot', 'TASK-001')
        self.assertEqual('in_review', task['status'])
        self.assertEqual([], task['reviews'])

    def test_agent_review_is_scoped_and_independent(self):
        from agentic_workplace.agent_tools import AgentTools
        self.engine.create_task(self.task())
        self.engine.submit(self.claim(), 'Evidence')
        self.engine.create_task(self.task('QA-001', owner='emp-fixture', allowed_write_paths=['quality/**'], reviewers=['emp-0001']))
        session = self.engine.claim('pilot', 'QA-001', 'emp-fixture')['session']
        tool = AgentTools(self.engine, session, self.root, self.task('QA-001', owner='emp-fixture'), 'emp-fixture', 65536)
        self.assertEqual(['TASK-001'], [x['task'] for x in tool.call('review_queue', {})['reviews']])
        self.assertEqual('TASK-001', tool.call('review_inspect', {'task':'TASK-001'})['id'])
        with self.assertRaises(WorkplaceError):
            tool.call('message_status', {'message':'review-request-1'})
        with self.assertRaisesRegex(WorkplaceError, 'Submission changed'):
            tool.call('review_decide', {'task':'TASK-001','submission':'999','decision':'accept','evidence':'Old'})
        self.assertEqual('completed', tool.call('review_decide', {'task':'TASK-001','submission':'1','decision':'accept','evidence':'Verified evidence'})['status'])
        with self.assertRaises(WorkplaceError):
            tool.call('review_decide', {'task':'QA-001','submission':'1','decision':'accept','evidence':'No'})
