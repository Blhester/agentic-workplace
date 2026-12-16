import json
import sqlite3
import tempfile
import unittest
import threading
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer
from pathlib import Path
from agentic_workplace.dashboard import snapshot, task_history, conversations
from agentic_workplace.dashboard.__main__ import handler


class DashboardSnapshotTests(unittest.TestCase):
    def test_read_only_inbox_threads_filters_and_pagination(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'inbox.sqlite3'; db=sqlite3.connect(path)
            db.executescript('''CREATE TABLE messages(id TEXT PRIMARY KEY,project,sender,subject,body,reply_to,created_at);
              CREATE TABLE message_deliveries(message,recipient,delivered_at,received_at,acknowledged_at);''')
            for i in range(27):
                db.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?)',(f'm{i}','p1' if i%2 else 'p2','fixture_author',f'Topic {i}',f'Body {i}',None,'2026-01-01'))
                db.execute('INSERT INTO message_deliveries VALUES (?,?,?,?,?)',(f'm{i}','fixture_reviewer',None,None,None))
            db.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?)',('reply','p1','fixture_reviewer','Reply','<script>unsafe</script>','m1','2026-01-02'))
            db.execute('INSERT INTO message_deliveries VALUES (?,?,?,?,?)',('reply','fixture_author','fetched','received','acknowledged'))
            db.commit();db.close();before=path.read_bytes()
            first=conversations(path,limit=10); self.assertEqual(10,len(first['items'])); self.assertIsNotNone(first['next_before'])
            second=conversations(path,limit=10,before=first['next_before']);self.assertTrue({x['root'] for x in first['items']}.isdisjoint(x['root'] for x in second['items']))
            filtered=conversations(path,project='p1',participant='fixture_reviewer',limit=50); self.assertTrue(all(x['project']=='p1' for x in filtered['items']))
            summary=next(x for x in filtered['items'] if x['root']=='m1');self.assertEqual(2,summary['count']);self.assertEqual(['fixture_author','fixture_reviewer'],summary['participants'])
            result=conversations(path,root='m1');self.assertEqual(['m1','reply'],[x['id'] for x in result['items']]);self.assertEqual('acknowledged',result['items'][1]['deliveries'][0]['acknowledged_at'])
            self.assertIsNone(conversations(path,root='unknown'));self.assertEqual(before,path.read_bytes())

    def test_inbox_missing_message_tables_is_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'empty.sqlite3';sqlite3.connect(path).close()
            self.assertEqual({'items':[],'next_before':None},conversations(path))

    def test_inbox_does_not_omit_deep_reply_chains(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'deep.sqlite3';db=sqlite3.connect(path)
            db.executescript('''CREATE TABLE messages(id TEXT PRIMARY KEY,project,sender,subject,body,reply_to,created_at);
              CREATE TABLE message_deliveries(message,recipient,delivered_at,received_at,acknowledged_at);''')
            for i in range(105):
                db.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?)',(f'm{i}','p','fixture_author','Topic',f'Body {i}',f'm{i-1}' if i else None,'2026-01-01'))
                db.execute('INSERT INTO message_deliveries VALUES (?,?,?,?,?)',(f'm{i}','fixture_reviewer',None,None,None))
            db.commit();db.close()
            self.assertEqual(105,conversations(path)['items'][0]['count'])
            cursor=None;seen=[]
            while True:
                page=conversations(path,root='m0',before=cursor,limit=20)
                seen.extend(item['id'] for item in page['items']);cursor=page['next_before']
                if cursor is None: break
            self.assertEqual(105,len(seen));self.assertEqual(set(f'm{i}' for i in range(105)),set(seen))
    def test_selected_task_history_is_bounded_scoped_and_never_returns_transcripts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'test.sqlite3'; db = sqlite3.connect(path)
            db.executescript('''CREATE TABLE tasks(project,id,owner,status,definition);
              CREATE TABLE sessions(id,project,task,employee,status,checkpoint,created_at,ended_at);
              CREATE TABLE submissions(id,session,evidence,created_at);
              CREATE TABLE reviews(id,submission,reviewer,decision,evidence,created_at);
              CREATE TABLE execution_events(id,session,type,payload,created_at);''')
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)',('p','t','e','completed','{}'))
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?)',('s','p','t','e','submitted','Saved note API_KEY=secret-fixture-value','2026-01-01',None))
            db.execute('INSERT INTO submissions VALUES (?,?,?,?)',(1,'s','Evidence ' + 'x'*7000,'2026-01-02'))
            db.execute('INSERT INTO reviews VALUES (?,?,?,?,?,?)',(1,1,'reviewer','accept','Reviewed result','2026-01-03'))
            db.execute('INSERT INTO execution_events VALUES (?,?,?,?,?)',(1,'s','reasoning','PRIVATE TRANSCRIPT','2026-01-04'))
            db.commit(); db.close(); before=path.read_bytes()
            result=task_history(path,'p','t')
            self.assertIn('[redacted]',result['checkpoints'][0]['text'])
            self.assertNotIn('secret-fixture-value',json.dumps(result))
            self.assertIn('[Note shortened]',result['submissions'][0]['text'])
            self.assertEqual('Reviewed result',result['reviews'][0]['text'])
            self.assertNotIn('PRIVATE TRANSCRIPT',json.dumps(result))
            self.assertIsNone(task_history(path,'p','other'))
            self.assertEqual(before,path.read_bytes())

    def test_snapshot_reads_real_records_without_leaking_definitions(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'test.sqlite3'
            db = sqlite3.connect(path)
            db.executescript('''CREATE TABLE employees(id, definition, status);
                CREATE TABLE projects(id, definition);
                CREATE TABLE tasks(project, id, owner, status, definition);
                CREATE TABLE sessions(id, project, task, employee, status, created_at, ended_at);
                CREATE TABLE executions(session, status, created_at, ended_at);''')
            db.execute('INSERT INTO employees VALUES (?,?,?)', ('e1', json.dumps({'name':'fixture_author','role':'Engineer','secret':'hidden'}),'active'))
            db.execute('INSERT INTO projects VALUES (?,?)', ('p1', json.dumps({'name':'Project'})))
            db.execute('INSERT INTO tasks VALUES (?,?,?,?,?)', ('p1','t1','e1','in_progress',json.dumps({'title':'Build'})))
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?)', ('s1','p1','t1','e1','active','now',None))
            db.commit(); db.close()
            result = snapshot(path)
            self.assertEqual('fixture_author', result['employees'][0]['name'])
            self.assertEqual('Build', result['tasks'][0]['title'])
            self.assertEqual('active', result['sessions'][0]['status'])
            self.assertEqual([], result['executions'])
            self.assertNotIn('hidden', json.dumps(result))
            self.assertTrue(result['generated_at'])

    def test_timestamped_activity_uses_only_observed_content_free_facts(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'db.sqlite3'; db=sqlite3.connect(path)
            db.executescript("""CREATE TABLE employees(id,definition,status); CREATE TABLE projects(id,definition);
            CREATE TABLE tasks(project,id,owner,status,definition); CREATE TABLE sessions(id,project,task,employee,status,created_at,ended_at);
            CREATE TABLE executions(session,status,created_at,ended_at); CREATE TABLE execution_events(id INTEGER PRIMARY KEY,session,type,payload,created_at);
            CREATE TABLE submissions(id INTEGER PRIMARY KEY,session,created_at); CREATE TABLE reviews(id INTEGER PRIMARY KEY,submission,decision,created_at);""")
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?)',('s','p','t','e','active','2026-01-01T00:00:00+00:00',None))
            db.execute('INSERT INTO executions VALUES (?,?,?,?)',('s','running','2026-01-01T00:01:00+00:00',None))
            db.execute('INSERT INTO execution_events VALUES (?,?,?,?,?)',(1,'s','tool_result',json.dumps({'name':'read_file','is_error':False,'result':'PRIVATE CONTENT'}),'2026-01-01T00:02:00+00:00'))
            db.execute('INSERT INTO execution_events VALUES (?,?,?,?,?)',(2,'s','tool_result',json.dumps({'name':'made_up','is_error':False}),'2026-01-01T00:03:00+00:00'))
            db.execute('INSERT INTO submissions VALUES (?,?,?)',(1,'s','2026-01-01T00:04:00+00:00'))
            db.execute('INSERT INTO reviews VALUES (?,?,?,?)',(1,1,'accept','2026-01-01T00:05:00+00:00'))
            db.commit(); db.close(); result=snapshot(path); events=result['activity']
            self.assertEqual(['review','submission','execution event','execution','session'],[e['source'] for e in events])
            self.assertEqual('Recorded file read result: success',events[2]['text'])
            self.assertNotIn('PRIVATE CONTENT',json.dumps(result)); self.assertNotIn('made_up',json.dumps(result))
            self.assertNotIn('live',json.dumps(events).lower())

    def test_missing_database_does_not_create_one(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'absent.sqlite3'
            with self.assertRaises(FileNotFoundError):
                snapshot(path)
            self.assertFalse(path.exists())

    def test_empty_and_claimed_session_does_not_invent_execution(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'test.sqlite3'; db = sqlite3.connect(path)
            db.executescript('''CREATE TABLE employees(id,definition,status); CREATE TABLE projects(id,definition);
                CREATE TABLE tasks(project,id,owner,status,definition); CREATE TABLE sessions(id,project,task,employee,status,created_at,ended_at);
                CREATE TABLE executions(session,status,created_at,ended_at);''')
            db.commit(); self.assertEqual([],snapshot(path)['employees'])
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?)',('s1','p1','t1','e1','active','now',None))
            db.commit(); before = path.read_bytes(); data = snapshot(path)
            self.assertEqual('active',data['sessions'][0]['status'])
            self.assertEqual([],data['executions'])
            self.assertEqual(before,path.read_bytes())
            db.close()

    def test_read_only_server_recovers_and_assets_are_scoped(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); path = root / 'test.sqlite3'; assets = root / 'art'
            (assets / 'avatars').mkdir(parents=True)
            (assets / 'manifest.json').write_text('{"version":1}',encoding='utf-8')
            (assets / 'avatars' / 'generic-idle.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>',encoding='utf-8')
            (root / 'secret.txt').write_text('not served',encoding='utf-8')
            db = sqlite3.connect(path)
            db.executescript('''CREATE TABLE employees(id, definition, status);
                CREATE TABLE projects(id, definition); CREATE TABLE tasks(project,id,owner,status,definition);
                CREATE TABLE sessions(id,project,task,employee,status,created_at,ended_at);
                CREATE TABLE executions(session,status,created_at,ended_at);''')
            db.execute('INSERT INTO employees VALUES (?,?,?)',('e1',json.dumps({'name':'Fixture'}),'active'))
            db.commit(); db.close()
            server = ThreadingHTTPServer(('127.0.0.1',0),handler(path,assets))
            thread = threading.Thread(target=server.serve_forever,daemon=True); thread.start()
            origin = f'http://127.0.0.1:{server.server_port}'
            try:
                with urllib.request.urlopen(origin + '/api/snapshot') as response:
                    self.assertEqual('Fixture',json.load(response)['employees'][0]['name'])
                with urllib.request.urlopen(origin + '/assets/manifest.json') as response:
                    self.assertEqual(1,json.load(response)['version'])
                with urllib.request.urlopen(origin + '/assets/avatars/generic-idle.svg') as response:
                    self.assertEqual('image/svg+xml',response.headers.get_content_type())
                for url,code in (('/api/history?project=p&task=missing',404),('/api/history?project=../p&task=t',400),('/api/history?project=p&task=t&task=x',400)):
                    with self.assertRaises(urllib.error.HTTPError) as exc:
                        urllib.request.urlopen(origin+url)
                    self.assertEqual(code,exc.exception.code); exc.exception.close()
                for url in ('/assets/../secret.txt','/assets/%2e%2e/secret.txt','/assets/avatars/../../secret.txt'):
                    with self.assertRaises(urllib.error.HTTPError) as exc:
                        urllib.request.urlopen(origin + url)
                    self.assertEqual(404,exc.exception.code)
                    exc.exception.close()
                moved = root / 'held.sqlite3'; path.rename(moved)
                with self.assertRaises(urllib.error.HTTPError) as exc:
                    urllib.request.urlopen(origin + '/api/snapshot')
                self.assertEqual(503,exc.exception.code)
                exc.exception.close()
                moved.rename(path)
                with urllib.request.urlopen(origin + '/api/snapshot') as response:
                    self.assertEqual('Fixture',json.load(response)['employees'][0]['name'])
                db = sqlite3.connect(path)
                self.assertEqual(1,db.execute('SELECT count(*) FROM employees').fetchone()[0]); db.close()
            finally:
                server.shutdown(); server.server_close(); thread.join(timeout=5)


if __name__ == '__main__':
    unittest.main()
