"""Trusted local control plane. This module never starts an agent process."""

import json
import sqlite3
import uuid
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .validation import (
    WorkplaceError, contained, identifier, mapping, nonempty, positive, read_yaml,
    scope, scope_contains, scopes_overlap, strings,
)

SCHEMA_VERSION = 2
SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS employees (
    id TEXT PRIMARY KEY, home TEXT NOT NULL UNIQUE, definition TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active','inactive','terminated')),
    capacity INTEGER NOT NULL CHECK(capacity > 0)
);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, definition TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS tasks (
    project TEXT NOT NULL REFERENCES projects(id), id TEXT NOT NULL,
    owner TEXT NOT NULL REFERENCES employees(id), definition TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN
      ('pending','in_progress','suspended','in_review','completed')),
    PRIMARY KEY(project,id)
);
CREATE TABLE IF NOT EXISTS dependencies (
    project TEXT NOT NULL, task TEXT NOT NULL, dependency TEXT NOT NULL,
    PRIMARY KEY(project,task,dependency),
    FOREIGN KEY(project,task) REFERENCES tasks(project,id),
    FOREIGN KEY(project,dependency) REFERENCES tasks(project,id),
    CHECK(task != dependency)
);
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY, project TEXT NOT NULL, task TEXT NOT NULL,
    employee TEXT NOT NULL REFERENCES employees(id),
    status TEXT NOT NULL CHECK(status IN ('active','suspended','submitted')),
    checkpoint TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    ended_at TEXT,
    FOREIGN KEY(project,task) REFERENCES tasks(project,id)
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_session_per_task
    ON sessions(project,task) WHERE status='active';
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY, session TEXT NOT NULL UNIQUE REFERENCES sessions(id),
    evidence TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY, submission INTEGER NOT NULL UNIQUE REFERENCES submissions(id),
    reviewer TEXT NOT NULL, decision TEXT NOT NULL CHECK(decision IN ('accept','reject')),
    evidence TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS context_metrics (
    id INTEGER PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(id),
    payload_bytes INTEGER NOT NULL, memory_paths TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS executions (
    session TEXT PRIMARY KEY REFERENCES sessions(id), profile TEXT NOT NULL,
    provider TEXT NOT NULL, model TEXT NOT NULL, repository TEXT NOT NULL,
    workspace TEXT, status TEXT NOT NULL CHECK(status IN
      ('running','suspended','submitted','failed')),
    model_calls INTEGER NOT NULL DEFAULT 0, tool_calls INTEGER NOT NULL DEFAULT 0,
    input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0,
    usage_complete INTEGER NOT NULL DEFAULT 1, reason TEXT,
    created_at TEXT NOT NULL, ended_at TEXT
);
CREATE TABLE IF NOT EXISTS execution_events (
    id INTEGER PRIMARY KEY, session TEXT NOT NULL REFERENCES executions(session),
    type TEXT NOT NULL, payload TEXT NOT NULL, created_at TEXT NOT NULL
);
"""


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError) as exc:
        raise WorkplaceError("Definitions must contain JSON-compatible values; quote dates as strings") from exc


class Engine:
    def __init__(self, root="organization"):
        self.root = Path(root).resolve()
        self.db_path = contained(self.root, "orchestration/runtime/workplace.sqlite3")
        self.config = read_yaml(contained(self.root, "orchestration/configuration/runtime.yaml"))
        if self.config.get("schema_version") != 1:
            raise WorkplaceError("Unsupported runtime configuration schema")
        positive(self.config.get("max_active_sessions"), "max_active_sessions")
        context = mapping(self.config.get("context"), "context")
        for key in ("max_bytes", "recall_max_bytes", "max_results"):
            positive(context.get(key), f"context.{key}")
        if context["recall_max_bytes"] > context["max_bytes"]:
            raise WorkplaceError("Recall allowance cannot exceed total context allowance")
        for path in strings(context.get("mandatory_memories", []), "mandatory_memories"):
            contained(contained(self.root, "company/knowledge"), path)

    @contextmanager
    def connection(self, *, write=False, bootstrap=False):
        if not bootstrap and not self.db_path.is_file():
            raise WorkplaceError("Runtime is not initialized; run workplace init")
        db = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if not bootstrap:
                row = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
                if not row or row[0] != str(SCHEMA_VERSION):
                    raise WorkplaceError("Unsupported runtime database schema; run workplace init to migrate schema 1")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def initialize(self):
        manifest = read_yaml(contained(self.root, "company/employee-registry.yaml"))
        if manifest.get("schema_version") != 1 or not isinstance(manifest.get("employees"), list):
            raise WorkplaceError("Invalid bootstrap employee registry")
        definitions = []
        seen = set()
        for entry in manifest["employees"]:
            mapping(entry, "registry employee")
            employee_id = identifier(entry.get("id"), "employee id")
            if employee_id in seen:
                raise WorkplaceError(f"Duplicate registry employee: {employee_id}")
            seen.add(employee_id)
            path = contained(self.root, entry.get("definition"))
            employee_root = contained(self.root, "employees")
            if not path.is_relative_to(employee_root) or path.name != "employee.yaml":
                raise WorkplaceError("Employee definitions must be under employees/*/employee.yaml")
            definition = read_yaml(path)
            if definition.get("id") != employee_id or definition.get("schema_version") != 1:
                raise WorkplaceError("Employee definition does not match registry/schema")
            nonempty(definition.get("name"), "employee name")
            nonempty(definition.get("role"), "employee role")
            if definition.get("status") not in ("active", "inactive", "terminated"):
                raise WorkplaceError("Invalid employment status")
            capacity = positive(mapping(definition.get("capacity"), "employee capacity").get("max_concurrent_assignments"), "capacity")
            home = path.parent.relative_to(self.root).as_posix()
            for required in ("AGENTS.md", "identity/CORE.md"):
                if not contained(path.parent, required).is_file():
                    raise WorkplaceError(f"Employee is missing {required}")
            definitions.append((employee_id, home, encode(definition), definition["status"], capacity))
        if not definitions:
            raise WorkplaceError("The organization requires a founding employee")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # Only idempotent bootstrap creates tables. Existing schema versions are
        # inspected before executing DDL so incompatible stores are untouched.
        with closing(sqlite3.connect(self.db_path)) as db, db:
            existing = db.execute("SELECT name FROM sqlite_master WHERE name='metadata'").fetchone()
            if existing:
                version = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()
                if not version or version[0] not in ("1", str(SCHEMA_VERSION)):
                    raise WorkplaceError("Unsupported runtime database schema")
            try:
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(path UNINDEXED, scope UNINDEXED, employee UNINDEXED, project UNINDEXED, title, summary, body)")
            except sqlite3.OperationalError as exc:
                raise WorkplaceError("SQLite FTS5 support is required") from exc
            db.executescript(SCHEMA)
            db.execute("INSERT INTO metadata VALUES ('schema_version', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(SCHEMA_VERSION),))
        with self.connection(write=True) as db:
            # Import only on the first initialization. Registry edits cannot hire
            # additional employees through repeated init calls.
            if not db.execute("SELECT 1 FROM metadata WHERE key='bootstrap_complete'").fetchone():
                db.executemany("INSERT INTO employees VALUES (?,?,?,?,?)", definitions)
                db.execute("INSERT INTO metadata VALUES ('bootstrap_complete','true')")
        return self.status()

    def employee(self, db, employee_id):
        row = db.execute("SELECT * FROM employees WHERE id=?", (employee_id,)).fetchone()
        if not row or row["status"] != "active":
            raise WorkplaceError(f"Employee is not active: {employee_id}")
        return row

    def task(self, db, project, task_id):
        row = db.execute("SELECT * FROM tasks WHERE project=? AND id=?", (project, task_id)).fetchone()
        if not row:
            raise WorkplaceError(f"Unknown task: {project}/{task_id}")
        return row

    def session(self, db, session_id, status="active"):
        row = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if not row or row["status"] != status:
            raise WorkplaceError(f"Session must be {status}: {session_id}")
        return row

    def validate_project(self, definition):
        mapping(definition, "project")
        project_id = identifier(definition.get("id"), "project id")
        nonempty(definition.get("name"), "project name")
        nonempty(definition.get("objective"), "project objective")
        if definition.get("schema_version") != 1:
            raise WorkplaceError("Unsupported project schema")
        team = strings(definition.get("team"), "team", required=True)
        strings(definition.get("acceptance_criteria"), "acceptance_criteria", required=True)
        ownership = definition.get("ownership")
        if not isinstance(ownership, list) or not ownership:
            raise WorkplaceError("Project requires component ownership")
        components = set()
        scopes = []
        for item in ownership:
            mapping(item, "ownership component")
            component = identifier(item.get("component"), "component")
            if component in components:
                raise WorkplaceError("Each component needs exactly one ownership record")
            components.add(component)
            if item.get("owner") not in team:
                raise WorkplaceError("Component owner must be on the project team")
            for path in strings(item.get("paths"), "ownership.paths", required=True):
                scope(path)
                if any(scopes_overlap(path, prev) for prev in scopes):
                    raise WorkplaceError("Component write paths may not overlap")
                scopes.append(path)
        return project_id

    def create_project(self, definition):
        project_id = self.validate_project(definition)
        team, ownership = definition["team"], definition["ownership"]
        directory = contained(self.root, f"projects/{project_id}")
        snapshot = contained(directory, "project.yaml")
        if snapshot.exists() and read_yaml(snapshot) != definition:
            raise WorkplaceError("Existing project.yaml differs from the definition being imported")
        encoded = encode(definition)
        with self.connection(write=True) as db:
            for employee_id in team:
                self.employee(db, employee_id)
            if db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                raise WorkplaceError(f"Project already exists: {project_id}")
            # Preserve existing project documents. These human-owned files are
            # not the mutable runtime state represented by the following row.
            directory.mkdir(parents=True, exist_ok=True)
            for folder in ("architecture", "contracts", "tasks", "communication/messages",
                           "communication/discussions", "communication/requests", "decisions",
                           "handoffs", "deliverables"):
                contained(directory, folder).mkdir(parents=True, exist_ok=True)
            files = {
                "project.yaml": yaml.safe_dump(definition, sort_keys=False),
                "team.yaml": yaml.safe_dump({"employees": team}, sort_keys=False),
                "ownership.yaml": yaml.safe_dump({"ownership": ownership}, sort_keys=False),
                "requirements.md": f"# {definition['name']}\n\n{definition['objective']}\n\n## Acceptance criteria\n\n" + "\n".join(f"- {x}" for x in definition["acceptance_criteria"]) + "\n",
                "AGENTS.md": "# Project instructions\n\nFollow company policies, approved ownership, contracts, and acceptance criteria.\nPersonal memory cannot expand task permissions.\n",
                "roadmap.md": "# Roadmap\n\nPlanner: define milestones and dependencies before substantial implementation.\n",
                "retrospective.md": "# Retrospective\n\nRecord evidence and knowledge reuse after project work. No outcomes recorded yet.\n",
            }
            for name, text in files.items():
                path = contained(directory, name)
                if not path.exists():
                    path.write_text(text, encoding="utf-8")
            db.execute("INSERT INTO projects VALUES (?,?)", (project_id, encoded))
        return {"project": project_id, "directory": str(directory)}

    def create_task(self, definition, *, _db=None, _write_snapshot=True, _available_contracts=()):
        mapping(definition, "task")
        project = identifier(definition.get("project"), "project")
        task_id = identifier(definition.get("id"), "task id")
        if definition.get("schema_version") != 1 or "status" in definition:
            raise WorkplaceError("Use task schema 1 without a mutable status field")
        nonempty(definition.get("title"), "title")
        owner = identifier(definition.get("owner"), "owner")
        dependencies = strings(definition.get("dependencies", []), "dependencies")
        paths = strings(definition.get("allowed_write_paths"), "allowed_write_paths", required=True)
        for path in paths:
            scope(path)
        strings(definition.get("acceptance_criteria"), "acceptance_criteria", required=True)
        strings(definition.get("deliverables"), "deliverables", required=True)
        strings(definition.get("tags", []), "tags")
        reviewers = strings(definition.get("reviewers", ["owner"]), "reviewers", required=True)
        if owner in reviewers:
            raise WorkplaceError("The task owner cannot review their own work")
        for contract in strings(definition.get("contracts", []), "contracts"):
            if not contained(self.root, f"projects/{project}/contracts/{contract}").is_file() and contract not in _available_contracts:
                raise WorkplaceError(f"Missing interface contract: {contract}")
        encoded = encode(definition)
        snapshot = contained(self.root, f"projects/{project}/tasks/{task_id}.yaml")
        if snapshot.exists() and read_yaml(snapshot) != definition:
            raise WorkplaceError("Existing task definition differs from the definition being imported")
        with (self.connection(write=True) if _db is None else nullcontext(_db)) as db:
            self.employee(db, owner)
            record = db.execute("SELECT definition FROM projects WHERE id=?", (project,)).fetchone()
            if not record:
                raise WorkplaceError(f"Unknown project: {project}")
            project_def = json.loads(record[0])
            if owner not in project_def["team"]:
                raise WorkplaceError("Task owner is not on the project team")
            owned_paths = [p for item in project_def["ownership"] if item["owner"] == owner for p in item["paths"]]
            if not all(any(scope_contains(p, allowed) for p in owned_paths) for allowed in paths):
                raise WorkplaceError("Task write paths exceed the employee's project ownership")
            for reviewer in reviewers:
                if reviewer != "owner":
                    self.employee(db, reviewer)
            for dependency in dependencies:
                identifier(dependency, "dependency")
                if dependency == task_id:
                    raise WorkplaceError("A task cannot depend on itself")
                self.task(db, project, dependency)
            if db.execute("SELECT 1 FROM tasks WHERE project=? AND id=?", (project, task_id)).fetchone():
                raise WorkplaceError(f"Task already exists: {project}/{task_id}")
            if _write_snapshot and not snapshot.exists():
                snapshot.write_text(yaml.safe_dump(definition, sort_keys=False), encoding="utf-8")
            db.execute("INSERT INTO tasks VALUES (?,?,?,?, 'pending')", (project, task_id, owner, encoded))
            db.executemany("INSERT INTO dependencies VALUES (?,?,?)", ((project, task_id, d) for d in dependencies))
        return {"project": project, "task": task_id, "status": "pending"}

    def inspect_task(self, project, task_id):
        with self.connection() as db:
            task = dict(self.task(db, project, task_id))
            task["definition"] = json.loads(task["definition"])
            task["submissions"] = [dict(row) for row in db.execute("""
                SELECT sub.id,sub.session,sub.evidence,sub.created_at FROM submissions sub
                JOIN sessions s ON s.id=sub.session WHERE s.project=? AND s.task=?
                ORDER BY sub.id""", (project, task_id))]
            task["reviews"] = [dict(row) for row in db.execute("""
                SELECT r.* FROM reviews r JOIN submissions sub ON sub.id=r.submission
                JOIN sessions s ON s.id=sub.session WHERE s.project=? AND s.task=?
                ORDER BY r.id""", (project, task_id))]
            return task

    def dependencies_met(self, db, project, task_id):
        return not db.execute("""SELECT 1 FROM dependencies d JOIN tasks t
            ON t.project=d.project AND t.id=d.dependency
            WHERE d.project=? AND d.task=? AND t.status!='completed' LIMIT 1""", (project, task_id)).fetchone()

    def ready(self):
        with self.connection() as db:
            return [{"project": r["project"], "task": r["id"], "owner": r["owner"],
                     "title": json.loads(r["definition"])["title"]}
                    for r in db.execute("SELECT * FROM tasks WHERE status='pending' ORDER BY project,id")
                    if self.dependencies_met(db, r["project"], r["id"])]

    def _start(self, db, task, checkpoint=""):
        employee = self.employee(db, task["owner"])
        active = db.execute("SELECT count(*) FROM sessions WHERE status='active'").fetchone()[0]
        personal = db.execute("SELECT count(*) FROM sessions WHERE status='active' AND employee=?", (task["owner"],)).fetchone()[0]
        if active >= self.config["max_active_sessions"] or personal >= employee["capacity"]:
            raise WorkplaceError("Active session capacity is exhausted")
        requested = json.loads(task["definition"])["allowed_write_paths"]
        for other in db.execute("""SELECT t.definition FROM sessions s JOIN tasks t
            ON t.project=s.project AND t.id=s.task
            WHERE s.status='active' AND s.project=?""", (task["project"],)):
            if any(scopes_overlap(a, b) for a in requested for b in json.loads(other[0])["allowed_write_paths"]):
                raise WorkplaceError("Write paths conflict with an active assignment")
        session_id = "session-" + uuid.uuid4().hex
        db.execute("INSERT INTO sessions(id,project,task,employee,status,checkpoint,created_at) VALUES (?,?,?,?,'active',?,?)",
                   (session_id, task["project"], task["id"], task["owner"], checkpoint, now()))
        db.execute("UPDATE tasks SET status='in_progress' WHERE project=? AND id=?", (task["project"], task["id"]))
        return {"session": session_id, "employee": task["owner"], "project": task["project"], "task": task["id"], "status": "active"}

    def claim(self, project, task_id, employee_id):
        with self.connection(write=True) as db:
            task = self.task(db, project, task_id)
            if task["owner"] != employee_id or task["status"] != "pending":
                raise WorkplaceError("Only the assigned owner can claim a pending task")
            if not self.dependencies_met(db, project, task_id):
                raise WorkplaceError("Task dependencies have not been accepted")
            checkpoint = db.execute("SELECT checkpoint FROM sessions WHERE project=? AND task=? ORDER BY rowid DESC LIMIT 1", (project, task_id)).fetchone()
            return self._start(db, task, checkpoint[0] if checkpoint else "")

    def checkpoint(self, session_id, text):
        nonempty(text, "checkpoint", 12000)
        with self.connection(write=True) as db:
            session = self.session(db, session_id)
            db.execute("UPDATE sessions SET checkpoint=? WHERE id=?", (text, session_id))
            home = db.execute("SELECT home FROM employees WHERE id=?", (session["employee"],)).fetchone()[0]
        result = {"session": session_id, "checkpoint_bytes": len(text.encode("utf-8"))}
        try:
            mirror = contained(self.root, f"{home}/state/checkpoint.md")
            mirror.parent.mkdir(parents=True, exist_ok=True)
            mirror.write_text(f"<!-- {session['project']}/{session['task']} | {session_id} -->\n{text}", encoding="utf-8")
        except (OSError, WorkplaceError) as exc:
            result["mirror_warning"] = str(exc)
        return result

    def suspend(self, session_id):
        with self.connection(write=True) as db:
            self._suspend(db, session_id)
        return {"session": session_id, "status": "suspended"}

    def _suspend(self, db, session_id):
        session = self.session(db, session_id)
        db.execute("UPDATE sessions SET status='suspended',ended_at=? WHERE id=?", (now(), session_id))
        db.execute("UPDATE tasks SET status='suspended' WHERE project=? AND id=?", (session["project"], session["task"]))

    def resume(self, session_id):
        with self.connection(write=True) as db:
            session = self.session(db, session_id, "suspended")
            task = self.task(db, session["project"], session["task"])
            latest = db.execute("SELECT id FROM sessions WHERE project=? AND task=? ORDER BY rowid DESC LIMIT 1", (session["project"], session["task"])).fetchone()[0]
            if task["status"] != "suspended" or latest != session_id:
                raise WorkplaceError("Only the latest suspended assignment can resume")
            return self._start(db, task, session["checkpoint"])

    def submit(self, session_id, evidence):
        nonempty(evidence, "submission evidence")
        with self.connection(write=True) as db:
            self._submit(db, session_id, evidence)
        return {"session": session_id, "status": "in_review"}

    def _submit(self, db, session_id, evidence):
        nonempty(evidence, "submission evidence")
        session = self.session(db, session_id)
        db.execute("INSERT INTO submissions(session,evidence,created_at) VALUES (?,?,?)", (session_id, evidence, now()))
        db.execute("UPDATE sessions SET status='submitted',ended_at=? WHERE id=?", (now(), session_id))
        db.execute("UPDATE tasks SET status='in_review' WHERE project=? AND id=?", (session["project"], session["task"]))

    def review(self, project, task_id, reviewer, decision, evidence):
        nonempty(evidence, "review evidence")
        if decision not in ("accept", "reject"):
            raise WorkplaceError("Review decision must be accept or reject")
        with self.connection(write=True) as db:
            task = self.task(db, project, task_id)
            if task["status"] != "in_review":
                raise WorkplaceError("Only a submitted task may be reviewed")
            definition = json.loads(task["definition"])
            if reviewer == task["owner"] or reviewer not in ["owner", *definition.get("reviewers", ["owner"])]:
                raise WorkplaceError("Reviewer must be independent and authorized")
            if reviewer != "owner":
                self.employee(db, reviewer)
            submission = db.execute("""SELECT sub.id FROM submissions sub JOIN sessions s
                ON s.id=sub.session WHERE s.project=? AND s.task=? ORDER BY sub.id DESC LIMIT 1""", (project, task_id)).fetchone()[0]
            db.execute("INSERT INTO reviews(submission,reviewer,decision,evidence,created_at) VALUES (?,?,?,?,?)", (submission, reviewer, decision, evidence, now()))
            status = "completed" if decision == "accept" else "pending"
            db.execute("UPDATE tasks SET status=? WHERE project=? AND id=?", (status, project, task_id))
        return {"project": project, "task": task_id, "status": status}

    def status(self):
        with self.connection() as db:
            return {"employees": [dict(r) for r in db.execute("SELECT id,home,status,capacity FROM employees ORDER BY id")],
                    "projects": [r[0] for r in db.execute("SELECT id FROM projects ORDER BY id")],
                    "tasks": [dict(r) for r in db.execute("SELECT project,id,owner,status FROM tasks ORDER BY project,id")],
                    "sessions": [dict(r) for r in db.execute("SELECT id,project,task,employee,status FROM sessions ORDER BY rowid")]}
