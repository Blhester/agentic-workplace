import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from agentic_workplace.communication import Mail
from agentic_workplace.engine import Engine
from agentic_workplace.execution import Runner
from agentic_workplace.supervision import Supervisor, worker_environment
from agentic_workplace.validation import WorkplaceError
from agentic_workplace.workspaces import git
from test_workplace import Fixture


class SupervisionTests(Fixture):
    def setUp(self):
        super().setUp()
        self.repo = Path(self.temp.name) / 'repo'
        self.repo.mkdir()
        git(self.repo, 'init', '--initial-branch=main')
        (self.repo / 'README.md').write_text('Fixture',encoding='utf-8')
        git(self.repo,'add','--','README.md')
        git(self.repo,'-c','user.name=Fixture','-c','user.email=fixture@example.invalid','commit','-m','init')
        self.engine.create_task(self.task(deliverables=['planning/TASK-001/plan.md']))
        self.supervisor = Supervisor(self.engine)
        self.worker_executable, self.worker_env = worker_environment()

    def reserve(self, request='req-1', wakeup=None):
        return self.supervisor.reserve(request,'pilot','TASK-001','emp-0001',wakeup)

    def test_retries_and_concurrent_reservation_create_one_session(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(lambda _: Supervisor(Engine(self.root)).reserve('req-1','pilot','TASK-001','emp-0001'),range(6)))
        self.assertEqual(1,sum(r['created'] for r in rows))
        self.assertEqual(1,len({r['session'] for r in rows}))
        with self.assertRaisesRegex(WorkplaceError,'different parameters'):
            self.supervisor.reserve('req-1','pilot','TASK-001','emp-fixture')
        with self.assertRaisesRegex(WorkplaceError,'supervised lease'):
            Runner(self.engine).execute(rows[0]['session'],'openai',str(self.repo),environ={'WORKPLACE_OPENAI_MODEL':'fixture'})
        with self.assertRaisesRegex(WorkplaceError,'supervisor-cancel'):
            self.engine.suspend(rows[0]['session'])
        self.assertEqual('recovered',self.supervisor.cancel('req-1','Cancelled before launch')['status'])
        self.assertEqual('suspended',self.engine.status()['sessions'][-1]['status'])

    def test_wakeup_mapping_is_scoped_and_never_duplicates(self):
        Mail(self.engine).send({'id':'wake-1','project':'pilot','sender':'owner','recipients':['emp-0001'],
                                'subject':'Task','body':'Check this.'})
        first = self.reserve(wakeup='wake-1')
        self.assertEqual(first['session'],self.reserve(wakeup='wake-1')['session'])
        self.supervisor.cancel('req-1','Not started')
        self.engine.create_task(self.task('TASK-002', allowed_write_paths=['planning/TASK-002/**'], deliverables=['planning/TASK-002/plan.md']))
        # Even with a separate pending task and free capacity, a wakeup can
        # never be mapped to a second dispatch after cancellation.
        with self.assertRaisesRegex(WorkplaceError, 'Wakeup already'):
            self.supervisor.reserve('req-2','pilot','TASK-002','emp-0001','wake-1')
        self.assertEqual(1,len(self.engine.status()['sessions']))

    def test_real_child_executes_fixture_backend_under_lease(self):
        row = self.reserve()
        script = r'''import os,sys
from agentic_workplace.engine import Engine
from agentic_workplace.execution import Runner
from agentic_workplace.backends import Turn
from agentic_workplace.supervision import register_child
class Backend:
    def step(self, instructions, history, tools, *, timeout):
        return Turn(text='Fixture finished',stop='stop',input_tokens=1,output_tokens=1)
e=Engine(sys.argv[1])
with e.connection() as db:
    token=db.execute("SELECT lease_token FROM supervised_dispatches WHERE request='req-1'").fetchone()[0]
register_child(e,'req-1',token,sys.argv[2],os.getpid())
r=Runner(e).execute(sys.argv[2],'openai',sys.argv[3],backend=Backend(),environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token=token)
assert r['status']=='suspended', r
'''
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
            result = self.supervisor.run('req-1','openai',str(self.repo),lease_seconds=10,
                                         _command=[self.worker_executable,'-c',script,str(self.root),row['session'],str(self.repo)])
        self.assertEqual('finished',result['status'])
        self.assertIsInstance(result['pid'],int)
        self.assertEqual(0,result['exit_code'])
        self.assertEqual('suspended',Runner(self.engine).inspect(row['session'])['status'])
        self.assertEqual('suspended',self.engine.status()['sessions'][-1]['status'])
        with self.assertRaises(WorkplaceError):
            self.supervisor.run('req-1','openai',str(self.repo),_command=[self.worker_executable,'-c','pass'])

    def test_expired_lease_cannot_be_stolen_while_child_alive_then_recovers(self):
        row = self.reserve()
        kwargs = {'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
        child = subprocess.Popen([self.worker_executable,'-c','import time; time.sleep(30)'],**kwargs)
        self.addCleanup(lambda: child.poll() is None and child.terminate())
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2000-01-01' WHERE request='req-1'",(child.pid,))
        self.assertEqual('2000-01-01',Supervisor(Engine(self.root)).inspect('req-1')['lease_expires'])
        with self.assertRaisesRegex(WorkplaceError,'alive or its state is unknown'):
            Supervisor(Engine(self.root)).recover('req-1','Expired')
        with self.assertRaisesRegex(WorkplaceError,'supervisor-cancel'):
            self.engine.suspend(row['session'])
        child.terminate(); child.wait(timeout=10)
        recovered = Supervisor(Engine(self.root)).recover('req-1','Verified child stopped')
        self.assertEqual('recovered',recovered['status'])
        self.assertEqual('suspended',self.engine.status()['sessions'][-1]['status'])

    def test_ambiguous_launch_without_pid_fails_closed(self):
        self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='launching',lease_token='fixture',lease_expires='2000-01-01' WHERE request='req-1'")
        with self.assertRaisesRegex(WorkplaceError,'alive or its state is unknown'):
            self.supervisor.recover('req-1','Unknown')
        self.assertEqual('launching',self.supervisor.inspect('req-1')['status'])

    def test_missing_provider_credential_never_launches_a_child(self):
        self.reserve()
        with patch.dict(os.environ, {'WORKPLACE_OPENAI_MODEL':'fixture','OPENAI_API_KEY':''}):
            with patch('agentic_workplace.supervision.subprocess.Popen') as launch:
                with self.assertRaisesRegex(WorkplaceError,'credential'):
                    self.supervisor.run('req-1','openai',str(self.repo))
                launch.assert_not_called()
        self.assertEqual('reserved', self.supervisor.inspect('req-1')['status'])

    def test_submitted_session_cannot_release_overlapping_work_until_child_exits(self):
        row = self.reserve()
        self.engine.create_task(self.task('TASK-002', allowed_write_paths=['planning/TASK-001/**']))
        with self.assertRaisesRegex(WorkplaceError,'supervised runner'):
            self.engine.submit(row['session'],'Unauthorized operator submission')
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=12345 WHERE request='req-1'")
            self.engine._submit(db,row['session'],'Simulated runner submission')
        self.engine.review('pilot','TASK-001','emp-fixture','accept','Fixture review')
        with self.assertRaisesRegex(WorkplaceError,'capacity|supervised process'):
            self.engine.claim('pilot','TASK-002','emp-0001')
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='finished' WHERE request='req-1'")
        self.assertEqual('active',self.engine.claim('pilot','TASK-002','emp-0001')['status'])

    def test_deadline_stops_real_child_and_preserves_suspended_work(self):
        import types
        self.reserve()
        ticks = iter([0,1000])
        clock = types.SimpleNamespace(monotonic=lambda: next(ticks), sleep=lambda _: None)
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
            with patch('agentic_workplace.supervision.time',clock):
                result = self.supervisor.run('req-1','openai',str(self.repo),lease_seconds=2,
                    _command=[self.worker_executable,'-c','import time; time.sleep(30)'])
        self.assertEqual('failed',result['status'])
        self.assertEqual('Supervisor deadline stopped child',result['reason'])
        self.assertEqual('suspended',self.engine.status()['sessions'][-1]['status'])

    def test_child_self_registers_pid_and_early_failure_can_recover(self):
        row = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='launching',lease_token='fixture',lease_expires='2999-01-01' WHERE request='req-1'")
        env = dict(self.worker_env, WORKPLACE_OPENAI_MODEL='fixture', OPENAI_API_KEY='')
        command = [self.worker_executable,'-m','agentic_workplace.supervision_worker','--root',str(self.root),
                   '--request','req-1','--session',row['session'],'--lease-token','fixture',
                   '--profile','openai','--repository',str(self.repo)]
        kwargs = {'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
        process = subprocess.Popen(command,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**kwargs)
        self.assertEqual(2, process.wait(timeout=20))
        record = self.supervisor.inspect('req-1')
        self.assertEqual(process.pid,record['pid'])
        self.assertEqual('running',record['status'])
        self.assertEqual('recovered',Supervisor(Engine(self.root)).recover('req-1','Verified child exited')['status'])
        self.assertEqual('suspended',self.engine.status()['sessions'][-1]['status'])

    def test_child_registration_rejects_wrong_token_or_other_pid(self):
        from agentic_workplace.supervision import register_child
        row = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='launching',lease_token='fixture',lease_expires='2999-01-01' WHERE request='req-1'")
        with self.assertRaises(WorkplaceError):
            register_child(self.engine,'req-1','wrong',row['session'],123)
        register_child(self.engine,'req-1','fixture',row['session'],123)
        with self.assertRaisesRegex(WorkplaceError,'different process'):
            register_child(self.engine,'req-1','fixture',row['session'],124)
        self.assertEqual(123,self.supervisor.inspect('req-1')['pid'])

    def test_supervisor_exception_stops_actual_child_before_releasing_lease(self):
        import types
        from agentic_workplace.supervision import process_state
        self.reserve()
        def fail_clock():
            raise RuntimeError('simulated controller failure')
        clock = types.SimpleNamespace(monotonic=fail_clock,sleep=lambda _: None)
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
            with patch('agentic_workplace.supervision.time',clock):
                with self.assertRaisesRegex(RuntimeError,'simulated controller failure'):
                    self.supervisor.run('req-1','openai',str(self.repo),lease_seconds=2,
                        _command=[self.worker_executable,'-c','import time; time.sleep(30)'])
        record = self.supervisor.inspect('req-1')
        self.assertEqual('failed',record['status'])
        self.assertEqual('dead',process_state(record['pid']))
        self.assertEqual('suspended',self.engine.status()['sessions'][-1]['status'])

    def test_supervisor_crash_keeps_lease_until_real_child_exits(self):
        import time
        from agentic_workplace.supervision import process_state
        self.reserve()
        code = r'''import sys
from agentic_workplace.engine import Engine
from agentic_workplace.supervision import Supervisor
Supervisor(Engine(sys.argv[1])).run('req-1','openai',sys.argv[2],lease_seconds=10,
    _command=[sys.executable,'-c','import time; time.sleep(4)'])
'''
        env = dict(self.worker_env, WORKPLACE_OPENAI_MODEL='fixture')
        kwargs = {'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
        parent = subprocess.Popen([self.worker_executable,'-c',code,str(self.root),str(self.repo)],
                                  env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,**kwargs)
        try:
            end = time.monotonic()+15
            record = None
            while time.monotonic() < end:
                record = Supervisor(Engine(self.root)).inspect('req-1')
                if record['status']=='running' and record['pid']:
                    break
                if parent.poll() is not None:
                    self.fail('Supervisor exited before recording its child')
                time.sleep(.05)
            self.assertIsNotNone(record['pid'])
            self.assertEqual('alive',process_state(record['pid']))
            parent.terminate(); parent.wait(timeout=10)
            with self.assertRaisesRegex(WorkplaceError,'alive or its state is unknown'):
                Supervisor(Engine(self.root)).recover('req-1','Supervisor crashed')
            end = time.monotonic()+15
            while process_state(record['pid']) == 'alive' and time.monotonic() < end:
                time.sleep(.1)
            self.assertEqual('dead',process_state(record['pid']))
            self.assertEqual('recovered',Supervisor(Engine(self.root)).recover('req-1','Child exited')['status'])
        finally:
            if parent.poll() is None:
                parent.terminate(); parent.wait(timeout=10)

    def test_operator_cli_reserves_inspects_and_cancels_without_provider(self):
        import json
        command = [self.worker_executable,'-m','agentic_workplace','--root',str(self.root)]
        def invoke(*args, ok=True):
            result = subprocess.run([*command,*args], env=self.worker_env, capture_output=True,text=True, timeout=20)
            if ok:
                self.assertEqual(0,result.returncode,result.stderr)
                return json.loads(result.stdout)
            self.assertNotEqual(0,result.returncode)
            return result.stderr
        first = invoke('schedule','--request','req-cli','--project','pilot','--task','TASK-001','--employee','emp-0001')
        second = invoke('schedule','--request','req-cli','--project','pilot','--task','TASK-001','--employee','emp-0001')
        self.assertTrue(first['created']); self.assertFalse(second['created'])
        self.assertEqual(first['session'],second['session'])
        self.assertEqual('reserved',invoke('supervisor-show','--request','req-cli')['status'])
        cancelled = invoke('supervisor-cancel','--request','req-cli','--reason','Fixture cancellation')
        self.assertEqual('recovered',cancelled['status'])
        self.assertEqual('suspended',self.engine.status()['sessions'][-1]['status'])

    def test_concurrent_reservations_across_processes_are_idempotent(self):
        import json
        code = """import json,sys; from agentic_workplace.engine import Engine; from agentic_workplace.supervision import Supervisor; print(json.dumps(Supervisor(Engine(sys.argv[1])).reserve('process-req','pilot','TASK-001','emp-0001')))"""
        def invoke(_):
            result = subprocess.run([self.worker_executable,'-c',code,str(self.root)],env=self.worker_env,
                                    capture_output=True,text=True,timeout=20)
            self.assertEqual(0,result.returncode,result.stderr)
            return json.loads(result.stdout)
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(invoke,range(3)))
        self.assertEqual(1,sum(r['created'] for r in results))
        self.assertEqual(1,len({r['session'] for r in results}))
        self.assertEqual(1,len(self.engine.status()['sessions']))

    def test_ineligible_assignment_does_not_reserve_session(self):
        task = self.task('PLANNING',workspace_kind='organization-project',
                         allowed_write_paths=['planning/PLANNING/**'],deliverables=['planning/PLANNING/plan.md'])
        self.engine.create_task(task)
        with self.assertRaisesRegex(WorkplaceError,'source-worktree'):
            self.supervisor.reserve('req-planning','pilot','PLANNING','emp-0001')
        self.assertEqual([],self.engine.status()['sessions'])
        with self.assertRaisesRegex(WorkplaceError,'assigned employee'):
            self.supervisor.reserve('req-wrong','pilot','TASK-001','emp-fixture')
        self.assertEqual([],self.engine.status()['sessions'])

    def test_supervised_resume_is_idempotent_and_preserves_checkpoint(self):
        first = self.reserve()
        self.engine.checkpoint(first['session'],'Checkpoint before cancel')
        self.supervisor.cancel('req-1','No launch')
        with self.assertRaisesRegex(WorkplaceError,'latest suspended'):
            self.supervisor.reserve('req-no-resume','pilot','TASK-001','emp-0001')
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = list(pool.map(lambda _: Supervisor(Engine(self.root)).reserve(
                'req-resume','pilot','TASK-001','emp-0001',resume_session=first['session']),range(3)))
        self.assertEqual(1,sum(r['created'] for r in results))
        self.assertEqual(1,len({r['session'] for r in results}))
        resumed = results[0]
        self.assertEqual(first['session'],resumed['resume_session'])
        with self.engine.connection() as db:
            session = db.execute('SELECT checkpoint FROM sessions WHERE id=?',(resumed['session'],)).fetchone()
            self.assertEqual('Checkpoint before cancel',session['checkpoint'])
        with self.assertRaisesRegex(WorkplaceError,'different parameters'):
            self.supervisor.reserve('req-resume','pilot','TASK-001','emp-0001')

    def test_supervised_resume_reuses_worktree_and_checkpoint(self):
        first = self.reserve()
        self.engine.checkpoint(first['session'], 'Durable fixture checkpoint')
        script = r'''import os,sys
from agentic_workplace.engine import Engine
from agentic_workplace.execution import Runner
from agentic_workplace.backends import Turn
from agentic_workplace.supervision import register_child
class Backend:
    def step(self, instructions, history, tools, *, timeout):
        assert 'Durable fixture checkpoint' in history[0]['text']
        return Turn(text='Fixture finished',stop='stop',input_tokens=1,output_tokens=1)
e=Engine(sys.argv[1])
with e.connection() as db:
    token=db.execute('SELECT lease_token FROM supervised_dispatches WHERE request=?',(sys.argv[4],)).fetchone()[0]
register_child(e,sys.argv[4],token,sys.argv[2],os.getpid())
r=Runner(e).execute(sys.argv[2],'openai',sys.argv[3],backend=Backend(),environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token=token)
assert r['status']=='suspended',r
'''
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
            result = self.supervisor.run('req-1','openai',str(self.repo),lease_seconds=10,
                _command=[self.worker_executable,'-c',script,str(self.root),first['session'],str(self.repo),'req-1'])
            self.assertEqual('finished',result['status'])
            workspace = Path(Runner(self.engine).inspect(first['session'])['workspace'])
            marker = workspace/'planning/TASK-001/preserved.txt'
            marker.parent.mkdir(parents=True,exist_ok=True)
            marker.write_text('Retained work',encoding='utf-8')
            resumed = self.supervisor.reserve('req-2','pilot','TASK-001','emp-0001',resume_session=first['session'])
            result = self.supervisor.run('req-2','openai',str(self.repo),lease_seconds=10,
                _command=[self.worker_executable,'-c',script,str(self.root),resumed['session'],str(self.repo),'req-2'])
        self.assertEqual('finished',result['status'])
        self.assertEqual(str(workspace),Runner(self.engine).inspect(resumed['session'])['workspace'])
        self.assertEqual('Retained work',marker.read_text(encoding='utf-8'))

    def test_supervised_resume_rejects_still_running_prior_execution(self):
        first = self.reserve()
        self.supervisor.cancel('req-1','No launch')
        with self.engine.connection(write=True) as db:
            db.execute("""INSERT INTO executions(session,profile,provider,model,repository,status,created_at)
                          VALUES (?, 'test','fixture','none','repo','running','now')""",(first['session'],))
        with self.assertRaisesRegex(WorkplaceError,'previous execution'):
            self.supervisor.reserve('req-resume','pilot','TASK-001','emp-0001',resume_session=first['session'])
        self.assertEqual(1,len(self.engine.status()['sessions']))

    def test_expired_lease_rejects_runner_before_provider_call(self):
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',lease_expires='2000-01-01' WHERE request='req-1'")
        class Backend:
            def step(self,*args,**kwargs):
                raise AssertionError('Provider must not be called')
        with self.assertRaisesRegex(WorkplaceError,'unexpired'):
            Runner(self.engine).execute(first['session'],'openai',str(self.repo),backend=Backend(),
                                        environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token='fixture')
        self.assertEqual('active',self.engine.status()['sessions'][-1]['status'])
        self.assertEqual('running',self.supervisor.inspect('req-1')['status'])

    def test_expiry_during_provider_call_blocks_returned_write(self):
        from agentic_workplace.backends import ToolCall, Turn
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2999-01-01' WHERE request='req-1'",(os.getpid(),))
        engine = self.engine
        class SlowBackend:
            def step(self,*args,**kwargs):
                with engine.connection(write=True) as db:
                    db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'")
                return Turn(calls=[ToolCall('write','write_file',{'path':'planning/TASK-001/plan.md','content':'Should not exist'})],
                            stop='tool_calls',input_tokens=2,output_tokens=1)
        result = Runner(engine).execute(first['session'],'openai',str(self.repo),backend=SlowBackend(),
                                        environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token='fixture')
        self.assertEqual('failed',result['status'])
        self.assertIn('unexpired',result['reason'])
        self.assertFalse((Path(result['workspace'])/'planning/TASK-001/plan.md').exists())
        self.assertEqual('suspended',engine.inspect_task('pilot','TASK-001')['status'])
        self.assertEqual('running',self.supervisor.inspect('req-1')['status'])

    def test_expiry_during_provider_call_blocks_submission(self):
        from agentic_workplace.backends import ToolCall, Turn
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2999-01-01' WHERE request='req-1'",(os.getpid(),))
        engine = self.engine
        class SlowBackend:
            def step(self,*args,**kwargs):
                with engine.connection(write=True) as db:
                    db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'")
                return Turn(calls=[ToolCall('submit','submit_work',{'evidence':'Must not submit'})],stop='tool_calls')
        result = Runner(engine).execute(first['session'],'openai',str(self.repo),backend=SlowBackend(),
                                        environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token='fixture')
        self.assertEqual('failed',result['status'])
        self.assertEqual([],engine.inspect_task('pilot','TASK-001')['submissions'])
        self.assertEqual('suspended',engine.inspect_task('pilot','TASK-001')['status'])

    def test_heartbeat_cannot_resurrect_an_expired_lease(self):
        import threading
        import time
        import types
        from agentic_workplace.supervision import process_state
        self.reserve()
        reached, resume = threading.Event(),threading.Event()
        def pause(_):
            reached.set()
            if not resume.wait(timeout=10):
                raise RuntimeError('Fixture timeout')
        clock = types.SimpleNamespace(monotonic=time.monotonic,sleep=pause)
        def run():
            with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
                with patch('agentic_workplace.supervision.time',clock):
                    return self.supervisor.run('req-1','openai',str(self.repo),lease_seconds=2,
                        _command=[self.worker_executable,'-c','import time; time.sleep(30)'])
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(run)
            self.assertTrue(reached.wait(timeout=10))
            with self.engine.connection(write=True) as db:
                db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'")
            resume.set()
            with self.assertRaisesRegex(WorkplaceError,'Lease expired'):
                future.result(timeout=20)
        record = self.supervisor.inspect('req-1')
        self.assertEqual('2000-01-01',record['lease_expires'])
        self.assertEqual('failed',record['status'])
        self.assertEqual('dead',process_state(record['pid']))

    def test_cli_supervised_resume_preserves_session_identity(self):
        import json
        command = [self.worker_executable,'-m','agentic_workplace','--root',str(self.root)]
        def invoke(*args):
            result = subprocess.run([*command,*args],env=self.worker_env,capture_output=True,text=True,timeout=20)
            self.assertEqual(0,result.returncode,result.stderr)
            return json.loads(result.stdout)
        first = invoke('schedule','--request','old','--project','pilot','--task','TASK-001','--employee','emp-0001')
        self.engine.checkpoint(first['session'],'CLI checkpoint')
        invoke('supervisor-cancel','--request','old','--reason','Fixture cancel')
        resumed = invoke('schedule','--request','new','--project','pilot','--task','TASK-001',
                         '--employee','emp-0001','--resume-session',first['session'])
        self.assertEqual(first['session'],resumed['resume_session'])
        self.assertNotEqual(first['session'],resumed['session'])
        with self.engine.connection() as db:
            self.assertEqual('CLI checkpoint',db.execute('SELECT checkpoint FROM sessions WHERE id=?',(resumed['session'],)).fetchone()[0])

    def test_resume_schema_migration_preserves_old_request_idempotency(self):
        import hashlib
        import json
        from agentic_workplace.supervision import DDL
        session = self.engine.claim('pilot','TASK-001','emp-0001')['session']
        old = {'request':'legacy','project':'pilot','task':'TASK-001','employee':'emp-0001','wakeup_message':None}
        digest = hashlib.sha256(json.dumps(old,sort_keys=True).encode()).hexdigest()
        with self.engine.connection(write=True) as db:
            db.execute(DDL)
            db.execute("INSERT INTO supervised_dispatches(request,request_sha256,project,task,employee,session,status,created_at) VALUES (?,?,?,?,?,?,'reserved','now')",
                       ('legacy',digest,'pilot','TASK-001','emp-0001',session))
        replay = self.supervisor.reserve('legacy','pilot','TASK-001','emp-0001')
        self.assertFalse(replay['created'])
        self.assertEqual(session,replay['session'])
        with self.engine.connection() as db:
            self.assertIn('resume_session',{r[1] for r in db.execute('PRAGMA table_info(supervised_dispatches)')})

    def test_duplicate_supervisors_never_launch_two_children(self):
        self.reserve()
        def run():
            try:
                return self.supervisor.run('req-1','openai',str(self.repo),lease_seconds=10,
                    _command=[self.worker_executable,'-c','import time; time.sleep(2)'])['status']
            except WorkplaceError:
                return 'refused'
        original = subprocess.Popen
        with patch.dict(os.environ,{'WORKPLACE_OPENAI_MODEL':'fixture'}):
            with patch('agentic_workplace.supervision.subprocess.Popen', wraps=original) as launch:
                with ThreadPoolExecutor(max_workers=2) as pool:
                    results = list(pool.map(lambda _: run(),range(2)))
                self.assertEqual(1,launch.call_count)
        self.assertIn('refused',results)
        self.assertEqual('failed',self.supervisor.inspect('req-1')['status'])

    def test_expiry_during_provider_call_blocks_message_send(self):
        from agentic_workplace.backends import ToolCall, Turn
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2999-01-01' WHERE request='req-1'",(os.getpid(),))
        engine = self.engine
        class SlowBackend:
            def step(self,*args,**kwargs):
                with engine.connection(write=True) as db:
                    db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'")
                return Turn(calls=[ToolCall('send','message_send',{'message':'late','recipient':'emp-fixture',
                    'subject':'Late','body':'Must not send','reply_to':''})],stop='tool_calls')
        result = Runner(engine).execute(first['session'],'openai',str(self.repo),backend=SlowBackend(),
                                        environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token='fixture')
        self.assertEqual('failed',result['status'])
        self.assertEqual([],Mail(engine).inbox('emp-fixture','pilot'))

    def test_supervised_child_holds_capacity_after_submission_across_projects(self):
        first = self.reserve()
        other = dict(self.project,id='other')
        self.engine.create_project(other)
        self.engine.create_task(self.task('OTHER',project='other',allowed_write_paths=['planning/OTHER/**']))
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=12345,lease_expires='2999-01-01' WHERE request='req-1'")
            self.engine._submit(db,first['session'],'Submitted while child is still exiting')
        self.engine.review('pilot','TASK-001','emp-fixture','accept','Fixture review')
        with self.assertRaisesRegex(WorkplaceError,'capacity'):
            self.engine.claim('other','OTHER','emp-0001')
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='finished' WHERE request='req-1'")
        self.assertEqual('active',self.engine.claim('other','OTHER','emp-0001')['status'])

    def test_active_supervised_session_counts_only_once_toward_global_capacity(self):
        self.engine.config['max_active_sessions'] = 2
        first = self.reserve()
        self.engine.create_task(self.task('QA-2',owner='emp-fixture',reviewers=['owner'],allowed_write_paths=['quality/**']))
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=12345,lease_expires='2999-01-01' WHERE request='req-1'")
        self.assertEqual('active',self.engine.claim('pilot','QA-2','emp-fixture')['status'])
        self.assertEqual(2,sum(x['status']=='active' for x in self.engine.status()['sessions']))

    def test_sqlite_agent_fence_rolls_back_when_lease_expires_before_commit(self):
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2999-01-01' WHERE request='req-1'",(os.getpid(),))
        with self.assertRaisesRegex(WorkplaceError,'unexpired'):
            with self.engine.agent_lease(first['session'],'fixture'):
                with self.engine.connection(write=True) as db:
                    db.execute("INSERT INTO metadata(key,value) VALUES ('should-rollback','x')")
                    db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'")
        with self.engine.connection() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM metadata WHERE key='should-rollback'").fetchone())
            self.assertEqual('2999-01-01',db.execute("SELECT lease_expires FROM supervised_dispatches WHERE request='req-1'").fetchone()[0])

    def test_message_send_is_fenced_inside_its_sqlite_transaction(self):
        import sqlite3
        from agentic_workplace.backends import ToolCall, Turn
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2999-01-01' WHERE request='req-1'",(os.getpid(),))
        class Backend:
            def step(self,*args,**kwargs):
                return Turn(calls=[ToolCall('send','message_send',{'message':'late','recipient':'emp-fixture',
                    'subject':'Late','body':'Must not commit','reply_to':''})],stop='tool_calls')
        original = Mail.send
        def expire_before_transaction(mail, definition):
            db = sqlite3.connect(str(self.engine.db_path))
            db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'")
            db.commit(); db.close()
            return original(mail,definition)
        with patch.object(Mail,'send',expire_before_transaction):
            result = Runner(self.engine).execute(first['session'],'openai',str(self.repo),backend=Backend(),
                                                environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token='fixture')
        self.assertEqual('failed',result['status'])
        self.assertEqual([],Mail(self.engine).inbox('emp-fixture','pilot'))

    def test_message_inbox_is_fenced_inside_its_sqlite_transaction(self):
        import sqlite3
        from agentic_workplace.backends import ToolCall, Turn
        Mail(self.engine).send({'id':'incoming','project':'pilot','sender':'owner','recipients':['emp-0001'],
                                'subject':'Hello','body':'Fixture'})
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2999-01-01' WHERE request='req-1'",(os.getpid(),))
        class Backend:
            def step(self,*args,**kwargs):
                return Turn(calls=[ToolCall('inbox','message_inbox',{})],stop='tool_calls')
        original = Mail.inbox
        def expire_before_transaction(mail,*args,**kwargs):
            db=sqlite3.connect(str(self.engine.db_path)); db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'"); db.commit(); db.close()
            return original(mail,*args,**kwargs)
        with patch.object(Mail,'inbox',expire_before_transaction):
            result = Runner(self.engine).execute(first['session'],'openai',str(self.repo),backend=Backend(),
                                                environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token='fixture')
        self.assertEqual('failed',result['status'])
        self.assertIsNone(Mail(self.engine).status('owner','incoming')['deliveries'][0]['delivered_at'])

    def test_message_history_read_and_receipt_obey_transaction_lease_fence(self):
        import sqlite3
        from agentic_workplace.agent_tools import AgentTools
        mail = Mail(self.engine)
        mail.send({'id':'incoming','project':'pilot','sender':'owner','recipients':['emp-0001'],
                   'subject':'Hello','body':'Fixture'})
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2999-01-01' WHERE request='req-1'",(os.getpid(),))
        tool = AgentTools(self.engine,first['session'],self.repo,self.task(),'emp-0001',4096)
        for name,args,method in [('message_history',{'after':''},'inbox'),('message_read',{'message':'incoming'},'inbox'),('message_receipt',{'message':'incoming'},'receipt')]:
            with self.engine.connection(write=True) as db:
                db.execute("UPDATE supervised_dispatches SET lease_expires='2999-01-01' WHERE request='req-1'")
            original = getattr(Mail,method)
            def expire_before_transaction(instance,*args,**kwargs):
                db = sqlite3.connect(str(self.engine.db_path))
                db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'")
                db.commit(); db.close()
                return original(instance,*args,**kwargs)
            with patch.object(Mail,method,expire_before_transaction):
                with self.engine.agent_lease(first['session'],'fixture'):
                    with self.assertRaises(WorkplaceError):
                        tool.call(name,args)
        status = mail.status('owner','incoming')['deliveries'][0]
        self.assertIsNone(status['delivered_at'])
        self.assertIsNone(status['received_at'])

    def test_message_ack_is_fenced_inside_its_sqlite_transaction(self):
        import sqlite3
        from agentic_workplace.backends import ToolCall, Turn
        mail = Mail(self.engine)
        mail.send({'id':'incoming','project':'pilot','sender':'owner','recipients':['emp-0001'],
                   'subject':'Hello','body':'Fixture'})
        mail.inbox('emp-0001','pilot')
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2999-01-01' WHERE request='req-1'",(os.getpid(),))
        class Backend:
            def step(self,*args,**kwargs):
                return Turn(calls=[ToolCall('ack','message_ack',{'message':'incoming'})],stop='tool_calls')
        original = Mail.acknowledge
        def expire_before_transaction(mail,*args,**kwargs):
            db=sqlite3.connect(str(self.engine.db_path)); db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'"); db.commit(); db.close()
            return original(mail,*args,**kwargs)
        with patch.object(Mail,'acknowledge',expire_before_transaction):
            result = Runner(self.engine).execute(first['session'],'openai',str(self.repo),backend=Backend(),
                                                environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token='fixture')
        self.assertEqual('failed',result['status'])
        self.assertIsNone(mail.status('owner','incoming')['deliveries'][0]['acknowledged_at'])

    def test_checkpoint_is_fenced_inside_its_sqlite_transaction(self):
        import sqlite3
        from agentic_workplace.backends import ToolCall, Turn
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2999-01-01' WHERE request='req-1'",(os.getpid(),))
        class Backend:
            def step(self,*args,**kwargs):
                return Turn(calls=[ToolCall('checkpoint','save_checkpoint',{'text':'Must not persist'})],stop='tool_calls')
        original = Engine.checkpoint
        def expire_before_transaction(engine,*args,**kwargs):
            db=sqlite3.connect(str(self.engine.db_path)); db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'"); db.commit(); db.close()
            return original(engine,*args,**kwargs)
        with patch.object(Engine,'checkpoint',expire_before_transaction):
            result = Runner(self.engine).execute(first['session'],'openai',str(self.repo),backend=Backend(),
                                                environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token='fixture')
        self.assertEqual('failed',result['status'])
        with self.engine.connection() as db:
            self.assertEqual('',db.execute('SELECT checkpoint FROM sessions WHERE id=?',(first['session'],)).fetchone()[0])

    def test_submission_is_fenced_inside_its_sqlite_transaction(self):
        import sqlite3
        from agentic_workplace.backends import ToolCall, Turn
        first = self.reserve()
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE supervised_dispatches SET status='running',lease_token='fixture',pid=?,lease_expires='2999-01-01' WHERE request='req-1'",(os.getpid(),))
        class Backend:
            calls = 0
            def step(self,*args,**kwargs):
                self.calls += 1
                if self.calls == 1:
                    return Turn(calls=[ToolCall('write','write_file',{'path':'planning/TASK-001/plan.md','content':'Fixture'})],stop='tool_calls')
                return Turn(calls=[ToolCall('submit','submit_work',{'evidence':'Must not submit'})],stop='tool_calls')
        original = Runner._finish
        def expire_before_transaction(runner,session_id,status,reason,evidence=None,lease_token=None):
            if evidence is not None:
                db=sqlite3.connect(str(self.engine.db_path)); db.execute("UPDATE supervised_dispatches SET lease_expires='2000-01-01' WHERE request='req-1'"); db.commit(); db.close()
            return original(runner,session_id,status,reason,evidence,lease_token=lease_token)
        with patch.object(Runner,'_finish',expire_before_transaction):
            result = Runner(self.engine).execute(first['session'],'openai',str(self.repo),backend=Backend(),
                                                environ={'WORKPLACE_OPENAI_MODEL':'fixture'},lease_token='fixture')
        self.assertEqual('failed',result['status'])
        self.assertEqual([],self.engine.inspect_task('pilot','TASK-001')['submissions'])
