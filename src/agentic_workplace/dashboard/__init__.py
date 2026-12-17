"""Local, read-only snapshot for the workplace dashboard."""
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .rooms import project as project_rooms
from .telemetry import empty as empty_telemetry, project as project_telemetry


def conversations(database, project='', participant='', before=None, limit=20, root=None):
    """Read persisted communication without fetching, acknowledging or modifying it."""
    if not 1 <= limit <= 50 or (before is not None and before < 1):
        raise ValueError('Invalid page')
    path = Path(database).resolve(strict=True)
    db = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA query_only=ON'); db.execute('BEGIN')
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'messages', 'message_deliveries'}.issubset(tables):
            return {'items': [], 'next_before': None}
        columns = {r[1] for r in db.execute('PRAGMA table_info(message_deliveries)')}
        received = 'd.received_at' if 'received_at' in columns else 'NULL'
        tree = '''WITH RECURSIVE tree(root,id) AS (
            SELECT id,id FROM messages WHERE reply_to IS NULL
            UNION SELECT tree.root,m.id FROM messages m
            JOIN tree ON m.reply_to=tree.id) '''
        if root is not None:
            if not db.execute('SELECT 1 FROM messages WHERE id=? AND reply_to IS NULL',(root,)).fetchone():
                return None
            sql = tree + '''SELECT m.rowid seq,m.id,m.project,m.sender,m.subject,m.body,m.reply_to,m.created_at
                FROM tree JOIN messages m ON m.id=tree.id WHERE tree.root=? AND (? IS NULL OR m.rowid<?)
                ORDER BY m.rowid DESC LIMIT ?'''
            rows = list(db.execute(sql,(root,before,before,limit+1)))
            more = len(rows)>limit; rows=rows[:limit]; items=[]
            for row in rows:
                item=dict(row)
                item['deliveries']=[dict(r) for r in db.execute(f'''SELECT d.recipient,d.delivered_at AS fetch_attempted_at,
                    {received} AS received_at,d.acknowledged_at FROM message_deliveries d WHERE d.message=? ORDER BY d.recipient''',(item['id'],))]
                items.append(item)
            return {'items':list(reversed(items)),'next_before':rows[-1]['seq'] if more else None}
        sql = tree + '''SELECT tree.root,MAX(m.rowid) latest,COUNT(*) count
            FROM tree JOIN messages m ON m.id=tree.id JOIN messages r ON r.id=tree.root
            WHERE (?='' OR r.project=?) AND (?='' OR EXISTS (
                SELECT 1 FROM tree t2 JOIN messages m2 ON m2.id=t2.id
                LEFT JOIN message_deliveries d2 ON d2.message=m2.id
                WHERE t2.root=tree.root AND (m2.sender=? OR d2.recipient=?)))
            GROUP BY tree.root HAVING (? IS NULL OR MAX(m.rowid)<?) ORDER BY latest DESC LIMIT ?'''
        rows=list(db.execute(sql,(project,project,participant,participant,participant,before,before,limit+1)))
        more=len(rows)>limit; rows=rows[:limit]; items=[]
        for row in rows:
            initial=db.execute('SELECT project,subject FROM messages WHERE id=?',(row['root'],)).fetchone()
            latest=db.execute('SELECT sender,body,created_at FROM messages WHERE rowid=?',(row['latest'],)).fetchone()
            participants=[r[0] for r in db.execute(tree + '''SELECT DISTINCT person FROM (
                SELECT m.sender person FROM tree JOIN messages m ON m.id=tree.id WHERE tree.root=?
                UNION SELECT d.recipient person FROM tree JOIN message_deliveries d ON d.message=tree.id WHERE tree.root=?) ORDER BY person''',(row['root'],row['root']))]
            items.append({'root':row['root'],'project':initial['project'],'subject':initial['subject'],
                          'latest':row['latest'],'count':row['count'],'sender':latest['sender'],
                          'preview':latest['body'][:180],'timestamp':latest['created_at'],'participants':participants})
        return {'items':items,'next_before':rows[-1]['latest'] if more else None}
    finally:
        db.close()


def _note(text):
    """Bound and mask common credential patterns; not a complete secret detector."""
    if not isinstance(text, str):
        return ''
    text = re.sub(r'(?i)\b(sk-[a-z0-9_-]{16,}|bearer\s+[a-z0-9._~+/-]{12,})', '[redacted]', text)
    text = re.sub(r'(?im)\b([a-z0-9_]*(?:api[_-]?key|secret|password|token)[a-z0-9_]*\s*[:=]\s*)([^\s,;]+)', r'\1[redacted]', text)
    return text[:6000] + ('\n[Note shortened]' if len(text) > 6000 else '')


