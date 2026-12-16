"""Headless, isolated browser verification; never opens a desktop window."""
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from agentic_workplace.dashboard.__main__ import handler


class HeadlessDashboardTests(unittest.TestCase):
    def test_desktop_mobile_focus_and_reconnect(self):
        browser_path = Path(os.environ.get('WORKPLACE_TEST_BROWSER','C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'))
        node = shutil.which('node')
        default_assets = Path(__file__).resolve().parents[2] / 'assets/workplace'
        assets = Path(os.environ.get('WORKPLACE_TEST_ART', str(default_assets)))
        if not browser_path.is_file() or not node or not (assets / 'manifest.json').is_file():
            self.skipTest('Headless Chromium/Edge, Node, or the reviewed art fixture is unavailable; see dashboard README')
        with tempfile.TemporaryDirectory(prefix='workplace-headless-') as directory:
            root = Path(directory); dbpath = root / 'snapshot.sqlite3'; db = sqlite3.connect(dbpath)
            db.executescript('''CREATE TABLE employees(id,definition,status); CREATE TABLE projects(id,definition);
                CREATE TABLE tasks(project,id,owner,status,definition); CREATE TABLE sessions(id,project,task,employee,status,created_at,ended_at,checkpoint);
                CREATE TABLE executions(session,status,created_at,ended_at); CREATE TABLE submissions(id,session,evidence,created_at);
                CREATE TABLE reviews(id,submission,reviewer,decision,evidence,created_at);
                CREATE TABLE messages(id TEXT PRIMARY KEY,project,sender,subject,body,reply_to,created_at);
                CREATE TABLE message_deliveries(message,recipient,delivered_at,received_at,acknowledged_at);''')
            for index, employee_id in enumerate(('emp-0001', 'emp-8002', 'emp-8003', 'emp-8004'), 1):
                db.execute('INSERT INTO employees VALUES (?,?,?)',(employee_id,json.dumps({'name':f'Fixture {index}','role':'Test role'}),'active'))
            db.execute('INSERT INTO projects VALUES (?,?)',('p1',json.dumps({'name':'Fixture project','objective':'Synthetic data only'})))
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',('p1','t1','emp-8002','in_progress',json.dumps({'title':'Fixture task'})))
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',('p1','t0','emp-8002','pending',json.dumps({'title':'Pending task'})))
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',('p1','t2','emp-8002','completed',json.dumps({'title':'Finished task'})))
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',('p1','t3','emp-8002','dismissed',json.dumps({'title':'Dismissed task'})))
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)',('s2','p1','t2','emp-8002','submitted','2026-01-01T00:00:00Z',None,'Saved checkpoint'))
            db.execute('INSERT INTO submissions VALUES (?,?,?,?)',(1,'s2','Saved evidence','2026-01-02T00:00:00Z'))
            db.execute('INSERT INTO reviews VALUES (?,?,?,?,?,?)',(1,1,'reviewer','accept','Review note','2026-01-03T00:00:00Z'))
            db.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?)',('fixture-message','p1','emp-0001','A real conversation','Hello from Oliver',None,'2026-01-01T00:00:00Z'))
            db.execute('INSERT INTO message_deliveries VALUES (?,?,?,?,?)',('fixture-message','emp-8002',None,None,None))
            db.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?)',('fixture-reply','p1','emp-8002','Re: A real conversation','<img src=x onerror=alert(1)>','fixture-message','2026-01-02T00:00:00Z'))
            db.execute('INSERT INTO message_deliveries VALUES (?,?,?,?,?)',('fixture-reply','emp-0001','2026-01-03',None,None))
            db.commit(); db.close()
            server = ThreadingHTTPServer(('127.0.0.1',0),handler(dbpath,assets))
            thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
            args = [str(browser_path),'--headless=new','--disable-gpu','--disable-extensions','--disable-background-networking',
                    '--no-first-run','--no-default-browser-check','--remote-allow-origins=*','--remote-debugging-port=0',
                    '--user-data-dir='+str(root/'browser-profile'),'about:blank']
            flags = getattr(subprocess,'CREATE_NO_WINDOW',0)
            browser = subprocess.Popen(args,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,creationflags=flags)
            try:
                marker = root/'browser-profile/DevToolsActivePort'; deadline=time.monotonic()+30
                while time.monotonic()<deadline and not marker.exists():
                    if browser.poll() is not None: self.fail('Headless browser exited before DevTools started')
                    time.sleep(.1)
                if not marker.exists(): self.fail('Headless browser did not expose DevTools')
                port=marker.read_text(encoding='utf-8').splitlines()[0]
                output=os.environ.get('WORKPLACE_DASHBOARD_SCREENSHOTS','')
                script=Path(__file__).with_name('headless_check.js')
                run=subprocess.run([node,'--experimental-websocket',str(script),port,
                                    f'http://127.0.0.1:{server.server_port}/',output],
                                   capture_output=True,text=True,timeout=60,creationflags=flags)
                self.assertEqual(0,run.returncode,run.stderr)
                self.assertIn('checks passed',run.stdout)
            finally:
                browser.terminate()
                try: browser.wait(timeout=10)
                except subprocess.TimeoutExpired: browser.kill(); browser.wait(timeout=10)
                server.shutdown(); server.server_close(); thread.join(timeout=5)
