import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from agentic_workplace.engine import Engine
from agentic_workplace.memory import ContextBuilder, Memory
from agentic_workplace.validation import WorkplaceError, contained, parse_yaml, scope

REPO = Path(__file__).resolve().parents[1]


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "organization"
        # Production organizations contain real employees, projects, and hiring
        # requests. Tests construct their own disposable records, not copies of them.
        def ignore_live_data(directory, names):
            path = Path(directory)
            ignored = set(shutil.ignore_patterns("*.sqlite3*", "checkpoint.md")(directory, names))
            if path == REPO / "organization" / "employees":
                ignored.update(name for name in names if name != "emp-0001-oliver")
            if path in (REPO / "organization" / "projects", REPO / "organization" / "workplace" / "hiring-requests", REPO / "organization" / "workplace" / "proposals"):
                ignored.update(name for name in names if name != ".gitkeep")
            return ignored
        shutil.copytree(REPO / "organization", self.root, ignore=ignore_live_data)
        # Approved fixture identity, restricted to this disposable organization.
        fixture = self.root / "employees/emp-fixture"
        shutil.copytree(self.root / "employees/emp-0001-oliver", fixture)
        definition = yaml.safe_load((fixture / "employee.yaml").read_text(encoding="utf-8"))
        definition.update(id="emp-fixture", name="Fixture reviewer")
        (fixture / "employee.yaml").write_text(yaml.safe_dump(definition), encoding="utf-8")
        registry = self.root / "company/employee-registry.yaml"
        manifest = yaml.safe_load(registry.read_text(encoding="utf-8"))
        manifest["employees"].append({"id": "emp-fixture", "definition": "employees/emp-fixture/employee.yaml"})
        registry.write_text(yaml.safe_dump(manifest), encoding="utf-8")
        self.engine = Engine(self.root)
        self.engine.initialize()
        self.project = {
            "schema_version": 1, "id": "pilot", "name": "Pilot", "objective": "Test planning",
            "team": ["emp-0001", "emp-fixture"],
            "ownership": [
                {"component": "planning", "owner": "emp-0001", "paths": ["planning/**"]},
                {"component": "quality", "owner": "emp-fixture", "paths": ["quality/**"]},
            ], "acceptance_criteria": ["Evidence reviewed"],
        }
        self.engine.create_project(self.project)

    def task(self, task_id="TASK-001", **updates):
        result = {"schema_version": 1, "id": task_id, "project": "pilot", "title": "Plan ownership dependencies",
                  "owner": "emp-0001", "dependencies": [], "contracts": [],
                  "allowed_write_paths": [f"planning/{task_id}/**"], "deliverables": ["plan.md"],
                  "acceptance_criteria": ["Requirements covered"], "reviewers": ["emp-fixture"],
                  "tags": ["ownership", "planning"]}
        result.update(updates)
        return result

    def claim(self, task_id="TASK-001"):
        return self.engine.claim("pilot", task_id, "emp-0001")["session"]

    def memory_file(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path


class RuntimeTests(Fixture):
    def test_project_extension_is_additive_atomic_and_idempotent(self):
        self.engine.create_task(self.task())
        extension = {"team": [], "ownership": [
            {"component": "art", "owner": "emp-fixture", "paths": ["art/**"]}],
            "reason": "Owner requested additional artwork"}
        self.assertTrue(self.engine.extend_project("pilot", extension)["changed"])
        self.assertFalse(self.engine.extend_project("pilot", extension)["changed"])
        before = self.engine.project_definition("pilot")
        with self.assertRaises(WorkplaceError):
            self.engine.extend_project("pilot", {"team": [], "ownership": [
                {"component": "bad", "owner": "emp-fixture", "paths": ["planning/sub/**"]}], "reason": "conflict"})
        with self.assertRaises(WorkplaceError):
            self.engine.extend_project("pilot", {"team": ["emp-missing"], "ownership": [], "reason": "invalid"})
        self.assertEqual(before, self.engine.project_definition("pilot"))
        self.assertEqual("pending", self.engine.inspect_task("pilot", "TASK-001")["status"])
        with self.engine.connection() as db:
            self.assertEqual(1, db.execute("SELECT count(*) FROM project_extensions").fetchone()[0])

    def test_extend_project_adds_only_active_members(self):
        solo = dict(self.project, id="solo", team=["emp-0001"], ownership=[self.project["ownership"][0]])
        self.engine.create_project(solo)
        change = {"team": ["emp-fixture"], "ownership": [
            {"component": "art", "owner": "emp-fixture", "paths": ["art/**"]}], "reason": "New team member"}
        self.engine.extend_project("solo", change)
        self.assertIn("emp-fixture", self.engine.project_definition("solo")["team"])
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE employees SET status='inactive' WHERE id='emp-fixture'")
        with self.assertRaisesRegex(WorkplaceError, "not active"):
            self.engine.extend_project("solo", {"team": ["emp-fixture"], "reason": "inactive"})

    def test_concurrent_project_extensions_preserve_both_changes(self):
        def extend(name):
            return self.engine.extend_project("pilot", {"team": [], "ownership": [
                {"component": name, "owner": "emp-fixture", "paths": [name + "/**"]}], "reason": "Owner assignment"})
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(extend, ["art", "engineering"]))
        components = {item["component"] for item in self.engine.project_definition("pilot")["ownership"]}
        self.assertTrue({"art", "engineering"}.issubset(components))

    def test_initialize_is_idempotent_and_does_not_import_new_hires(self):
        self.engine.create_task(self.task())
        session = self.claim()
        registry = self.root / "company/employee-registry.yaml"
        manifest = yaml.safe_load(registry.read_text(encoding="utf-8"))
        fixture = self.root / "employees/emp-later"
        shutil.copytree(self.root / "employees/emp-fixture", fixture)
        definition = yaml.safe_load((fixture / "employee.yaml").read_text(encoding="utf-8"))
        definition["id"] = "emp-later"
        (fixture / "employee.yaml").write_text(yaml.safe_dump(definition), encoding="utf-8")
        manifest["employees"].append({"id": "emp-later", "definition": "employees/emp-later/employee.yaml"})
        registry.write_text(yaml.safe_dump(manifest), encoding="utf-8")
        status = self.engine.initialize()
        self.assertEqual(2, len(status["employees"]))
        self.assertEqual(session, status["sessions"][0]["id"])

    def test_only_review_acceptance_releases_dependencies(self):
        self.engine.create_task(self.task())
        self.engine.create_task(self.task("TASK-002", dependencies=["TASK-001"]))
        self.assertEqual(["TASK-001"], [row["task"] for row in self.engine.ready()])
        with self.assertRaisesRegex(WorkplaceError, "dependencies"):
            self.claim("TASK-002")
        session = self.claim()
        self.engine.submit(session, "Validation output and deliverable references")
        self.assertEqual([], self.engine.ready())
        self.engine.review("pilot", "TASK-001", "emp-fixture", "accept", "Verified all criteria")
        self.assertEqual(["TASK-002"], [row["task"] for row in self.engine.ready()])

    def test_rejection_preserves_evidence_and_returns_for_rework(self):
        self.engine.create_task(self.task())
        session = self.claim()
        self.engine.submit(session, "First attempt")
        self.engine.review("pilot", "TASK-001", "owner", "reject", "Missing an acceptance check")
        self.assertEqual("TASK-001", self.engine.ready()[0]["task"])
        second = self.claim()
        self.assertIn("Missing an acceptance check", ContextBuilder(self.engine).build(second)["text"])
        self.engine.submit(second, "Revised attempt")
        self.engine.review("pilot", "TASK-001", "owner", "accept", "Rechecked missing criterion")
        with self.engine.connection() as db:
            self.assertEqual(2, db.execute("SELECT count(*) FROM submissions").fetchone()[0])
            self.assertEqual(2, db.execute("SELECT count(*) FROM reviews").fetchone()[0])
        inspected = self.engine.inspect_task("pilot", "TASK-001")
        self.assertEqual("First attempt", inspected["submissions"][0]["evidence"])
        self.assertEqual("accept", inspected["reviews"][-1]["decision"])

    def test_empty_evidence_and_self_review_are_rejected(self):
        self.engine.create_task(self.task())
        session = self.claim()
        with self.assertRaises(WorkplaceError):
            self.engine.submit(session, " ")
        self.engine.submit(session, "Actual evidence")
        with self.assertRaisesRegex(WorkplaceError, "independent"):
            self.engine.review("pilot", "TASK-001", "emp-0001", "accept", "I approve myself")
        with self.assertRaises(WorkplaceError):
            self.engine.review("pilot", "TASK-001", "unknown", "accept", "Unknown reviewer")
        self.assertEqual("in_review", self.engine.status()["tasks"][0]["status"])

    def test_checkpoint_survives_new_engine_and_resume_is_single_use(self):
        self.engine.create_task(self.task())
        session = self.claim()
        self.engine.checkpoint(session, "Next: finish the dependency graph")
        self.engine.suspend(session)
        restarted = Engine(self.root)
        self.assertEqual([], restarted.ready())
        resumed = restarted.resume(session)["session"]
        self.assertNotEqual(session, resumed)
        context = ContextBuilder(restarted).build(resumed)
        self.assertIn("Next: finish the dependency graph", context["text"])
        with self.assertRaises(WorkplaceError):
            restarted.resume(session)
        with self.assertRaises(WorkplaceError):
            restarted.checkpoint(session, "Stale session update")

    def test_suspension_releases_capacity_without_stealing_task(self):
        self.engine.create_task(self.task())
        self.engine.create_task(self.task("TASK-002"))
        session = self.claim()
        with self.assertRaisesRegex(WorkplaceError, "capacity"):
            self.claim("TASK-002")
        self.engine.suspend(session)
        self.claim("TASK-002")
        with self.assertRaises(WorkplaceError):
            self.engine.resume(session)
        with self.assertRaises(WorkplaceError):
            self.claim("TASK-001")

    def test_two_processes_cannot_claim_the_same_task(self):
        self.engine.create_task(self.task())
        command = [sys.executable, "-m", "agentic_workplace", "--root", str(self.root),
                   "claim", "--project", "pilot", "--task", "TASK-001", "--employee", "emp-0001"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: subprocess.run(command, capture_output=True, text=True), range(2)))
        self.assertEqual([0, 2], sorted(r.returncode for r in results), [r.stderr for r in results])
        self.assertEqual(1, len(self.engine.status()["sessions"]))

    def test_global_capacity_blocks_other_available_employee(self):
        self.engine.create_task(self.task())
        self.engine.create_task(self.task("TASK-QA", owner="emp-fixture", reviewers=["owner"],
                                          allowed_write_paths=["quality/**"]))
        self.engine.config["max_active_sessions"] = 1
        self.claim()
        with self.assertRaisesRegex(WorkplaceError, "capacity"):
            self.engine.claim("pilot", "TASK-QA", "emp-fixture")

    def test_definitions_cannot_exceed_ownership_or_create_invalid_edges(self):
        for updates in ({"allowed_write_paths": ["quality/**"]},
                        {"allowed_write_paths": ["planning-other/**"]},
                        {"dependencies": ["MISSING"]}, {"dependencies": ["TASK-001"]},
                        {"contracts": ["missing.md"]}, {"status": "completed"},
                        {"reviewers": ["emp-0001"]}):
            with self.subTest(updates=updates), self.assertRaises(WorkplaceError):
                self.engine.create_task(self.task(**updates))
        self.assertEqual([], self.engine.status()["tasks"])

    def test_task_ids_are_scoped_to_project_and_duplicate_import_is_rejected(self):
        self.engine.create_task(self.task())
        other = copy.deepcopy(self.project)
        other["id"] = "second"
        self.engine.create_project(other)
        self.engine.create_task(self.task(project="second"))
        with self.assertRaisesRegex(WorkplaceError, "already exists"):
            self.engine.create_task(self.task())
        self.assertEqual(2, len(self.engine.status()["tasks"]))

    def test_unknown_database_schema_is_rejected(self):
        with self.engine.connection(write=True) as db:
            db.execute("UPDATE metadata SET value='999' WHERE key='schema_version'")
        with self.assertRaisesRegex(WorkplaceError, "schema"):
            self.engine.initialize()

    def test_import_preserves_conflicting_existing_project_and_task_files(self):
        conflicting = copy.deepcopy(self.project)
        conflicting["id"] = "existing"
        directory = self.root / "projects/existing"
        directory.mkdir()
        original = "schema_version: 1\nid: existing\nname: Existing work\n"
        (directory / "project.yaml").write_text(original, encoding="utf-8")
        with self.assertRaisesRegex(WorkplaceError, "differs"):
            self.engine.create_project(conflicting)
        self.assertEqual(original, (directory / "project.yaml").read_text(encoding="utf-8"))
        task_file = self.root / "projects/pilot/tasks/TASK-001.yaml"
        task_file.write_text("id: TASK-001\ntitle: Existing task\n", encoding="utf-8")
        with self.assertRaisesRegex(WorkplaceError, "differs"):
            self.engine.create_task(self.task())
        self.assertEqual([], self.engine.status()["tasks"])

    def test_malformed_structures_raise_definition_errors(self):
        for ownership in (["incorrect"], None, {}):
            value = copy.deepcopy(self.project)
            value.update(id="malformed", ownership=ownership)
            with self.subTest(ownership=ownership), self.assertRaises(WorkplaceError):
                self.engine.create_project(value)