def task_history(database, project, task):
    """Selected task's saved evidence, checkpoints and decisions, never transcripts."""
    path = Path(database).resolve(strict=True)
    connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute('PRAGMA query_only=ON')
        connection.execute('BEGIN')
        if not connection.execute('SELECT 1 FROM tasks WHERE project=? AND id=?', (project, task)).fetchone():
            return None
        tables={row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        columns={row[1] for row in connection.execute('PRAGMA table_info(sessions)')}
        checkpoints=[]
        if 'checkpoint' in columns:
            checkpoints=[{'session':row['id'],'timestamp':row['created_at'],'text':_note(row['checkpoint'])} for row in connection.execute('''
                SELECT id,created_at,checkpoint FROM sessions WHERE project=? AND task=? AND checkpoint<>'' ORDER BY rowid DESC LIMIT 10''',(project,task))]
        submissions=[]; reviews=[]
        if 'submissions' in tables:
            submissions=[{'id':row['id'],'timestamp':row['created_at'],'text':_note(row['evidence'])} for row in connection.execute('''
                SELECT b.id,b.created_at,b.evidence FROM submissions b JOIN sessions s ON s.id=b.session
                WHERE s.project=? AND s.task=? ORDER BY b.id DESC LIMIT 10''',(project,task))]
        if 'reviews' in tables and 'submissions' in tables:
            reviews=[{'submission':row['submission'],'reviewer':row['reviewer'],'decision':row['decision'],'timestamp':row['created_at'],'text':_note(row['evidence'])} for row in connection.execute('''
                SELECT r.submission,r.reviewer,r.decision,r.created_at,r.evidence FROM reviews r
                JOIN submissions b ON b.id=r.submission JOIN sessions s ON s.id=b.session
                WHERE s.project=? AND s.task=? ORDER BY r.id DESC LIMIT 10''',(project,task))]
        connection.commit()
        return {'project':project,'task':task,'checkpoints':checkpoints,'submissions':submissions,'reviews':reviews}
    finally:
        connection.close()


TOOLS = {
    'read_file':'file read', 'write_file':'file write', 'list_files':'file listing',
    'search_memory':'memory search', 'read_memory':'memory read',
    'message_inbox':'inbox fetch', 'message_history':'message history fetch',
    'message_read':'message read', 'message_receipt':'message receipt',
    'message_ack':'message acknowledgment', 'message_send':'message send',
    'save_checkpoint':'checkpoint', 'submit_work':'submission',
}


def activity(connection):
    """Return bounded, content-free facts from persisted timestamps only."""
    tables={row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    events=[]
    def add(timestamp, employee, project, task, source, text):
        if not isinstance(timestamp,str): return
        try:
            parsed=datetime.fromisoformat(timestamp.replace('Z','+00:00'))
            if parsed.tzinfo is None: return
        except ValueError: return
        events.append({'timestamp':timestamp,'employee':employee,'project':project,'task':task,'source':source,'text':text,'_sort':parsed.timestamp()})
    for row in connection.execute('SELECT employee,project,task,created_at,ended_at,status FROM sessions ORDER BY rowid DESC LIMIT 40'):
        add(row['created_at'],row['employee'],row['project'],row['task'],'session','Session created')
        if row['ended_at']:
            add(row['ended_at'],row['employee'],row['project'],row['task'],'session',f"Session ended: {row['status']}")
    if 'executions' in tables:
        for row in connection.execute('''SELECT s.employee,s.project,s.task,e.created_at,e.ended_at,e.status
            FROM executions e JOIN sessions s ON s.id=e.session ORDER BY e.rowid DESC LIMIT 40'''):
            add(row['created_at'],row['employee'],row['project'],row['task'],'execution','Execution record created')
            if row['ended_at']:
                add(row['ended_at'],row['employee'],row['project'],row['task'],'execution',f"Execution ended: {row['status']}")
    if 'execution_events' in tables:
        for row in connection.execute('''SELECT s.employee,s.project,s.task,e.created_at,
            CASE WHEN json_valid(e.payload) THEN json_extract(e.payload,'$.name') END AS tool,
            CASE WHEN json_valid(e.payload) THEN json_type(e.payload,'$.is_error') END AS error_type
            FROM execution_events e JOIN sessions s ON s.id=e.session
            WHERE e.type='tool_result' ORDER BY e.id DESC LIMIT 40'''):
            if row['tool'] in TOOLS and row['error_type'] in ('true','false'):
                outcome='error' if row['error_type']=='true' else 'success'
                add(row['created_at'],row['employee'],row['project'],row['task'],'execution event',f"Recorded {TOOLS[row['tool']]} result: {outcome}")
    if 'submissions' in tables:
        for row in connection.execute('''SELECT s.employee,s.project,s.task,b.created_at FROM submissions b
            JOIN sessions s ON s.id=b.session ORDER BY b.id DESC LIMIT 40'''):
            add(row['created_at'],row['employee'],row['project'],row['task'],'submission','Work submitted for review')
    if 'reviews' in tables and 'submissions' in tables:
        for row in connection.execute('''SELECT s.employee,s.project,s.task,r.created_at,r.decision FROM reviews r
            JOIN submissions b ON b.id=r.submission JOIN sessions s ON s.id=b.session ORDER BY r.id DESC LIMIT 40'''):
            if row['decision'] in ('accept','reject'):
                add(row['created_at'],row['employee'],row['project'],row['task'],'review',f"Review recorded: {row['decision']}")
    ordered=sorted(events,key=lambda item:item['_sort'],reverse=True)[:60]
    for item in ordered: del item['_sort']
    return ordered


def snapshot(database):
    path = Path(database).resolve(strict=True)
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5, isolation_level=None)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only=ON")
        connection.execute("BEGIN")
        tables={row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        approved={}
        if 'avatar_requests' in tables:
            for row in connection.execute("SELECT id,employee,asset_sha256 FROM avatar_requests WHERE status='completed' ORDER BY approved_at DESC,rowid DESC"):
                if row['employee'] not in approved:
                    approved[row['employee']]={'request':row['id'],'sha256':row['asset_sha256']}
        employees = []
        for row in connection.execute("SELECT id, definition, status FROM employees ORDER BY id"):
            identity = json.loads(row["definition"])
            employees.append({"id": row["id"], "name": identity.get("name"), "role": identity.get("role"),
                              "department": identity.get("department"), "status": row["status"],
                              "approved_avatar": approved.get(row['id'])})
        projects = []
        for row in connection.execute("SELECT id, definition FROM projects ORDER BY id"):
            definition = json.loads(row["definition"])
            projects.append({"id": row["id"], "name": definition.get("name"), "objective": definition.get("objective")})
        tasks = []
        for row in connection.execute("SELECT project, id, owner, status, definition FROM tasks ORDER BY project, id"):
            definition = json.loads(row["definition"])
            status = row['status']
            if status == 'in_review' and 'review_dismissals' in tables and connection.execute('''SELECT 1 FROM review_dismissals rd
                JOIN submissions b ON b.id=rd.submission JOIN sessions s ON s.id=b.session
                WHERE s.project=? AND s.task=? AND b.id=(SELECT MAX(b2.id) FROM submissions b2
                JOIN sessions s2 ON s2.id=b2.session WHERE s2.project=s.project AND s2.task=s.task)''',
                (row['project'],row['id'])).fetchone():
                status = 'dismissed'
            tasks.append({"project": row["project"], "id": row["id"], "owner": row["owner"],
                          "status": status, "title": definition.get("title")})
        sessions = [dict(row) for row in connection.execute(
            "SELECT id, project, task, employee, status, created_at, ended_at FROM sessions ORDER BY rowid DESC")]
        executions = [dict(row) for row in connection.execute(
            "SELECT session, status, created_at, ended_at FROM executions ORDER BY created_at DESC")]
        events = activity(connection)
        generated_at = datetime.now(timezone.utc).isoformat()
        try:
            telemetry = project_telemetry(connection, generated_at)
        except (sqlite3.DatabaseError, ValueError, TypeError, KeyError):
            telemetry = empty_telemetry(generated_at)
            telemetry["telemetry"]["error"] = "Telemetry records could not be read"
        rooms = project_rooms(employees, tasks, sessions, telemetry)
        connection.commit()
        return {"generated_at": generated_at, "employees": employees,
                "projects": projects, "tasks": tasks, "sessions": sessions, "executions": executions,
                "activity": events, **telemetry, **rooms}
    finally:
        connection.close()
