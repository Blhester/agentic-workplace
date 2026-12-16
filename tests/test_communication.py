import sqlite3
from concurrent.futures import ThreadPoolExecutor

from agentic_workplace.communication import Mail
from agentic_workplace.engine import Engine
from agentic_workplace.validation import WorkplaceError
from test_workplace import Fixture


class CommunicationTests(Fixture):
    def setUp(self):
        super().setUp()
        self.mail = Mail(self.engine)
        self.message = {'id':'msg-001', 'project':'pilot', 'sender':'emp-0001',
                        'recipients':['emp-fixture'], 'subject':'Handoff', 'body':'Please review.'}

    def test_delivery_acknowledgement_response_and_restart(self):
        self.mail.send(self.message)
        self.assertEqual(1, len(self.mail.wakeups('emp-fixture')))
        pending = self.mail.status('emp-0001','msg-001')['deliveries'][0]
        self.assertIsNone(pending['delivered_at'])
        with self.assertRaises(WorkplaceError):
            self.mail.acknowledge('emp-fixture','msg-001')
        mailbox = Mail(Engine(self.root)).inbox('emp-fixture','pilot',unread=True)
        self.assertEqual('Please review.', mailbox[0]['body'])
        self.assertIsNotNone(mailbox[0]['delivered_at'])
        first = self.mail.acknowledge('emp-fixture','msg-001')
        self.assertEqual(first, self.mail.acknowledge('emp-fixture','msg-001'))
        self.assertEqual([], self.mail.wakeups('emp-fixture'))
        self.mail.send({'id':'msg-002','project':'pilot','sender':'emp-fixture',
                        'recipients':['emp-0001'],'subject':'Re: Handoff','body':'Done.', 'reply_to':'msg-001'})
        self.assertEqual('msg-002', self.mail.status('emp-0001','msg-001')['responses'][0]['id'])
        self.assertEqual([], self.mail.inbox('emp-fixture','pilot',unread=True))
        with self.assertRaises(WorkplaceError):
            self.mail.status('emp-fixture','msg-001')

    def test_scoped_read_accesses_acknowledged_history_past_first_page(self):
        for i in range(25):
            self.mail.send(dict(self.message,id=f'history-{i:03}'))
        while True:
            page = self.mail.inbox('emp-fixture','pilot',unread=True)
            if not page:
                break
            for row in page:
                self.mail.acknowledge('emp-fixture',row['id'])
        self.assertEqual(20,len(self.mail.inbox('emp-fixture','pilot')))
        first = self.mail.inbox('emp-fixture','pilot')
        # New inserts remain after an existing cursor even when their ID sorts first.
        self.mail.send(dict(self.message,id='a-late-insert'))
        later = self.mail.inbox('emp-fixture','pilot',after=first[-1]['id'])
        self.assertEqual([f'history-{i:03}' for i in range(20,25)] + ['a-late-insert'],[item['id'] for item in later])
        with self.assertRaises(WorkplaceError):
            self.mail.inbox('emp-0001','pilot',after=first[-1]['id'])
        row = Mail(Engine(self.root)).read('emp-fixture','pilot','history-024')
        self.assertEqual('history-024',row['id'])
        self.assertIsNotNone(row['acknowledged_at'])
        self.assertIsNotNone(row['received_at'])
        for recipient, project in [('emp-0001','pilot'),('emp-fixture','other')]:
            with self.assertRaises(WorkplaceError):
                self.mail.read(recipient,project,'history-024')

    def test_failed_fetch_does_not_claim_receipt_and_explicit_receipt_is_idempotent(self):
        from contextlib import contextmanager
        from unittest.mock import patch
        self.mail.send(self.message)
        original = self.engine.connection
        @contextmanager
        def fail_after_commit(*args, **kwargs):
            with original(*args, **kwargs) as db:
                yield db
            raise RuntimeError('response lost after commit')
        with patch.object(self.engine,'connection',fail_after_commit):
            with self.assertRaisesRegex(RuntimeError,'response lost'):
                self.mail.inbox('emp-fixture','pilot',unread=True)
        status = self.mail.status('emp-0001','msg-001')['deliveries'][0]
        self.assertIsNotNone(status['delivered_at'])  # historical name: fetch attempt
        self.assertIsNone(status['received_at'])
        self.assertIsNone(status['acknowledged_at'])
        self.assertEqual('msg-001',self.mail.inbox('emp-fixture','pilot',unread=True)[0]['id'])
        first = self.mail.receipt('emp-fixture','msg-001',project='pilot')
        self.assertEqual(first,self.mail.receipt('emp-fixture','msg-001',project='pilot'))
        self.assertEqual(first['received_at'],self.mail.status('emp-0001','msg-001')['deliveries'][0]['received_at'])
        self.assertEqual(1,len(self.mail.wakeups('emp-fixture')))
        with self.assertRaises(WorkplaceError):
            self.mail.receipt('emp-0001','msg-001',project='pilot')
        with self.assertRaises(WorkplaceError):
            self.mail.receipt('emp-fixture','msg-001',project='other')

    def test_pagination_with_concurrent_sends_has_no_duplicate_or_missing_entries(self):
        for i in range(20):
            self.mail.send(dict(self.message,id=f'initial-{i:03}'))
        page = self.mail.inbox('emp-fixture','pilot',limit=10)
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda i: Mail(Engine(self.root)).send(dict(self.message,id=f'concurrent-{i:03}')),range(12)))
        ids = [item['id'] for item in page]
        while page:
            page = self.mail.inbox('emp-fixture','pilot',limit=10,after=page[-1]['id'])
            ids.extend(item['id'] for item in page)
        self.assertEqual(32,len(ids))
        self.assertEqual(32,len(set(ids)))
        self.assertEqual({f'initial-{i:03}' for i in range(20)} | {f'concurrent-{i:03}' for i in range(12)},set(ids))

    def test_legacy_delivery_evidence_and_acknowledgment_are_preserved(self):
        from agentic_workplace.communication import DDL
        with self.engine.connection(write=True) as db:
            for statement in DDL:
                db.execute(statement)
            db.execute("INSERT INTO messages VALUES ('msg-001','pilot','emp-0001','Subject','Body',NULL,'legacy-hash','2026-01-01')")
            db.execute("INSERT INTO message_deliveries VALUES ('msg-001','emp-fixture','2026-01-02','2026-01-03')")
        status = Mail(Engine(self.root)).status('emp-0001','msg-001')['deliveries'][0]
        self.assertEqual('2026-01-02',status['fetch_attempted_at'])
        self.assertEqual('2026-01-03',status['received_at'])
        self.assertEqual('2026-01-03',status['acknowledged_at'])

    def test_concurrent_retries_do_not_duplicate_message_or_wakeup(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: Mail(Engine(self.root)).send(self.message), range(8)))
        self.assertEqual(1, sum(r['created'] for r in results))
        self.assertEqual(1, len(self.mail.wakeups('emp-fixture')))
        with self.assertRaises(WorkplaceError):
            self.mail.send(dict(self.message, body='Changed'))
        with self.engine.connection(write=True) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("UPDATE messages SET body='altered' WHERE id='msg-001'")

    def test_invalid_response_and_recipient_cannot_create_partial_records(self):
        self.mail.send(self.message)
        with self.assertRaises(WorkplaceError):
            self.mail.send({'id':'wrong','project':'pilot','sender':'emp-0001',
                            'recipients':['emp-fixture'],'subject':'bad','body':'bad','reply_to':'msg-001'})
        with self.assertRaises(WorkplaceError):
            self.mail.send(dict(self.message, id='wrong2', recipients=['unknown']))
        self.assertEqual([], self.mail.inbox('emp-0001','pilot'))
        self.assertEqual(1, len(self.mail.wakeups('emp-fixture')))

    def test_agent_tools_bind_sender_and_project_and_inbox(self):
        from agentic_workplace.agent_tools import AgentTools
        self.engine.create_task(self.task())
        session = self.claim()
        tool = AgentTools(self.engine, session, self.root, self.task(), 'emp-0001', 4096)
        self.mail.send({'id':'owner-msg','project':'pilot','sender':'owner',
                        'recipients':['emp-0001'],'subject':'Welcome','body':'Hello.'})
        received = tool.call('message_inbox', {})['messages']
        self.assertEqual('owner-msg', received[0]['id'])
        tool.call('message_ack', {'message':'owner-msg'})
        tool.call('message_send', {'message':'reply-1','recipient':'owner','subject':'Re: Welcome',
                                   'body':'Thank you.','reply_to':'owner-msg'})
        self.assertEqual('emp-0001', self.mail.inbox('owner','pilot')[0]['sender'])
        self.assertEqual('reply-1', self.mail.status('owner','owner-msg')['responses'][0]['id'])

    def test_agent_history_and_read_are_bounded_and_project_scoped(self):
        from agentic_workplace.agent_tools import AgentTools
        self.engine.create_task(self.task())
        session = self.claim()
        tool = AgentTools(self.engine,session,self.root,self.task(),'emp-0001',4096)
        for i in range(5):
            self.mail.send({'id':f'own-{i}','project':'pilot','sender':'owner','recipients':['emp-0001'],'subject':'S','body':'B'})
        for entry in self.mail.inbox('emp-0001','pilot'):
            self.mail.acknowledge('emp-0001',entry['id'])
        page = tool.call('message_history',{'after':''})['messages']
        self.assertEqual(3,len(page))
        self.assertEqual(['own-3','own-4'],[x['id'] for x in tool.call('message_history',{'after':page[-1]['id']})['messages']])
        self.assertEqual('own-4',tool.call('message_read',{'message':'own-4'})['id'])
        self.engine.create_project(dict(self.project,id='other'))
        self.mail.send({'id':'other','project':'other','sender':'owner','recipients':['emp-0001'],'subject':'S','body':'B'})
        for name,args in [('message_read',{'message':'other'}),('message_history',{'after':'other'}),('message_receipt',{'message':'other'})]:
            with self.assertRaises(WorkplaceError):
                tool.call(name,args)

    def test_partial_delivery_failure_rolls_back_message_and_wakeups(self):
        from agentic_workplace.communication import prepare
        with self.engine.connection(write=True) as db:
            prepare(db)
            db.execute("""CREATE TRIGGER test_abort_delivery BEFORE INSERT ON message_deliveries
                          BEGIN SELECT RAISE(ABORT,'simulated failure'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            self.mail.send(self.message)
        with self.engine.connection(write=True) as db:
            self.assertEqual(0, db.execute('SELECT count(*) FROM messages').fetchone()[0])
            self.assertEqual(0, db.execute('SELECT count(*) FROM message_wakeups').fetchone()[0])
            db.execute('DROP TRIGGER test_abort_delivery')
        self.assertTrue(self.mail.send(self.message)['created'])

    def test_agent_cannot_acknowledge_other_project_delivery(self):
        from agentic_workplace.agent_tools import AgentTools
        other = dict(self.project, id='other')
        self.engine.create_project(other)
        self.mail.send({'id':'other-msg','project':'other','sender':'emp-fixture',
                        'recipients':['emp-0001'],'subject':'Private','body':'Other project.'})
        self.mail.inbox('emp-0001','other')
        self.engine.create_task(self.task())
        session = self.claim()
        tool = AgentTools(self.engine, session, self.root, self.task(), 'emp-0001', 4096)
        self.assertEqual([], tool.call('message_inbox', {})['messages'])
        with self.assertRaises(WorkplaceError):
            tool.call('message_ack', {'message':'other-msg'})
        self.assertIsNone(self.mail.status('emp-fixture','other-msg')['deliveries'][0]['acknowledged_at'])
