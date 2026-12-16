"""Transactional employee inboxes and durable wakeup requests.

The local operator is trusted; employee identifiers are not authentication.
Fetching records an attempt, not proof of receipt. Receipt is explicit.
Wakeups are durable requests, never evidence that a process was launched.
"""
import hashlib
import json
from .engine import encode, now, dismissal_exclusion
from .validation import WorkplaceError, identifier, mapping, nonempty, strings

DDL = (
    """CREATE TABLE IF NOT EXISTS messages (
      id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
      sender TEXT NOT NULL, subject TEXT NOT NULL, body TEXT NOT NULL,
      reply_to TEXT REFERENCES messages(id), request_sha256 TEXT NOT NULL,
      created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS message_deliveries (
      message TEXT NOT NULL REFERENCES messages(id), recipient TEXT NOT NULL,
      delivered_at TEXT, acknowledged_at TEXT, PRIMARY KEY(message,recipient))""",
    """CREATE TABLE IF NOT EXISTS message_wakeups (
      message TEXT NOT NULL, recipient TEXT NOT NULL, created_at TEXT NOT NULL,
      PRIMARY KEY(message,recipient), FOREIGN KEY(message,recipient)
      REFERENCES message_deliveries(message,recipient))""",
    """CREATE TRIGGER IF NOT EXISTS messages_immutable_update BEFORE UPDATE ON messages
       BEGIN SELECT RAISE(ABORT,'message content is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS messages_immutable_delete BEFORE DELETE ON messages
       BEGIN SELECT RAISE(ABORT,'message content is immutable'); END""",
)


def prepare(db):
    for statement in DDL:
        db.execute(statement)
    columns = {row[1] for row in db.execute('PRAGMA table_info(message_deliveries)')}
    if 'received_at' not in columns:
        db.execute('ALTER TABLE message_deliveries ADD COLUMN received_at TEXT')


