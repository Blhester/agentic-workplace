"""Projection tests use disposable real-format Markdown and SQLite, never live writes."""
import hashlib
import json
import sqlite3
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen
from urllib.error import HTTPError
import yaml
from agentic_workplace.dashboard.learnings import catalog, safe_path, digest
from agentic_workplace.dashboard.__main__ import handler

class LearningTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name); self.database=self.root/'orchestration/runtime/workplace.sqlite3'; self.database.parent.mkdir(parents=True)
        self.home='employees/fixture_author'; self.db=sqlite3.connect(self.database)
        self.db.executescript('CREATE TABLE employees(id,home); CREATE TABLE sessions(id,employee,project,task); CREATE TABLE memory_fts(path); CREATE TABLE context_metrics(id,session,created_at,memory_paths);')
        self.db.execute('INSERT INTO employees VALUES (?,?)',('fixture_author',self.home));self.db.execute("INSERT INTO sessions VALUES ('s','fixture_author','p','t')");self.db.commit()
        self.addCleanup(self.db.close)
        (self.root/'company/knowledge').mkdir(parents=True)
    def doc(self,path,meta,body='body'):
        target=self.root/path; target.parent.mkdir(parents=True,exist_ok=True); target.write_text('---\n'+yaml.safe_dump(meta)+'---\n'+body,encoding='utf-8');return target
    def proposal(self,scope='company',decision='accept',suffix='one'):
        relative=self.home+'/knowledge-workflows/'+suffix+'.md'
        meta=dict(kind='knowledge-proposal-v1',id=suffix,author='fixture_author',project='p',scope=scope,title='Safe title '+suffix,guidance='SECRET_GUIDANCE' if scope=='personal' else 'Shared guidance',limitations='SECRET_LIMIT' if scope=='personal' else 'Fixture only',reviewer='oliver',handoff_session='s',sources=[dict(path='session:s:checkpoint',content='SECRET_CHECKPOINT',sha256=digest('SECRET_CHECKPOINT'))])
        target=self.doc(relative,meta); fingerprint=digest(target.read_text(encoding='utf-8'))
        if decision:self.doc(relative[:-3]+'.review.md',dict(kind='knowledge-review-v1',author='fixture_author',reviewer='oliver',decision=decision,proposal_sha256=fingerprint,reviewed_at='2026-01-01',evidence='SECRET_REVIEW'))
        self.doc(self.home+'/knowledge-assessments/'+suffix+'.md',dict(kind='learning-assessment-v1',author='fixture_author',project='p',task='t',session='s',outcome='candidate',proposal=suffix,proposal_sha256=fingerprint))
        return fingerprint
    def publish(self,fp,scope='company',suffix='one',status='validated'):
        path=('company' if scope=='company' else self.home)+'/knowledge/reviewed/'+suffix+'.md'
        self.doc(path,dict(author='fixture_author',title='Safe title '+suffix,status=status,summary='SECRET_SUMMARY' if scope=='personal' else 'Shared summary',limitations='SECRET_LIMIT',proposal_sha256=fp),'SECRET_BODY' if scope=='personal' else 'Shared body')
        self.db.execute('INSERT INTO memory_fts VALUES (?)',(path,));self.db.commit();return path
    def test_lineage_none_privacy_and_denominators(self):
        fp=self.proposal('personal');path=self.publish(fp,'personal')
        self.doc(self.home+'/knowledge-assessments/none.md',dict(kind='learning-assessment-v1',author='fixture_author',project='p',task='t',session='s',outcome='none'))
        for n,paths in enumerate([[path,path],[],[path]]):self.db.execute('INSERT INTO context_metrics VALUES (?,?,?,?)',(n,'s','2026-01-01',json.dumps(paths)))
        self.db.commit();d=catalog(self.database);encoded=json.dumps(d)
        for private in ['SECRET_GUIDANCE','SECRET_LIMIT','SECRET_CHECKPOINT','SECRET_REVIEW','SECRET_BODY','SECRET_SUMMARY']:self.assertNotIn(private,encoded)
        self.assertEqual([None,None],[a['timestamp'] for a in d['assessments']]);self.assertEqual({'none','candidate'},{a['outcome'] for a in d['assessments']})
        self.assertEqual(3,d['retrieval']['builds']);self.assertEqual(1,d['retrieval']['sessions']);self.assertEqual(3,d['retrieval']['path_appearances']);self.assertEqual(1,d['retrieval']['distinct_paths']);self.assertEqual(2,d['retrieval']['builds_with_paths'])
        self.assertEqual('accepted',d['proposals'][0]['status']);self.assertTrue(d['library'][0]['indexed'])
    def test_pending_rejected_mismatches_and_missing_publication(self):
        self.proposal(decision=None,suffix='pending');self.proposal(decision='reject',suffix='rejected');self.proposal(suffix='missing')
        fp=self.proposal(suffix='bad');path=self.home+'/knowledge-workflows/bad.review.md'
        self.doc(path,dict(kind='knowledge-review-v1',author='wrong',reviewer='fixture_author',decision='accept',proposal_sha256='wrong'))
        d=catalog(self.database);items={x['proposal']:x for x in d['proposals']}
        self.assertEqual('pending',items['pending']['status']);self.assertEqual('rejected',items['rejected']['status']);self.assertIn('Accepted proposal has no matching publication',items['missing']['issues']);self.assertEqual('inconsistent',items['bad']['status'])
        self.assertIn('Review identity',items['bad']['issues'][0])
        target=self.root/(self.home+'/knowledge-workflows/pending.md');target.write_text(target.read_text().replace('SECRET_CHECKPOINT','CHANGED'),encoding='utf-8')
        d=catalog(self.database);self.assertTrue(any('hash mismatch' in issue for p in d['proposals'] for issue in p['issues']))
    def test_history_index_and_supersession(self):
        fp=self.proposal();old=self.publish(fp);new=self.publish('other',suffix='two')
        self.doc('company/knowledge-supersessions/two.md',dict(kind='knowledge-supersession-v1',old=dict(path=old,sha256=digest((self.root/old).read_text())),replacement=new,replacement_sha256=digest((self.root/new).read_text()),proposal_sha256=fp))
        self.publish('invalid',suffix='invalid',status='invalidated')
        d=catalog(self.database);items={p['id']:p for p in d['library']};self.assertEqual('superseded',items[old]['status']);self.assertFalse(items[old]['recallable']);self.assertEqual([new],items[old]['replacements']);self.assertTrue(items[old]['issues'])
    def test_malformed_missing_and_refresh(self):
        self.assertEqual([],catalog(self.database)['library']);self.proposal();self.assertEqual(1,len(catalog(self.database)['proposals']))
        self.doc('company/knowledge/bad.md',{'title':['unsafe']})
        self.db.execute("INSERT INTO context_metrics VALUES (1,'s','2026-01-01','bad json')");self.db.commit()
        d=catalog(self.database);self.assertEqual('partial',d['state']);self.assertEqual(1,d['retrieval']['malformed_builds'])
        self.db.execute('DROP TABLE memory_fts');self.db.commit();self.assertTrue(any(c['source']=='SQLite index' and c['state']=='unavailable' for c in catalog(self.database)['coverage']))
        missing=self.root/'missing/orchestration/runtime/no.sqlite3';d=catalog(missing);self.assertEqual('partial',d['state']);self.assertFalse(missing.exists());self.assertIsNone(d['retrieval'])
    def test_containment_and_symlink(self):
        for path in ['../escape.md','/absolute.md','C:/secret','employees/../../secret','employees\\escape']:
            with self.assertRaises(ValueError):safe_path(self.root,path)
        outside=Path(self.temp.name).parent/(Path(self.temp.name).name+'-outside.md');outside.write_text('SECRET_OUTSIDE');self.addCleanup(lambda:outside.unlink(missing_ok=True))
        link=self.root/'company/knowledge/escape.md'
        try:link.symlink_to(outside)
        except OSError:self.skipTest('OS symlink privilege unavailable')
        self.assertEqual('partial',catalog(self.database)['state']);self.assertNotIn('SECRET_OUTSIDE',json.dumps(catalog(self.database)))
    def reuse_fixture(self,scope='company'):
        fingerprints=[]
        for suffix in ('original','duplicate'):
            self.proposal(scope=scope,suffix=suffix)
            relative=self.home+'/knowledge-workflows/'+suffix+'.md'
            meta=yaml.safe_load((self.root/relative).read_text().split('---')[1])
            meta.update(title='Same title',summary='Same summary',confidence='high')
            fingerprint=digest(self.doc(relative,meta).read_text());fingerprints.append(fingerprint)
            self.doc(relative[:-3]+'.review.md',dict(kind='knowledge-review-v1',author='fixture_author',reviewer='oliver',decision='accept',proposal_sha256=fingerprint))
            self.doc(self.home+'/knowledge-assessments/'+suffix+'.md',dict(kind='learning-assessment-v1',author='fixture_author',project='p',task='t',session='s',outcome='candidate',proposal=suffix,proposal_sha256=fingerprint))
        memory=('company' if scope=='company' else self.home)+'/knowledge/reviewed/original.md'
        expected='# '+meta['title']+'\n\n'+meta['guidance']+'\n\n## Limitations\n\n'+meta['limitations']
        self.doc(memory,dict(author='fixture_author',reviewer='oliver',status='validated',title=meta['title'],summary=meta['summary'],limitations=meta['limitations'],confidence=meta['confidence'],proposal_sha256=fingerprints[0],learning_fingerprint=digest(json.dumps([meta[k].strip() for k in ('title','summary','guidance','limitations','confidence')],ensure_ascii=False,separators=(',',':')))),expected)
        marker_path=self.home+'/knowledge-workflows/duplicate.promotion.md'
        marker=dict(kind='learning-reuse-v1',proposal_sha256=fingerprints[1],memory=memory,memory_sha256=hashlib.sha256((self.root/memory).read_bytes()).hexdigest())
        self.doc(marker_path,marker)
        self.db.execute('INSERT INTO memory_fts VALUES (?)',(memory,));self.db.commit()
        return marker_path,marker,memory
    def test_reuse_preserves_original_and_duplicate_lineage(self):
        marker_path,marker,memory=self.reuse_fixture()
        d=catalog(self.database);items={p['proposal']:p for p in d['proposals']};publication=d['library'][0]
        self.assertEqual('accepted',items['duplicate']['status']);self.assertEqual([memory],items['duplicate']['publications']);self.assertEqual(marker_path,items['duplicate']['reuse']['marker'])
        self.assertEqual('original',publication['lineage']['proposal']);self.assertEqual('duplicate',publication['reused_by'][0]['proposal']);self.assertTrue(publication['indexed'])
        self.assertNotEqual(items['original']['sha256'],items['duplicate']['sha256']);json.dumps(d)
    def test_reuse_rejects_hash_scope_path_and_content_mismatches(self):
        marker_path,marker,memory=self.reuse_fixture('personal')
        for field,value in [('proposal_sha256','wrong'),('memory_sha256','wrong'),('memory','../secret'),('memory','company/knowledge/reviewed/original.md')]:
            with self.subTest(field=field,value=value):
                self.doc(marker_path,{**marker,field:value});item=next(p for p in catalog(self.database)['proposals'] if p['proposal']=='duplicate')
                self.assertEqual('inconsistent',item['status']);self.assertEqual([],item['publications']);self.assertIsNone(item['reuse'])
        self.doc(marker_path,marker);target=self.root/memory;target.write_bytes(target.read_bytes()+b'changed');item=next(p for p in catalog(self.database)['proposals'] if p['proposal']=='duplicate');self.assertEqual('inconsistent',item['status'])
        self.assertNotIn('SECRET_',json.dumps(catalog(self.database)))
    def test_handoff_identity_issues_propagate_without_changing_review(self):
        fp=self.proposal();self.publish(fp)
        path=self.home+'/knowledge-assessments/one.md';original=yaml.safe_load((self.root/path).read_text().split('---')[1])
        for field,value in [('project','wrong'),('author','wrong'),('task','wrong'),('session','wrong'),('outcome','none')]:
            with self.subTest(field=field):
                self.doc(path,{**original,field:value});d=catalog(self.database);proposal=d['proposals'][0]
                self.assertEqual('inconsistent',proposal['status']);self.assertEqual('accept',proposal['decision']);self.assertTrue(d['library'][0]['issues']);self.assertEqual('t',proposal['task']);self.assertTrue(d['assessments'][0]['issues'])
    def test_nested_markers_report_partial_coverage(self):
        fp=self.proposal();self.publish(fp)
        for old in (['malformed'],None,{'path':'x'}):
            self.doc('company/knowledge-supersessions/bad.md',dict(kind='knowledge-supersession-v1',old=old))
            d=catalog(self.database);self.assertEqual('partial',d['state']);self.assertTrue(d['library'][0]['recallable']);self.assertTrue(any(c['source']=='company/knowledge-supersessions' and c['state']=='partial' for c in d['coverage']))
        self.doc(self.home+'/knowledge-workflows/one.promotion.md',dict(kind='learning-reuse-v1',memory=['SECRET_BAD']))
        d=catalog(self.database);self.assertEqual('partial',d['state']);self.assertNotIn('SECRET_BAD',json.dumps(d))
    def test_http_read_only_and_parameters(self):
        fp=self.proposal('personal');self.publish(fp,'personal');before={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob('*') if p.is_file()}
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(self.database));thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            base=f'http://127.0.0.1:{server.server_port}'
            body=urlopen(base+'/api/learnings').read().decode();self.assertNotIn('SECRET_',body)
            for query in ['?employee=fixture_author','?path=../../secret','?scope=personal','?id=one']:
                with self.assertRaises(HTTPError) as err:urlopen(base+'/api/learnings'+query)
                self.assertEqual(400,err.exception.code);self.assertNotIn('SECRET_',err.exception.read().decode());err.exception.close()
        finally:server.shutdown();server.server_close();thread.join()
        after={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.rglob('*') if p.is_file()};self.assertEqual(before,after)

if __name__=='__main__':unittest.main()
