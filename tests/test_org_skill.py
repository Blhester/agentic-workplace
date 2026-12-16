import json
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from test_workplace import Fixture, REPO


class OrgSkillUpgradeTests(Fixture):
    def setUp(self):
        super().setUp()
        self.target = Path(self.temp.name) / 'installed' / 'org'
        self.installer = [sys.executable, str(REPO / 'scripts/install_org_skill.py'), '--destination', str(self.target)]

    def command(self, *args, success=True):
        result = subprocess.run([*self.installer, *args], cwd=self.temp.name, capture_output=True, text=True)
        if success:
            self.assertEqual(0, result.returncode, result.stderr)
            return json.loads(result.stdout)
        self.assertNotEqual(0, result.returncode)
        return result.stderr

    def launch(self, *args):
        command = [sys.executable, str(self.target / 'scripts/org.py'), '--organization', str(self.root), *args]
        result = subprocess.run(command, cwd=self.temp.name, capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)
        return json.loads(result.stdout)

    def test_fresh_install_planning_uses_bootstrap_and_successor_owners(self):
        self.command()
        first = {'id':'owner-test','name':'Owner test','objective':'Verify intake', 'acceptance_criteria':['Works']}
        first_path = Path(self.temp.name) / 'owner-test.yaml'
        first_path.write_text(yaml.safe_dump(first), encoding='utf-8')
        self.assertEqual('emp-0001', self.launch('planner-show')['planner'])
        result = self.launch('project-start','--file',str(first_path))
        self.assertEqual('emp-0001', result['planning_owner'])
        task = self.launch('task-show','--project','owner-test','--task','PLAN-001')
        session = self.launch('claim','--project','owner-test','--task','PLAN-001','--employee',task['owner'])['session']
        self.assertIn('Oliver', self.launch('context','--session',session)['text'])
        self.launch('suspend','--session',session)
        # Resolve the test planning session before handoff by using a separate fixture organization.
        from agentic_workplace.engine import Engine
        from agentic_workplace.lifecycle import Lifecycle
        other = Path(self.temp.name) / 'successor-organization'
        shutil.copytree(REPO / 'organization', other, ignore=shutil.ignore_patterns('*.sqlite3*','checkpoint.md'))
        # Reuse the test-only active successor and registry from our fixture, without modifying production.
        shutil.copytree(self.root / 'employees/emp-fixture', other / 'employees/emp-fixture')
        shutil.copy2(self.root / 'company/employee-registry.yaml', other / 'company/employee-registry.yaml')
        engine = Engine(other); engine.initialize(); Lifecycle(engine).planner_handoff('emp-fixture','Fixture handoff')
        second_path = Path(self.temp.name) / 'successor.yaml'
        second_path.write_text(yaml.safe_dump(dict(first,id='successor-test')), encoding='utf-8')
        helper = [sys.executable, str(self.target / 'scripts/org.py'), '--organization', str(other)]
        def invoke(*args):
            value = subprocess.run([*helper,*args], cwd=self.temp.name, capture_output=True, text=True)
            self.assertEqual(0,value.returncode,value.stderr)
            return json.loads(value.stdout)
        self.assertEqual('emp-fixture', invoke('planner-show')['planner'])
        start = invoke('project-start','--file',str(second_path))
        self.assertEqual('emp-fixture',start['planning_owner'])
        owner = invoke('task-show','--project','successor-test','--task','PLAN-001')['owner']
        session = invoke('claim','--project','successor-test','--task','PLAN-001','--employee',owner)['session']
        self.assertIn('emp-fixture',invoke('context','--session',session)['text'])
        plan = {'schema_version':1,'project':'successor-test','requirements':'# Requirements\nFixture.',
                'roadmap':'# Roadmap\nFixture.','team':['emp-fixture'],
                'ownership':[{'component':'discovery','owner':'emp-fixture','paths':['docs/discovery/**']}],
                'contracts':{},'staffing_proposals':[],
                'tasks':[{'schema_version':1,'id':'TASK-1','project':'successor-test','title':'Fixture task',
                          'owner':'emp-fixture','dependencies':['PLAN-001'],'contracts':[],
                          'allowed_write_paths':['docs/discovery/**'],'deliverables':['docs/discovery/fixture.md'],
                          'acceptance_criteria':['Fixture criterion'],'reviewers':['owner'],'tags':[]}]}
        Path(start['plan_path']).write_text(yaml.safe_dump(plan), encoding='utf-8')
        invoke('plan-check','--project','successor-test')
        invoke('plan-submit','--project','successor-test','--session',session)
        premature = subprocess.run([*helper,'plan-apply','--project','successor-test'],cwd=self.temp.name,capture_output=True,text=True)
        self.assertNotEqual(0,premature.returncode)
        review = Path(self.temp.name) / 'successor-review.txt'
        review.write_text('Synthetic fixture owner acceptance only',encoding='utf-8')
        invoke('review','--project','successor-test','--task','PLAN-001','--reviewer','owner',
               '--decision','accept','--evidence-file',str(review))
        invoke('plan-apply','--project','successor-test')
        invoke('planner-handoff','--employee','emp-0001','--reason','Fixture second handoff')
        reused = invoke('project-start','--file',str(second_path))
        self.assertEqual('completed',reused['planning_status'])
        self.assertEqual('emp-fixture',reused['planning_owner'])
        self.assertEqual('emp-0001',reused['coordinator'])

    def test_update_preserves_binding_unmanaged_files_and_full_backup(self):
        self.command()
        (self.target / 'personal-notes.md').write_text('Keep me',encoding='utf-8')
        local = self.target / 'local.json'
        local.write_text('{"workplace":"custom-binding","note":"keep"}\n',encoding='utf-8')
        dry = self.command('--update','--check')
        self.assertTrue(dry['checked'])
        updated = self.command('--update')
        self.assertEqual('Keep me',(self.target / 'personal-notes.md').read_text(encoding='utf-8'))
        self.assertIn('custom-binding',local.read_text(encoding='utf-8'))
        backup = Path(updated['backup'])
        self.assertTrue((backup / 'SKILL.md').is_file())
        self.assertFalse(backup.is_relative_to(self.target.parent))
        self.assertEqual('Keep me',(backup / 'personal-notes.md').read_text(encoding='utf-8'))
        self.assertIn('custom-binding',(backup / 'local.json').read_text(encoding='utf-8'))

    def test_split_code_and_organization_binding(self):
        self.command()
        local = self.target / 'local.json'
        local.write_text(json.dumps({'workplace': str(REPO), 'organization': str(self.root), 'python': sys.executable}), encoding='utf-8')
        result = subprocess.run([sys.executable, str(self.target / 'scripts/org.py'), 'status'], cwd=self.temp.name, capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn('emp-fixture', [x['id'] for x in json.loads(result.stdout)['employees']])

    def test_skill_source_pin_refuses_other_installer_checkout(self):
        self.command()
        local = self.target / 'local.json'
        local.write_text(json.dumps({'workplace': str(REPO), 'skill_source': str(Path(self.temp.name) / 'elsewhere')}), encoding='utf-8')
        self.assertIn('pinned to a different skill source', self.command('--update', '--check', success=False))

    def test_manifest_upgrade_replaces_only_unchanged_old_managed_version(self):
        import hashlib
        self.command()
        managed = self.target / 'SKILL.md'
        current = managed.read_bytes()
        older = current + b'\nOld release marker.\n'
        managed.write_bytes(older)
        manifest_path = self.target / '.org-skill-manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        manifest['files']['SKILL.md'] = hashlib.sha256(older).hexdigest()
        manifest_path.write_text(json.dumps(manifest),encoding='utf-8')
        upgraded = self.command('--update')
        self.assertEqual(current, managed.read_bytes())
        self.assertEqual(older, (Path(upgraded['backup']) / 'SKILL.md').read_bytes())

    def test_interrupted_upgrade_and_recovery_survive_process_death(self):
        import hashlib
        self.command()
        local = self.target / 'local.json'
        local.write_text('{"workplace":"custom","note":"keep"}',encoding='utf-8')
        personal = self.target / 'personal.txt'
        personal.write_text('before',encoding='utf-8')
        manifest_path = self.target / '.org-skill-manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        originals = {}
        for name in ('SKILL.md','agents/openai.yaml'):
            path = self.target / name
            originals[name] = path.read_bytes() + b'\n# prior release\n'
            path.write_bytes(originals[name])
            manifest['files'][name] = hashlib.sha256(originals[name]).hexdigest()
        manifest_path.write_text(json.dumps(manifest),encoding='utf-8')
        original_manifest = manifest_path.read_bytes()
        # Terminate the interpreter after its first atomic destination replacement.
        program = '''import os, runpy, sys\nfrom pathlib import Path\nreal = os.replace\ntarget = Path(sys.argv[2]).resolve()\ndef replace(a, b):\n    real(a, b)\n    if Path(b).resolve().is_relative_to(target): os._exit(73)\nos.replace = replace\nsys.argv = [sys.argv[1], "--destination", str(target), *sys.argv[3:]]\nrunpy.run_path(sys.argv[0], run_name="__main__")\n'''
        def die(*args):
            return subprocess.run([sys.executable,'-c',program,str(REPO / 'scripts/install_org_skill.py'),str(self.target),*args],capture_output=True,text=True)
        self.assertEqual(73,die('--update').returncode)
        self.assertIn('Interrupted update',self.command('--update','--check',success=False))
        # Changes made after the interruption are not overwritten by recovery.
        changed = self.target / 'SKILL.md'
        changed.write_bytes(b'user change after interruption')
        personal.write_text('after',encoding='utf-8')
        self.assertIn('overwrite local changes',self.command('--recover',success=False))
        self.assertEqual(b'user change after interruption',changed.read_bytes())
        # Resolve the conflict explicitly, then interrupt recovery itself and retry.
        changed.write_bytes((REPO / 'skills/org/SKILL.md').read_bytes())
        self.assertEqual(73,die('--recover').returncode)
        result = self.command('--recover')
        for name, content in originals.items():
            self.assertEqual(content,(self.target / name).read_bytes())
            self.assertEqual(content,(Path(result['backup']) / name).read_bytes())
        self.assertEqual(original_manifest,manifest_path.read_bytes())
        self.assertEqual('after',personal.read_text(encoding='utf-8'))
        self.assertIn('custom',local.read_text(encoding='utf-8'))
        self.assertTrue(self.command('--update','--check')['checked'])

    def test_interrupted_legacy_upgrade_restores_absent_manifest_and_added_file(self):
        self.command()
        baseline = Path(self.temp.name) / 'legacy'
        shutil.copytree(self.target,baseline)
        (self.target / '.org-skill-manifest.json').unlink()
        # Simulate an older version which did not manage this source file.
        (baseline / 'agents/openai.yaml').unlink()
        (self.target / 'agents/openai.yaml').unlink()
        program = '''import os, runpy, sys\nfrom pathlib import Path\nreal = os.replace\ntarget = Path(sys.argv[2]).resolve()\ndef replace(a, b):\n    real(a, b)\n    if Path(b).resolve() == target / ".org-skill-manifest.json": os._exit(74)\nos.replace = replace\nsys.argv = [sys.argv[1], "--destination", str(target), "--update", "--baseline", sys.argv[3]]\nrunpy.run_path(sys.argv[0], run_name="__main__")\n'''
        result = subprocess.run([sys.executable,'-c',program,str(REPO / 'scripts/install_org_skill.py'),str(self.target),str(baseline)],capture_output=True,text=True)
        self.assertEqual(74,result.returncode,result.stderr)
        self.assertTrue((self.target / 'agents/openai.yaml').exists())
        self.command('--recover')
        self.assertFalse((self.target / 'agents/openai.yaml').exists())
        self.assertFalse((self.target / '.org-skill-manifest.json').exists())
        self.assertTrue(self.command('--update','--baseline',str(baseline),'--check')['checked'])

    def test_managed_user_changes_and_legacy_without_baseline_are_never_overwritten(self):
        self.command()
        modified = self.target / 'SKILL.md'
        modified.write_text(modified.read_text(encoding='utf-8')+'\nUser customization.\n',encoding='utf-8')
        before = modified.read_bytes()
        self.assertIn('Local changes',self.command('--update',success=False))
        self.assertEqual(before,modified.read_bytes())
        (self.target / '.org-skill-manifest.json').unlink()
        self.assertIn('Legacy installation',self.command('--update',success=False))
        self.assertEqual(before,modified.read_bytes())

    def test_legacy_cannot_use_itself_as_a_baseline(self):
        self.command()
        (self.target / '.org-skill-manifest.json').unlink()
        message = self.command('--update','--baseline',str(self.target),success=False)
        self.assertIn('separately verified', message)
        self.assertFalse((self.target / '.org-skill-manifest.json').exists())

    def test_new_file_collision_is_not_overwritten(self):
        self.command()
        baseline = Path(self.temp.name) / 'prior'
        shutil.copytree(self.target,baseline)
        (self.target / '.org-skill-manifest.json').unlink()
        (baseline / 'agents/openai.yaml').unlink()
        target = self.target / 'agents/openai.yaml'
        target.write_text('interface: {display_name: Custom}\n',encoding='utf-8')
        before = target.read_bytes()
        self.assertIn('Local changes',self.command('--update','--baseline',str(baseline),success=False))
        self.assertEqual(before,target.read_bytes())

    def test_verified_legacy_baseline_enables_upgrade_and_conflicts_are_preserved(self):
        self.command()
        baseline = Path(self.temp.name) / 'verified-legacy'
        shutil.copytree(self.target,baseline)
        (self.target / '.org-skill-manifest.json').unlink()
        # Simulate a verified older release whose managed file differs from this source.
        old = (baseline / 'SKILL.md').read_bytes() + b'\nPrevious release.\n'
        (baseline / 'SKILL.md').write_bytes(old)
        (self.target / 'SKILL.md').write_bytes(old)
        self.assertTrue(self.command('--update','--baseline',str(baseline),'--check')['checked'])
        modified = self.target / 'references/workflow.md'
        modified.write_text(modified.read_text(encoding='utf-8')+'\nLocal custom instruction.\n',encoding='utf-8')
        before = modified.read_bytes()
        self.assertIn('Local changes',self.command('--update','--baseline',str(baseline),success=False))
        self.assertEqual(before,modified.read_bytes())
        # Restore only inside this disposable test fixture, then prove successful upgrade.
        shutil.copy2(baseline / 'references/workflow.md',modified)
        result = self.command('--update','--baseline',str(baseline))
        self.assertTrue(Path(result['backup']).is_dir())
        self.assertEqual(old,(Path(result['backup']) / 'SKILL.md').read_bytes())
        self.assertNotEqual(old,(self.target / 'SKILL.md').read_bytes())
        self.assertTrue((self.target / '.org-skill-manifest.json').is_file())
