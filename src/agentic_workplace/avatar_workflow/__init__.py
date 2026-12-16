"""Explicit local avatar requests; separate from task and employment state."""
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import xml.etree.ElementTree as ET

ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}\Z')
ASSET = re.compile(r'avatars/[A-Za-z0-9][A-Za-z0-9_-]{0,79}-idle\.svg\Z')
NAMESPACE = '{http://www.w3.org/2000/svg}'


class AvatarError(ValueError):
    pass


def identifier(value, label):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise AvatarError(f'Invalid {label}')
    return value


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def asset_bytes(root, relative):
    """Read only a small local pixel SVG; reject active or external content."""
    if not isinstance(relative, str) or not ASSET.fullmatch(relative):
        raise AvatarError('Asset must be avatars/<request-id>-idle.svg')
    base = Path(root).resolve(); target = (base / relative).resolve()
    if not target.is_relative_to(base):
        raise AvatarError('Asset is outside the asset directory')
    try:
        with target.open('rb') as stream:
            content = stream.read(65537)
    except OSError as exc:
        raise AvatarError('Avatar asset is unavailable') from exc
    if len(content) > 65536 or b'<!doctype' in content.lower() or b'<!entity' in content.lower():
        raise AvatarError('Avatar asset is too large or has unsupported declarations')
    try:
        tree = ET.fromstring(content)
    except ET.ParseError as exc:
        raise AvatarError('Invalid avatar SVG') from exc
    if tree.tag != NAMESPACE+'svg' or tree.get('viewBox') != '0 0 32 48':
        raise AvatarError('Avatar must be a 32 by 48 SVG')
    allowed = {'svg','g','rect','style'}
    attrs = {'viewBox','role','aria-label','class','fill','height','width','x','y'}
    for element in tree.iter():
        if not element.tag.startswith(NAMESPACE) or element.tag[len(NAMESPACE):] not in allowed:
            raise AvatarError('Avatar contains unsupported SVG elements')
        if any(key not in attrs for key in element.attrib):
            raise AvatarError('Avatar contains unsupported SVG attributes')
        for value in element.attrib.values():
            if any(part in value.lower() for part in ('url(', 'http:', 'https:', 'javascript:', '\\')):
                raise AvatarError('Avatar contains external or escaped references')
        if element.tag == NAMESPACE+'style':
            style = ''.join(element.itertext())
            if not re.fullmatch(r'[A-Za-z0-9\s.#,:;(){}%_+@\-]*', style):
                raise AvatarError('Avatar stylesheet contains unsupported characters')
            if any(part in style.lower() for part in ('url(', '@import', 'http:', 'https:')):
                raise AvatarError('Avatar stylesheet contains external references')
    return content


DDL = '''CREATE TABLE IF NOT EXISTS avatar_requests (
    id TEXT PRIMARY KEY, employee TEXT NOT NULL REFERENCES employees(id),
    artist TEXT NOT NULL REFERENCES employees(id), requester TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('onboarding','personalization')),
    notes TEXT NOT NULL, supersedes TEXT REFERENCES avatar_requests(id),
    status TEXT NOT NULL CHECK(status IN ('pending','proposed','completed')),
    asset TEXT, asset_sha256 TEXT, reviewer TEXT, created_at TEXT NOT NULL,
    proposed_at TEXT, approved_at TEXT)'''


