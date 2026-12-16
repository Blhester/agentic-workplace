import json
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from agentic_workplace.memory import ContextBuilder
from agentic_workplace.planning import Planning
from agentic_workplace.staffing import Staffing
from agentic_workplace.validation import WorkplaceError
from test_workplace import Fixture, REPO


class OrgTests(Fixture):
    def setUp(self):
        super().setUp()
        self.planning = Planning(self.engine)
        self.brief = {"id": "new-product", "name": "New product", "objective": "Build a local tracker",
                      "requirements": ["Track progress"], "constraints": ["Local data only"],
                      "acceptance_criteria": ["Progress survives restart"], "source_repository": None}
        self.intake = self.planning.start(self.brief)
        self.plan_path = Path(self.intake["plan_path"])

    def draft(self, **updates):
        plan = {"schema_version": 1, "project": self.brief["id"], "requirements": "# Requirements\nTrack progress locally.",
                "roadmap": "# Roadmap\nDesign then implement and validate persistence.",
                "team": ["emp-0001", "emp-fixture"],
                "ownership": [{"component": "discovery", "owner": "emp-0001", "paths": ["docs/discovery/**"]}],
                "contracts": {"persistence-v1.md": "# Contract\nProgress must survive restart.\n"},
                "tasks": [self.task("TASK-DESIGN", project="new-product", dependencies=["PLAN-001"],
                    contracts=["persistence-v1.md"], allowed_write_paths=["docs/discovery/**"],
                    deliverables=["docs/discovery/design.md"])], "staffing_proposals": []}
        plan.update(updates)
        self.plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding="utf-8")
        return plan

    def accept(self):
        session = self.engine.claim("new-product", "PLAN-001", "emp-0001")["session"]
        self.planning.submit("new-product", session)
        self.engine.review("new-product", "PLAN-001", "owner", "accept", "Synthetic test owner accepts this exact fixture plan")
        return session

    def test_intake_needs_no_git_or_api_and_is_idempotent(self):
        second = self.planning.start(self.brief)
        self.assertEqual(self.intake, second)
        tasks = [task for task in self.engine.status()["tasks"] if task["project"] == "new-product"]
        self.assertEqual(1, len(tasks))
        self.assertEqual([], self.engine.status()["sessions"])
        changed = dict(self.brief, objective="Different objective")
        with self.assertRaisesRegex(WorkplaceError, "different brief"):
            self.planning.start(changed)

    def test_failed_intake_retries_before_and_after_planner_handoff(self):
        from unittest.mock import patch
        from agentic_workplace.lifecycle import Lifecycle
        for suffix, handoff in [('same',False),('handoff',True)]:
            brief = dict(self.brief,id=f'partial-{suffix}')
            with patch.object(self.engine,'create_task',side_effect=WorkplaceError('injected task failure')):
                with self.assertRaisesRegex(WorkplaceError,'injected'):
                    self.planning.start(brief)
            self.assertNotIn(brief['id'],self.engine.status()['projects'])
            self.assertFalse((self.root / 'projects' / brief['id'] / 'project.yaml').exists())
            if handoff:
                Lifecycle(self.engine).planner_handoff('emp-fixture','fixture handoff')
            result = self.planning.start(brief)
            self.assertEqual('emp-fixture' if handoff else 'emp-0001',result['planning_owner'])
            self.assertEqual(result['planning_owner'],yaml.safe_load((Path(result['directory']) / 'project.yaml').read_text(encoding='utf-8'))['team'][0])

    def test_intake_export_failure_recovers_and_preserves_user_files(self):
        from unittest.mock import patch
        brief = dict(self.brief,id='export-retry')
        with patch.object(self.engine,'materialize_project',side_effect=OSError('export failed')):
            with self.assertRaisesRegex(OSError,'export failed'):
                self.planning.start(brief)
        self.assertIn('export-retry',self.engine.status()['projects'])
        directory = self.root / 'projects/export-retry'
        directory.mkdir(parents=True,exist_ok=True)
        (directory / 'requirements.md').write_text('User authored',encoding='utf-8')
        self.planning.start(brief)
        self.assertEqual('User authored',(directory / 'requirements.md').read_text(encoding='utf-8'))
        self.assertTrue((directory / 'project.yaml').exists())
        self.assertTrue((directory / 'tasks/PLAN-001.yaml').exists())

    def test_existing_conflicting_project_snapshot_is_never_overwritten(self):
        brief = dict(self.brief,id='user-project')
        directory = self.root / 'projects/user-project'
        directory.mkdir(parents=True)
        snapshot = directory / 'project.yaml'
        snapshot.write_text('id: authored\n',encoding='utf-8')
        with self.assertRaisesRegex(WorkplaceError,'Existing project.yaml differs'):
            self.planning.start(brief)
        self.assertEqual('id: authored\n',snapshot.read_text(encoding='utf-8'))
        self.assertNotIn('user-project',self.engine.status()['projects'])

    def test_process_death_before_initial_file_publish_is_recoverable(self):
        from agentic_workplace.lifecycle import Lifecycle
        files = ['project.yaml','requirements.md','AGENTS.md','tasks/PLAN-001.yaml','brief.yaml']
        program = '''import json, os, sys\nfrom pathlib import Path\nfrom agentic_workplace.engine import Engine\nfrom agentic_workplace.planning import Planning\nroot, brief, wanted = Path(sys.argv[1]), json.loads(sys.argv[2]), sys.argv[3]\nreal = os.link\ndef link(src,dst,*a,**kw):\n    if str(dst).replace("\\\\","/").endswith(wanted): os._exit(83)\n    return real(src,dst,*a,**kw)\nos.link = link\nPlanning(Engine(root)).start(brief)\n'''
        for index,name in enumerate(files):
            brief = dict(self.brief,id=f'crash-publish-{index}')
            process = subprocess.run([sys.executable,'-c',program,str(self.root),json.dumps(brief),name],capture_output=True,text=True)
            self.assertEqual(83,process.returncode,process.stderr)
            directory = self.root / 'projects' / brief['id']
            self.assertFalse((directory / name).exists())
            if index == 0:
                Lifecycle(self.engine).planner_handoff('emp-fixture','fixture handoff after interrupted export')
            result = Planning(self.engine).start(brief)
            self.assertEqual('emp-fixture',result['planning_owner'])
            self.assertTrue((directory / name).is_file())
            if name.endswith('.yaml'):
                self.assertIsInstance(yaml.safe_load((directory / name).read_text(encoding='utf-8')),dict)

    def test_planner_context_has_actual_workspace_and_owner_brief(self):
        session = self.engine.claim("new-product", "PLAN-001", "emp-0001")["session"]
        context = ContextBuilder(self.engine).build(session)
        self.assertIn("Oliver", context["text"])
        self.assertIn("organization-project", context["text"])
        self.assertIn("Local data only", context["text"])
        self.assertIn(str(Path(self.intake["directory"])).replace("\\", "\\\\"), context["text"])

    def test_plan_check_rolls_back_all_runtime_changes_and_exports_nothing(self):
        self.draft()
        result = self.planning.check("new-product")
        self.assertEqual("valid_draft", result["status"])
        self.assertFalse((self.plan_path.parents[1] / "tasks/TASK-DESIGN.yaml").exists())
        self.assertFalse((self.plan_path.parents[1] / "contracts/persistence-v1.md").exists())
        with self.engine.connection() as db:
            definition = json.loads(db.execute("SELECT definition FROM projects WHERE id='new-product'").fetchone()[0])
            self.assertEqual(["emp-0001"], definition["team"])
            self.assertEqual(1, db.execute("SELECT count(*) FROM tasks WHERE project='new-product'").fetchone()[0])

    def test_import_requires_owner_acceptance_of_fingerprinted_submission(self):
        self.draft()
        with self.assertRaisesRegex(WorkplaceError, "owner acceptance"):
            self.planning.check("new-product", apply=True)
        self.accept()
        result = self.planning.check("new-product", apply=True)
        repeated = self.planning.check("new-product", apply=True)
        self.assertEqual(result, repeated)
        self.assertTrue((self.plan_path.parents[1] / "contracts/persistence-v1.md").is_file())
        self.assertEqual(["TASK-DESIGN"], [task["task"] for task in self.engine.ready() if task["project"] == "new-product"])
        with self.engine.connection() as db:
            self.assertEqual(2, db.execute("SELECT count(*) FROM tasks WHERE project='new-product'").fetchone()[0])

    def test_extension_before_plan_apply_is_rejected_without_changes(self):
        self.draft()
        self.accept()
        before = self.engine.project_definition("new-product")
        extension = {"team": ["emp-fixture"], "ownership": [
            {"component": "art", "owner": "emp-fixture", "paths": ["art/**"]}],
            "reason": "Owner approved art"}
        with self.assertRaisesRegex(WorkplaceError, "Apply the accepted"):
            self.engine.extend_project("new-product", extension)
        self.assertEqual(before, self.engine.project_definition("new-product"))
        self.planning.check("new-product", apply=True)
        self.engine.extend_project("new-product", extension)
        self.planning.check("new-product", apply=True)
        self.assertIn(extension["ownership"][0], self.engine.project_definition("new-product")["ownership"])

    def test_concurrent_apply_and_extension_never_lose_extension(self):
        from concurrent.futures import ThreadPoolExecutor
        self.draft()
        self.accept()
        extension = {"team": ["emp-fixture"], "ownership": [
            {"component": "art", "owner": "emp-fixture", "paths": ["art/**"]}],
            "reason": "Owner approved art"}
        def try_extend():
            try:
                self.engine.extend_project("new-product", extension)
                return "applied"
            except WorkplaceError as exc:
                if "Apply the accepted" not in str(exc):
                    raise
                return "retry"
        with ThreadPoolExecutor(max_workers=2) as pool:
            apply = pool.submit(self.planning.check, "new-product", apply=True)
            extend = pool.submit(try_extend)
            apply.result()
            result = extend.result()
        if result == "retry":
            self.engine.extend_project("new-product", extension)
        self.assertIn(extension["ownership"][0], self.engine.project_definition("new-product")["ownership"])

    def test_reapplying_plan_preserves_later_ownership_extension(self):
        self.draft()
        self.accept()
        self.planning.check("new-product", apply=True)
        extension = {"team": [], "ownership": [
            {"component": "art", "owner": "emp-fixture", "paths": ["art/**"]}],
            "reason": "Owner approved art work"}
        self.engine.extend_project("new-product", extension)
        self.planning.check("new-product", apply=True)
        project_dir = self.plan_path.parents[1]
        exported = yaml.safe_load((project_dir / "ownership.yaml").read_text(encoding="utf-8"))
        self.assertIn(extension["ownership"][0], exported["ownership"])
        self.assertIn(extension["ownership"][0], self.engine.project_definition("new-product")["ownership"])

    def test_draft_modified_after_acceptance_needs_new_review(self):
        self.draft()
        self.accept()
        self.draft(roadmap="# Revised roadmap\nAdditional scope")
        with self.assertRaisesRegex(WorkplaceError, "exact plan"):
            self.planning.check("new-product", apply=True)
        self.planning.revise("new-product", "Synthetic test owner requests expanded roadmap")
        self.accept()
        self.planning.check("new-product", apply=True)
        with self.assertRaisesRegex(WorkplaceError, "applied plan"):
            self.planning.revise("new-product", "Must not reopen accepted downstream work")

    def test_invalid_later_task_does_not_partially_import_team_or_tasks(self):
        plan = self.draft()
        plan["tasks"].append(dict(plan["tasks"][0], id="TASK-BAD", allowed_write_paths=["outside/**"]))
        self.plan_path.write_text(yaml.safe_dump(plan), encoding="utf-8")
        with self.assertRaisesRegex(WorkplaceError, "ownership"):
            self.planning.check("new-product")
        with self.engine.connection() as db:
            self.assertEqual(1, db.execute("SELECT count(*) FROM tasks WHERE project='new-product'").fetchone()[0])
            definition = json.loads(db.execute("SELECT definition FROM projects WHERE id='new-product'").fetchone()[0])
            self.assertEqual(["emp-0001"], definition["team"])

    def test_cycles_and_unregistered_people_are_rejected(self):
        plan = self.draft()
        plan["tasks"][0]["dependencies"].append("TASK-DESIGN")
        self.plan_path.write_text(yaml.safe_dump(plan), encoding="utf-8")
        with self.assertRaisesRegex(WorkplaceError, "cycle"):
            self.planning.check("new-product")
        self.draft(team=["emp-0001", "imaginary-employee"])
        with self.assertRaisesRegex(WorkplaceError, "not active"):
            self.planning.check("new-product")

    def test_arbitrary_task_order_is_topologically_imported(self):
        plan = self.draft()
        later = dict(plan["tasks"][0], id="TASK-LATER", dependencies=["PLAN-001", "TASK-DESIGN"])
        plan["tasks"].insert(0, later)
        self.plan_path.write_text(yaml.safe_dump(plan), encoding="utf-8")
        self.assertEqual(["TASK-DESIGN", "TASK-LATER"], self.planning.check("new-product")["tasks"])

    def test_contract_traversal_cannot_escape_project(self):
        self.draft(contracts={"../escape.md": "Should not write"})
        with self.assertRaises(WorkplaceError):
            self.planning.check("new-product")
        self.assertFalse((self.plan_path.parents[1] / "escape.md").exists())

    def test_installed_skill_runs_from_another_directory_and_preserves_existing_install(self):
        target = Path(self.temp.name) / "installed/org"
        install = [sys.executable, str(REPO / "scripts/install_org_skill.py"), "--destination", str(target)]
        first = subprocess.run(install, capture_output=True, text=True, cwd=self.temp.name)
        self.assertEqual(0, first.returncode, first.stderr)
        self.assertTrue((target / "SKILL.md").is_file())
        second = subprocess.run(install, capture_output=True, text=True, cwd=self.temp.name)
        self.assertEqual(2, second.returncode)
        status = subprocess.run([sys.executable, str(target / "scripts/org.py"), "--organization", str(self.root), "status"],
                                capture_output=True, text=True, cwd=self.temp.name)
        self.assertEqual(0, status.returncode, status.stderr)
        self.assertIn("new-product", json.loads(status.stdout)["projects"])

    def test_cli_skill_workflow_from_brief_to_review_and_ready_work(self):
        helper = [sys.executable, str(REPO / "skills/org/scripts/org.py"), "--organization", str(self.root)]

        def invoke(*arguments):
            result = subprocess.run([*helper, *arguments], capture_output=True, text=True, cwd=self.temp.name)
            self.assertEqual(0, result.returncode, result.stderr)
            return json.loads(result.stdout)

        brief_path = Path(self.temp.name) / "brief.yaml"
        brief_path.write_text(yaml.safe_dump(self.brief), encoding="utf-8")
        intake = invoke("project-start", "--file", str(brief_path))
        self.assertEqual("PLAN-001", intake["planning_task"])
        session = invoke("claim", "--project", "new-product", "--task", "PLAN-001", "--employee", "emp-0001")["session"]
        context = invoke("context", "--session", session)
        self.assertIn("organization-project", context["text"])
        self.draft()
        invoke("plan-check", "--project", "new-product")
        invoke("plan-submit", "--project", "new-product", "--session", session)
        evidence = Path(self.temp.name) / "review.md"
        evidence.write_text("Synthetic fixture owner acceptance for isolated CLI test only", encoding="utf-8")
        invoke("review", "--project", "new-product", "--task", "PLAN-001", "--reviewer", "owner",
               "--decision", "accept", "--evidence-file", str(evidence))
        invoke("plan-apply", "--project", "new-product")
        self.assertIn("TASK-DESIGN", [task["task"] for task in invoke("ready")])


    def test_transfer_survives_reapplying_plan_in_database_and_exports(self):
        from agentic_workplace.lifecycle import Lifecycle
        plan = self.draft()
        plan['tasks'][0]['reviewers'] = ['owner']
        self.plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding='utf-8')
        self.accept()
        self.planning.check('new-product', apply=True)
        result = Lifecycle(self.engine).transfer_component('new-product', 'discovery', 'emp-0001', 'emp-fixture', 'Transfer')
        self.assertEqual(['TASK-DESIGN'], result['transferred_tasks'])
        self.planning.check('new-product', apply=True)
        self.assertEqual('emp-fixture', self.engine.inspect_task('new-product','TASK-DESIGN')['owner'])
        task_file = self.plan_path.parents[1] / 'tasks/TASK-DESIGN.yaml'
        self.assertEqual('emp-fixture', yaml.safe_load(task_file.read_text(encoding='utf-8'))['owner'])
        self.assertEqual('emp-0001', yaml.safe_load(self.plan_path.read_text(encoding='utf-8'))['tasks'][0]['owner'])

    def test_reserved_planning_component_cannot_be_transferred(self):
        from agentic_workplace.lifecycle import Lifecycle
        self.draft()
        self.accept()
        self.planning.check('new-product', apply=True)
        with self.assertRaisesRegex(WorkplaceError, 'planner-handoff'):
            Lifecycle(self.engine).transfer_component('new-product','organization-planning','emp-0001','emp-fixture','Transfer')
    def test_planner_handoff_preserves_applied_plan_and_new_intake_after_restart(self):
        from agentic_workplace.lifecycle import Lifecycle
        from agentic_workplace.engine import Engine
        self.draft()
        self.accept()
        self.planning.check('new-product', apply=True)
        before = self.plan_path.read_bytes()
        handoff = Lifecycle(self.engine).planner_handoff('emp-fixture', 'Owner designated successor')
        self.assertTrue(handoff['changed'])
        self.assertEqual('emp-0001', self.engine.inspect_task('new-product', 'PLAN-001')['owner'])
        self.assertEqual('emp-fixture', Lifecycle(Engine(self.root)).planner()['planner'])
        self.planning.check('new-product', apply=True)
        self.assertEqual(before, self.plan_path.read_bytes())
        current = self.engine.project_definition('new-product')
        self.assertEqual('emp-fixture', next(x for x in current['ownership'] if x['component']=='organization-planning')['owner'])
        fresh = dict(self.brief, id='after-handoff')
        Planning(Engine(self.root)).start(fresh)
        self.assertEqual('emp-fixture', self.engine.inspect_task('after-handoff','PLAN-001')['owner'])
        with self.engine.connection() as db:
            event = db.execute('SELECT old_planner,new_planner FROM planner_handoffs').fetchone()
            self.assertEqual(('emp-0001','emp-fixture'), tuple(event))

    def test_planner_handoff_transfers_only_unstarted_task_and_new_planner_can_submit(self):
        from agentic_workplace.lifecycle import Lifecycle
        handoff = Lifecycle(self.engine).planner_handoff('emp-fixture', 'Owner designated successor')
        self.assertIn('new-product', handoff['projects'])
        self.assertEqual('emp-fixture', self.engine.inspect_task('new-product','PLAN-001')['owner'])
        with self.engine.connection() as db:
            prior = db.execute("SELECT before_definition FROM planner_handoff_tasks WHERE project=? AND task=?", ('new-product','PLAN-001')).fetchone()
            self.assertEqual('emp-0001', json.loads(prior[0])['owner'])
        plan = self.draft()
        session = self.engine.claim('new-product','PLAN-001','emp-fixture')['session']
        self.planning.submit('new-product',session)
        self.engine.review('new-product','PLAN-001','owner','accept','Fixture owner accepted')
        self.planning.check('new-product',apply=True)
        self.assertEqual('completed', self.engine.inspect_task('new-product','PLAN-001')['status'])

    def test_planner_handoff_rejects_active_suspended_and_review_planning_work(self):
        from agentic_workplace.lifecycle import Lifecycle
        life = Lifecycle(self.engine)
        self.draft()
        session = self.engine.claim('new-product','PLAN-001','emp-0001')['session']
        with self.assertRaisesRegex(WorkplaceError, 'running planning sessions'):
            life.planner_handoff('emp-fixture','Switch')
        self.engine.suspend(session)
        with self.assertRaisesRegex(WorkplaceError, 'Resolve'):
            life.planner_handoff('emp-fixture','Switch')
        resumed = self.engine.resume(session)['session']
        self.planning.submit('new-product', resumed)
        with self.assertRaisesRegex(WorkplaceError, 'Resolve'):
            life.planner_handoff('emp-fixture','Switch')
        self.engine.review('new-product','PLAN-001','owner','reject','Rework required')
        with self.assertRaisesRegex(WorkplaceError, 'prior sessions'):
            life.planner_handoff('emp-fixture','Switch')
        self.assertEqual('emp-0001', life.planner()['planner'])

    def test_planner_handoff_requires_completed_plan_be_applied_first(self):
        from agentic_workplace.lifecycle import Lifecycle
        self.draft()
        self.accept()
        with self.assertRaisesRegex(WorkplaceError, 'Apply the accepted'):
            Lifecycle(self.engine).planner_handoff('emp-fixture','Switch')
        self.planning.check('new-product', apply=True)
        self.assertTrue(Lifecycle(self.engine).planner_handoff('emp-fixture','Switch')['changed'])

    def test_planner_handoff_concurrent_with_intake_keeps_owner_consistent(self):
        from agentic_workplace.lifecycle import Lifecycle
        from concurrent.futures import ThreadPoolExecutor
        life = Lifecycle(self.engine)
        fresh = dict(self.brief, id='concurrent-intake')
        with ThreadPoolExecutor(max_workers=2) as pool:
            a = pool.submit(self.planning.start, fresh)
            b = pool.submit(life.planner_handoff, 'emp-fixture', 'Switch')
            a.result(); b.result()
        task = self.engine.inspect_task('concurrent-intake','PLAN-001')
        definition = self.engine.project_definition('concurrent-intake')
        owner = next(x['owner'] for x in definition['ownership'] if x['component']=='organization-planning')
        self.assertEqual('emp-fixture', owner)
        self.assertEqual(owner, task['owner'])

    def test_planner_cannot_inactivate_before_handoff_and_old_planner_can_then_terminate(self):
        from agentic_workplace.lifecycle import Lifecycle
        life = Lifecycle(self.engine)
        with self.assertRaisesRegex(WorkplaceError, 'Hand off'):
            life.transition('emp-0001','inactive','Owner request')
        life.planner_handoff('emp-fixture','Owner designated successor')
        life.transfer_component('pilot','planning','emp-0001','emp-fixture','Owner handoff')
        approval = {'employee':'emp-0001','approved_by':'owner','decision':'approve',
                    'evidence':'Fixture owner approved','credentials_resolved':True}
        life.transition('emp-0001','terminated','Fixture departure',approval)
        self.assertEqual('terminated', next(e for e in self.engine.status()['employees'] if e['id']=='emp-0001')['status'])
        Planning(self.engine).start(dict(self.brief, id='after-termination'))
        self.assertEqual('emp-fixture', self.engine.inspect_task('after-termination','PLAN-001')['owner'])

    def test_planner_handoff_rejects_running_execution_for_completed_plan(self):
        from agentic_workplace.lifecycle import Lifecycle
        self.draft()
        session = self.accept()
        self.planning.check('new-product', apply=True)
        with self.engine.connection(write=True) as db:
            db.execute("INSERT INTO executions(session,profile,provider,model,repository,status,created_at) VALUES (?, 'test', 'fixture', 'none', 'repo', 'running', 'now')", (session,))
        with self.assertRaisesRegex(WorkplaceError, 'running planning sessions'):
            Lifecycle(self.engine).planner_handoff('emp-fixture','Switch')
        self.assertEqual('emp-0001', Lifecycle(self.engine).planner()['planner'])

    def test_planner_handoff_export_failure_is_recoverable(self):
        from unittest.mock import patch
        from agentic_workplace.lifecycle import Lifecycle
        with patch.object(self.engine, 'sync_project_exports', side_effect=OSError('unavailable')):
            result = Lifecycle(self.engine).planner_handoff('emp-fixture','Switch')
        self.assertEqual('emp-fixture', Lifecycle(self.engine).planner()['planner'])
        self.assertTrue(result['export_warnings'])
        self.engine.sync_project_exports('new-product')
        snapshot = yaml.safe_load((self.plan_path.parents[1] / 'tasks/PLAN-001.yaml').read_text(encoding='utf-8'))
        self.assertEqual('emp-fixture', snapshot['owner'])

    def test_handoff_process_death_keeps_complete_export_until_explicit_sync(self):
        from agentic_workplace.lifecycle import Lifecycle
        project_yaml = self.root / 'projects/new-product/project.yaml'
        original = project_yaml.read_bytes()
        program = '''import os,sys\nfrom pathlib import Path\nfrom agentic_workplace.engine import Engine\nfrom agentic_workplace.lifecycle import Lifecycle\nreal = os.replace\ndef replace(src,dst):\n    if Path(dst).name == "project.yaml": os._exit(84)\n    return real(src,dst)\nos.replace = replace\nLifecycle(Engine(Path(sys.argv[1]))).planner_handoff("emp-fixture","fixture interrupted export")\n'''
        process = subprocess.run([sys.executable,'-c',program,str(self.root)],capture_output=True,text=True)
        self.assertEqual(84,process.returncode,process.stderr)
        self.assertEqual('emp-fixture',Lifecycle(self.engine).planner()['planner'])
        self.assertEqual(original,project_yaml.read_bytes())
        self.assertEqual('emp-0001',yaml.safe_load(project_yaml.read_text(encoding='utf-8'))['ownership'][0]['owner'])
        self.engine.sync_project_exports('new-product')
        self.assertEqual('emp-fixture',yaml.safe_load(project_yaml.read_text(encoding='utf-8'))['ownership'][0]['owner'])

    def test_planner_handoff_rejects_inactive_or_unqualified_successor(self):
        from agentic_workplace.lifecycle import Lifecycle
        life = Lifecycle(self.engine)
        life.transition('emp-fixture', 'inactive', 'Fixture leave')
        with self.assertRaisesRegex(WorkplaceError, 'not active'):
            life.planner_handoff('emp-fixture','Switch')
        life.transition('emp-fixture', 'active', 'Fixture return')
        with self.engine.connection(write=True) as db:
            row = db.execute('SELECT definition FROM employees WHERE id=?',('emp-fixture',)).fetchone()
            definition = json.loads(row[0]); definition['capabilities'] = []
            db.execute('UPDATE employees SET definition=? WHERE id=?',(json.dumps(definition),'emp-fixture'))
        with self.assertRaisesRegex(WorkplaceError, 'plan-projects'):
            life.planner_handoff('emp-fixture','Switch')
        self.assertEqual('emp-0001', life.planner()['planner'])

    def test_planner_handoff_cli_drives_new_intake_and_recovers_exports(self):
        from agentic_workplace.lifecycle import Lifecycle
        helper = [sys.executable, str(REPO / 'skills/org/scripts/org.py'), '--organization', str(self.root)]
        def invoke(*args):
            result = subprocess.run([*helper,*args], capture_output=True, text=True, cwd=self.temp.name)
            self.assertEqual(0,result.returncode,result.stderr)
            return json.loads(result.stdout)
        result = invoke('planner-handoff','--employee','emp-fixture','--reason','Fixture handoff')
        self.assertEqual('emp-fixture',result['new_planner'])
        self.assertEqual('emp-fixture',invoke('planner-show')['planner'])
        path = Path(self.temp.name) / 'new-brief.yaml'
        path.write_text(yaml.safe_dump(dict(self.brief,id='post-cli-handoff')),encoding='utf-8')
        intake = invoke('project-start','--file',str(path))
        self.assertEqual('emp-fixture',intake['planning_owner'])
        self.assertEqual('emp-fixture',intake['coordinator'])
        self.assertEqual('exported',invoke('project-sync','--project','post-cli-handoff')['status'])

    def test_handoff_reapply_after_old_planner_termination_preserves_plan_and_history(self):
        from agentic_workplace.lifecycle import Lifecycle
        self.draft()
        # No self-review conflict when the pending design task is reassigned.
        plan = yaml.safe_load(self.plan_path.read_text(encoding='utf-8'))
        plan['tasks'][0]['reviewers'] = ['owner']
        self.plan_path.write_text(yaml.safe_dump(plan, sort_keys=False), encoding='utf-8')
        self.accept()
        self.planning.check('new-product',apply=True)
        plan_bytes = self.plan_path.read_bytes()
        life = Lifecycle(self.engine)
        life.planner_handoff('emp-fixture','Fixture handoff')
        life.transfer_component('new-product','discovery','emp-0001','emp-fixture','Fixture handoff')
        life.transfer_component('pilot','planning','emp-0001','emp-fixture','Fixture handoff')
        approval = {'employee':'emp-0001','approved_by':'owner','decision':'approve',
                    'evidence':'Fixture approval','credentials_resolved':True}
        life.transition('emp-0001','terminated','Fixture departure',approval)
        self.planning.check('new-product',apply=True)
        self.assertEqual(plan_bytes, self.plan_path.read_bytes())
        self.assertEqual('emp-0001', self.engine.inspect_task('new-product','PLAN-001')['owner'])
        self.assertEqual('emp-fixture', self.engine.inspect_task('new-product','TASK-DESIGN')['owner'])
        self.assertTrue(self.engine.inspect_task('new-product','PLAN-001')['reviews'])

    def test_handoff_concurrent_with_new_intake_in_separate_processes(self):
        from concurrent.futures import ThreadPoolExecutor
        import os
        program = ("import json,sys; from agentic_workplace.engine import Engine; "
                   "from agentic_workplace.planning import Planning; from agentic_workplace.lifecycle import Lifecycle; "
                   "e=Engine(sys.argv[1]); "
                   "print(json.dumps(Planning(e).start(json.loads(sys.argv[2])) if sys.argv[3]=='start' "
                   "else Lifecycle(e).planner_handoff('emp-fixture','Fixture handoff')))" )
        fresh = json.dumps(dict(self.brief,id='process-race'))
        def invoke(action):
            result = subprocess.run([sys.executable,'-c',program,str(self.root),fresh,action],
                                    capture_output=True,text=True,env=os.environ.copy(),timeout=30)
            self.assertEqual(0,result.returncode,result.stderr)
            return json.loads(result.stdout)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(invoke,['start','handoff']))
        self.assertEqual('emp-fixture',self.engine.inspect_task('process-race','PLAN-001')['owner'])
        self.assertEqual('emp-fixture',next(x['owner'] for x in self.engine.project_definition('process-race')['ownership'] if x['component']=='organization-planning'))
        self.assertEqual(2,len(results))
        self.assertEqual(results[0]['planning_owner'], results[0]['coordinator'])


