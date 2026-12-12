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


class StaffingTests(Fixture):
    def setUp(self):
        super().setUp()
        self.staffing = Staffing(self.engine)
        self.candidate = self.root / "workplace/hiring-requests/HIRE-001/candidate"
        shutil.copytree(self.root / "employees/emp-0001-oliver", self.candidate)
        metadata = yaml.safe_load((self.candidate / "employee.yaml").read_text(encoding="utf-8"))
        metadata.update(id="emp-0003", name="Test specialist", role="Software Engineer")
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
        self.assertEqual("emp-0003", result["employee"])
        self.assertTrue((Path(result["home"]) / "identity/CORE.md").is_file())
        with self.engine.connection() as db:
            self.assertEqual("Software Engineer", json.loads(self.engine.employee(db, "emp-0003")["definition"])["role"])
            self.assertIsNotNone(db.execute("SELECT value FROM metadata WHERE key='employment:emp-0003'").fetchone())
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
        target = self.root / "employees/emp-0003-test-specialist"
        target.mkdir()
        (target / "preserve.md").write_text("Existing data", encoding="utf-8")
        with self.assertRaisesRegex(WorkplaceError, "differs"):
            self.staffing.hire(self.candidate / "employee.yaml", approval)
        self.assertEqual("Existing data", (target / "preserve.md").read_text(encoding="utf-8"))

    def test_candidates_must_be_prepared_in_hiring_requests(self):
        with self.assertRaisesRegex(WorkplaceError, "hiring-requests"):
            self.staffing.inspect(self.root / "employees/emp-0001-oliver/employee.yaml")
