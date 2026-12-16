"""Explicit, durable reservations and foreground child-process supervision.

Leases are fencing records, not automatic permission to steal an expired run.
The local operator is trusted; these checks do not provide OS isolation.
"""
import hashlib
import json
import os
import subprocess
import sys
import sysconfig
import time
from pathlib import Path
import uuid
from datetime import datetime, timedelta, timezone

from .backends import execution_plan
from .communication import prepare as prepare_mail
from .engine import encode, now, dismissal_exclusion
from .validation import WorkplaceError, identifier, nonempty, positive, relative, scope_contains

DDL = """CREATE TABLE IF NOT EXISTS supervised_dispatches (
 request TEXT PRIMARY KEY, request_sha256 TEXT NOT NULL,
 project TEXT NOT NULL, task TEXT NOT NULL, employee TEXT NOT NULL,
 session TEXT NOT NULL UNIQUE REFERENCES sessions(id), wakeup_message TEXT,
 status TEXT NOT NULL CHECK(status IN ('reserved','launching','running','finished','failed','recovered')),
 lease_token TEXT, pid INTEGER, lease_expires TEXT, created_at TEXT NOT NULL,
 ended_at TEXT, exit_code INTEGER, reason TEXT,
 UNIQUE(wakeup_message,employee))"""


def prepare(db):
    db.execute(DDL)
    columns = {row[1] for row in db.execute("PRAGMA table_info(supervised_dispatches)")}
    if 'resume_session' not in columns:
        db.execute("ALTER TABLE supervised_dispatches ADD COLUMN resume_session TEXT REFERENCES sessions(id)")


def lease_deadline(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def process_state(pid):
    """Conservatively report alive, dead, or unknown; never signal a process."""
    if type(pid) is not int or pid <= 0:
        return 'unknown'
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetExitCodeProcess.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD))
        kernel.GetExitCodeProcess.restype = wintypes.BOOL
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return 'dead' if ctypes.get_last_error() == 87 else 'unknown'
        try:
            code = wintypes.DWORD()
            if not kernel.GetExitCodeProcess(handle, ctypes.byref(code)):
                return 'unknown'
            return 'alive' if code.value == 259 else 'dead'
        finally:
            kernel.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return 'alive'
    except ProcessLookupError:
        return 'dead'
    except (PermissionError, OSError):
        return 'unknown'


def worker_environment():
    """Avoid the Windows venv redirector, whose PID may differ from Python's."""
    env = dict(os.environ)
    executable = sys.executable
    if os.name == 'nt' and sys.prefix != sys.base_prefix:
        executable = getattr(sys, '_base_executable', None)
        if not executable or not Path(executable).is_file():
            raise WorkplaceError('Cannot locate the real Python interpreter for safe supervision')
        # The direct base interpreter must still import this exact runtime and
        # its venv dependencies; avoid printing any inherited environment.
        paths = [str(Path(__file__).resolve().parents[1]), sysconfig.get_path('purelib'),
                 sysconfig.get_path('platlib'), env.get('PYTHONPATH', '')]
        env['PYTHONPATH'] = os.pathsep.join(dict.fromkeys(p for p in paths if p))
    return executable, env


def register_child(engine, request, token, session, pid):
    """Bind a child PID to its fenced lease before it can start the runner."""
    identifier(request, 'request'); identifier(session, 'session')
    if not isinstance(token, str) or not token or type(pid) is not int or pid <= 0:
        raise WorkplaceError('Invalid child registration')
    with engine.connection(write=True) as db:
        prepare(db)
        row = db.execute("""SELECT *,COALESCE(julianday(lease_expires)>julianday('now'),0) AS unexpired
                            FROM supervised_dispatches WHERE request=?""", (request,)).fetchone()
        if not row or row['lease_token'] != token or row['session'] != session or row['status'] not in ('launching','running') or not row['unexpired']:
            raise WorkplaceError('Child does not own an unexpired launch lease')
        if row['pid'] is not None and row['pid'] != pid:
            raise WorkplaceError('A different process already owns this launch')
        db.execute("UPDATE supervised_dispatches SET pid=?,status='running' WHERE request=?", (pid,request))



