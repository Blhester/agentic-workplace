"""Trusted local control plane. This module never starts an agent process."""

import json
import os
import sqlite3
import uuid
from contextlib import closing, contextmanager, nullcontext
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .validation import (
    WorkplaceError, contained, identifier, mapping, nonempty, positive, read_yaml, read_configuration,
    scope, scope_contains, scopes_overlap, strings,
)

_AGENT_LEASE = ContextVar("agent_lease_fence", default=None)


def write_missing_atomic(path, text):
    """Publish complete initial content without replacing a pre-existing file."""
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8', newline='\n') as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        try:
            os.link(temporary, path)
        except FileExistsError:
            pass
    finally:
        temporary.unlink(missing_ok=True)


def replace_export_atomic(path, text):
    """Replace a rebuildable export only after staging its complete content."""
    temporary = path.with_name('.' + path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temporary.open('x', encoding='utf-8', newline='\n') as output:
            output.write(text)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)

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


def dismissal_exclusion(db, message_expr):
    """SQL condition excluding requests dismissed by explicit operator action."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_dismissals'").fetchone():
        return ''
    return f" AND NOT EXISTS (SELECT 1 FROM review_dismissals rd WHERE {message_expr}='review-request-'||rd.submission)"


def task_dismissal(db, project, task_id):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_dismissals'").fetchone():
        return None
    return db.execute('''SELECT rd.* FROM review_dismissals rd JOIN submissions b ON b.id=rd.submission
        JOIN sessions s ON s.id=b.session WHERE s.project=? AND s.task=?
        AND b.id=(SELECT MAX(b2.id) FROM submissions b2 JOIN sessions s2 ON s2.id=b2.session
                  WHERE s2.project=s.project AND s2.task=s.task)''', (project,task_id)).fetchone()


class Engine:
    def __init__(self, root="organization"):
        self.root = Path(root).resolve()
        self.db_path = contained(self.root, "orchestration/runtime/workplace.sqlite3")
        self.config = read_configuration(self.root, "runtime")
        if self.config.get("schema_version") != 1:
            raise WorkplaceError("Unsupported runtime configuration schema")
        positive(self.config.get("max_active_sessions"), "max_active_sessions")
        required_since = self.config.get('learning_handoff_required_since')
        if required_since is not None:
            import datetime
            try:
                parsed = datetime.datetime.fromisoformat(required_since)
                if parsed.tzinfo is None:
                    raise ValueError('timezone required')
            except (TypeError, ValueError) as exc:
                raise WorkplaceError('learning_handoff_required_since must be an ISO timestamp with timezone') from exc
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
            fence = _AGENT_LEASE.get()
            if write and fence and fence[0] == self.db_path:
                self.check_agent_lease(db, fence[1], fence[2])
            yield db
            if write and fence and fence[0] == self.db_path:
                self.check_agent_lease(db, fence[1], fence[2])
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @contextmanager
    def agent_lease(self, session_id, lease_token):
        """Fence agent-triggered SQLite writes at transaction start and commit."""
        marker = _AGENT_LEASE.set((self.db_path, session_id, lease_token))
        try:
            yield
        finally:
            _AGENT_LEASE.reset(marker)

    def check_agent_lease(self, db, session_id, lease_token):
        table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='supervised_dispatches'").fetchone()
        if not table:
            return
        dispatch = db.execute("""SELECT status,lease_token,pid,
            COALESCE(julianday(lease_expires)>julianday('now'),0) AS unexpired
            FROM supervised_dispatches WHERE session=?""", (session_id,)).fetchone()
        if dispatch and (dispatch['status'] not in ('launching','running') or not lease_token or
                         dispatch['lease_token'] != lease_token or dispatch['pid'] != os.getpid() or not dispatch['unexpired']):
            raise WorkplaceError("This session requires an unexpired current supervised lease")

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

    def create_project(self, definition, *, _db=None, _write_files=True):
        project_id = self.validate_project(definition)
        team, ownership = definition["team"], definition["ownership"]
        directory = contained(self.root, f"projects/{project_id}")
        snapshot = contained(directory, "project.yaml")
        if snapshot.exists() and read_yaml(snapshot) != definition:
            raise WorkplaceError("Existing project.yaml differs from the definition being imported")
        encoded = encode(definition)
        with (self.connection(write=True) if _db is None else nullcontext(_db)) as db:
            for employee_id in team:
                self.employee(db, employee_id)
            if db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                raise WorkplaceError(f"Project already exists: {project_id}")
            if _write_files:
                self.materialize_project(definition)
            db.execute("INSERT INTO projects VALUES (?,?)", (project_id, encoded))
        return {"project": project_id, "directory": str(directory)}

    def materialize_project(self, definition):
        """Create missing initial project documents without replacing existing files."""
        project_id = self.validate_project(definition)
        team, ownership = definition["team"], definition["ownership"]
        directory = contained(self.root, f"projects/{project_id}")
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
            write_missing_atomic(path, text)

    def extend_project(self, project, additions):
        """Add team members and ownership atomically; never change existing scopes."""
        identifier(project, "project")
        mapping(additions, "project extension")
        members = strings(additions.get("team", []), "team")
        ownership = additions.get("ownership", [])
        if not isinstance(ownership, list):
            raise WorkplaceError("ownership must be a list")
        reason = nonempty(additions.get("reason"), "reason", 2000)
        with self.connection(write=True) as db:
            row = db.execute("SELECT definition FROM projects WHERE id=?", (project,)).fetchone()
            if not row:
                raise WorkplaceError(f"Unknown project: {project}")
            definition = json.loads(row[0])
            # Planning imports replace the initial project definition. Until the
            # reviewed plan is applied, an extension would be silently lost.
            # The write transaction serializes this check with plan application.
            if definition.get("intake_sha256") and not db.execute(
                "SELECT 1 FROM metadata WHERE key=?", (f"plan:{project}",)
            ).fetchone():
                raise WorkplaceError("Apply the accepted project plan before extending ownership")
            for employee_id in members:
                self.employee(db, employee_id)
                if employee_id not in definition["team"]:
                    definition["team"].append(employee_id)
            existing = {item["component"]: item for item in definition["ownership"]}
            for item in ownership:
                mapping(item, "ownership component")
                component = identifier(item.get("component"), "component")
                self.employee(db, identifier(item.get("owner"), "owner"))
                if component in existing:
                    if existing[component] != item:
                        raise WorkplaceError("Existing ownership cannot be replaced by an extension")
                else:
                    definition["ownership"].append(item)
                    existing[component] = item
            self.validate_project(definition)
            updated = encode(definition)
            if updated != row[0]:
                db.execute("CREATE TABLE IF NOT EXISTS project_extensions (id INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), additions TEXT NOT NULL, reason TEXT NOT NULL, created_at TEXT NOT NULL)")
                db.execute("UPDATE projects SET definition=? WHERE id=?", (updated, project))
                db.execute("INSERT INTO project_extensions(project,additions,reason,created_at) VALUES (?,?,?,?)", (project, encode(additions), reason, now()))
        return {"project": project, "team": definition["team"], "ownership": definition["ownership"], "changed": updated != row[0]}

    def project_definition(self, project):
        identifier(project, "project")
        with self.connection() as db:
            row = db.execute("SELECT definition FROM projects WHERE id=?", (project,)).fetchone()
            if not row:
                raise WorkplaceError(f"Unknown project: {project}")
            return json.loads(row[0])

    def sync_project_exports(self, project):
        """Refresh rebuildable ownership and task views from one SQLite snapshot."""
        identifier(project, "project")
        with self.connection() as db:
            row = db.execute("SELECT definition FROM projects WHERE id=?", (project,)).fetchone()
            if not row:
                raise WorkplaceError(f"Unknown project: {project}")
            definition = json.loads(row[0])
            tasks = [json.loads(row[0]) for row in db.execute(
                "SELECT definition FROM tasks WHERE project=? ORDER BY id", (project,))]
        directory = contained(self.root, f"projects/{project}")
        exports = {"project.yaml": definition, "team.yaml": {"employees": definition["team"]},
                   "ownership.yaml": {"ownership": definition["ownership"]}}
        exports.update({f"tasks/{task['id']}.yaml": task for task in tasks})
        for name, value in exports.items():
            target = contained(directory, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            replace_export_atomic(target, yaml.safe_dump(value, sort_keys=False))
        return {"project": project, "tasks": len(tasks), "status": "exported"}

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
            dismissal = task_dismissal(db, project, task_id)
            if task['status'] == 'in_review' and dismissal:
                task['status'] = 'dismissed'
            task['dismissal'] = dict(dismissal) if dismissal else None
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
                    for r in db.execute("SELECT t.* FROM tasks t JOIN employees e ON e.id=t.owner WHERE t.status='pending' AND e.status='active' ORDER BY t.project,t.id")
                    if self.dependencies_met(db, r["project"], r["id"])]

    def _start(self, db, task, checkpoint=""):
        employee = self.employee(db, task["owner"])
        supervised = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='supervised_dispatches'").fetchone()
        if supervised and db.execute("SELECT 1 FROM supervised_dispatches WHERE project=? AND task=? AND status IN ('launching','running')", (task['project'],task['id'])).fetchone():
            raise WorkplaceError("A supervised process may still be running for this task")
        # A submitted or suspended session can still have a live supervised
        # child. Count the union by session ID so that it neither releases its
        # capacity early nor consumes the same slot twice while active.
        live = "s.status='active'"
        if supervised:
            live += " OR EXISTS (SELECT 1 FROM supervised_dispatches d WHERE d.session=s.id AND d.status IN ('launching','running'))"
        active = db.execute(f"SELECT count(*) FROM sessions s WHERE ({live})").fetchone()[0]
        personal = db.execute(f"SELECT count(*) FROM sessions s WHERE s.employee=? AND ({live})", (task["owner"],)).fetchone()[0]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_auto_attempts'").fetchone():
            active += db.execute("SELECT count(*) FROM review_auto_attempts WHERE status='running'").fetchone()[0]
            personal += db.execute("SELECT count(*) FROM review_auto_attempts WHERE reviewer=? AND status='running'", (task['owner'],)).fetchone()[0]
        if active >= self.config["max_active_sessions"] or personal >= employee["capacity"]:
            raise WorkplaceError("Active session capacity is exhausted")
        requested = json.loads(task["definition"])["allowed_write_paths"]
        # A submitted worker may still be exiting. Do not release overlapping
        # components until its supervised process is known to have stopped.
        if supervised:
            for other in db.execute("""SELECT t.definition FROM supervised_dispatches d JOIN tasks t
                ON t.project=d.project AND t.id=d.task
                WHERE d.project=? AND d.status IN ('launching','running')""", (task['project'],)):
                if any(scopes_overlap(a,b) for a in requested for b in json.loads(other[0])['allowed_write_paths']):
                    raise WorkplaceError("Write paths conflict with a supervised process that may still be running")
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
            home = db.execute("SELECT home FROM employees WHERE id=?", (session["employee"],)).fetchone()[0]
            assessment = contained(self.root, f'{home}/knowledge-assessments/{session_id}.md')
            if assessment.is_file():
                from .knowledge import Knowledge, metadata
                item = metadata(assessment)
                if item.get('outcome') == 'candidate':
                    _, proposal, _ = Knowledge(self)._load(home, item.get('proposal'))
                    if proposal['sources'][0].get('path') == f'session:{session_id}:checkpoint' and text != session['checkpoint']:
                        raise WorkplaceError('A learning candidate uses this checkpoint; preserve its evidence')
            db.execute("UPDATE sessions SET checkpoint=? WHERE id=?", (text, session_id))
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
            supervised = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='supervised_dispatches'").fetchone()
            if supervised and db.execute("SELECT 1 FROM supervised_dispatches WHERE session=? AND status IN ('reserved','launching','running')", (session_id,)).fetchone():
                raise WorkplaceError("Use supervisor-cancel or supervisor-recover for a supervised dispatch")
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

    def _review_notice(self, db, kind, record_id, project, task_id, sender, recipients, body):
        # The transition and its durable delivery records share one transaction.
        from .communication import prepare
        import hashlib
        prepare(db)
        message_id = "review-" + kind + "-" + str(record_id)
        subject = ("Review requested: " if kind == "request" else "Review decision: ") + task_id
        digest = hashlib.sha256(encode([kind, record_id, project, task_id, sender, recipients, body]).encode("utf-8")).hexdigest()
        existing = db.execute("SELECT request_sha256 FROM messages WHERE id=?", (message_id,)).fetchone()
        if existing:
            if existing[0] != digest:
                raise WorkplaceError("Review notice identifier conflicts with an existing message")
            return False
        timestamp = now()
        db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?)", (message_id, project, sender, subject, body, None, digest, timestamp))
        for recipient in sorted(set(recipients)):
            db.execute("INSERT INTO message_deliveries(message,recipient) VALUES (?,?)", (message_id, recipient))
            if recipient != "owner":
                db.execute("INSERT INTO message_wakeups VALUES (?,?,?)", (message_id, recipient, timestamp))
        return True

    def _review_request(self, db, task, submission_id):
        definition = json.loads(task["definition"])
        return self._review_notice(db, "request", submission_id, task["project"], task["id"], task["owner"],
            definition.get("reviewers", ["owner"]),
            f"{task['project']}/{task['id']} submission {submission_id} needs an independent review. "
            "Inspect task-show and its evidence; confirm the task is still in review before acting. "
            "Record an evidence-based accept or reject using review. Acknowledge this request after taking responsibility.")

    def reconcile_review_requests(self):
        # Backfill only current outstanding submissions; never invent review decisions.
        with self.connection(write=True) as db:
            rows = db.execute("""SELECT t.*, (SELECT sub.id FROM submissions sub JOIN sessions s ON s.id=sub.session
                WHERE s.project=t.project AND s.task=t.id ORDER BY sub.id DESC LIMIT 1) AS submission_id
                FROM tasks t WHERE t.status='in_review' ORDER BY t.project,t.id""").fetchall()
            created = 0
            for task in rows:
                if task['submission_id'] is None:
                    raise WorkplaceError("In-review task has no submission")
                if task_dismissal(db, task['project'], task['id']):
                    continue
                created += self._review_request(db, task, task['submission_id'])
            return {"outstanding": sum(not task_dismissal(db, t['project'], t['id']) for t in rows), "created": created}

    def dismiss_reviews(self, definition, *, apply=False):
        """Dismiss exactly the frozen current submission IDs, atomically."""
        mapping(definition, 'dismissal')
        reason = nonempty(definition.get('reason'), 'reason', 2000)
        items = definition.get('submissions')
        if not isinstance(items, list) or not 1 <= len(items) <= 1000 or type(apply) is not bool:
            raise WorkplaceError('Expected 1-1000 submissions and a boolean apply flag')
        keys = set()
        for item in items:
            mapping(item, 'submission')
            identifier(item.get('project'), 'project'); identifier(item.get('task'), 'task')
            positive(item.get('submission'), 'submission')
            key = (item['project'], item['task'])
            if key in keys:
                raise WorkplaceError('Duplicate task in dismissal scope')
            keys.add(key)
        with self.connection(write=apply) as db:
            exists = bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_dismissals'").fetchone())
            states = []
            for item in items:
                task = self.task(db, item['project'], item['task'])
                latest = db.execute('''SELECT MAX(b.id) FROM submissions b JOIN sessions s ON s.id=b.session
                    WHERE s.project=? AND s.task=?''', (item['project'],item['task'])).fetchone()[0]
                if task['status'] != 'in_review' or latest != item['submission']:
                    raise WorkplaceError('Frozen dismissal scope is stale; no changes made')
                previous = task_dismissal(db, item['project'],item['task']) if exists else None
                if previous and previous['reason'] != reason:
                    raise WorkplaceError('Submission already dismissed for a different reason')
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='supervised_dispatches'").fetchone():
                    live = db.execute("SELECT 1 FROM supervised_dispatches WHERE wakeup_message=? AND status IN ('reserved','launching','running')", ('review-request-'+str(latest),)).fetchone()
                    if live:
                        raise WorkplaceError('A review wakeup has an active dispatch; resolve it first')
                states.append({**item, 'status': 'already_dismissed' if previous else ('dismissed' if apply else 'would_dismiss')})
            if apply:
                db.execute('''CREATE TABLE IF NOT EXISTS review_dismissals (
                    submission INTEGER PRIMARY KEY REFERENCES submissions(id), reason TEXT NOT NULL,
                    dismissed_by TEXT NOT NULL CHECK(dismissed_by='owner'), created_at TEXT NOT NULL)''')
                db.execute("""CREATE TRIGGER IF NOT EXISTS review_dismissals_no_update BEFORE UPDATE ON review_dismissals
                    BEGIN SELECT RAISE(ABORT,'dismissal records are immutable'); END""")
                db.execute("""CREATE TRIGGER IF NOT EXISTS review_dismissals_no_delete BEFORE DELETE ON review_dismissals
                    BEGIN SELECT RAISE(ABORT,'dismissal records are immutable'); END""")
                for item in states:
                    if item['status'] == 'dismissed':
                        db.execute('INSERT INTO review_dismissals VALUES (?,?,?,?)', (item['submission'],reason,'owner',now()))
            return {'dry_run': not apply, 'reason':reason, 'items':states}

    def review_handoffs(self, unacknowledged=False):
        with self.connection() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='messages'").fetchone():
                return []
            condition = "AND d.acknowledged_at IS NULL" if unacknowledged else ""
            if unacknowledged:
                condition += dismissal_exclusion(db, 'm.id')
            return [dict(row) for row in db.execute(f"""SELECT m.id,m.project,m.sender,m.subject,m.created_at,
                d.recipient,d.delivered_at,d.acknowledged_at FROM messages m JOIN message_deliveries d ON d.message=m.id
                WHERE (m.id GLOB 'review-request-[0-9]*' OR m.id GLOB 'review-result-[0-9]*') {condition}
                ORDER BY m.created_at,m.id,d.recipient""")]

    def review_queue(self, reviewer=None):
        with self.connection() as db:
            rows = db.execute("""SELECT t.*, sub.id AS submission_id, sub.created_at AS submitted_at
                FROM tasks t JOIN sessions s ON s.project=t.project AND s.task=t.id
                JOIN submissions sub ON sub.session=s.id WHERE t.status='in_review'
                AND sub.id=(SELECT MAX(s2.id) FROM submissions s2 JOIN sessions x ON x.id=s2.session
                WHERE x.project=t.project AND x.task=t.id) ORDER BY sub.created_at""").fetchall()
            result = []
            for row in rows:
                if task_dismissal(db, row['project'], row['id']):
                    continue
                definition = json.loads(row['definition'])
                reviewers = definition.get('reviewers', ['owner'])
                if reviewer and reviewer != 'owner' and reviewer not in reviewers:
                    continue
                result.append({'project': row['project'], 'task': row['id'], 'owner': row['owner'],
                               'title': definition['title'], 'reviewers': reviewers,
                               'submission': row['submission_id'], 'submitted_at': row['submitted_at']})
            return result

    def submit(self, session_id, evidence, *, artifact_worktree=None):
        nonempty(evidence, "submission evidence")
        with self.connection(write=True) as db:
            supervised = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='supervised_dispatches'").fetchone()
            if supervised and db.execute("SELECT 1 FROM supervised_dispatches WHERE session=? AND status IN ('reserved','launching','running')", (session_id,)).fetchone():
                raise WorkplaceError("Only the supervised runner may submit this session")
            self._submit(db, session_id, evidence)
            if artifact_worktree is not None:
                from .review_auto import bind_host_source
                bind_host_source(self,db,session_id,artifact_worktree)
        return {"session": session_id, "status": "in_review"}

    def _submit(self, db, session_id, evidence):
        nonempty(evidence, "submission evidence")
        session = self.session(db, session_id)
        required_since = self.config.get('learning_handoff_required_since')
        from datetime import datetime
        if required_since and datetime.fromisoformat(session['created_at']) >= datetime.fromisoformat(required_since):
            from .knowledge import metadata
            home = self.employee(db, session['employee'])['home']
            assessment = contained(self.root, f"{home}/knowledge-assessments/{session_id}.md")
            if not assessment.is_file():
                raise WorkplaceError('Record a learning assessment before submitting')
            item = metadata(assessment)
            if (item.get('kind') != 'learning-assessment-v1' or item.get('session') != session_id
                    or item.get('author') != session['employee'] or item.get('outcome') not in ('none','candidate')):
                raise WorkplaceError('Invalid learning assessment')
            if item['outcome'] == 'candidate':
                from .knowledge import Knowledge
                _, candidate, fingerprint = Knowledge(self)._load(home, item.get('proposal'))
                if (fingerprint != item.get('proposal_sha256') or candidate.get('handoff_session') != session_id
                        or candidate.get('author') != session['employee']):
                    raise WorkplaceError('Learning proposal differs from its assessment')
                from .learning_handoff import LearningHandoff
                LearningHandoff(self)._inspect(db, session['project'], candidate.get('reviewer'), session['employee'], item['proposal'])
        cursor = db.execute("INSERT INTO submissions(session,evidence,created_at) VALUES (?,?,?)", (session_id, evidence, now()))
        self._review_request(db, self.task(db, session["project"], session["task"]), cursor.lastrowid)
        db.execute("UPDATE sessions SET status='submitted',ended_at=? WHERE id=?", (now(), session_id))
        db.execute("UPDATE tasks SET status='in_review' WHERE project=? AND id=?", (session["project"], session["task"]))

    def review(self, project, task_id, reviewer, decision, evidence, expected_submission=None, _guard=None):
        nonempty(evidence, "review evidence")
        if decision not in ("accept", "reject"):
            raise WorkplaceError("Review decision must be accept or reject")
        with self.connection(write=True) as db:
            if _guard is not None:
                _guard(db)
            task = self.task(db, project, task_id)
            if task["status"] != "in_review":
                raise WorkplaceError("Only a submitted task may be reviewed")
            if task_dismissal(db, project, task_id):
                raise WorkplaceError('The submitted task was dismissed, not accepted or reviewed')
            definition = json.loads(task["definition"])
            if reviewer == task["owner"] or reviewer not in ["owner", *definition.get("reviewers", ["owner"])]:
                raise WorkplaceError("Reviewer must be independent and authorized")
            if reviewer != "owner":
                self.employee(db, reviewer)
            submission = db.execute("""SELECT sub.id FROM submissions sub JOIN sessions s
                ON s.id=sub.session WHERE s.project=? AND s.task=? ORDER BY sub.id DESC LIMIT 1""", (project, task_id)).fetchone()[0]
            if expected_submission is not None and str(submission) != str(expected_submission):
                raise WorkplaceError("Submission changed since it was inspected; inspect again")
            cursor = db.execute("INSERT INTO reviews(submission,reviewer,decision,evidence,created_at) VALUES (?,?,?,?,?)", (submission, reviewer, decision, evidence, now()))
            from .telemetry import record_review_outcome
            record_review_outcome(db, submission, cursor.lastrowid, decision)
            self._review_notice(db, "result", cursor.lastrowid, project, task_id, reviewer, [task["owner"]],
                f"{project}/{task_id} submission {submission}: {decision}. Inspect task-show for the full review evidence. "
                "Acknowledge this decision; if rejected, address the feedback before resubmitting.")
            status = "completed" if decision == "accept" else "pending"
            db.execute("UPDATE tasks SET status=? WHERE project=? AND id=?", (status, project, task_id))
        return {"project": project, "task": task_id, "status": status}

    def status(self):
        with self.connection() as db:
            tasks = [dict(r) for r in db.execute("SELECT project,id,owner,status FROM tasks ORDER BY project,id")]
            for task in tasks:
                if task['status'] == 'in_review' and task_dismissal(db,task['project'],task['id']):
                    task['status'] = 'dismissed'
            return {"employees": [dict(r) for r in db.execute("SELECT id,home,status,capacity FROM employees ORDER BY id")],
                    "projects": [r[0] for r in db.execute("SELECT id FROM projects ORDER BY id")],
                    "tasks": tasks,
                    "sessions": [dict(r) for r in db.execute("SELECT id,project,task,employee,status FROM sessions ORDER BY rowid")]}
