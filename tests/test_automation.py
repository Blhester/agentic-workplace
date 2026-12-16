import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from agentic_workplace.automation import Dispatcher
from agentic_workplace.communication import Mail
from agentic_workplace.engine import Engine
from agentic_workplace.supervision import Supervisor
from agentic_workplace.validation import WorkplaceError
from agentic_workplace.workspaces import git
from test_workplace import Fixture


class AutomationTests(Fixture):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.temp.name)/'repo'; self.repo.mkdir()
        git(self.repo,'init','--initial-branch=main')
        (self.repo/'README.md').write_text('Synthetic fixture',encoding='utf-8')
        git(self.repo,'add','README.md')
        git(self.repo,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','init')
        self.engine.create_task(self.task(deliverables=['planning/TASK-001/plan.md']))
        self.mail = Mail(self.engine); self.dispatcher = Dispatcher(self.engine)
        self.mail.send({'id':'origin','project':'pilot','sender':'emp-0001','recipients':['emp-fixture'],
                        'subject':'Question','body':'Synthetic request'})

    def reply(self, message='response'):
        return self.mail.send({'id':message,'project':'pilot','sender':'emp-fixture','recipients':['emp-0001'],
                               'subject':'Reply','body':'Synthetic reply','reply_to':'origin'})

    def route(self):
        return self.dispatcher.route('origin','emp-0001','pilot','TASK-001','openai',str(self.repo))

    def test_route_before_response_and_idempotent_single_dispatch(self):
        self.assertTrue(self.route()['created'])
        self.assertFalse(self.route()['created'])
        self.reply()
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
            result = self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=400,
                _execute=lambda supervisor,job: supervisor.cancel(job['request'],'Synthetic test'))
        self.assertEqual(1,result['attempted_dispatches'])
        state = self.dispatcher.status()
        self.assertEqual('response',state['routes'][0]['bound_message'])
        self.assertEqual('recovered',state['bindings'][0]['dispatch_status'])
        self.assertEqual('stopped',state['owner']['status'])
        self.assertEqual(1,len(self.engine.status()['sessions']))

    def test_response_arriving_while_dispatcher_runs_triggers_authorized_work(self):
        self.route()
        script = '''import sys\nfrom agentic_workplace.engine import Engine\nfrom agentic_workplace.automation import Dispatcher\nd=Dispatcher(Engine(sys.argv[1]))\nd.run(enabled=True,max_dispatches=1,max_seconds=400,_execute=lambda s,j:s.cancel(j["request"],"fixture"))\n'''
        env = dict(os.environ); env.pop('OPENAI_API_KEY',None); env['WORKPLACE_OPENAI_MODEL']='fixture'
        parent = subprocess.Popen([sys.executable,'-c',script,str(self.root)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        try:
            deadline=time.monotonic()+20
            while time.monotonic()<deadline:
                owner=self.dispatcher.status()['owner']
                if owner and owner['status']=='running': break
                time.sleep(.05)
            else: self.fail('Dispatcher did not start')
            self.reply()
            self.assertEqual(0,parent.wait(timeout=30),parent.stderr.read().decode(errors='replace'))
            state=self.dispatcher.status()
            self.assertEqual('response',state['routes'][0]['bound_message'])
            self.assertEqual('recovered',state['bindings'][0]['dispatch_status'])
        finally:
            if parent.poll() is None: parent.terminate(); parent.wait(timeout=10)
            parent.stderr.close()

    def test_only_scoped_response_and_eligible_task_can_be_bound(self):
        with self.assertRaises(WorkplaceError):
            self.dispatcher.bind('origin','emp-fixture','pilot','TASK-001','openai',str(self.repo))
        with self.assertRaises(WorkplaceError):
            self.dispatcher.route('origin','emp-fixture','pilot','TASK-001','openai',str(self.repo))
        self.reply()
        with self.assertRaises(WorkplaceError):
            self.dispatcher.bind('response','emp-0001','other','TASK-001','openai',str(self.repo))
        self.engine.claim('pilot','TASK-001','emp-0001')
        with self.assertRaises(WorkplaceError):
            self.dispatcher.route('origin','emp-0001','pilot','TASK-001','openai',str(self.repo))

    def test_acknowledged_before_launch_blocks_supervisor(self):
        self.reply(); self.route()
        bound = self.dispatcher.bind('response','emp-0001','pilot','TASK-001','openai',str(self.repo))
        supervisor = Supervisor(self.engine)
        supervisor.reserve(bound['request'],'pilot','TASK-001','emp-0001','response')
        self.mail.inbox('emp-0001','pilot'); self.mail.acknowledge('emp-0001','response')
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
            with self.assertRaisesRegex(WorkplaceError,'acknowledged before launch'):
                supervisor.run(bound['request'],'openai',str(self.repo),_command=[sys.executable,'-c','pass'])
        self.assertEqual('reserved',supervisor.inspect(bound['request'])['status'])

    def test_explicit_enable_and_limits(self):
        with self.assertRaises(WorkplaceError):
            self.dispatcher.run(max_dispatches=1,max_seconds=400)
        for kwargs in ({'max_dispatches':0,'max_seconds':400},{'max_dispatches':11,'max_seconds':400},
                       {'max_dispatches':1,'max_seconds':3601}):
            with self.assertRaises(WorkplaceError): self.dispatcher.run(enabled=True,**kwargs)
        self.assertIsNone(self.dispatcher.status()['owner'])

    def test_cli_requires_explicit_enable(self):
        result=subprocess.run([sys.executable,'-m','agentic_workplace.cli','--root',str(self.root),
                               'dispatcher-run','--max-dispatches','1','--max-seconds','400'],
                              capture_output=True,text=True,timeout=20)
        self.assertNotEqual(0,result.returncode)
        self.assertIn('explicit enablement',result.stderr)
        self.assertIsNone(self.dispatcher.status()['owner'])

    def test_revoke_before_reply_retains_record_and_prevents_dispatch(self):
        self.route(); self.dispatcher.revoke('origin','emp-0001'); self.reply()
        with self.assertRaisesRegex(WorkplaceError,'revoked'):
            self.route()
        result = self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=1)
        self.assertEqual(0,result['attempted_dispatches'])
        self.assertEqual([],self.dispatcher.status()['bindings'])
        self.assertIsNotNone(self.dispatcher.status()['routes'][0]['revoked_at'])

    def test_disable_bound_response_preserves_history_and_prevents_launch(self):
        self.reply()
        self.dispatcher.bind('response','emp-0001','pilot','TASK-001','openai',str(self.repo))
        self.dispatcher.disable_binding('response','emp-0001')
        with self.assertRaisesRegex(WorkplaceError,'disabled'):
            self.dispatcher.bind('response','emp-0001','pilot','TASK-001','openai',str(self.repo))
        result=self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=1)
        self.assertEqual(0,result['attempted_dispatches'])
        self.assertIsNotNone(self.dispatcher.status()['bindings'][0]['disabled_at'])
        self.assertEqual([],self.engine.status()['sessions'])

    def test_disabling_after_selection_fences_reservation(self):
        self.route(); self.reply()
        original = Supervisor.reserve
        def disable_then_reserve(supervisor,*args,**kwargs):
            self.dispatcher.disable_binding('response','emp-0001')
            return original(supervisor,*args,**kwargs)
        with patch.object(Supervisor,'reserve',disable_then_reserve):
            result=self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=400)
        self.assertEqual('Dispatch requires operator inspection',result['reason'])
        self.assertIn('disabled',result['error'])
        self.assertEqual([],self.engine.status()['sessions'])

    def test_suspended_assignment_resumes_latest_checkpoint_only(self):
        session = self.engine.claim('pilot','TASK-001','emp-0001')['session']
        self.engine.checkpoint(session,'Synthetic retained progress')
        self.engine.suspend(session)
        self.dispatcher.route('origin','emp-0001','pilot','TASK-001','openai',str(self.repo),resume_session=session)
        self.reply()
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
            self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=400,
                _execute=lambda supervisor,job: supervisor.cancel(job['request'],'Synthetic test'))
        state=self.dispatcher.status(); resumed=state['bindings'][0]['session']
        self.assertNotEqual(session,resumed)
        with self.engine.connection() as db:
            self.assertEqual('Synthetic retained progress',db.execute('SELECT checkpoint FROM sessions WHERE id=?',(resumed,)).fetchone()[0])

    def test_inactive_recipient_and_capacity_prevent_dispatch(self):
        self.route(); self.reply()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE employees SET status='inactive' WHERE id='emp-0001'")
        result=self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=1)
        self.assertEqual(0,result['attempted_dispatches'])
        self.assertEqual([],self.dispatcher.status()['bindings'])
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE employees SET status='active' WHERE id='emp-0001'")
        self.engine.create_task(self.task('TASK-OTHER',allowed_write_paths=['planning/TASK-OTHER/**'],deliverables=['planning/TASK-OTHER/plan.md']))
        self.engine.claim('pilot','TASK-OTHER','emp-0001')
        result=self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=400)
        self.assertEqual('Dispatch requires operator inspection',result['reason'])
        self.assertIn('capacity',result['error'].lower())
        self.assertIsNone(self.dispatcher.status()['bindings'][0]['dispatch_status'])

    def test_failed_execution_stops_batch_for_operator_inspection(self):
        from agentic_workplace.execution import Runner
        self.route(); self.reply()
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}), \
             patch.object(Supervisor,'run',return_value={'status':'finished'}), \
             patch.object(Runner,'inspect',return_value={'status':'failed'}):
            result=self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=400)
        self.assertEqual('Dispatch requires operator inspection',result['reason'])
        self.assertEqual('Execution failed; inspect its recorded events',result['error'])
        self.assertEqual(1,result['attempted_dispatches'])

    def test_real_process_singleton_stop_and_recovery(self):
        self.route(); self.reply()
        script = r'''import os,sys,time
from agentic_workplace.engine import Engine
from agentic_workplace.automation import Dispatcher
from agentic_workplace.supervision import worker_environment
e=Engine(sys.argv[1]); d=Dispatcher(e)
def execute(supervisor,job):
    executable,_=worker_environment()
    child='import time;time.sleep(3)'
    supervisor.run(job['request'],job['profile'],job['repository'],lease_seconds=10,_command=[executable,'-c',child])
d.run(enabled=True,max_dispatches=1,max_seconds=400,_execute=execute)
'''
        env = dict(os.environ); env.pop('OPENAI_API_KEY',None); env['WORKPLACE_OPENAI_MODEL']='fixture'
        child = subprocess.Popen([sys.executable,'-c',script,str(self.root)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
        try:
            deadline = time.monotonic()+30
            while time.monotonic()<deadline:
                state=self.dispatcher.status()
                if state['owner'] and state['owner']['status']=='running' and state['bindings'] and state['bindings'][0]['dispatch_status']=='running':
                    break
                time.sleep(.05)
            else: self.fail('Dispatcher child did not enter running state')
            with self.assertRaisesRegex(WorkplaceError,'already running'):
                self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=400)
            with self.assertRaisesRegex(WorkplaceError,'alive'):
                self.dispatcher.recover()
            self.assertTrue(self.dispatcher.stop()['stop_requested'])
            self.assertEqual(0,child.wait(timeout=30),child.stderr.read().decode(errors='replace'))
            self.assertEqual('stopped',self.dispatcher.status()['owner']['status'])
            self.assertEqual(1,len(self.engine.status()['sessions']))
        finally:
            if child.poll() is None:
                child.terminate(); child.wait(timeout=10)
            child.stderr.close()

    def test_dispatcher_crash_never_restarts_a_live_or_unrecovered_child(self):
        from agentic_workplace.supervision import process_state
        self.route(); self.reply()
        script = r'''import sys
from agentic_workplace.engine import Engine
from agentic_workplace.automation import Dispatcher
from agentic_workplace.supervision import worker_environment
def execute(supervisor,job):
    executable,_=worker_environment()
    supervisor.run(job['request'],job['profile'],job['repository'],lease_seconds=10,_command=[executable,'-c','import time; time.sleep(4)'])
Dispatcher(Engine(sys.argv[1])).run(enabled=True,max_dispatches=1,max_seconds=400,_execute=execute)
'''
        env=dict(os.environ); env.pop('OPENAI_API_KEY',None); env['WORKPLACE_OPENAI_MODEL']='fixture'
        parent=subprocess.Popen([sys.executable,'-c',script,str(self.root)],env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            deadline=time.monotonic()+30
            while time.monotonic()<deadline:
                state=self.dispatcher.status()
                if state['bindings'] and state['bindings'][0]['dispatch_status']=='running': break
                time.sleep(.05)
            else: self.fail('Supervised child did not start')
            request=state['bindings'][0]['request']; info=Supervisor(self.engine).inspect(request); pid=info['pid']
            self.assertEqual('alive',process_state(pid))
            parent.terminate(); parent.wait(timeout=10)
            with self.assertRaisesRegex(WorkplaceError,'child may still be alive'):
                self.dispatcher.recover()
            with self.assertRaisesRegex(WorkplaceError,'already running'):
                self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=400)
            deadline=time.monotonic()+20
            while time.monotonic()<deadline and process_state(pid) != 'dead': time.sleep(.1)
            self.assertEqual('dead',process_state(pid))
            Supervisor(self.engine).recover(request,'Fixture child verified stopped')
            self.dispatcher.recover()
            result=self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=1)
            self.assertEqual(0,result['attempted_dispatches'])
            self.assertEqual(1,len(self.engine.status()['sessions']))
        finally:
            if parent.poll() is None:
                parent.terminate(); parent.wait(timeout=10)

    def test_dispatcher_crash_after_reservation_reuses_same_session(self):
        self.route(); self.reply()
        script = '''import os,sys\nfrom agentic_workplace.engine import Engine\nfrom agentic_workplace.automation import Dispatcher\nfrom agentic_workplace.supervision import Supervisor\nreal=Supervisor.reserve\ndef reserve(self,*a,**k):\n    real(self,*a,**k)\n    os._exit(85)\nSupervisor.reserve=reserve\nDispatcher(Engine(sys.argv[1])).run(enabled=True,max_dispatches=1,max_seconds=400)\n'''
        env=dict(os.environ); env.pop('OPENAI_API_KEY',None); env['WORKPLACE_OPENAI_MODEL']='fixture'
        result=subprocess.run([sys.executable,'-c',script,str(self.root)],env=env,capture_output=True,text=True,timeout=30)
        self.assertEqual(85,result.returncode,result.stderr)
        before=self.dispatcher.status()['bindings'][0]
        self.assertEqual('reserved',before['dispatch_status'])
        self.dispatcher.recover()
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
            self.dispatcher.run(enabled=True,max_dispatches=1,max_seconds=400,
                _execute=lambda supervisor,job: supervisor.cancel(job['request'],'Fixture'))
        after=self.dispatcher.status()['bindings'][0]
        self.assertEqual(before['session'],after['session'])
        self.assertEqual('recovered',after['dispatch_status'])
        self.assertEqual(1,len(self.engine.status()['sessions']))
