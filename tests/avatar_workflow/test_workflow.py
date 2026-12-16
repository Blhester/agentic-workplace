import concurrent.futures
import hashlib
import json
import sqlite3
import tempfile
import unittest
import threading
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
from agentic_workplace.avatar_workflow import AvatarWorkflow, AvatarError
from agentic_workplace.dashboard import snapshot
from agentic_workplace.dashboard.__main__ import handler

SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 48"><rect width="1" height="1"/></svg>'

class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name); self.org = self.root/'organization'; self.assets = self.root/'assets'
        (self.org/'orchestration/runtime').mkdir(parents=True); (self.assets/'avatars').mkdir(parents=True)
        self.path = self.org/'orchestration/runtime/workplace.sqlite3'
        db = sqlite3.connect(self.path)
        db.executescript('''CREATE TABLE employees(id PRIMARY KEY,definition,status); CREATE TABLE projects(id,definition);
        CREATE TABLE tasks(project,id,owner,status,definition); CREATE TABLE sessions(id,project,task,employee,status,created_at,ended_at);
        CREATE TABLE executions(session,status,created_at,ended_at);''')
        for emp,status in [('artist','active'),('old','active'),('new','active'),('former','terminated')]:
            db.execute('INSERT INTO employees VALUES (?,?,?)',(emp,json.dumps({'name':emp}),status))
        db.commit(); db.close()
        for emp in ('artist','old'):
            (self.assets/'avatars'/f'{emp}-idle.svg').write_bytes(SVG)
        (self.assets/'manifest.json').write_text(json.dumps({'version':1,'avatars':{e:{'idle':f'avatars/{e}-idle.svg'} for e in ('artist','old')}}))
        self.w = AvatarWorkflow(self.org,self.assets)

    def test_scan_is_concurrent_idempotent_and_only_active_registered(self):
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results=list(pool.map(lambda _: AvatarWorkflow(self.org,self.assets).scan('artist'),range(4)))
        ids=[x for r in results for x in r['created']]
        self.assertEqual(1,len(ids)); self.assertEqual([],self.w.scan('artist')['created'])
        rows=self.w.list('artist'); self.assertEqual(['new'],[r['employee'] for r in rows]); self.assertEqual(ids[0],rows[0]['id'])

    def test_request_fulfillment_approval_and_tampering(self):
        w=self.w
        self.assertTrue(w.request('req-1','new','artist','new','Blue shirt')['created'])
        self.assertFalse(w.request('req-1','new','artist','new','Blue shirt')['created'])
        with self.assertRaises(AvatarError): w.request('req-1','new','artist','new','Different')
        with self.assertRaises(AvatarError): w.request('req-2','new','artist','old','not mine')
        with self.assertRaises(AvatarError): w.request('req-2','absent','artist','owner','notes')
        with self.assertRaises(AvatarError): w.fulfill('req-1','artist','../req-1-idle.svg')
        art=self.assets/'avatars/req-1-idle.svg'; art.write_bytes(SVG)
        with self.assertRaises(AvatarError): w.fulfill('req-1','old','avatars/req-1-idle.svg')
        self.assertEqual(hashlib.sha256(SVG).hexdigest(),w.fulfill('req-1','artist','avatars/req-1-idle.svg')['sha256'])
        with self.assertRaises(AvatarError): w.approve('req-1','artist')
        art.write_bytes(SVG+b' ')
        with self.assertRaises(AvatarError): w.approve('req-1','owner')
        art.write_bytes(SVG); self.assertTrue(w.approve('req-1','owner')['changed'])
        self.assertFalse(w.approve('req-1','owner')['changed'])
        result=snapshot(self.path)
        employee=next(e for e in result['employees'] if e['id']=='new')
        self.assertEqual('req-1',employee['approved_avatar']['request'])
        self.assertNotIn('Blue shirt',json.dumps(result))
        self.assertEqual([],w.scan('artist')['created'])
        self.assertTrue(w.request('req-2','new','artist','new','Green',supersedes='req-1')['created'])
        with self.assertRaises(AvatarError): w.request('bad','old','artist','old','x',supersedes='req-1')

    def test_server_only_serves_unchanged_approved_asset(self):
        self.w.request('req-1','new','artist','new','private preference')
        art=self.assets/'avatars/req-1-idle.svg'; art.write_bytes(SVG)
        digest=self.w.fulfill('req-1','artist','avatars/req-1-idle.svg')['sha256']
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(self.path,self.assets))
        thread=threading.Thread(target=server.serve_forever,daemon=True); thread.start()
        url=f'http://127.0.0.1:{server.server_port}/api/avatar/req-1/{digest}.svg'
        try:
            with self.assertRaises(urllib.error.HTTPError) as error: urllib.request.urlopen(url)
            error.exception.close()
            self.w.approve('req-1','owner')
            with urllib.request.urlopen(url) as response: self.assertEqual(SVG,response.read())
            snapshot_url=f'http://127.0.0.1:{server.server_port}/api/snapshot'
            with urllib.request.urlopen(snapshot_url) as response:
                before=next(e for e in json.load(response)['employees'] if e['id']=='new')
            self.assertEqual('req-1',before['approved_avatar']['request'])
            art.write_bytes(SVG+b' ')
            with urllib.request.urlopen(snapshot_url) as response:
                after=next(e for e in json.load(response)['employees'] if e['id']=='new')
            self.assertIsNone(after['approved_avatar'])
            with self.assertRaises(urllib.error.HTTPError) as error: urllib.request.urlopen(url)
            self.assertEqual(404,error.exception.code); error.exception.close()
        finally:
            server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_unsafe_svg_is_rejected(self):
        self.w.request('evil','new','artist','new','x')
        art=self.assets/'avatars/evil-idle.svg'
        for svg in (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 48"><script/></svg>',
                    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 48"><rect fill="url(https://x)"/></svg>'):
            art.write_bytes(svg)
            with self.assertRaises(AvatarError): self.w.fulfill('evil','artist','avatars/evil-idle.svg')

if __name__ == '__main__': unittest.main()
