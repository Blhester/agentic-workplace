"""Cross-feature checks for reviewed knowledge on the newer FIX baseline."""
from agentic_workplace.agent_tools import AgentTools
from agentic_workplace.automation import Dispatcher
from agentic_workplace.communication import Mail
from agentic_workplace.knowledge import Knowledge
from agentic_workplace.memory import ContextBuilder, Memory
from agentic_workplace.supervision import Supervisor
from agentic_workplace.validation import WorkplaceError
from test_workplace import Fixture
from unittest.mock import patch
import os


class KnowledgeIntegrationTests(Fixture):
    def test_reviewed_recall_and_message_history_in_supervised_session(self):
        old = 'company/knowledge/old.md'
        self.memory_file(old,'# Ownership\nObsolete ownership note.')
        private = 'employees/emp-fixture/learnings/private.md'
        self.memory_file(private,'# Ownership\nOther employee private note.')
        knowledge = Knowledge(self.engine)
        proposal = knowledge.propose('emp-0001','integrated','pilot',[old],
            'Ownership boundary','Reviewed ownership rule','Check the ownership boundary.',
            'Synthetic fixture only.',supersedes=old)
        knowledge.review('emp-0001','integrated','emp-fixture','accept','Reviewed fixture source',proposal['sha256'])
        promoted = knowledge.promote('emp-0001','integrated')['path']
        memory = Memory(self.engine); memory.index()
        self.engine.create_task(self.task(deliverables=['planning/TASK-001/plan.md']))
        mail = Mail(self.engine)
        for i in range(21):
            mail.send({'id':f'joint-{i:03}','project':'pilot','sender':'emp-fixture','recipients':['emp-0001'],
                       'subject':'Fixture','body':'Synthetic message'})
        while True:
            rows = mail.inbox('emp-0001','pilot',unread=True)
            if not rows: break
            for row in rows: mail.acknowledge('emp-0001',row['id'])
        reserved = Supervisor(self.engine).reserve('joint','pilot','TASK-001','emp-0001')
        context = ContextBuilder(self.engine).build(reserved['session'])
        self.assertIn(promoted,context['metrics']['memory_paths'])
        self.assertNotIn(old,context['metrics']['memory_paths'])
        self.assertNotIn(private,context['text'])
        self.assertLessEqual(context['metrics']['payload_bytes'],context['metrics']['max_bytes'])
        tool = AgentTools(self.engine,reserved['session'],self.root,self.task(),'emp-0001',4096)
        self.assertEqual('joint-020',tool.call('message_read',{'message':'joint-020'})['id'])
        self.assertIsNotNone(mail.status('emp-fixture','joint-020')['deliveries'][0]['received_at'])
        with self.assertRaises(WorkplaceError):
            memory.read('emp-0001',private,'pilot')
        Supervisor(self.engine).cancel('joint','Fixture complete')

    def test_response_route_uses_reviewed_knowledge_and_scoped_inbox(self):
        source = 'company/knowledge/old.md'
        self.memory_file(source,'# Ownership\nOlder fixture observation.')
        private = 'employees/emp-fixture/learnings/private.md'
        self.memory_file(private,'# Ownership\nOther employee private material.')
        knowledge=Knowledge(self.engine)
        proposal=knowledge.propose('emp-0001','joint-route','pilot',[source],
            'Ownership route','Reviewed ownership route guidance','Use the reviewed route.',
            'Synthetic fixture.',supersedes=source)
        knowledge.review('emp-0001','joint-route','emp-fixture','accept','Reviewed fixture',proposal['sha256'])
        promoted=knowledge.promote('emp-0001','joint-route')['path']
        Memory(self.engine).index()
        self.engine.create_task(self.task(deliverables=['planning/TASK-001/plan.md']))
        mail=Mail(self.engine)
        mail.send({'id':'origin','project':'pilot','sender':'emp-0001','recipients':['emp-fixture'],
                   'subject':'Fixture','body':'Synthetic question'})
        dispatcher=Dispatcher(self.engine)
        dispatcher.route('origin','emp-0001','pilot','TASK-001','openai',str(self.root))
        mail.send({'id':'reply','project':'pilot','sender':'emp-fixture','recipients':['emp-0001'],
                   'subject':'Fixture reply','body':'Synthetic response','reply_to':'origin'})
        observed=[]
        def verify(supervisor,job):
            session=supervisor.inspect(job['request'])['session']
            context=ContextBuilder(self.engine).build(session)
            self.assertIn(promoted,context['metrics']['memory_paths'])
            self.assertNotIn(source,context['metrics']['memory_paths'])
            self.assertNotIn(private,context['text'])
            tool=AgentTools(self.engine,session,self.root,self.task(),'emp-0001',4096)
            self.assertEqual('reply',tool.call('message_inbox',{})['messages'][0]['id'])
            observed.append(session)
            supervisor.cancel(job['request'],'Synthetic integration fixture')
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
            result=dispatcher.run(enabled=True,max_dispatches=1,max_seconds=400,_execute=verify)
        self.assertEqual(1,result['attempted_dispatches'])
        self.assertEqual(1,len(observed))
        self.assertEqual('reply',dispatcher.status()['routes'][0]['bound_message'])