class Supervisor:
    def __init__(self, engine):
        self.engine = engine

    def reserve(self, request, project, task_id, employee, wakeup_message=None, *, resume_session=None, _automatic=False):
        for value, label in ((request, 'request'), (project, 'project'), (task_id, 'task'), (employee, 'employee')):
            identifier(value, label)
        if wakeup_message is not None:
            identifier(wakeup_message, 'wakeup message')
        if resume_session is not None:
            identifier(resume_session, 'resume session')
        payload = {'request': request, 'project': project, 'task': task_id,
                   'employee': employee, 'wakeup_message': wakeup_message}
        if resume_session is not None:
            payload['resume_session'] = resume_session
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with self.engine.connection(write=True) as db:
            prepare(db)
            if _automatic:
                binding = db.execute('SELECT disabled_at FROM automatic_bindings WHERE request=?',(request,)).fetchone()
                if not binding or binding['disabled_at']:
                    raise WorkplaceError('Automatic response binding was disabled')
            existing = db.execute('SELECT * FROM supervised_dispatches WHERE request=?', (request,)).fetchone()
            if existing:
                if existing['request_sha256'] != fingerprint:
                    raise WorkplaceError('Request ID already exists with different parameters')
                result = dict(existing); result.pop('lease_token', None)
                return {**result, 'created': False}
            task = self.engine.task(db, project, task_id)
            if task['owner'] != employee:
                raise WorkplaceError('Only the assigned employee can reserve a task')
            checkpoint = ''
            if resume_session is None:
                if task['status'] != 'pending':
                    raise WorkplaceError('Reserve a pending task or specify the latest suspended session')
                prior = db.execute('SELECT checkpoint FROM sessions WHERE project=? AND task=? ORDER BY rowid DESC LIMIT 1', (project,task_id)).fetchone()
                checkpoint = prior[0] if prior else ''
            else:
                previous = self.engine.session(db, resume_session, 'suspended')
                latest = db.execute('SELECT id FROM sessions WHERE project=? AND task=? ORDER BY rowid DESC LIMIT 1', (project,task_id)).fetchone()
                if (task['status'] != 'suspended' or previous['project'] != project or
                    previous['task'] != task_id or previous['employee'] != employee or not latest or latest[0] != resume_session):
                    raise WorkplaceError('Only the latest suspended assignment can be reserved for supervised resume')
                if db.execute("""SELECT 1 FROM executions e JOIN sessions s ON s.id=e.session
                    WHERE s.project=? AND s.task=? AND e.status='running' LIMIT 1""", (project,task_id)).fetchone():
                    raise WorkplaceError('A previous execution may still be running; recover it before resuming')
                if db.execute("SELECT 1 FROM supervised_dispatches WHERE project=? AND task=? AND status IN ('reserved','launching','running')", (project,task_id)).fetchone():
                    raise WorkplaceError('A previous supervised dispatch may still be running')
                checkpoint = previous['checkpoint']
            if not self.engine.dependencies_met(db, project, task_id):
                raise WorkplaceError('Task dependencies have not been accepted')
            definition = json.loads(task['definition'])
            if definition.get('workspace_kind', 'source-worktree') != 'source-worktree':
                raise WorkplaceError('Only source-worktree assignments support supervised execution')
            for deliverable in definition['deliverables']:
                relative(deliverable)
                if not any(scope_contains(path, deliverable) for path in definition['allowed_write_paths']):
                    raise WorkplaceError('Executable deliverables must be within the task write paths')
            if wakeup_message:
                prepare_mail(db)
                condition = dismissal_exclusion(db, 'w.message')
                wakeup = db.execute('''SELECT m.project,d.acknowledged_at FROM message_wakeups w
                    JOIN messages m ON m.id=w.message JOIN message_deliveries d
                    ON d.message=w.message AND d.recipient=w.recipient
                    WHERE w.message=? AND w.recipient=?''' + condition, (wakeup_message,employee)).fetchone()
                if not wakeup or wakeup['project'] != project or wakeup['acknowledged_at'] is not None:
                    raise WorkplaceError('Wakeup must be unacknowledged and addressed to this employee in this project')
                if db.execute('SELECT 1 FROM supervised_dispatches WHERE wakeup_message=? AND employee=?', (wakeup_message,employee)).fetchone():
                    raise WorkplaceError('Wakeup already has a durable dispatch')
            session = self.engine._start(db, task, checkpoint)['session']
            db.execute('''INSERT INTO supervised_dispatches(request,request_sha256,project,task,employee,session,wakeup_message,status,created_at,resume_session)
                          VALUES (?,?,?,?,?,?,?,'reserved',?,?)''', (request,fingerprint,project,task_id,employee,session,wakeup_message,now(),resume_session))
            result = dict(db.execute('SELECT * FROM supervised_dispatches WHERE request=?', (request,)).fetchone())
            result.pop('lease_token', None)
            return {**result, 'created': True}

    def cancel(self, request, reason):
        identifier(request, 'request'); nonempty(reason, 'cancellation reason', 2000)
        with self.engine.connection(write=True) as db:
            prepare(db)
            row = db.execute('SELECT * FROM supervised_dispatches WHERE request=?', (request,)).fetchone()
            if not row or row['status'] != 'reserved':
                raise WorkplaceError('Only an unlaunched reservation can be cancelled')
            self.engine._suspend(db,row['session'])
            db.execute("UPDATE supervised_dispatches SET status='recovered',reason=?,ended_at=? WHERE request=?", ('Cancelled before launch: ' + reason,now(),request))
        return self.inspect(request)

    def inspect(self, request):
        identifier(request, 'request')
        with self.engine.connection(write=True) as db:
            prepare(db)
            row = db.execute('SELECT * FROM supervised_dispatches WHERE request=?', (request,)).fetchone()
            if not row:
                raise WorkplaceError('Unknown dispatch request')
            result = dict(row)
            result.pop('lease_token', None)
            return result

    def run(self, request, profile=None, repository=None, *, lease_seconds=30, _command=None):
        identifier(request, 'request')
        positive(lease_seconds, 'lease_seconds')
        if lease_seconds > 300:
            raise WorkplaceError('lease_seconds must not exceed 300')
        current = self.inspect(request)
        # Validate session/profile/model before claiming a lease. This does not
        # read or print credentials and does not launch a process.
        plan = execution_plan(self.engine, current['session'], profile)
        if _command is None and plan.get('api_key_env') and not os.environ.get(plan['api_key_env'], '').strip():
            raise WorkplaceError(f"Configure the named provider credential environment variable: {plan['api_key_env']}")
        executable, child_env = worker_environment()
        token = uuid.uuid4().hex
        with self.engine.connection(write=True) as db:
            prepare(db)
            row = db.execute('SELECT * FROM supervised_dispatches WHERE request=?', (request,)).fetchone()
            if row['status'] != 'reserved':
                raise WorkplaceError('Dispatch already launched or requires recovery; expiry never permits a second launch')
            self.engine.session(db, row['session'])
            self.engine.employee(db, row['employee'])
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='automatic_bindings'").fetchone():
                binding = db.execute('SELECT disabled_at FROM automatic_bindings WHERE request=?',(request,)).fetchone()
                if binding and binding['disabled_at']:
                    raise WorkplaceError('Automatic response binding was disabled')
            if row['wakeup_message']:
                prepare_mail(db)
                delivery = db.execute('SELECT acknowledged_at FROM message_deliveries WHERE message=? AND recipient=?',
                                      (row['wakeup_message'],row['employee'])).fetchone()
                if not delivery or delivery['acknowledged_at'] is not None:
                    raise WorkplaceError('Wakeup was acknowledged before launch; cancel the reservation')
            db.execute("UPDATE supervised_dispatches SET status='launching',lease_token=?,lease_expires=? WHERE request=?", (token,lease_deadline(lease_seconds),request))
        command = _command or [executable, '-m', 'agentic_workplace.supervision_worker',
                               '--root', str(self.engine.root), '--request', request,
                               '--session', current['session'], '--lease-token', token]
        if _command is None and profile:
            command.extend(['--profile', profile])
        if _command is None and repository:
            command.extend(['--repository', repository])
        kwargs = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.DEVNULL, 'stderr': subprocess.DEVNULL, 'env': child_env}
        if os.name == 'nt':
            kwargs['creationflags'] = subprocess.CREATE_NO_WINDOW
        try:
            process = subprocess.Popen(command, **kwargs)
        except OSError as exc:
            # No process was created; it is safe to release the reservation.
            self._finish_stopped(request, token, None, 'Process launch failed', 'failed')
            raise WorkplaceError(f'Process launch failed ({type(exc).__name__})') from exc
        # The launch-to-PID-registration window is intentionally fail-closed:
        # if the supervisor crashes here, no automatic retry is allowed.
        try:
            with self.engine.connection(write=True) as db:
                row = db.execute("""SELECT status,lease_token,pid,
                    COALESCE(julianday(lease_expires)>julianday('now'),0) AS unexpired
                    FROM supervised_dispatches WHERE request=?""", (request,)).fetchone()
                if not row or not row['unexpired'] or row['status'] not in ('launching','running') or row['lease_token'] != token or (row['pid'] is not None and row['pid'] != process.pid):
                    raise WorkplaceError('Dispatch lease expired or changed after launch; stop the child and investigate')
                changed = db.execute("""UPDATE supervised_dispatches SET pid=?,status='running',lease_expires=?
                    WHERE request=? AND lease_token=? AND julianday(lease_expires)>julianday('now')""",
                    (process.pid,lease_deadline(lease_seconds),request,token)).rowcount
                if not changed:
                    raise WorkplaceError('Dispatch lease expired before child registration')
            deadline = time.monotonic() + plan['limits']['max_seconds'] + 30
            terminated = False
            while process.poll() is None:
                if time.monotonic() >= deadline:
                    process.terminate()
                    terminated = True
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        raise WorkplaceError('Child did not stop; retain the lease and stop it before recovery')
                    break
                with self.engine.connection(write=True) as db:
                    changed = db.execute("""UPDATE supervised_dispatches SET lease_expires=?
                        WHERE request=? AND lease_token=? AND status='running'
                        AND julianday(lease_expires)>julianday('now')""", (lease_deadline(lease_seconds),request,token)).rowcount
                    if not changed:
                        raise WorkplaceError('Lease expired or no longer belongs to this supervisor; stop the child before recovery')
                time.sleep(min(1, max(0.05, lease_seconds / 3)))
            self._finish_stopped(request, token, process.returncode,
                                 'Supervisor deadline stopped child' if terminated else 'Child exited',
                                 'failed' if terminated or process.returncode else 'finished')
            return self.inspect(request)
        except BaseException:
            # We own a real process handle here, so stop and wait before any
            # best-effort recovery. If we cannot prove it stopped, leave the
            # durable lease untouched for explicit operator investigation.
            try:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=10)
                if process.poll() is not None:
                    self._finish_stopped(request, token, process.returncode,
                                         'Supervisor interrupted after child stopped', 'failed')
            except Exception:
                pass
            raise

    def _finish_stopped(self, request, token, exit_code, reason, result):
        with self.engine.connection(write=True) as db:
            row = db.execute('SELECT * FROM supervised_dispatches WHERE request=?', (request,)).fetchone()
            if not row or row['lease_token'] != token or row['status'] not in ('launching','running'):
                raise WorkplaceError('Dispatch is not owned by this lease')
            session = db.execute('SELECT status FROM sessions WHERE id=?', (row['session'],)).fetchone()
            execution = db.execute('SELECT status FROM executions WHERE session=?', (row['session'],)).fetchone()
            if not execution or execution['status'] == 'running':
                result = 'failed' if result == 'finished' else result
            if execution and execution['status'] == 'running':
                db.execute("UPDATE executions SET status='failed',usage_complete=0,reason=?,ended_at=? WHERE session=?", (reason,now(),row['session']))
            if session and session['status'] == 'active':
                self.engine._suspend(db,row['session'])
            db.execute('UPDATE supervised_dispatches SET status=?,ended_at=?,exit_code=?,reason=? WHERE request=?', (result,now(),exit_code,reason,request))

    def recover(self, request, reason):
        identifier(request, 'request'); nonempty(reason, 'recovery reason', 2000)
        row = self.inspect(request)
        if row['status'] not in ('launching','running'):
            raise WorkplaceError('Only a launched dispatch can be recovered')
        if process_state(row['pid']) != 'dead':
            raise WorkplaceError('Child is alive or its state is unknown; verify and stop it before recovery')
        with self.engine.connection() as db:
            token = db.execute('SELECT lease_token FROM supervised_dispatches WHERE request=?', (request,)).fetchone()[0]
        self._finish_stopped(request, token, None, 'Operator recovery: ' + reason, 'recovered')
        return self.inspect(request)