class AvatarWorkflow:
    def __init__(self, organization, assets):
        self.root = Path(organization).resolve()
        self.database = self.root / 'orchestration/runtime/workplace.sqlite3'
        self.assets = Path(assets).resolve()

    @contextmanager
    def transaction(self):
        if not self.database.is_file():
            raise AvatarError('Organization database does not exist')
        db = sqlite3.connect(self.database.as_uri()+'?mode=rw',uri=True,timeout=10,isolation_level=None)
        db.row_factory = sqlite3.Row; db.execute('PRAGMA foreign_keys=ON')
        try:
            db.execute('BEGIN IMMEDIATE'); db.execute(DDL)
            yield db
            db.commit()
        except BaseException:
            db.rollback(); raise
        finally:
            db.close()

    def employee(self, db, employee):
        identifier(employee,'employee')
        row = db.execute('SELECT id,status FROM employees WHERE id=?',(employee,)).fetchone()
        if not row or row['status'] != 'active':
            raise AvatarError('Employee must be registered and active')
        return row

    def request(self, request, employee, artist, requester, notes, *, kind='personalization', supersedes=None):
        identifier(request,'request'); identifier(requester,'requester')
        if kind not in ('onboarding','personalization'):
            raise AvatarError('Invalid request kind')
        if requester not in (employee,'owner'):
            raise AvatarError('Only the employee or owner can request personalization')
        if not isinstance(notes,str) or len(notes.encode('utf-8')) > 4000 or (kind == 'personalization' and not notes.strip()):
            raise AvatarError('Personalization notes must be nonempty and at most 4000 bytes')
        if supersedes is not None: identifier(supersedes,'prior request')
        with self.transaction() as db:
            self.employee(db,employee); self.employee(db,artist)
            if supersedes:
                prior = db.execute('SELECT employee FROM avatar_requests WHERE id=?',(supersedes,)).fetchone()
                if not prior or prior['employee'] != employee:
                    raise AvatarError('Prior request must belong to this employee')
            prior = db.execute('SELECT * FROM avatar_requests WHERE id=?',(request,)).fetchone()
            values = (employee,artist,requester,kind,notes,supersedes)
            if prior:
                if tuple(prior[k] for k in ('employee','artist','requester','kind','notes','supersedes')) != values:
                    raise AvatarError('Request ID already used with different content')
                return {'id':request,'status':prior['status'],'created':False}
            db.execute('''INSERT INTO avatar_requests(id,employee,artist,requester,kind,notes,supersedes,status,created_at)
                          VALUES (?,?,?,?,?,?,?,'pending',?)''',(request,*values,timestamp()))
        return {'id':request,'status':'pending','created':True}

    def scan(self, artist):
        """Explicitly queue existing active employees lacking a manifest avatar."""
        identifier(artist,'artist')
        manifest = self.assets/'manifest.json'
        try:
            data = json.loads(manifest.read_text(encoding='utf-8'))
        except (OSError,ValueError) as exc:
            raise AvatarError('A valid art manifest is required before scanning') from exc
        avatars = data.get('avatars') if isinstance(data,dict) and data.get('version') == 1 else None
        if not isinstance(avatars,dict): raise AvatarError('Invalid art manifest')
        created = []
        with self.transaction() as db:
            self.employee(db,artist)
            for row in db.execute("SELECT id FROM employees WHERE status='active' ORDER BY id").fetchall():
                employee = row['id']; entry = avatars.get(employee)
                try:
                    if isinstance(entry,dict):
                        asset_bytes(self.assets,entry.get('idle'))
                        continue
                except AvatarError:
                    pass
                if db.execute("SELECT 1 FROM avatar_requests WHERE employee=? AND (kind='onboarding' OR status='completed')",(employee,)).fetchone():
                    continue
                request = 'onboard-'+hashlib.sha256(employee.encode()).hexdigest()[:32]
                db.execute('''INSERT INTO avatar_requests(id,employee,artist,requester,kind,notes,status,created_at)
                              VALUES (?,?,?,'owner','onboarding','','pending',?)''',(request,employee,artist,timestamp()))
                created.append(request)
        return {'created':created}

    def list(self, artist, status=None):
        identifier(artist,'artist')
        if status not in (None,'pending','proposed','completed'): raise AvatarError('Invalid status')
        with self.transaction() as db:
            self.employee(db,artist)
            where=' AND status=?' if status else ''
            return [dict(row) for row in db.execute('SELECT * FROM avatar_requests WHERE artist=?'+where+' ORDER BY created_at,id', (artist,status) if status else (artist,))]

    def fulfill(self, request, artist, asset):
        identifier(request,'request'); identifier(artist,'artist')
        if asset != f'avatars/{request}-idle.svg':
            raise AvatarError('Asset filename must match the request ID')
        content = asset_bytes(self.assets,asset); digest = hashlib.sha256(content).hexdigest()
        with self.transaction() as db:
            self.employee(db,artist)
            row = db.execute('SELECT * FROM avatar_requests WHERE id=?',(request,)).fetchone()
            if not row or row['artist'] != artist: raise AvatarError('Request not assigned to this artist')
            self.employee(db,row['employee'])
            if row['status'] != 'pending':
                if row['asset'] == asset and row['asset_sha256'] == digest:
                    return {'id':request,'status':row['status'],'sha256':digest,'changed':False}
                raise AvatarError('Request already has a different fulfillment')
            db.execute("UPDATE avatar_requests SET status='proposed',asset=?,asset_sha256=?,proposed_at=? WHERE id=?",(asset,digest,timestamp(),request))
        return {'id':request,'status':'proposed','sha256':digest,'changed':True}

    def approve(self, request, reviewer):
        identifier(request,'request'); identifier(reviewer,'reviewer')
        with self.transaction() as db:
            row = db.execute('SELECT * FROM avatar_requests WHERE id=?',(request,)).fetchone()
            if not row or row['status'] not in ('proposed','completed'): raise AvatarError('A proposed fulfillment is required')
            if reviewer == row['artist']: raise AvatarError('Artist cannot approve their own fulfillment')
            if reviewer != 'owner': self.employee(db,reviewer)
            self.employee(db,row['employee'])
            if hashlib.sha256(asset_bytes(self.assets,row['asset'])).hexdigest() != row['asset_sha256']:
                raise AvatarError('Asset changed after fulfillment')
            if row['status'] == 'completed':
                if row['reviewer'] != reviewer: raise AvatarError('Fulfillment was already reviewed')
                return {'id':request,'status':'completed','changed':False}
            db.execute("UPDATE avatar_requests SET status='completed',reviewer=?,approved_at=? WHERE id=?",(reviewer,timestamp(),request))
        return {'id':request,'status':'completed','changed':True}
