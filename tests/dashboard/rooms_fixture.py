"""Disposable fixtures for the V2 rooms dashboard tests (UI-ROOMS-001).

Builds a synthetic organization directory whose runtime database sits at
orchestration/runtime/workplace.sqlite3, with telemetry rows and, optionally,
approved rooms-kit-2 seat sprites composed by the vendored kit (the same compositor
SPRITE-HIRE-001 uses). All people, tasks, numbers and approvals are fictional test
data written to a temporary directory; nothing touches a live organization.
"""
import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agentic_workplace import telemetry as runtime_telemetry
from agentic_workplace.avatar_pipeline import VENDORED_KIT, idle_svg

BASE_SCHEMA = '''CREATE TABLE employees(id,definition,status); CREATE TABLE projects(id,definition);
    CREATE TABLE tasks(project,id,owner,status,definition);
    CREATE TABLE sessions(id,project,task,employee,status,created_at,ended_at,checkpoint);
    CREATE TABLE executions(session,status,created_at,ended_at,provider,model,input_tokens,output_tokens,usage_complete);
    CREATE TABLE submissions(id,session,evidence,created_at);
    CREATE TABLE reviews(id,submission,reviewer,decision,evidence,created_at);
    CREATE TABLE messages(id TEXT PRIMARY KEY,project,sender,subject,body,reply_to,created_at);
    CREATE TABLE message_deliveries(message,recipient,delivered_at,received_at,acknowledged_at);
    CREATE TABLE avatar_requests(id TEXT PRIMARY KEY,employee,artist,kind,status,asset,asset_sha256,created_at,approved_at);
    CREATE TABLE hire_sprite_jobs(id TEXT PRIMARY KEY,employee,generator_version,trigger,event,status,attempts,last_error,request,provenance,created_at,updated_at);'''

# (id, name, role, department): a studio-like organization with eight responsibility rooms.
WORKPLACE = (
    ('emp-0001', 'Oliver', 'Project Coordinator', 'Planning'),
    ('emp-0002', 'Alex', 'Software Engineer', 'Engineering'),
    ('emp-0003', 'Maya', 'Pixel Artist', 'Art'),
    ('emp-0004', 'Quinn', 'Quality Assurance Engineer', 'Quality'),
    ('emp-0005', 'Riley', 'Playtest Analyst', 'Quality'),
    ('emp-0006', 'Jordan', 'Multiplayer Networking Engineer', 'Engineering'),
    ('emp-0007', 'Sam', 'Gameplay Client Engineer', 'Engineering'),
    ('emp-0008', 'Avery', 'Game Designer', 'Game Design'),
    ('emp-0009', 'Morgan', 'Animator', 'Animation'),
    ('emp-0010', 'Ellis', 'Audio Designer', 'Audio'),
    ('emp-0011', 'Rowan', '3D Prop Modeler', 'Art'),
    ('emp-0012', 'Casey', 'Game UI/UX Developer', 'Design'),
    ('emp-0013', 'Sienna', 'Concept Artist', 'Art'),
    ('emp-0014', 'Nico', 'Level Designer', 'Game Design'),
)

# A differently structured organization: department text varies in case and spacing, one
# person has only a role, one has neither, and an inactive department must not get a tab.
CLONED = (
    ('emp-0001', 'Planner', 'Coordinator', 'Operations', 'active'),
    ('emp-0101', 'Kim', 'Account Executive', 'Sales', 'active'),
    ('emp-0102', 'Dana', 'Customer Service Representative', 'Support', 'active'),
    ('emp-0103', 'Lee', 'Customer Service Representative', '  support ', 'active'),
    ('emp-0104', 'Pat', 'Website Designer', 'Web Design', 'active'),
    ('emp-0105', 'Rae', 'Website Designer', 'Web  Design', 'active'),
    ('emp-0106', 'Sky', 'Website Designer', None, 'active'),
    ('emp-0107', 'Tao', None, None, 'active'),
    ('emp-0108', 'Vic', 'Customer Success Manager', 'Customer Success', 'inactive'),
)


def iso(value):
    return value.isoformat()


def _compose(directory, employee, role, department):
    """Run the vendored rooms-kit-2 compositor; returns {file name: bytes}."""
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        done = subprocess.run([sys.executable, '-B', str(VENDORED_KIT), 'compose', '--employee-id', employee,
                               '--role', role or '', '--department', department or '', '--out-dir', scratch],
                              capture_output=True, text=True, timeout=120)
        if done.returncode != 0:
            raise RuntimeError('compositor failed: ' + done.stderr[-300:])
        report = json.loads(done.stdout.strip().splitlines()[-1])
        return {name: (Path(scratch) / name).read_bytes() for name in report['files']}, report


