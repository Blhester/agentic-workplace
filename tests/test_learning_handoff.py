import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from agentic_workplace.agent_tools import AgentTools
from agentic_workplace.communication import Mail
from agentic_workplace.learning_handoff import LearningHandoff
from agentic_workplace.memory import ContextBuilder, Memory
from agentic_workplace.validation import WorkplaceError
from test_workplace import Fixture
from test_workplace import REPO

class LearningHandoffTests(Fixture):
    def setUp(self):
        super().setUp()
        self.engine.create_task(self.task())
        self.session=self.claim()
        self.handoff=LearningHandoff(self.engine)

    def candidate(self, scope='personal'):
        self.engine.checkpoint(self.session,'Fixture evidence: checking the orbital boundary prevented a regression.')
        return self.handoff.assess(self.session,'candidate', reviewer='emp-fixture', confidence='low', scope=scope,
            title='Orbital boundary',summary='Check orbital boundary before release',
            guidance='Inspect the orbital boundary before release.',limitations='One controlled fixture only.')

    def test_end_to_end_personal_cross_project_context_and_isolation(self):
        candidate=self.candidate()
        request=Mail(self.engine).inbox('emp-fixture','pilot',unread=True)
        self.assertEqual('Learning review requested',request[0]['subject'])
        self.assertEqual([],Memory(self.engine).search('emp-0001','orbital'))
        self.assertEqual([],self.handoff.inbox('pilot','emp-0001'))
        self.assertEqual(candidate['proposal'],self.handoff.inbox('pilot','emp-fixture')[0]['proposal'])
        inspected=self.handoff.inspect('pilot','emp-fixture','emp-0001',candidate['proposal'])
        with self.assertRaises(WorkplaceError):
            self.handoff.inspect('pilot','emp-0001','emp-0001',candidate['proposal'])
        result=self.handoff.decide('pilot','emp-fixture','emp-0001',candidate['proposal'],'accept','Inspected fixture.',inspected['sha256'])
        self.assertEqual('Learning review decision',Mail(self.engine).inbox('emp-0001','pilot',unread=True)[0]['subject'])
        self.assertEqual(result,self.handoff.decide('pilot','emp-fixture','emp-0001',candidate['proposal'],'accept','Inspected fixture.',inspected['sha256']))
        self.assertIn(result['memory'],[x['path'] for x in Memory(self.engine).search('emp-0001','orbital')])
        self.assertEqual([],Memory(self.engine).search('emp-fixture','orbital'))
        self.engine.submit(self.session,'Completed original fixture.')
        self.engine.create_project(dict(self.project,id='next-project'))
        task=self.task('NEXT-001', project='next-project', title='Inspect orbital boundary',allowed_write_paths=['planning/NEXT-001/**'])
        self.engine.create_task(task)
        next_session=self.engine.claim('next-project','NEXT-001','emp-0001')['session']
        context=ContextBuilder(self.engine).build(next_session)
        self.assertIn(result['memory'],context['metrics']['memory_paths'])
        self.assertIn('Check orbital boundary before release', context['text'])
        self.assertIn('Inspect the orbital boundary', Memory(self.engine).read('emp-0001',result['memory'],'next-project')['content'])
        self.assertLessEqual(context['metrics']['payload_bytes'],context['metrics']['max_bytes'])

    def test_none_and_submission_gate(self):
        self.engine.config['learning_handoff_required_since']='2000-01-01T00:00:00+00:00'
        with self.assertRaisesRegex(WorkplaceError,'learning assessment'):
            self.engine.submit(self.session,'Evidence')
        self.assertEqual({'session':self.session,'outcome':'none'},self.handoff.assess(self.session,'none'))
        self.assertEqual({'session':self.session,'outcome':'none'},self.handoff.assess(self.session,'none'))
        self.engine.submit(self.session,'Evidence')
        self.assertEqual([],Memory(self.engine).search('emp-0001','orbital'))

    def test_existing_sessions_are_not_retroactively_blocked(self):
        self.engine.config['learning_handoff_required_since']='2999-01-01T00:00:00+00:00'
        self.assertEqual('in_review',self.engine.submit(self.session,'Existing session evidence')['status'])

    def test_rejected_and_tampered_evidence_never_recalled(self):
        c=self.candidate('company')
        with self.assertRaises(WorkplaceError):
            self.handoff.decide('pilot','emp-fixture','emp-0001',c['proposal'],'accept','Checked','wrong')
        self.handoff.decide('pilot','emp-fixture','emp-0001',c['proposal'],'reject','Insufficient evidence.',c['sha256'])
        self.assertEqual([],Memory(self.engine).search('emp-fixture','orbital'))
        with self.assertRaises(WorkplaceError):
            self.handoff.decide('pilot','emp-fixture','emp-0001',c['proposal'],'accept','Different decision',c['sha256'])

    def test_proposal_change_after_assessment_cannot_be_reviewed(self):
        c=self.candidate()
        path=self.handoff.knowledge.proposal_path('employees/emp-0001-oliver',c['proposal'])
        path.write_text(path.read_text(encoding='utf-8')+'\nChanged after assessment\n',encoding='utf-8')
        with self.assertRaisesRegex(WorkplaceError,'differs from its recorded assessment'):
            self.handoff.inspect('pilot','emp-fixture','emp-0001',c['proposal'])

    def test_checkpoint_change_invalidates_candidate(self):
        c=self.candidate()
        with self.assertRaisesRegex(WorkplaceError,'preserve its evidence'):
            self.engine.checkpoint(self.session,'Changed checkpoint after proposal')
        with self.engine.connection(write=True) as db:
            db.execute('UPDATE sessions SET checkpoint=? WHERE id=?',('Simulated tampering',self.session))
        with self.assertRaisesRegex(WorkplaceError,'no longer matches'):
            self.handoff.inspect('pilot','emp-fixture','emp-0001',c['proposal'])
        self.engine.config['learning_handoff_required_since']='2000-01-01T00:00:00+00:00'
        with self.assertRaises(WorkplaceError): self.engine.submit(self.session,'Evidence')

    def test_index_failure_can_retry_without_duplicate_promotion(self):
        c=self.candidate('company')
        with patch.object(Memory,'index',side_effect=OSError('fixture')):
            with self.assertRaisesRegex(WorkplaceError,'retry'):
                self.handoff.decide('pilot','emp-fixture','emp-0001',c['proposal'],'accept','Checked fixture',c['sha256'])
        result=self.handoff.decide('pilot','emp-fixture','emp-0001',c['proposal'],'accept','Checked fixture',c['sha256'])
        self.assertIn(result['memory'],[x['path'] for x in Memory(self.engine).search('emp-fixture','orbital')])

    def test_concurrent_same_assessment_is_idempotent(self):
        self.engine.checkpoint(self.session,'Concurrent fixture checkpoint')
        def invoke(_):
            return self.handoff.assess(self.session,'candidate',reviewer='emp-fixture',confidence='low', scope='company',title='Title',summary='Summary',guidance='Guidance',limitations='Fixture')
        with ThreadPoolExecutor(max_workers=4) as pool:
            values=list(pool.map(invoke,range(4)))
        self.assertEqual(1,len({v['sha256'] for v in values}))
        self.assertEqual(1,len(self.handoff.inbox('pilot','emp-fixture')))

    def test_api_tool_cannot_submit_without_assessment(self):
        self.engine.config['learning_handoff_required_since']='2000-01-01T00:00:00+00:00'
        task=self.task()
        tools=AgentTools(self.engine,self.session,self.root,task,'emp-0001',65536)
        with self.assertRaisesRegex(WorkplaceError,'assess_learning'):
            tools.call('submit_work',{'evidence':'Evidence'})
        args=dict(outcome='none', reviewer='',scope='',title='',summary='',guidance='',limitations='',evidence_ref='',confidence='')
        self.assertEqual('none',tools.call('assess_learning',args)['outcome'])

    def test_prior_submission_is_scoped_and_bound_to_actual_evidence(self):
        self.engine.submit(self.session,'Verified original fixture observation.')
        self.engine.create_task(self.task('TASK-002',allowed_write_paths=['planning/TASK-002/**']))
        second=self.engine.claim('pilot','TASK-002','emp-0001')['session']
        proposal=self.handoff.assess(second,'candidate',reviewer='emp-fixture',confidence='low', scope='company',
            title='Verified observation',summary='Use the verified observation',guidance='Apply the observed boundary',
            limitations='Fixture only',evidence_ref='submission:1')
        inspected=self.handoff.inspect('pilot','emp-fixture','emp-0001',proposal['proposal'])
        self.assertEqual('Verified original fixture observation.',inspected['data']['sources'][0]['content'])
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE submissions SET evidence='tampered' WHERE id=1")
        with self.assertRaisesRegex(WorkplaceError,'no longer matches'):
            self.handoff.inspect('pilot','emp-fixture','emp-0001',proposal['proposal'])

    def test_api_reviewer_uses_only_assigned_project(self):
        c=self.candidate('company')
        self.engine.create_task(self.task('REVIEW-001',owner='emp-fixture',allowed_write_paths=['quality/**'],reviewers=['emp-0001']))
        session=self.engine.claim('pilot','REVIEW-001','emp-fixture')['session']
        tool=AgentTools(self.engine,session,self.root,self.task('REVIEW-001',owner='emp-fixture',project='pilot'),'emp-fixture',65536)
        self.assertEqual(c['proposal'],tool.call('learning_inbox',{})['proposals'][0]['proposal'])
        observed=tool.call('learning_inspect',{'author':'emp-0001','proposal':c['proposal']})
        result=tool.call('learning_decide',{'author':'emp-0001','proposal':c['proposal'],'decision':'accept',
            'evidence':'Independently checked the fixture.','fingerprint':observed['sha256']})
        self.assertIn(result['memory'],[x['path'] for x in Memory(self.engine).search('emp-fixture','orbital')])

    def test_host_cli_can_record_no_learning(self):
        file=self.root.parent/'assessment.yaml'
        file.write_text('outcome: none\n',encoding='utf-8')
        result=subprocess.run([sys.executable,str(REPO/'skills/org/scripts/org.py'),'--workplace',str(REPO),
            '--organization',str(self.root),'learning-assess','--session',self.session,'--file',str(file)],
            capture_output=True,text=True)
        self.assertEqual(0,result.returncode,result.stderr)
        self.assertEqual('none',json.loads(result.stdout)['outcome'])

    def test_invalid_evidence_reference_fails_cleanly(self):
        with self.assertRaisesRegex(WorkplaceError,'Evidence reference'):
            self.handoff.assess(self.session,'candidate',reviewer='emp-fixture',confidence='low', scope='company',
                title='Title',summary='Summary',guidance='Guidance',limitations='Fixture',evidence_ref=42)

    def test_owner_can_independently_review_without_an_employee_wakeup(self):
        with self.engine.connection(write=True) as db:
            definition=json.loads(db.execute("SELECT definition FROM projects WHERE id='pilot'").fetchone()[0])
            definition['team']=['emp-0001']
            db.execute("UPDATE projects SET definition=? WHERE id='pilot'",(json.dumps(definition),))
        self.engine.checkpoint(self.session,'The boundary was checked in a fixture.')
        c=self.handoff.assess(self.session,'candidate',reviewer='owner',confidence='low', scope='company',title='Boundary',
            summary='Check boundary',guidance='Check the boundary.',limitations='Fixture only')
        self.assertEqual(c['proposal'],self.handoff.inbox('pilot','owner')[0]['proposal'])
        with self.engine.connection() as db:
            self.assertEqual(0,db.execute("SELECT count(*) FROM message_wakeups WHERE recipient='owner'").fetchone()[0])
        result=self.handoff.decide('pilot','owner','emp-0001',c['proposal'],'accept','Owner checked fixture',c['sha256'])
        self.assertIn(result['memory'],[x['path'] for x in Memory(self.engine).search('emp-fixture','boundary')])

    def test_exact_company_duplicate_reuses_memory_without_exposing_private_scope(self):
        first=self.candidate('company')
        published=self.handoff.decide('pilot','emp-fixture','emp-0001',first['proposal'],'accept','Checked',first['sha256'])
        self.engine.create_task(self.task('OTHER-001',owner='emp-fixture',allowed_write_paths=['quality/**'],reviewers=['emp-0001']))
        other=self.engine.claim('pilot','OTHER-001','emp-fixture')['session']
        self.engine.checkpoint(other,'Independent corroborating fixture observation.')
        second=self.handoff.assess(other,'candidate',reviewer='emp-0001',confidence='low', scope='company',
            title='Orbital boundary',summary='Check orbital boundary before release',
            guidance='Inspect the orbital boundary before release.',limitations='One controlled fixture only.')
        reused=self.handoff.decide('pilot','emp-0001','emp-fixture',second['proposal'],'accept','Checked too',second['sha256'])
        self.assertEqual(published['memory'],reused['memory'])
        self.assertEqual(1,len(list((self.root/'company/knowledge/reviewed').glob('*.md'))))
        link=self.root/'employees/emp-fixture/knowledge-workflows'/f"{second['proposal']}.promotion.md"
        self.assertTrue(link.is_file())

    def test_identical_personal_lessons_remain_separate_per_employee(self):
        first=self.candidate('personal')
        one=self.handoff.decide('pilot','emp-fixture','emp-0001',first['proposal'],'accept','Checked',first['sha256'])
        self.engine.create_task(self.task('OTHER-001',owner='emp-fixture',allowed_write_paths=['quality/**'],reviewers=['emp-0001']))
        other=self.engine.claim('pilot','OTHER-001','emp-fixture')['session']
        self.engine.checkpoint(other,'Independent fixture observation.')
        second=self.handoff.assess(other,'candidate',reviewer='emp-0001',confidence='low', scope='personal',
            title='Orbital boundary',summary='Check orbital boundary before release',
            guidance='Inspect the orbital boundary before release.',limitations='One controlled fixture only.')
        two=self.handoff.decide('pilot','emp-0001','emp-fixture',second['proposal'],'accept','Checked',second['sha256'])
        self.assertNotEqual(one['memory'],two['memory'])
        self.assertNotIn(one['memory'],[x['path'] for x in Memory(self.engine).search('emp-fixture','orbital')])
        self.assertNotIn(two['memory'],[x['path'] for x in Memory(self.engine).search('emp-0001','orbital')])

    def test_concurrent_identical_company_promotions_create_one_memory(self):
        first=self.candidate('company')
        self.engine.create_task(self.task('OTHER-001',owner='emp-fixture',allowed_write_paths=['quality/**'],reviewers=['emp-0001']))
        other=self.engine.claim('pilot','OTHER-001','emp-fixture')['session']
        self.engine.checkpoint(other,'Independent fixture observation.')
        second=self.handoff.assess(other,'candidate',reviewer='emp-0001',confidence='low', scope='company',
            title='Orbital boundary',summary='Check orbital boundary before release',
            guidance='Inspect the orbital boundary before release.',limitations='One controlled fixture only.')
        def review(item):
            author,reviewer,c=item
            return self.handoff.decide('pilot',reviewer,author,c['proposal'],'accept','Checked',c['sha256'])
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(review,[('emp-0001','emp-fixture',first),('emp-fixture','emp-0001',second)]))
        self.assertEqual(results[0]['memory'],results[1]['memory'])
        self.assertEqual(1,len(list((self.root/'company/knowledge/reviewed').glob('*.md'))))

    def test_modified_published_lesson_is_not_silently_reused(self):
        first=self.candidate('company')
        original=self.handoff.decide('pilot','emp-fixture','emp-0001',first['proposal'],'accept','Checked',first['sha256'])
        path=self.root/original['memory']
        path.write_text(path.read_text(encoding='utf-8')+'\nTampered body\n',encoding='utf-8')
        self.engine.create_task(self.task('OTHER-001',owner='emp-fixture',allowed_write_paths=['quality/**'],reviewers=['emp-0001']))
        other=self.engine.claim('pilot','OTHER-001','emp-fixture')['session']
        self.engine.checkpoint(other,'Independent fixture observation.')
        second=self.handoff.assess(other,'candidate',reviewer='emp-0001',confidence='low', scope='company',
            title='Orbital boundary',summary='Check orbital boundary before release',
            guidance='Inspect the orbital boundary before release.',limitations='One controlled fixture only.')
        with self.assertRaisesRegex(WorkplaceError,'modified'):
            self.handoff.decide('pilot','emp-0001','emp-fixture',second['proposal'],'accept','Checked',second['sha256'])

    def test_archived_or_invalidated_lesson_is_not_reused(self):
        for status in ('invalidated','archived'):
            with self.subTest(status=status):
                # Separate fixture directories keep each history independent.
                import tempfile, shutil
                from pathlib import Path
                from agentic_workplace.engine import Engine
                with tempfile.TemporaryDirectory() as tmp:
                    root=Path(tmp)/'organization'
                    shutil.copytree(self.root,root,ignore=shutil.ignore_patterns('*.sqlite3*','checkpoint.md'))
                    engine=Engine(root); engine.initialize()
                    project=dict(self.project,id='isolated')
                    engine.create_project(project)
                    task=self.task('TASK-A',project='isolated',allowed_write_paths=['planning/TASK-A/**'])
                    engine.create_task(task); session=engine.claim('isolated','TASK-A','emp-0001')['session']
                    engine.checkpoint(session,'First independently observed fixture fact.')
                    handoff=LearningHandoff(engine)
                    kwargs=dict(scope='company',title='Boundary',summary='Boundary summary',guidance='Check boundary.',limitations='Fixture',confidence='low')
                    c=handoff.assess(session,'candidate',reviewer='emp-fixture',**kwargs)
                    old=handoff.decide('isolated','emp-fixture','emp-0001',c['proposal'],'accept','Checked',c['sha256'])
                    path=root/old['memory']; path.write_text(path.read_text(encoding='utf-8').replace('status: validated',f'status: {status}'),encoding='utf-8')
                    engine.create_task(self.task('TASK-B',project='isolated',owner='emp-fixture',allowed_write_paths=['quality/**'],reviewers=['emp-0001']))
                    second=engine.claim('isolated','TASK-B','emp-fixture')['session'];engine.checkpoint(second,'A second independent fixture fact.')
                    c2=handoff.assess(second,'candidate',reviewer='emp-0001',**kwargs)
                    result=handoff.decide('isolated','emp-0001','emp-fixture',c2['proposal'],'accept','Checked',c2['sha256'])
                    self.assertNotEqual(old['memory'],result['memory'])
                    self.assertIn(result['memory'],[x['path'] for x in Memory(engine).search('emp-fixture','boundary')])

    def test_superseded_personal_and_company_lessons_are_not_reused(self):
        from agentic_workplace.knowledge import document, sha
        for scope in ('company','personal'):
            with self.subTest(scope=scope):
                import tempfile, shutil
                from pathlib import Path
                from agentic_workplace.engine import Engine
                with tempfile.TemporaryDirectory() as tmp:
                    root=Path(tmp)/'organization'; shutil.copytree(self.root,root,ignore=shutil.ignore_patterns('*.sqlite3*','checkpoint.md'))
                    engine=Engine(root);engine.initialize();engine.create_project(dict(self.project,id='isolated'))
                    engine.create_task(self.task('TASK-A',project='isolated',allowed_write_paths=['planning/TASK-A/**']))
                    first=engine.claim('isolated','TASK-A','emp-0001')['session']; engine.checkpoint(first,'First fixture fact.')
                    h=LearningHandoff(engine)
                    args=dict(scope=scope,title='Boundary',summary='Boundary summary',guidance='Check boundary.',limitations='Fixture',confidence='low')
                    c=h.assess(first,'candidate',reviewer='emp-fixture',**args)
                    old=h.decide('isolated','emp-fixture','emp-0001',c['proposal'],'accept','Checked',c['sha256'])
                    base='company/knowledge' if scope=='company' else 'employees/emp-0001-oliver/knowledge'
                    markers='company/knowledge-supersessions' if scope=='company' else 'employees/emp-0001-oliver/knowledge-supersessions'
                    replacement=f'{base}/reviewed/replacement.md'; repl=root/replacement;repl.write_text('# Replacement\n\nDifferent fixture guidance.\n',encoding='utf-8')
                    marker=root/markers/'fixture.md';marker.parent.mkdir(parents=True,exist_ok=True)
                    marker.write_text(document({'kind':'knowledge-supersession-v1','old':{'path':old['memory'],'sha256':sha((root/old['memory']).read_text(encoding='utf-8'))},'replacement':replacement,'replacement_sha256':sha(repl.read_text(encoding='utf-8'))},'# Fixture supersession'),encoding='utf-8')
                    engine.submit(first,'Finished first fixture.')
                    engine.create_task(self.task('TASK-B',project='isolated',allowed_write_paths=['planning/TASK-B/**']))
                    second=engine.claim('isolated','TASK-B','emp-0001')['session']; engine.checkpoint(second,'Second fixture fact.')
                    c2=h.assess(second,'candidate',reviewer='emp-fixture',**args)
                    result=h.decide('isolated','emp-fixture','emp-0001',c2['proposal'],'accept','Checked',c2['sha256'])
                    self.assertNotEqual(old['memory'],result['memory'])
                    self.assertIn(result['memory'],[x['path'] for x in Memory(engine).search('emp-0001','boundary')])
