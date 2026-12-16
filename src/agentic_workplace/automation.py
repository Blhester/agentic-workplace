"""Opt-in bounded foreground dispatch of explicitly mapped response wakeups."""
import hashlib
import json
import os
import time
import uuid
from pathlib import Path

from .communication import prepare as prepare_mail
from .engine import now, dismissal_exclusion
from .supervision import Supervisor, prepare as prepare_supervisor, process_state
from .validation import WorkplaceError, identifier, nonempty

DDL = (
    """CREATE TABLE IF NOT EXISTS automatic_bindings (
       message TEXT NOT NULL, recipient TEXT NOT NULL, project TEXT NOT NULL,
       task TEXT NOT NULL, request TEXT NOT NULL UNIQUE, profile TEXT NOT NULL,
       repository TEXT NOT NULL, resume_session TEXT, created_at TEXT NOT NULL,
       PRIMARY KEY(message,recipient))""",
    """CREATE TABLE IF NOT EXISTS automatic_owner (
       singleton INTEGER PRIMARY KEY CHECK(singleton=1), token TEXT NOT NULL,
       pid INTEGER NOT NULL, status TEXT NOT NULL, stop_requested INTEGER NOT NULL,
       started_at TEXT NOT NULL, ended_at TEXT, reason TEXT)""",
    """CREATE TABLE IF NOT EXISTS automatic_routes (
       parent TEXT NOT NULL, recipient TEXT NOT NULL, project TEXT NOT NULL,
       task TEXT NOT NULL, profile TEXT NOT NULL, repository TEXT NOT NULL,
       resume_session TEXT, bound_message TEXT, created_at TEXT NOT NULL,
       PRIMARY KEY(parent,recipient))""",
    """CREATE TABLE IF NOT EXISTS automatic_runs (
       token TEXT PRIMARY KEY, pid INTEGER NOT NULL, started_at TEXT NOT NULL,
       ended_at TEXT, status TEXT NOT NULL, reason TEXT, max_dispatches INTEGER NOT NULL,
       max_seconds INTEGER NOT NULL, attempted INTEGER NOT NULL DEFAULT 0)""",
)


def prepare(db):
    prepare_mail(db); prepare_supervisor(db)
    for statement in DDL:
        db.execute(statement)
    if 'revoked_at' not in {row[1] for row in db.execute('PRAGMA table_info(automatic_routes)')}:
        db.execute('ALTER TABLE automatic_routes ADD COLUMN revoked_at TEXT')
    if 'disabled_at' not in {row[1] for row in db.execute('PRAGMA table_info(automatic_bindings)')}:
        db.execute('ALTER TABLE automatic_bindings ADD COLUMN disabled_at TEXT')


