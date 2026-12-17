"""Serve the dashboard on loopback; no mutation endpoints."""
import argparse
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import snapshot, task_history, conversations
from .learnings import catalog
from ..avatar_workflow import AvatarError, asset_bytes
from .room_assets import ROOMS_KIT, Unavailable, kit_file, kit_manifest, room_avatar, room_sprite

ROOT = Path(__file__).resolve().parents[3] / "dashboard"
DEFAULT_ASSETS = ROOT.parent / "assets/workplace"
FILES = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/style.css": ("style.css", "text/css; charset=utf-8")}


def handler(database, assets=DEFAULT_ASSETS, rooms_kit=ROOMS_KIT):
    asset_root = Path(assets).resolve()
    kit_root = Path(rooms_kit).resolve()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if urlsplit(self.path).path == '/api/learnings':
                if urlsplit(self.path).query:
                    body, status = b'{"error":"Invalid learnings request"}', 400
                else:
                    try:
                        body = json.dumps(catalog(database), ensure_ascii=False, default=str).encode('utf-8')
                        status = 200
                    except Exception:
                        body, status = b'{"error":"Learnings unavailable"}', 503
                content_type = 'application/json; charset=utf-8'
            elif self.path == "/api/snapshot":
                try:
                    data = snapshot(database)
                    # Browsers may reuse a decoded image even with no-store. Verify
                    # the approved bytes on every snapshot, so the next poll drops
                    # a missing or changed asset without relying on an image fetch.
                    for employee in data['employees']:
                        approved = employee.get('approved_avatar')
                        if approved:
                            try:
                                content = asset_bytes(asset_root, f"avatars/{approved['request']}-idle.svg")
                                if hashlib.sha256(content).hexdigest() != approved['sha256']:
                                    employee['approved_avatar'] = None
                            except (AvatarError, KeyError, TypeError):
                                employee['approved_avatar'] = None
                        # V2 rooms: approved generated sprite or the neutral placeholder (UI-ROOMS-001).
                        employee['room_avatar'] = room_avatar(database, asset_root, employee.get('id'))
                    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
                    status, content_type = 200, "application/json; charset=utf-8"
                except Exception:
                    # Keep database paths and exception text out of HTTP responses.
                    body = b'{"error":"Snapshot unavailable"}'
                    status, content_type = 503, "application/json; charset=utf-8"
            elif urlsplit(self.path).path in ('/api/inbox', '/api/conversation'):
                endpoint=urlsplit(self.path).path
                params=parse_qs(urlsplit(self.path).query,keep_blank_values=True)
                allowed={'project','participant','before'} if endpoint=='/api/inbox' else {'root','before'}
                valid=set(params).issubset(allowed) and all(len(v)==1 for v in params.values())
                valid=valid and (endpoint!='/api/conversation' or bool(params.get('root',[''])[0]))
                for key in ('project','participant','root'):
                    value=params.get(key,[''])[0]
                    valid=valid and (not value or bool(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,127}',value)))
                cursor=params.get('before',[''])[0]
                valid=valid and (not cursor or (cursor.isascii() and cursor.isdigit() and 0<int(cursor)<=9223372036854775807))
                if not valid:
                    body,status,content_type=b'{"error":"Invalid inbox request"}',400,'application/json; charset=utf-8'
                else:
                    try:
                        result=conversations(database,project=params.get('project',[''])[0],participant=params.get('participant',[''])[0],before=int(cursor) if cursor else None,root=params.get('root',[None])[0])
                        body=json.dumps(result if result is not None else {'error':'Conversation not found'},ensure_ascii=False).encode('utf-8')
                        status,content_type=(200 if result is not None else 404),'application/json; charset=utf-8'
                    except (OSError,sqlite3.Error,ValueError):
                        body,status,content_type=b'{"error":"Inbox unavailable"}',503,'application/json; charset=utf-8'
            elif urlsplit(self.path).path == '/api/history':
                params = parse_qs(urlsplit(self.path).query, keep_blank_values=True, strict_parsing=False)
                if set(params) != {'project', 'task'} or any(len(params[k]) != 1 or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', params[k][0]) for k in ('project','task')):
                    body,status,content_type=b'{"error":"Invalid task"}',400,'application/json; charset=utf-8'
                else:
                    try:
                        result=task_history(database,params['project'][0],params['task'][0])
                        body=json.dumps(result if result is not None else {'error':'Task not found'},ensure_ascii=False).encode('utf-8')
                        status,content_type=(200 if result is not None else 404),'application/json; charset=utf-8'
                    except (OSError,sqlite3.Error,ValueError):
                        body,status,content_type=b'{"error":"History unavailable"}',503,'application/json; charset=utf-8'
            elif self.path in FILES:
                filename, content_type = FILES[self.path]
                try:
                    body = (ROOT / filename).read_bytes()
                    status = 200
                except OSError:
                    body, status = b"Not found", 404
            elif re.fullmatch(r'/api/avatar/[A-Za-z0-9][A-Za-z0-9_-]{0,79}/[0-9a-f]{64}\.svg',self.path):
                _,_,_,request,filename=self.path.split('/')
                expected=filename.removesuffix('.svg')
                try:
                    dbpath=Path(database).resolve(strict=True)
                    with closing(sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True)) as db:
                        row=db.execute("SELECT asset,asset_sha256 FROM avatar_requests WHERE id=? AND status='completed'",(request,)).fetchone()
                    if not row or row[1] != expected:
                        raise AvatarError('Approved avatar unavailable')
                    body=asset_bytes(asset_root,row[0])
                    if hashlib.sha256(body).hexdigest()!=expected:
                        raise AvatarError('Approved avatar changed')
                    status,content_type=200,'image/svg+xml'
                except (OSError,sqlite3.Error,AvatarError):
                    body,status,content_type=b'Not found',404,'text/plain; charset=utf-8'
            elif self.path == '/assets/rooms/manifest.json' or re.fullmatch(r'/assets/rooms/[a-z0-9_-]{1,40}/[a-z0-9_.-]{1,80}\.png', self.path):
                # Maya's accepted rooms-kit-2: only files the kit manifest lists, verified by sha256.
                try:
                    if self.path == '/assets/rooms/manifest.json':
                        body, content_type = kit_manifest(kit_root)[0], 'application/json; charset=utf-8'
                    else:
                        body, content_type = kit_file(kit_root, self.path.removeprefix('/assets/rooms/')), 'image/png'
                    status = 200
                except Unavailable:
                    body, status, content_type = b'Not found', 404, 'text/plain; charset=utf-8'
            elif re.fullmatch(r'/api/room-sprite/[A-Za-z0-9][A-Za-z0-9_-]{0,79}/(desk|portrait)/[0-9a-f]{64}\.png', self.path):
                _, _, _, employee_id, kind, filename = self.path.split('/')
                try:
                    body = room_sprite(database, asset_root, employee_id, kind, filename.removesuffix('.png'))
                    status, content_type = 200, 'image/png'
                except Unavailable:
                    body, status, content_type = b'Not found', 404, 'text/plain; charset=utf-8'
            elif self.path == '/assets/manifest.json' or re.fullmatch(r'/assets/avatars/[A-Za-z0-9_.-]+\.svg', self.path):
                relative = self.path.removeprefix('/assets/')
                target = (asset_root / relative).resolve()
                content_type = 'application/json; charset=utf-8' if relative == 'manifest.json' else 'image/svg+xml'
                try:
                    if not target.is_relative_to(asset_root) or not target.is_file() or target.stat().st_size > 1_000_000:
                        raise OSError('Unavailable')
                    body, status = target.read_bytes(), 200
                except OSError:
                    body, status, content_type = b'Not found', 404, 'text/plain; charset=utf-8'
            else:
                body, status, content_type = b"Not found", 404, "text/plain; charset=utf-8"
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    return Handler


def main():
    parser = argparse.ArgumentParser(description="Read-only local workplace dashboard")
    parser.add_argument("--organization", required=True, help="Path to the organization directory")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--assets", default=str(DEFAULT_ASSETS), help="Optional local workplace asset directory")
    args = parser.parse_args()
    database = Path(args.organization) / "orchestration/runtime/workplace.sqlite3"
    if not database.is_file():
        parser.error("Organization runtime database not found")
    server = ThreadingHTTPServer(("127.0.0.1", args.port), handler(database, args.assets))
    print(f"Workplace dashboard: http://127.0.0.1:{server.server_port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