def approve_sprite(db, assets, employee, role, department, approved_at):
    """Write a composed seat sprite plus an approved avatar request, as SPRITE-HIRE-001 would after review."""
    blobs, report = _compose(assets, employee, role, department)
    version = report.get('generator_version', 'rooms-kit-2')
    folder = Path('generated') / employee / version
    (assets / folder).mkdir(parents=True, exist_ok=True)
    for name, data in blobs.items():
        (assets / folder / name).write_bytes(data)
    seated, portrait = blobs[employee + '-seated.png'], blobs[employee + '-portrait.png']
    request = 'fixture-sprite-' + employee
    idle = idle_svg(seated, 'Generated workplace character (synthetic fixture)')
    (assets / 'avatars').mkdir(parents=True, exist_ok=True)
    (assets / 'avatars' / (request + '-idle.svg')).write_bytes(idle)
    digest = lambda data: hashlib.sha256(data).hexdigest()
    outputs = {'seated': {'path': (folder / (employee + '-seated.png')).as_posix(), 'sha256': digest(seated)},
               'portrait': {'path': (folder / (employee + '-portrait.png')).as_posix(), 'sha256': digest(portrait)},
               'idle': {'path': 'avatars/' + request + '-idle.svg', 'sha256': digest(idle)}}
    db.execute('INSERT INTO avatar_requests VALUES (?,?,?,?,?,?,?,?,?)',
               (request, employee, 'emp-fixture', 'onboarding', 'completed', outputs['idle']['path'], digest(idle), approved_at, approved_at))
    db.execute('INSERT INTO hire_sprite_jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
               ('job-' + employee, employee, version, 'backfill', None, 'proposed', 1, None, request,
                json.dumps({'employee': employee, 'outputs': outputs, 'note': 'synthetic fixture approval'}), approved_at, approved_at))


def build(root, kind='workplace', now=None, sprites=True, pending=()):
    """Create <root>/org (runtime database) and <root>/assets; returns (database, assets)."""
    now = now or datetime.now(timezone.utc)
    root = Path(root)
    database = root / 'org/orchestration/runtime/workplace.sqlite3'
    assets = root / 'assets'
    database.parent.mkdir(parents=True, exist_ok=True)
    (assets / 'avatars').mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(database)
    try:
        db.executescript(BASE_SCHEMA)
        db.executescript(runtime_telemetry.SCHEMA)
        db.execute('INSERT INTO projects VALUES (?,?)', ('virtual-workplace-v2-rooms', json.dumps({'name': 'V2 rooms (fixture)', 'objective': 'Synthetic fixture project'})))
        people = [(e, n, r, d, 'active') for e, n, r, d in WORKPLACE] if kind == 'workplace' else list(CLONED)
        for employee, name, role, department, status in people:
            definition = {'name': name}
            if role is not None:
                definition['role'] = role
            if department is not None:
                definition['department'] = department
            db.execute('INSERT INTO employees VALUES (?,?,?)', (employee, json.dumps(definition), status))
        if kind == 'workplace':
            _workplace_activity(db, now)
            if sprites:
                for employee, name, role, department in WORKPLACE:
                    if employee not in pending:
                        approve_sprite(db, assets, employee, role, department, iso(now - timedelta(days=1)))
            for employee in pending:
                db.execute('INSERT INTO avatar_requests VALUES (?,?,?,?,?,?,?,?,?)',
                           ('fixture-pending-' + employee, employee, 'emp-fixture', 'onboarding', 'proposed', None, None, iso(now), None))
        else:
            task = lambda task_id, owner, status, title: db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',
                ('virtual-workplace-v2-rooms', task_id, owner, status, json.dumps({'title': title})))
            task('C-1', 'emp-0102', 'in_progress', 'Answer the refund queue')
            task('C-2', 'emp-0104', 'in_review', 'Landing page refresh')
        db.commit()
    finally:
        db.close()
    return database, assets


