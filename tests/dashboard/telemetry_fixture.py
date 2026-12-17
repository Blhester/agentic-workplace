"""Synthetic telemetry fixture for the dashboard UI tests (UI-TELEMETRY-001).

Builds a disposable SQLite file with the additive telemetry tables. It never
touches a live organization database.
"""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from agentic_workplace import telemetry as runtime_telemetry

BASE_SCHEMA = '''CREATE TABLE employees(id,definition,status); CREATE TABLE projects(id,definition);
    CREATE TABLE tasks(project,id,owner,status,definition);
    CREATE TABLE sessions(id,project,task,employee,status,created_at,ended_at,checkpoint);
    CREATE TABLE executions(session,status,created_at,ended_at,provider,model,input_tokens,output_tokens,usage_complete);
    CREATE TABLE submissions(id,session,evidence,created_at);
    CREATE TABLE reviews(id,submission,reviewer,decision,evidence,created_at);
    CREATE TABLE messages(id TEXT PRIMARY KEY,project,sender,subject,body,reply_to,created_at);
    CREATE TABLE message_deliveries(message,recipient,delivered_at,received_at,acknowledged_at);'''

LONG_LABEL = 'Codex desktop on bhnode with an intentionally long host label'

# (session, start, minutes, predicted_tokens, predicted_seconds, late, usage, outcome)
# usage is (input, output, completeness) or None; outcome is (status, source) or None.
HISTORY = (
    ('h1', '2026-01-02T10:00:00+00:00', 60, 10000, 3600, 0, (8000, 2000, 'observed'), ('done', 'review')),
    ('h2', '2026-01-04T09:00:00+00:00', 90, 10000, 3600, 0, (6000, 6000, 'observed'), ('done', 'review')),
    ('h3', '2026-01-06T09:00:00+00:00', 60, 10000, 3600, 1, (5000, 5000, 'observed'), ('done', 'review')),
    ('h4', '2026-01-08T09:00:00+00:00', 60, 10000, 3600, 0, None, ('done', 'review')),
    ('h5', '2026-01-10T09:00:00+00:00', 120, 100000, 7200, 0, (100000, 28000, 'observed'), ('sent-back', 'review')),
    ('h6', '2026-01-12T09:00:00+00:00', 60, 10000, 3600, 0, (5000, 5000, 'observed'), ('done', 'review')),
    ('h7', '2026-01-14T09:00:00+00:00', 60, 10000, 3600, 0, (4100, None, 'partial'), ('rework-needed', 'report')),
)


def iso(value):
    return value.isoformat()


def build(path, now=None):
    """Write the fixture to path. Times for presence are relative to now."""
    now = now or datetime.now(timezone.utc)
    db = sqlite3.connect(path)
    try:
        db.executescript(BASE_SCHEMA)
        db.executescript(runtime_telemetry.SCHEMA)
        people = (('emp-0001', 'Oliver Fixture'), ('emp-8002', 'Alex Fixture'),
                  ('emp-8003', 'Casey Fixture'), ('emp-8004', 'Quinn Fixture'))
        for employee_id, name in people:
            db.execute('INSERT INTO employees VALUES (?,?,?)', (employee_id, json.dumps({'name': name, 'role': 'Test role'}), 'active'))
        db.execute('INSERT INTO projects VALUES (?,?)', ('p1', json.dumps({'name': 'Fixture project', 'objective': 'Synthetic data only'})))
        task = lambda task_id, owner, status, title: db.execute(
            'INSERT INTO tasks VALUES (?,?,?,?,?)', ('p1', task_id, owner, status, json.dumps({'title': title})))
        session = lambda sid, task_id, owner, status, start, end: db.execute(
            'INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)', (sid, 'p1', task_id, owner, status, start, end, None))
        host = lambda sid, family, label, reported, heartbeat: db.execute(
            'INSERT INTO session_hosts VALUES (?,?,?,?,?,?)', (sid, family, label, iso(reported), iso(heartbeat) if heartbeat else None, 'host-reported'))
        # Active work: two fresh hosts (Codex +1), one stale host and one unreported claim.
        task('a1', 'emp-8002', 'in_progress', 'Alex current task')
        task('a2', 'emp-8002', 'in_progress', 'Alex second task')
        task('a3', 'emp-8003', 'in_progress', 'Casey current task')
        task('a4', 'emp-8004', 'in_progress', 'Quinn current task')
        started = iso(now - timedelta(hours=3))
        for sid, owner in (('a1', 'emp-8002'), ('a2', 'emp-8002'), ('a3', 'emp-8003'), ('a4', 'emp-8004')):
            session(sid, sid, owner, 'active', started, None)
        host('a1', 'codex', LONG_LABEL, now - timedelta(minutes=30), now - timedelta(seconds=60))
        host('a2', 'grok-bot', 'Grok Bot box', now - timedelta(minutes=5), None)
        host('a3', 'codex', 'Codex laptop', now - timedelta(hours=2), None)
        # Alex's completed history: a series with gaps (complete, complete, late, unreported, complete, complete, partial).
        for sid, start, minutes, tokens, seconds, late, usage, outcome in HISTORY:
            begin = datetime.fromisoformat(start)
            end = begin + timedelta(minutes=minutes)
            task(sid, 'emp-8002', 'completed', 'History ' + sid)
            session(sid, sid, 'emp-8002', 'submitted', iso(begin), iso(end))
            committed = begin + timedelta(minutes=10) if late else begin
            db.execute('INSERT INTO session_predictions VALUES (?,?,?,?,?)', (sid, tokens, seconds, iso(committed), late))
            if usage:
                db.execute('INSERT INTO session_usage_reports(session,input_tokens,output_tokens,completeness,reported_by,reported_at) VALUES (?,?,?,?,?,?)',
                           (sid, usage[0], usage[1], usage[2], 'emp-8002', iso(end)))
            db.execute('INSERT INTO session_outcomes(session,status,source,recorded_at,review) VALUES (?,?,?,?,?)',
                       (sid, outcome[0], outcome[1], iso(end + timedelta(hours=1)), None))
        # Casey: an API-runner execution that explicitly recorded zero tokens.
        task('z1', 'emp-8003', 'completed', 'Zero token run')
        session('z1', 'z1', 'emp-8003', 'submitted', '2026-01-03T09:00:00+00:00', '2026-01-03T09:05:00+00:00')
        db.execute('INSERT INTO executions VALUES (?,?,?,?,?,?,?,?,?)',
                   ('z1', 'completed', '2026-01-03T09:00:00+00:00', '2026-01-03T09:05:00+00:00', 'fixture', 'fixture-model', 0, 0, 1))
        db.commit()
    finally:
        db.close()
    return path
