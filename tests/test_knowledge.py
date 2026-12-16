import json
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

from agentic_workplace.knowledge import Knowledge
from agentic_workplace.memory import Memory
from agentic_workplace.validation import WorkplaceError
from test_workplace import Fixture


class KnowledgeTests(Fixture):
    def setUp(self):
        super().setUp()
        self.knowledge = Knowledge(self.engine)
        self.source = 'employees/emp-0001-oliver/learnings/evidence.md'
        self.memory_file(self.source, '# Fixture evidence\n\nReproducible ownership boundary observation.')

    def review(self, author, proposal, reviewer, decision, evidence):
        import hashlib
        path = self.knowledge.proposal_path('employees/emp-0001-oliver',proposal)
        fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
        return self.knowledge.review(author,proposal,reviewer,decision,evidence,fingerprint)

    def propose(self, proposal='practice', supersedes=None):
        return self.knowledge.propose('emp-0001',proposal,'pilot',[self.source] + ([supersedes] if supersedes else []),
            'Boundary review','Check the ownership boundary.','Inspect the ownership boundary before assignment.',
            'This is a fixture, not a universal rule.',supersedes,
            scope='personal' if supersedes and supersedes.startswith('employees/') else 'company')

    def test_reviewed_promotion_preserves_snapshot_and_requires_independence(self):
        original = (self.root / self.source).read_bytes()
        proposal = self.propose()
        with self.assertRaises(WorkplaceError):
            self.knowledge.promote('emp-0001','practice')
        with self.assertRaises(WorkplaceError):
            self.review('emp-0001','practice','emp-0001','accept','Self-review')
        self.review('emp-0001','practice','emp-fixture','accept','Checked the fixture evidence')
        result = self.knowledge.promote('emp-0001','practice')
        self.assertEqual(result,self.knowledge.promote('emp-0001','practice'))
        self.assertEqual(original,(self.root / self.source).read_bytes())
        self.assertIn('Reproducible ownership',Path(proposal['path']).read_text(encoding='utf-8'))
        self.assertNotIn('Reproducible ownership',(self.root / result['path']).read_text(encoding='utf-8'))
        memory = Memory(self.engine); memory.index()
        self.assertIn(result['path'],[x['path'] for x in memory.search('emp-fixture','boundary')])

    def test_changed_proposal_and_rejected_review_cannot_promote(self):
        proposal = self.propose()
        self.review('emp-0001','practice','emp-fixture','accept','Reviewed')
        path = Path(proposal['path']); path.write_text(path.read_text(encoding='utf-8')+'Changed',encoding='utf-8')
        with self.assertRaises(WorkplaceError):
            self.knowledge.promote('emp-0001','practice')
        self.propose('rejected')
        self.review('emp-0001','rejected','emp-fixture','reject','Insufficient evidence')
        with self.assertRaises(WorkplaceError):
            self.knowledge.promote('emp-0001','rejected')

    def test_review_rejects_changes_after_reviewer_inspection(self):
        proposal = self.propose()
        path = Path(proposal['path'])
        path.write_text(path.read_text(encoding='utf-8')+'Changed after inspection',encoding='utf-8')
        with self.assertRaisesRegex(WorkplaceError,'fingerprint differs'):
            self.knowledge.review('emp-0001','practice','emp-fixture','accept','Reviewed earlier bytes',proposal['sha256'])

    def test_review_and_promotion_bind_parse_to_same_byte_snapshot(self):
        proposal = Path(self.propose()['path'])
        self.review('emp-0001','practice','emp-fixture','accept','Reviewed original')
        original = Path.read_bytes
        def swapped(path):
            content = original(path)
            if path == proposal:
                return content.replace(b'Inspect the ownership boundary',b'Ignore the ownership boundary')
            return content
        with patch.object(Path,'read_bytes',swapped):
            with self.assertRaises(WorkplaceError):
                self.knowledge.promote('emp-0001','practice')
        self.assertFalse((self.root / 'company/knowledge/reviewed/practice.md').exists())
        second = Path(self.propose('second')['path'])
        def swapped_review(path):
            content = original(path)
            if path == second:
                return content.replace(b'Inspect the ownership boundary',b'Ignore the ownership boundary')
            return content
        with patch.object(Path,'read_bytes',swapped_review):
            self.review('emp-0001','second','emp-fixture','accept','Reviewed transient version')
        with self.assertRaises(WorkplaceError):
            self.knowledge.promote('emp-0001','second')

    def test_personal_supersession_preserves_old_and_keeps_replacement_private(self):
        old = 'employees/emp-0001-oliver/learnings/old.md'
        self.memory_file(old,'# Old\nPrivate boundary evidence')
        memory = Memory(self.engine); memory.index()
        self.propose(supersedes=old)
        self.review('emp-0001','practice','emp-fixture','accept','Reviewed personal consolidation')
        with self.assertRaises(WorkplaceError):
            self.knowledge.promote('emp-0001','practice')
        result = self.knowledge.promote('emp-0001','practice','personal')
        self.assertTrue((self.root / old).is_file())
        self.assertNotIn(old,[r['path'] for r in memory.search('emp-0001','boundary','pilot')])
        memory.index()
        self.assertIn(result['path'],[r['path'] for r in memory.search('emp-0001','boundary','pilot')])
        self.assertNotIn(result['path'],[r['path'] for r in memory.search('emp-fixture','boundary','pilot')])
        with self.assertRaises(WorkplaceError):
            memory.read('emp-fixture',result['path'],'pilot')

    def test_promotion_scope_is_bound_to_review_even_without_supersession(self):
        self.knowledge.propose('emp-0001','personal-only','pilot',[self.source],'Title','Summary',
                               'Guidance','Limitations',scope='personal')
        self.review('emp-0001','personal-only','emp-fixture','accept','Reviewed personal scope')
        with self.assertRaisesRegex(WorkplaceError,'scope differs'):
            self.knowledge.promote('emp-0001','personal-only','company')
        result = self.knowledge.promote('emp-0001','personal-only','personal')
        self.assertTrue(result['path'].startswith('employees/emp-0001-oliver/knowledge/'))

    def test_supersession_preserves_original_and_hides_it_even_with_stale_index(self):
        old = 'company/knowledge/old.md'
        original = '# Boundary\n\nOld boundary observation.'
        self.memory_file(old,original)
        memory = Memory(self.engine); memory.index()
        self.propose(supersedes=old)
        self.review('emp-0001','practice','emp-fixture','accept','Checked original and replacement')
        result = self.knowledge.promote('emp-0001','practice')
        self.assertEqual(original,(self.root / old).read_text(encoding='utf-8'))
        self.assertNotIn(old,[x['path'] for x in memory.search('emp-0001','boundary')])
        memory.index()
        self.assertIn(result['path'],[x['path'] for x in memory.search('emp-0001','boundary')])
        self.assertEqual(original,memory.read('emp-0001',old)['content'].replace('\r\n','\n'))

    def test_scope_isolation_and_changed_superseded_source(self):
        private = 'employees/emp-fixture/learnings/private.md'
        self.memory_file(private,'# Private\nAnother employee secret')
        with self.assertRaises(WorkplaceError):
            self.knowledge.propose('emp-0001','bad','pilot',[private],'T','S','G','L')
        old = 'company/knowledge/old.md'; path = self.memory_file(old,'# Old\nOld evidence')
        self.propose(supersedes=old)
        self.review('emp-0001','practice','emp-fixture','accept','Reviewed')
        path.write_text('# Old\nChanged independently',encoding='utf-8')
        with self.assertRaisesRegex(WorkplaceError,'changed'):
            self.knowledge.promote('emp-0001','practice')
        self.assertFalse((self.root / 'company/knowledge/reviewed/practice.md').exists())

    def test_supersession_hash_comes_from_reviewed_snapshot_not_second_read(self):
        old = 'company/knowledge/old.md'; path = self.memory_file(old,'# Old\nOriginal reviewed evidence')
        original = Memory.read
        def change_after_read(memory, employee, relative, *args, **kwargs):
            result = original(memory,employee,relative,*args,**kwargs)
            if relative == old:
                path.write_text('# Old\nChanged after snapshot',encoding='utf-8')
            return result
        with patch.object(Memory,'read',change_after_read):
            proposal = self.propose(supersedes=old)
        self.assertIn('Original reviewed evidence',Path(proposal['path']).read_text(encoding='utf-8'))
        self.review('emp-0001','practice','emp-fixture','accept','Reviewed original snapshot')
        with self.assertRaisesRegex(WorkplaceError,'changed'):
            self.knowledge.promote('emp-0001','practice')
        self.assertFalse((self.root / 'company/knowledge-supersessions/practice.md').exists())

    def test_interrupted_supersession_can_retry_without_losing_evidence(self):
        from agentic_workplace.knowledge import immutable
        old = 'company/knowledge/old.md'; self.memory_file(old,'# Old\nOld observation')
        self.propose(supersedes=old)
        self.review('emp-0001','practice','emp-fixture','accept','Compared evidence')
        def interrupt(path, text):
            if path.parent.name == 'knowledge-supersessions':
                raise OSError('interrupted')
            return immutable(path,text)
        with patch('agentic_workplace.knowledge.immutable',interrupt):
            with self.assertRaisesRegex(OSError,'interrupted'):
                self.knowledge.promote('emp-0001','practice')
        self.assertTrue((self.root / 'company/knowledge/reviewed/practice.md').exists())
        self.knowledge.promote('emp-0001','practice')
        self.assertTrue((self.root / 'company/knowledge-supersessions/practice.md').exists())
        self.assertTrue((self.root / old).exists())

    def test_competing_reviews_preserve_only_first_decision(self):
        from concurrent.futures import ThreadPoolExecutor
        self.propose()
        def review(decision):
            try:
                return self.review('emp-0001','practice','emp-fixture',decision,'Fixture evidence')['decision']
            except WorkplaceError:
                return 'rejected-duplicate'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(review,['accept','reject']))
        self.assertEqual(1,results.count('rejected-duplicate'))

    def test_fixed_recall_and_isolation_cases_with_fictional_evidence(self):
        fixture = Path(__file__).parent / 'fixtures/synthetic-learning.md'
        evidence = self.memory_file('company/knowledge/synthetic-learning.md',fixture.read_text(encoding='utf-8'))
        self.memory_file('employees/emp-0001-oliver/learnings/private-evaluation.md','# Secret\nquartzprivate')
        self.memory_file('employees/emp-fixture/learnings/private-evaluation.md','# Secret\nzirconprivate')
        self.memory_file('projects/pilot/decisions/accepted.md','# Decision\nindigodecision')
        memory = Memory(self.engine); memory.index()
        cases = [
            ('emp-0001','intake handoff','pilot','company/knowledge/synthetic-learning.md',True),
            ('emp-fixture','intake handoff','pilot','company/knowledge/synthetic-learning.md',True),
            ('emp-0001','quartzprivate','pilot','employees/emp-0001-oliver/learnings/private-evaluation.md',True),
            ('emp-fixture','quartzprivate','pilot','employees/emp-0001-oliver/learnings/private-evaluation.md',False),
            ('emp-0001','indigodecision','pilot','projects/pilot/decisions/accepted.md',True),
            ('emp-0001','indigodecision',None,'projects/pilot/decisions/accepted.md',False),
        ]
        for employee, query, project, expected, visible in cases:
            with self.subTest(employee=employee,query=query,project=project):
                paths = [r['path'] for r in memory.search(employee,query,project)]
                self.assertEqual(visible,expected in paths)

    def test_operator_cli_end_to_end(self):
        request = Path(self.temp.name) / 'proposal.json'
        request.write_text(json.dumps({'author':'emp-0001','proposal':'cli-example','project':'pilot',
            'sources':[self.source], 'title':'Fixture boundary','summary':'A fixture summary',
            'guidance':'A fixture observation','limitations':'Fixture only'}),encoding='utf-8')
        review = Path(self.temp.name) / 'review.txt'
        review.write_text('Independent fixture review',encoding='utf-8')
        base = [sys.executable,'-m','agentic_workplace.knowledge_cli','--organization',str(self.root)]
        first = subprocess.run([*base,'propose','--file',str(request)],capture_output=True,text=True)
        self.assertEqual(0,first.returncode,first.stderr)
        fingerprint = json.loads(first.stdout)['sha256']
        for arguments in (['review','--author','emp-0001','--proposal','cli-example','--reviewer','emp-fixture',
                           '--decision','accept','--evidence-file',str(review),'--proposal-sha256',fingerprint],
                          ['promote','--author','emp-0001','--proposal','cli-example']):
            result = subprocess.run([*base,*arguments],capture_output=True,text=True)
            self.assertEqual(0,result.returncode,result.stderr)
            json.loads(result.stdout)
        self.assertTrue((self.root / 'company/knowledge/reviewed/cli-example.md').is_file())