class Mail:
    def __init__(self, engine):
        self.engine = engine

    def send(self, definition):
        mapping(definition, 'message')
        msg_id = identifier(definition.get('id'), 'message id')
        project = identifier(definition.get('project'), 'project')
        sender = identifier(definition.get('sender'), 'sender')
        recipients = strings(definition.get('recipients'), 'recipients', required=True)
        for recipient in recipients:
            identifier(recipient, 'recipient')
        subject = nonempty(definition.get('subject'), 'subject', 500)
        body = nonempty(definition.get('body'), 'body', 8000)
        reply_to = definition.get('reply_to')
        if reply_to is not None:
            identifier(reply_to, 'reply_to')
        canonical = {'id': msg_id, 'project': project, 'sender': sender,
                     'recipients': sorted(recipients), 'subject': subject,
                     'body': body, 'reply_to': reply_to}
        digest = hashlib.sha256(json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
        with self.engine.connection(write=True) as db:
            prepare(db)
            existing = db.execute('SELECT request_sha256 FROM messages WHERE id=?', (msg_id,)).fetchone()
            if existing:
                if existing[0] != digest:
                    raise WorkplaceError('Message ID already used with different content or recipients')
                return {'id': msg_id, 'created': False}
            record = db.execute('SELECT definition FROM projects WHERE id=?', (project,)).fetchone()
            if not record:
                raise WorkplaceError('Unknown project')
            members = set(json.loads(record[0])['team'])
            for person in [sender, *recipients]:
                if person != 'owner':
                    self.engine.employee(db, person)
                    if person not in members:
                        raise WorkplaceError('Message participant is not on the project team')
            if reply_to:
                parent = db.execute('SELECT sender,project FROM messages WHERE id=?', (reply_to,)).fetchone()
                if not parent or parent['project'] != project:
                    raise WorkplaceError('Unknown response target in project')
                addressed = db.execute('SELECT 1 FROM message_deliveries WHERE message=? AND recipient=?', (reply_to, sender)).fetchone()
                if not addressed or parent['sender'] not in recipients:
                    raise WorkplaceError('A reply must come from a recipient and address the original sender')
            timestamp = now()
            db.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)', (msg_id, project, sender, subject, body, reply_to, digest, timestamp))
            db.executemany('INSERT INTO message_deliveries(message,recipient) VALUES (?,?)', [(msg_id, r) for r in recipients])
            db.executemany('INSERT INTO message_wakeups VALUES (?,?,?)', [(msg_id, r, timestamp) for r in recipients if r != 'owner'])
        return {'id': msg_id, 'created': True}

    def inbox(self, recipient, project, *, unread=False, limit=20, message=None, after=None):
        identifier(recipient, 'recipient'); identifier(project, 'project')
        if message is not None:
            identifier(message, 'message')
        if after is not None:
            identifier(after, 'after')
        if type(limit) is not int or not 1 <= limit <= 20:
            raise WorkplaceError('Inbox limit must be between 1 and 20')
        with self.engine.connection(write=True) as db:
            prepare(db)
            if recipient != 'owner':
                self.engine.employee(db, recipient)
            where = 'AND d.acknowledged_at IS NULL' if unread else ''
            if unread:
                where += dismissal_exclusion(db, 'm.id')
            if message is not None:
                where += ' AND m.id=?'
            parameters = [recipient, project]
            if message is not None:
                parameters.append(message)
            if after is not None:
                cursor = db.execute('SELECT m.rowid FROM messages m JOIN message_deliveries d ON d.message=m.id WHERE m.id=? AND d.recipient=? AND m.project=?', (after,recipient,project)).fetchone()
                if not cursor:
                    raise WorkplaceError('Inbox cursor not found for recipient in project')
                where += ' AND m.rowid>?'
                parameters.append(cursor[0])
            parameters.append(limit)
            rows = db.execute(f'''SELECT m.id,m.project,m.sender,m.subject,m.body,m.reply_to,m.created_at,
                d.delivered_at,d.acknowledged_at,COALESCE(d.received_at,d.acknowledged_at) AS received_at FROM messages m JOIN message_deliveries d ON d.message=m.id
                WHERE d.recipient=? AND m.project=? {where} ORDER BY m.rowid LIMIT ?''', parameters).fetchall()
            timestamp = now()
            for row in rows:
                db.execute('UPDATE message_deliveries SET delivered_at=COALESCE(delivered_at,?) WHERE message=? AND recipient=?', (timestamp,row['id'],recipient))
            return [{**dict(row), 'delivered_at': row['delivered_at'] or timestamp,
                     'fetch_attempted_at': row['delivered_at'] or timestamp} for row in rows]

    def read(self, recipient, project, message):
        rows = self.inbox(recipient, project, limit=1, message=message)
        if not rows:
            raise WorkplaceError('Message not found for recipient in project')
        return rows[0]

    def receipt(self, recipient, message, *, project=None):
        identifier(recipient, 'recipient'); identifier(message, 'message')
        if project is not None:
            identifier(project, 'project')
        with self.engine.connection(write=True) as db:
            prepare(db)
            row = db.execute('SELECT d.delivered_at,d.received_at,d.acknowledged_at,m.project FROM message_deliveries d JOIN messages m ON m.id=d.message WHERE d.message=? AND d.recipient=?', (message,recipient)).fetchone()
            if row and project is not None and row['project'] != project:
                raise WorkplaceError('Message is outside the current project')
            if not row or not row['delivered_at']:
                raise WorkplaceError('Message must be fetched by this recipient before receipt')
            timestamp = row['received_at'] or row['acknowledged_at'] or now()
            db.execute('UPDATE message_deliveries SET received_at=COALESCE(received_at,?) WHERE message=? AND recipient=?', (timestamp,message,recipient))
        return {'message': message, 'recipient': recipient, 'received_at': timestamp}

    def acknowledge(self, recipient, message, *, project=None):
        identifier(recipient, 'recipient'); identifier(message, 'message')
        if project is not None:
            identifier(project, 'project')
        with self.engine.connection(write=True) as db:
            prepare(db)
            row = db.execute('SELECT d.delivered_at,d.acknowledged_at,m.project FROM message_deliveries d JOIN messages m ON m.id=d.message WHERE d.message=? AND d.recipient=?', (message,recipient)).fetchone()
            if row and project is not None and row['project'] != project:
                raise WorkplaceError('Message is outside the current project')
            if not row or not row['delivered_at']:
                raise WorkplaceError('Message must be delivered to this recipient before acknowledgement')
            timestamp = row['acknowledged_at'] or now()
            db.execute('UPDATE message_deliveries SET acknowledged_at=?,received_at=COALESCE(received_at,?) WHERE message=? AND recipient=?', (timestamp,timestamp,message,recipient))
        return {'message': message, 'recipient': recipient, 'acknowledged_at': timestamp}

    def status(self, sender, message):
        identifier(sender, 'sender'); identifier(message, 'message')
        with self.engine.connection(write=True) as db:
            prepare(db)
            msg = db.execute('SELECT id,project,sender,subject,created_at FROM messages WHERE id=? AND sender=?', (message,sender)).fetchone()
            if not msg:
                raise WorkplaceError('Message not found for sender')
            deliveries = [dict(r) for r in db.execute('SELECT recipient,delivered_at,acknowledged_at,COALESCE(received_at,acknowledged_at) AS received_at FROM message_deliveries WHERE message=? ORDER BY recipient', (message,))]
            for delivery in deliveries:
                delivery['fetch_attempted_at'] = delivery['delivered_at']
            responses = [dict(r) for r in db.execute('SELECT id,sender,created_at FROM messages WHERE reply_to=? ORDER BY created_at,id', (message,))]
            return {**dict(msg), 'deliveries': deliveries, 'responses': responses}

    def wakeups(self, recipient):
        identifier(recipient, 'recipient')
        with self.engine.connection(write=True) as db:
            prepare(db)
            self.engine.employee(db, recipient)
            condition = dismissal_exclusion(db, 'w.message')
            return [dict(r) for r in db.execute(
                "SELECT w.message,w.recipient,w.created_at FROM message_wakeups w "
                "JOIN message_deliveries d ON d.message=w.message AND d.recipient=w.recipient "
                "WHERE w.recipient=? AND d.acknowledged_at IS NULL " + condition + " ORDER BY w.created_at,w.message",
                (recipient,))]