class Dispatcher:
    def __init__(self, engine):
        self.engine = engine

    def bind(self, message, recipient, project, task, profile, repository, resume_session=None):
        for value,label in ((message,'message'),(recipient,'recipient'),(project,'project'),(task,'task'),(profile,'profile')):
            identifier(value,label)
        if resume_session is not None:
            identifier(resume_session,'resume session')
        nonempty(repository,'repository',2000)
        repo = Path(repository).expanduser().resolve()
        if not repo.is_dir():
            raise WorkplaceError('Repository must be an existing local directory')
        request = 'auto-' + hashlib.sha256(json.dumps([message,recipient],ensure_ascii=False).encode()).hexdigest()[:40]
        with self.engine.connection(write=True) as db:
            prepare(db)
            old = db.execute('SELECT * FROM automatic_bindings WHERE message=? AND recipient=?',(message,recipient)).fetchone()
            value = (project,task,profile,str(repo),resume_session)
            if old:
                if old['disabled_at']:
                    raise WorkplaceError('A disabled response binding cannot be reused')
                if (old['project'],old['task'],old['profile'],old['repository'],old['resume_session']) != value:
                    raise WorkplaceError('Wakeup is already bound to different work')
                return {'message':message,'recipient':recipient,'request':request,'created':False}
            condition = dismissal_exclusion(db, 'm.id')
            row = db.execute('''SELECT m.project,m.reply_to,d.acknowledged_at FROM messages m
                JOIN message_wakeups w ON w.message=m.id JOIN message_deliveries d
                ON d.message=w.message AND d.recipient=w.recipient
                WHERE m.id=? AND w.recipient=?''' + condition,(message,recipient)).fetchone()
            if not row or row['project'] != project or not row['reply_to'] or row['acknowledged_at'] is not None:
                raise WorkplaceError('Only an unacknowledged response addressed to this recipient in this project can be bound')
            self.engine.employee(db,recipient)
            assigned = self.engine.task(db,project,task)
            if assigned['owner'] != recipient:
                raise WorkplaceError('Response recipient must own the authorized task')
            if assigned['status'] not in ('pending','suspended'):
                raise WorkplaceError('Only pending or suspended authorized tasks can be bound')
            if (assigned['status'] == 'suspended') != (resume_session is not None):
                raise WorkplaceError('A suspended task requires its latest session; pending tasks must not specify one')
            db.execute('''INSERT INTO automatic_bindings(message,recipient,project,task,request,profile,repository,resume_session,created_at)
                          VALUES (?,?,?,?,?,?,?,?,?)''',
                       (message,recipient,project,task,request,profile,str(repo),resume_session,now()))
        return {'message':message,'recipient':recipient,'request':request,'created':True}

    def route(self, parent, recipient, project, task, profile, repository, resume_session=None):
        for value,label in ((parent,'parent'),(recipient,'recipient'),(project,'project'),(task,'task'),(profile,'profile')):
            identifier(value,label)
        if resume_session is not None:
            identifier(resume_session,'resume session')
        nonempty(repository,'repository',2000)
        repo = Path(repository).expanduser().resolve()
        if not repo.is_dir():
            raise WorkplaceError('Repository must be an existing local directory')
        with self.engine.connection(write=True) as db:
            prepare(db)
            old = db.execute('SELECT * FROM automatic_routes WHERE parent=? AND recipient=?',(parent,recipient)).fetchone()
            if old:
                if old['revoked_at']:
                    raise WorkplaceError('A revoked response route cannot be reused')
                if (old['project'],old['task'],old['profile'],old['repository'],old['resume_session']) != (project,task,profile,str(repo),resume_session):
                    raise WorkplaceError('Response route is already authorized for different work')
                return {'parent':parent,'recipient':recipient,'created':False}
            origin = db.execute('SELECT sender,project FROM messages WHERE id=?',(parent,)).fetchone()
            if not origin or origin['sender'] != recipient or origin['project'] != project:
                raise WorkplaceError('Response route must target the original sender in the same project')
            self.engine.employee(db,recipient)
            assigned = self.engine.task(db,project,task)
            if assigned['owner'] != recipient or assigned['status'] not in ('pending','suspended'):
                raise WorkplaceError('The original sender must own an eligible authorized task')
            if (assigned['status'] == 'suspended') != (resume_session is not None):
                raise WorkplaceError('A suspended task requires its latest session; pending tasks must not specify one')
            db.execute('''INSERT INTO automatic_routes(parent,recipient,project,task,profile,repository,resume_session,bound_message,created_at)
                          VALUES (?,?,?,?,?,?,?,NULL,?)''',
                       (parent,recipient,project,task,profile,str(repo),resume_session,now()))
        return {'parent':parent,'recipient':recipient,'created':True}

    def revoke(self, parent, recipient):
        identifier(parent,'parent'); identifier(recipient,'recipient')
        with self.engine.connection(write=True) as db:
            prepare(db)
            route = db.execute('SELECT * FROM automatic_routes WHERE parent=? AND recipient=?',(parent,recipient)).fetchone()
            if not route:
                raise WorkplaceError('Unknown response route')
            if route['bound_message']:
                raise WorkplaceError('Route has already bound a response; inspect and cancel any reservation')
            db.execute('UPDATE automatic_routes SET revoked_at=COALESCE(revoked_at,?) WHERE parent=? AND recipient=?',
                       (now(),parent,recipient))
        return {'parent':parent,'recipient':recipient,'revoked':True}

    def disable_binding(self, message, recipient):
        identifier(message,'message'); identifier(recipient,'recipient')
        with self.engine.connection(write=True) as db:
            prepare(db)
            binding = db.execute('SELECT * FROM automatic_bindings WHERE message=? AND recipient=?',(message,recipient)).fetchone()
            if not binding:
                raise WorkplaceError('Unknown response binding')
            dispatch = db.execute('SELECT status FROM supervised_dispatches WHERE request=?',(binding['request'],)).fetchone()
            if dispatch and dispatch['status'] in ('reserved','launching','running'):
                raise WorkplaceError('Cancel an unlaunched reservation or stop and recover its child before disabling')
            db.execute('UPDATE automatic_bindings SET disabled_at=COALESCE(disabled_at,?) WHERE message=? AND recipient=?',
                       (now(),message,recipient))
        return {'message':message,'recipient':recipient,'disabled':True}

    def discover(self, token):
        """Atomically bind the first eligible response per preauthorized route."""
        with self.engine.connection(write=True) as db:
            prepare(db)
            owner = db.execute('SELECT token,status,stop_requested FROM automatic_owner WHERE singleton=1').fetchone()
            if not owner or owner['token'] != token or owner['status'] != 'running' or owner['stop_requested']:
                return
            condition = dismissal_exclusion(db, 'm.id')
            routes = db.execute('''SELECT r.* FROM automatic_routes r JOIN employees e ON e.id=r.recipient
                JOIN tasks t ON t.project=r.project AND t.id=r.task
                WHERE r.bound_message IS NULL AND r.revoked_at IS NULL AND e.status='active'
                AND t.owner=r.recipient AND t.status=CASE WHEN r.resume_session IS NULL THEN 'pending' ELSE 'suspended' END
                AND EXISTS (SELECT 1 FROM messages m JOIN message_wakeups w ON w.message=m.id
                    JOIN message_deliveries d ON d.message=w.message AND d.recipient=w.recipient
                    WHERE m.reply_to=r.parent AND m.project=r.project AND w.recipient=r.recipient AND d.acknowledged_at IS NULL''' + condition + ''')
                ORDER BY r.created_at,r.parent,r.recipient LIMIT 100''').fetchall()
            for route in routes:
                try:
                    self.engine.employee(db,route['recipient'])
                    task = self.engine.task(db,route['project'],route['task'])
                    if task['owner'] != route['recipient'] or task['status'] != ('suspended' if route['resume_session'] else 'pending'):
                        continue
                    message = db.execute('''SELECT m.id FROM messages m JOIN message_wakeups w ON w.message=m.id
                        JOIN message_deliveries d ON d.message=w.message AND d.recipient=w.recipient
                        WHERE m.reply_to=? AND m.project=? AND w.recipient=? AND d.acknowledged_at IS NULL''' + condition + '''
                        ORDER BY m.rowid LIMIT 1''',(route['parent'],route['project'],route['recipient'])).fetchone()
                    if not message:
                        continue
                    request = 'auto-' + hashlib.sha256(json.dumps([message['id'],route['recipient']],ensure_ascii=False).encode()).hexdigest()[:40]
                    existing = db.execute('SELECT * FROM automatic_bindings WHERE message=? AND recipient=?',(message['id'],route['recipient'])).fetchone()
                    expected = (route['project'],route['task'],route['profile'],route['repository'],route['resume_session'])
                    if existing and existing['disabled_at']:
                        continue
                    if existing and (existing['project'],existing['task'],existing['profile'],existing['repository'],existing['resume_session']) != expected:
                        continue
                    if not existing:
                        db.execute('''INSERT INTO automatic_bindings(message,recipient,project,task,request,profile,repository,resume_session,created_at)
                                      VALUES (?,?,?,?,?,?,?,?,?)''',
                            (message['id'],route['recipient'],route['project'],route['task'],request,route['profile'],route['repository'],route['resume_session'],now()))
                    db.execute('UPDATE automatic_routes SET bound_message=? WHERE parent=? AND recipient=?',
                               (message['id'],route['parent'],route['recipient']))
                except WorkplaceError:
                    continue

    def status(self):
        with self.engine.connection(write=True) as db:
            prepare(db)
            owner = db.execute('SELECT pid,status,stop_requested,started_at,ended_at,reason FROM automatic_owner').fetchone()
            jobs = [dict(r) for r in db.execute('''SELECT b.message,b.recipient,b.project,b.task,b.request,b.disabled_at,
                d.status AS dispatch_status,d.session FROM automatic_bindings b
                LEFT JOIN supervised_dispatches d ON d.request=b.request ORDER BY b.created_at,b.request''')]
            routes = [dict(r) for r in db.execute('SELECT parent,recipient,project,task,bound_message,revoked_at FROM automatic_routes ORDER BY created_at,parent')]
            runs = [dict(r) for r in db.execute('''SELECT pid,started_at,ended_at,status,reason,max_dispatches,max_seconds,attempted
                FROM automatic_runs ORDER BY rowid DESC LIMIT 20''')]
        return {'owner':dict(owner) if owner else None,'bindings':jobs,'routes':routes,'runs':runs}

    def stop(self):
        with self.engine.connection(write=True) as db:
            prepare(db)
            changed = db.execute("UPDATE automatic_owner SET stop_requested=1 WHERE singleton=1 AND status='running'").rowcount
        return {'stop_requested':bool(changed)}

    def recover(self):
        with self.engine.connection(write=True) as db:
            prepare(db)
            owner = db.execute("SELECT * FROM automatic_owner WHERE singleton=1 AND status='running'").fetchone()
            if not owner:
                raise WorkplaceError('No interrupted dispatcher requires recovery')
            if process_state(owner['pid']) != 'dead':
                raise WorkplaceError('Previous dispatcher is alive or its state is unknown')
            live = db.execute("""SELECT d.request FROM automatic_bindings b JOIN supervised_dispatches d
                ON d.request=b.request WHERE d.status IN ('launching','running') LIMIT 1""").fetchone()
            if live:
                raise WorkplaceError('A supervised child may still be alive; recover its dispatch first')
            db.execute("UPDATE automatic_owner SET status='stopped',ended_at=?,reason='Operator verified dispatcher stopped' WHERE singleton=1",(now(),))
            db.execute("UPDATE automatic_runs SET status='recovered',ended_at=?,reason='Operator verified dispatcher stopped' WHERE token=?",(now(),owner['token']))
        return self.status()

    def run(self, *, enabled=False, max_dispatches, max_seconds, poll_seconds=1, _execute=None):
        if enabled is not True:
            raise WorkplaceError('Dispatcher requires explicit enablement')
        if type(max_dispatches) is not int or not 1 <= max_dispatches <= 10:
            raise WorkplaceError('max_dispatches must be between 1 and 10')
        if type(max_seconds) is not int or not 1 <= max_seconds <= 3600:
            raise WorkplaceError('max_seconds must be between 1 and 3600')
        if type(poll_seconds) is not int or not 1 <= poll_seconds <= 60:
            raise WorkplaceError('poll_seconds must be between 1 and 60')
        token = uuid.uuid4().hex
        with self.engine.connection(write=True) as db:
            prepare(db)
            prior = db.execute('SELECT * FROM automatic_owner WHERE singleton=1').fetchone()
            if prior and prior['status'] == 'running':
                raise WorkplaceError('Dispatcher is already running or needs explicit recovery')
            live = db.execute("""SELECT d.request FROM automatic_bindings b JOIN supervised_dispatches d
                ON d.request=b.request WHERE d.status IN ('launching','running') LIMIT 1""").fetchone()
            if live:
                raise WorkplaceError('An earlier supervised child may still be alive; recover it first')
            db.execute("""INSERT INTO automatic_owner VALUES (1,?,?, 'running',0,?,NULL,NULL)
                ON CONFLICT(singleton) DO UPDATE SET token=excluded.token,pid=excluded.pid,
                status='running',stop_requested=0,started_at=excluded.started_at,ended_at=NULL,reason=NULL""",
                (token,os.getpid(),now()))
            db.execute("INSERT INTO automatic_runs(token,pid,started_at,status,max_dispatches,max_seconds) VALUES (?,?,?,'running',?,?)",
                       (token,os.getpid(),now(),max_dispatches,max_seconds))
        deadline = time.monotonic()+max_seconds
        count = 0; reason = 'Time limit reached'; failure = None
        try:
            while time.monotonic() < deadline and count < max_dispatches:
                self.discover(token)
                with self.engine.connection(write=True) as db:
                    state = db.execute('SELECT token,status,stop_requested FROM automatic_owner WHERE singleton=1').fetchone()
                    if not state or state['token'] != token or state['status'] != 'running':
                        raise WorkplaceError('Dispatcher ownership changed')
                    if state['stop_requested']:
                        reason = 'Operator requested stop'; break
                    condition = dismissal_exclusion(db, 'b.message')
                    row = db.execute('''SELECT b.* FROM automatic_bindings b
                        JOIN message_deliveries m ON m.message=b.message AND m.recipient=b.recipient
                        LEFT JOIN supervised_dispatches d ON d.request=b.request
                        WHERE b.disabled_at IS NULL AND (d.status='reserved' OR (d.request IS NULL AND m.acknowledged_at IS NULL))''' + condition + '''
                        ORDER BY b.created_at,b.request LIMIT 1''').fetchone()
                if row is None:
                    time.sleep(min(poll_seconds,max(0,deadline-time.monotonic())))
                    continue
                job = dict(row)
                supervisor = Supervisor(self.engine)
                try:
                    reserved = supervisor.reserve(job['request'],job['project'],job['task'],job['recipient'],
                                                  job['message'],resume_session=job['resume_session'],_automatic=True)
                    # Only launch if the configured worker's entire deadline plus
                    # supervisor grace fits the remaining dispatcher window.
                    from .backends import execution_plan
                    plan = execution_plan(self.engine,reserved['session'],job['profile'])
                    if plan['limits']['max_seconds'] + 30 > deadline-time.monotonic():
                        reason = 'Insufficient remaining time for configured worker'; break
                    with self.engine.connection(write=True) as db:
                        owner = db.execute('SELECT token,status,stop_requested FROM automatic_owner WHERE singleton=1').fetchone()
                        if not owner or owner['token'] != token or owner['status'] != 'running' or owner['stop_requested']:
                            reason = 'Operator requested stop'; break
                        db.execute('UPDATE automatic_runs SET attempted=attempted+1 WHERE token=?',(token,))
                        count += 1
                    if _execute is None:
                        outcome = supervisor.run(job['request'],job['profile'],job['repository'])
                        if outcome['status'] != 'finished':
                            reason = 'Dispatch requires operator inspection'; failure = 'Supervisor did not finish successfully'; break
                        from .execution import Runner
                        execution = Runner(self.engine).inspect(reserved['session'])
                        if execution['status'] == 'failed':
                            reason = 'Dispatch requires operator inspection'; failure = 'Execution failed; inspect its recorded events'; break
                    else:
                        _execute(supervisor,job)
                except (WorkplaceError,OSError) as exc:
                    # Never retry automatically: the operator must inspect the
                    # reservation, process state and failure before another run.
                    reason = 'Dispatch requires operator inspection'; failure = str(exc); break
            if count >= max_dispatches and failure is None:
                reason = 'Dispatch limit reached'
        except BaseException:
            reason = 'Dispatcher interrupted'
            raise
        finally:
            with self.engine.connection(write=True) as db:
                db.execute("UPDATE automatic_owner SET status='stopped',ended_at=?,reason=? WHERE singleton=1 AND token=?",
                           (now(),reason,token))
                db.execute("UPDATE automatic_runs SET status='stopped',ended_at=?,reason=? WHERE token=?",
                           (now(),reason,token))
        return {'status':'stopped','reason':reason,'attempted_dispatches':count,'error':failure}