class MemoryTests(Fixture):
    def test_search_is_scoped_and_returns_summaries(self):
        self.memory_file("employees/emp-0001-oliver/learnings/planning.md",
                         "---\nsummary: Ownership matters.\nstatus: validated\n---\n# Planning\n\nOwnership dependencies. FULL_SECRET_BODY")
        self.memory_file("employees/emp-fixture/learnings/private.md", "# Private\nOwnership private experience")
        self.memory_file("company/knowledge/ownership.md", "# Ownership\nShared ownership guidance")
        self.memory_file("projects/pilot/decisions/owner.md", "# Ownership\nProject ownership agreement")
        memory = Memory(self.engine)
        self.assertEqual(4, memory.index()["indexed_documents"])
        results = memory.search("emp-0001", "ownership", "pilot", limit=10)
        self.assertEqual({"personal", "company", "project"}, {item["scope"] for item in results})
        self.assertNotIn("private.md", json.dumps(results))
        self.assertNotIn("FULL_SECRET_BODY", json.dumps(results))

    def test_superseded_invalidated_and_deleted_records_stay_out_of_recall(self):
        active = self.memory_file("employees/emp-0001-oliver/learnings/active.md", "# Ownership\nUseful ownership")
        self.memory_file("company/knowledge/old.md", "---\nstatus: superseded\n---\n# Ownership\nOld rule")
        memory = Memory(self.engine)
        self.assertEqual(1, memory.index()["indexed_documents"])
        self.assertEqual(1, len(memory.search("emp-0001", "ownership")))
        active.write_text("---\nstatus: invalidated\n---\n# Ownership\nWrong conclusion", encoding="utf-8")
        self.assertEqual([], memory.search("emp-0001", "ownership"))
        active.unlink()
        self.assertEqual([], memory.search("emp-0001", "ownership"))

    def test_search_input_is_literal_and_unknown_projects_are_rejected(self):
        self.memory_file("company/knowledge/a.md", "# Ownership\nOwnership")
        memory = Memory(self.engine)
        memory.index()
        self.assertEqual([], memory.search("emp-0001", "***"))
        self.assertIsInstance(memory.search("emp-0001", 'ownership OR " ; --'), list)
        with self.assertRaises(WorkplaceError):
            memory.search("emp-0001", "ownership", "unknown")

    def test_context_is_bounded_as_history_grows_and_loads_role_explicitly(self):
        self.engine.create_task(self.task())
        session = self.claim()
        base = ContextBuilder(self.engine).build(session)
        self.assertIn("Oliver — Project Planner", base["text"])
        for index in range(150):
            self.memory_file(f"employees/emp-0001-oliver/learnings/memory-{index:03}.md",
                             f"---\nsummary: Ownership rule {index}.\nstatus: validated\n---\n# Ownership {index}\n" + "Long history " * 300)
        Memory(self.engine).index()
        result = ContextBuilder(self.engine).build(session)
        self.assertLessEqual(result["metrics"]["payload_bytes"], 24000)
        self.assertLessEqual(result["metrics"]["recall_bytes"], 6000)
        self.assertEqual(5, len(result["metrics"]["memory_paths"]))
        self.assertNotIn("Long history", result["text"])
        self.assertIsNone(result["metrics"]["token_count"])
        self.assertEqual(len(result["text"].encode("utf-8")), result["metrics"]["payload_bytes"])

    def test_required_overflow_fails_instead_of_truncating(self):
        self.engine.create_task(self.task())
        session = self.claim()
        self.engine.config["context"]["max_bytes"] = 100
        with self.assertRaisesRegex(WorkplaceError, "byte budget|bytes; budget"):
            ContextBuilder(self.engine).build(session)

    def test_contracts_and_owner_configured_standards_are_required(self):
        self.memory_file("projects/pilot/contracts/ownership.md", "# Contract\nUse agreed component boundaries.")
        self.memory_file("company/knowledge/standard.md", "# Standard\nMandatory reviewed boundary.")
        self.engine.config["context"]["mandatory_memories"] = ["standard.md"]
        self.engine.create_task(self.task(contracts=["ownership.md"]))
        session = self.claim()
        result = ContextBuilder(self.engine).build(session)
        self.assertIn("Use agreed component boundaries.", result["text"])
        self.assertIn("Mandatory reviewed boundary.", result["text"])
        (self.root / "projects/pilot/contracts/ownership.md").unlink()
        with self.assertRaisesRegex(WorkplaceError, "missing"):
            ContextBuilder(self.engine).build(session)

    def test_missing_policy_fails_instead_of_silently_dropping_authority(self):
        self.engine.create_task(self.task())
        session = self.claim()
        (self.root / "company/policies/quality-assurance.md").unlink()
        with self.assertRaisesRegex(WorkplaceError, "missing"):
            ContextBuilder(self.engine).build(session)

    def test_search_revalidates_symlink_scope_after_indexing(self):
        path = self.memory_file("employees/emp-0001-oliver/learnings/own.md", "# Ownership\nMy knowledge")
        other = self.memory_file("employees/emp-fixture/learnings/private.md", "# Ownership\nPrivate other-employee knowledge")
        memory = Memory(self.engine)
        memory.index()
        path.unlink()
        try:
            path.symlink_to(other)
        except OSError:
            self.skipTest("Creating symlinks is not permitted on this platform")
        with self.assertRaisesRegex(WorkplaceError, "escapes"):
            memory.search("emp-0001", "ownership")

    def test_checkpoint_does_not_leak_from_another_task(self):
        self.engine.create_task(self.task())
        self.engine.create_task(self.task("TASK-002"))
        first = self.claim()
        self.engine.checkpoint(first, "Private progress specific to first task")
        self.engine.suspend(first)
        second = self.claim("TASK-002")
        self.assertNotIn("Private progress specific to first task", ContextBuilder(self.engine).build(second)["text"])

    def test_malformed_memory_preserves_previous_index(self):
        self.memory_file("company/knowledge/active.md", "# Ownership\nUseful ownership")
        memory = Memory(self.engine)
        memory.index()
        self.memory_file("company/knowledge/broken.md", "---\nstatus: active\n# Ownership")
        with self.assertRaisesRegex(WorkplaceError, "frontmatter"):
            memory.index()
        self.assertEqual(1, len(memory.search("emp-0001", "ownership")))


class ValidationTests(unittest.TestCase):
    def test_duplicate_yaml_keys_are_not_silently_overwritten(self):
        with self.assertRaisesRegex(WorkplaceError, "unique"):
            parse_yaml("id: first\nid: second\n")

    def test_absolute_and_traversing_paths_are_rejected_on_every_platform(self):
        with tempfile.TemporaryDirectory() as directory:
            for path in ("../escape", "/absolute", "C:/Windows/file", "C:relative", "a/../b", "a\\b", "a//b", "./a"):
                with self.subTest(path=path), self.assertRaises(WorkplaceError):
                    contained(directory, path)
        for path in ("**", "planning/*/x", "planning/[ab].md"):
            with self.subTest(scope=path), self.assertRaises(WorkplaceError):
                scope(path)

    def test_symlink_escape_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / "base"
            outside = Path(directory) / "outside"
            base.mkdir()
            outside.mkdir()
            try:
                (base / "link").symlink_to(outside, target_is_directory=True)
            except OSError:
                self.skipTest("Creating symlinks is not permitted on this platform")
            with self.assertRaisesRegex(WorkplaceError, "escapes"):
                contained(base, "link/file.md")


if __name__ == "__main__":
    unittest.main()