def _workplace_activity(db, now):
    project = 'virtual-workplace-v2-rooms'
    task = lambda task_id, owner, status, title: db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)', (project, task_id, owner, status, json.dumps({'title': title})))
    session = lambda sid, task_id, owner, status, start, end: db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)', (sid, project, task_id, owner, status, iso(start), iso(end) if end else None, None))
    predict = lambda sid, tokens, seconds, committed, late: db.execute('INSERT INTO session_predictions VALUES (?,?,?,?,?)', (sid, tokens, seconds, iso(committed), late))
    usage = lambda sid, inp, out, completeness, owner, at: db.execute(
        'INSERT INTO session_usage_reports(session,input_tokens,output_tokens,completeness,reported_by,reported_at) VALUES (?,?,?,?,?,?)', (sid, inp, out, completeness, owner, iso(at)))
    outcome = lambda sid, status, at: db.execute('INSERT INTO session_outcomes(session,status,source,recorded_at,review) VALUES (?,?,?,?,?)', (sid, status, 'review', iso(at), None))
    host = lambda sid, family, label, reported: db.execute('INSERT INTO session_hosts VALUES (?,?,?,?,?,?)', (sid, family, label, iso(reported), None, 'host-reported'))
    # Completed history gives each person an accuracy series (some complete, some incomplete).
    history = {'emp-0002': ((3000, 3600, 52000, 61000), (5400, 5000, 90000, 84000), (2700, 3300, 40000, None)),
               'emp-0003': ((3600, 4000, 30000, 26000), (1800, 2400, 20000, 31000)),
               'emp-0006': ((7200, 6900, 120000, 110500),),
               'emp-0007': ((3600, 3500, 45000, 47000), (2400, 2000, 30000, 28000)),
               'emp-0011': ((2400, 3600, 25000, 41000),), 'emp-0012': ((4500, 4200, 60000, 52000),)}
    counter = 0
    for owner, rows in history.items():
        for predicted_seconds, actual_seconds, predicted_tokens, actual_tokens in rows:
            counter += 1
            sid, begin = 'hist-%02d' % counter, now - timedelta(days=12 - counter % 9, hours=counter)
            task(sid, owner, 'completed', 'Earlier fixture task %d' % counter)
            session(sid, sid, owner, 'submitted', begin, begin + timedelta(seconds=actual_seconds))
            predict(sid, predicted_tokens, predicted_seconds, begin, 0)
            if actual_tokens is not None:
                usage(sid, int(actual_tokens * 0.82), actual_tokens - int(actual_tokens * 0.82), 'observed', owner, begin + timedelta(seconds=actual_seconds))
            outcome(sid, 'done', begin + timedelta(seconds=actual_seconds + 3600))
    # Current work: claimed tasks with active sessions, plus review states.
    active = (('UI-ROOMS-001', 'emp-0002', 'Implement V2 dynamic tabbed rooms in the Office view', 70, 9000, 0, (18240, 3130, 'observed'), ('grok-bot', 'Grok Bot desktop')),
              ('NET-SYNC-004', 'emp-0006', 'Rollback netcode for the duel lobby', 95, 3600, 0, (41800, 9020, 'partial'), ('codex', 'Codex desktop')),
              ('QA-ROOMS-001', 'emp-0004', 'Independent QA of the V2 rooms', 25, None, 0, None, None),
              ('ART-PROPS-002', 'emp-0011', 'Desk prop variations for the loft', 160, 5400, 0, (22000, 4100, 'observed'), ('codex', 'Codex laptop')),
              ('UX-MARKDOWN-001', 'emp-0012', 'Markdown rendering in the dashboard', 40, 2700, 1, None, ('codex', 'Codex desktop')))
    for task_id, owner, title, minutes, predicted_seconds, late, used, reported in active:
        started = now - timedelta(minutes=minutes)
        task(task_id, owner, 'in_progress', title)
        session('s-' + task_id, task_id, owner, 'active', started, None)
        if predicted_seconds:
            predict('s-' + task_id, 60000, predicted_seconds, started + timedelta(minutes=12 if late else 0), late)
        if used:
            usage('s-' + task_id, used[0], used[1] if used[2] == 'observed' else None, used[2], owner, now - timedelta(minutes=2))
        if reported:
            host('s-' + task_id, reported[0], reported[1], now - timedelta(minutes=3))
    task('SPRITE-HIRE-001', 'emp-0007', 'in_review', 'Hire-time sprite pipeline')
    task('ART-ROOMS-001', 'emp-0003', 'in_review', 'Brick loft sprite kit')
    task('PLAN-002', 'emp-0001', 'pending', 'Plan the next milestone')