class StaffingTests(Fixture):
    def setUp(self):
        super().setUp()
        self.staffing = Staffing(self.engine)
        self.candidate = self.root / "workplace/hiring-requests/HIRE-001/candidate"
        shutil.copytree(self.root / "employees/emp-0001-oliver", self.candidate)
        metadata = yaml.safe_load((self.candidate / "employee.yaml").read_text(encoding="utf-8"))
        metadata.update(id="emp-8003", name="Test specialist", role="Software Engineer")
        metadata["employment"]["hiring_reason"] = "Synthetic fixture: recurring engineering need approved by fixture owner"
        (self.candidate / "employee.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")

    def approval(self):
        return {"approved_by": "owner", "decision": "approve", "candidate_sha256": self.staffing.inspect(self.candidate / "employee.yaml")["candidate_sha256"],
                "evidence": "Synthetic fixture approval; not a real organizational hiring decision"}

    def test_hire_requires_exact_owner_approval_and_preserves_identity(self):
        approval = self.approval()
        with self.assertRaises(WorkplaceError):
            self.staffing.hire(self.candidate / "employee.yaml", dict(approval, approved_by="emp-0001"))
        result = self.staffing.hire(self.candidate / "employee.yaml", approval)
        self.assertEqual("emp-8003", result["employee"])
        self.assertTrue((Path(result["home"]) / "identity/CORE.md").is_file())
        with self.engine.connection() as db:
            self.assertEqual("Software Engineer", json.loads(self.engine.employee(db, "emp-8003")["definition"])["role"])
            self.assertIsNotNone(db.execute("SELECT value FROM metadata WHERE key='employment:emp-8003'").fetchone())
        with self.assertRaisesRegex(WorkplaceError, "cannot be reused"):
            self.staffing.hire(self.candidate / "employee.yaml", approval)

    def test_candidate_file_changes_invalidate_owner_approval(self):
        approval = self.approval()
        (self.candidate / "AGENTS.md").write_text("Changed role instructions", encoding="utf-8")
        with self.assertRaisesRegex(WorkplaceError, "fingerprint"):
            self.staffing.hire(self.candidate / "employee.yaml", approval)
        self.assertEqual(2, len(self.engine.status()["employees"]))

    def test_invalid_candidate_cannot_overwrite_an_existing_home(self):
        approval = self.approval()
        target = self.root / "employees/emp-8003-test-specialist"
        target.mkdir()
        (target / "preserve.md").write_text("Existing data", encoding="utf-8")
        with self.assertRaisesRegex(WorkplaceError, "differs"):
            self.staffing.hire(self.candidate / "employee.yaml", approval)
        self.assertEqual("Existing data", (target / "preserve.md").read_text(encoding="utf-8"))

    def test_candidates_must_be_prepared_in_hiring_requests(self):
        with self.assertRaisesRegex(WorkplaceError, "hiring-requests"):
            self.staffing.inspect(self.root / "employees/emp-0001-oliver/employee.yaml")
