"""Project intake and review-bound plan import for the organization skill."""

import hashlib
import json

import yaml

from .engine import encode, now, write_missing_atomic
from .validation import WorkplaceError, contained, identifier, mapping, nonempty, read_yaml, strings

DEFAULT_PLANNER = "emp-0001"
PLAN_TASK = "PLAN-001"
PLANNING_COMPONENT = "organization-planning"


def current_planner(db):
    row = db.execute("SELECT value FROM metadata WHERE key='planner:current'").fetchone()
    return identifier(row[0] if row else DEFAULT_PLANNER, "planner")


def planner_ownership(planner):
    return {"component": PLANNING_COMPONENT, "owner": planner, "paths": ["planning/**"]}


def digest(value):
    encode(value)
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


class Planning:
    def __init__(self, engine):
        self.engine = engine

    def directory(self, project):
        identifier(project, "project")
        return contained(contained(self.engine.root, "projects"), project)

    def start(self, brief):
        mapping(brief, "project brief")
        project = identifier(brief.get("id"), "project id")
        nonempty(brief.get("name"), "project name")
        nonempty(brief.get("objective"), "project objective", 6000)
        strings(brief.get("acceptance_criteria"), "acceptance_criteria", required=True)
        strings(brief.get("constraints", []), "constraints")
        strings(brief.get("requirements", []), "requirements")
        if brief.get("source_repository") is not None:
            nonempty(brief["source_repository"], "source_repository")
        # Project creation and coordinator selection share one write transaction
        # with handoff, so a new intake cannot be stranded on the old planner.
        with self.engine.connection(write=True) as db:
            planner = current_planner(db)
            self.engine.employee(db, planner)
            definition = {"schema_version": 1, "id": project, "name": brief["name"],
                          "objective": brief["objective"], "source_repository": brief.get("source_repository"),
                          "acceptance_criteria": brief["acceptance_criteria"], "team": [planner],
                          "ownership": [planner_ownership(planner)], "intake": brief, "intake_sha256": digest(brief)}
            record = db.execute("SELECT definition FROM projects WHERE id=?", (project,)).fetchone()
            if record and json.loads(record[0]).get("intake_sha256") != definition["intake_sha256"]:
                raise WorkplaceError("Project already exists with a different brief; resume it or choose a new ID")
            if not record:
                self.engine.create_project(definition, _db=db, _write_files=False)
            else:
                existing = json.loads(record[0])
                item = next((x for x in existing['ownership'] if x['component'] == PLANNING_COMPONENT), None)
                if not item:
                    raise WorkplaceError("Existing intake has no planning owner")
                planner = item['owner']
            task = {"schema_version": 1, "id": PLAN_TASK, "project": project,
                    "title": f"Plan {brief['name']}: requirements, ownership, staffing and task graph",
                    "owner": planner, "workspace_kind": "organization-project", "dependencies": [],
                    "contracts": [], "allowed_write_paths": ["planning/**"],
                    "deliverables": ["planning/plan.yaml"], "reviewers": ["owner"],
                    "acceptance_criteria": ["Requirements and roadmap reflect the owner's brief.",
                        "Workstreams have owners, contracts, dependencies and observable acceptance criteria.",
                        "Staffing gaps and alternatives are explicit; no unapproved hires are assumed."],
                    "tags": ["project-intake", "planning", "ownership", "staffing"]}
            exists = db.execute("SELECT 1 FROM tasks WHERE project=? AND id=?", (project, PLAN_TASK)).fetchone()
            if not exists:
                self.engine.create_task(task, _db=db, _write_snapshot=False)
        directory = self.directory(project)
        # Export only after the intake transaction commits. A failed transaction
        # must never leave snapshots that can strand a later planner handoff.
        # Serialize export with handoff and use the current database snapshot.
        with self.engine.connection(write=True) as db:
            current_definition = json.loads(db.execute(
                "SELECT definition FROM projects WHERE id=?", (project,)).fetchone()[0])
            current_task_definition = json.loads(db.execute(
                "SELECT definition FROM tasks WHERE project=? AND id=?", (project, PLAN_TASK)).fetchone()[0])
            self.engine.materialize_project(current_definition)
            task_file = contained(directory, "tasks/PLAN-001.yaml")
            write_missing_atomic(task_file, yaml.safe_dump(current_task_definition, sort_keys=False))
        contained(directory, "planning").mkdir(exist_ok=True)
        brief_file = contained(directory, "brief.yaml")
        write_missing_atomic(brief_file, yaml.safe_dump(brief, sort_keys=False))
        # Return ownership and task from the same snapshot if a handoff races
        # with intake. A later handoff can still make a claim fail safely.
        with self.engine.connection() as db:
            current_task = self.engine.task(db, project, PLAN_TASK)
            current_definition = json.loads(db.execute(
                "SELECT definition FROM projects WHERE id=?", (project,)).fetchone()[0])
            coordinator = next(x['owner'] for x in current_definition['ownership'] if x['component'] == PLANNING_COMPONENT)
            planning_status, planning_owner = current_task['status'], current_task['owner']
        return {"project": project, "directory": str(directory), "planning_task": PLAN_TASK,
                "planning_status": planning_status, "planning_owner": planning_owner,
                "coordinator": coordinator,
                "plan_path": str(contained(directory, "planning/plan.yaml"))}

    def _prepare(self, project):
        directory = self.directory(project)
        plan = read_yaml(contained(directory, "planning/plan.yaml"))
        if plan.get("schema_version") != 1 or plan.get("project") != project:
            raise WorkplaceError("Plan must use schema_version 1 and match its project")
        for field in ("requirements", "roadmap"):
            nonempty(plan.get(field), field, 16000)
        team = strings(plan.get("team"), "team", required=True)
        tasks = plan.get("tasks")
        if not isinstance(tasks, list) or not tasks:
            raise WorkplaceError("Plan needs at least one executable task")
        proposed = {}
        for task in tasks:
            mapping(task, "planned task")
            task_id = identifier(task.get("id"), "task id")
            if task_id == PLAN_TASK or task_id in proposed or task.get("project") != project:
                raise WorkplaceError("Planned tasks must have unique IDs, match the project, and preserve PLAN-001")
            # The planning dependency stays visible in the draft the owner reviews.
            if PLAN_TASK not in strings(task.get("dependencies", []), "dependencies"):
                raise WorkplaceError("Each imported task must depend on PLAN-001")
            proposed[task_id] = task
        ordered, remaining = [], dict(proposed)
        while remaining:
            ready = [key for key, task in remaining.items()
                     if all(dep == PLAN_TASK or dep in {t['id'] for t in ordered} for dep in task.get("dependencies", []))]
            if not ready:
                raise WorkplaceError("Plan task graph has a cycle or an unknown dependency")
            for key in sorted(ready):
                ordered.append(remaining.pop(key))
        contracts = mapping(plan.get("contracts", {}), "contracts")
        for path, content in contracts.items():
            target = contained(contained(directory, "contracts"), path)
            nonempty(content, "contract content", 16000)
            if target.exists() and target.read_text(encoding="utf-8") != content:
                raise WorkplaceError("Existing contract differs; introduce a new version instead of replacing it")
        proposals = plan.get("staffing_proposals", [])
        if not isinstance(proposals, list):
            raise WorkplaceError("staffing_proposals must be a list")
        for proposal in proposals:
            mapping(proposal, "staffing proposal")
            nonempty(proposal.get("role"), "proposed role")
            nonempty(proposal.get("justification"), "staffing justification")
        with self.engine.connection() as db:
            row = db.execute("SELECT definition FROM projects WHERE id=?", (project,)).fetchone()
            if not row:
                raise WorkplaceError("Project must be started before planning")
            definition = json.loads(row[0])
        ownership = plan.get("ownership")
        if not isinstance(ownership, list):
            raise WorkplaceError("Plan ownership must be a list")
        if any(item.get("component") == PLANNING_COMPONENT for item in ownership if isinstance(item, dict)):
            raise WorkplaceError("Planning ownership is reserved and added by the runtime")
        reserved = next((item for item in definition["ownership"] if item["component"] == PLANNING_COMPONENT), None)
        if reserved is None:
            raise WorkplaceError("Project has no planning owner")
        coordinator = reserved["owner"]
        # An accepted plan remains immutable when its coordinator is replaced.
        # For a draft, require the coordinator in the owner-reviewed team.
        with self.engine.connection() as db:
            applied = db.execute("SELECT 1 FROM metadata WHERE key=?", (f"plan:{project}",)).fetchone()
        if not applied and coordinator not in team:
            raise WorkplaceError("The project plan must retain its coordinator")
        effective_team = list(team)
        if coordinator not in effective_team:
            effective_team.append(coordinator)
        definition.update(team=effective_team, ownership=[reserved, *ownership])
        self.engine.validate_project(definition)
        return plan, definition, ordered, contracts

    def check(self, project, *, apply=False):
        plan, definition, tasks, contracts = self._prepare(project)
        plan_digest = digest(plan)
        with self.engine.connection(write=True) as db:
            latest = json.loads(db.execute("SELECT definition FROM projects WHERE id=?", (project,)).fetchone()[0])
            actual = next((x for x in latest['ownership'] if x['component'] == PLANNING_COMPONENT), None)
            expected = next((x for x in definition['ownership'] if x['component'] == PLANNING_COMPONENT), None)
            if actual != expected:
                raise WorkplaceError("Project planning coordinator changed; retry plan operation")
            applied = db.execute("SELECT value FROM metadata WHERE key=?", (f"plan:{project}",)).fetchone()
            if applied:
                if json.loads(applied[0])["sha256"] != plan_digest:
                    raise WorkplaceError("A different plan is already applied; task re-planning needs an explicit revision workflow")
                already_applied = True
            else:
                already_applied = False
                if apply:
                    planning = self.engine.task(db, project, PLAN_TASK)
                    evidence = db.execute("""SELECT sub.evidence FROM submissions sub JOIN sessions s ON s.id=sub.session
                        WHERE s.project=? AND s.task=? ORDER BY sub.id DESC LIMIT 1""", (project, PLAN_TASK)).fetchone()
                    try:
                        approved_digest = json.loads(evidence[0])["plan_sha256"] if evidence else None
                    except (ValueError, KeyError, TypeError):
                        approved_digest = None
                    if planning["status"] != "completed" or approved_digest != plan_digest:
                        raise WorkplaceError("Submit this exact plan with plan-submit and obtain owner acceptance before plan-apply")
                for employee in definition["team"]:
                    self.engine.employee(db, employee)
                db.execute("SAVEPOINT plan_preview")
                db.execute("UPDATE projects SET definition=? WHERE id=?", (encode(definition), project))
                for task in tasks:
                    self.engine.create_task(task, _db=db, _write_snapshot=False, _available_contracts=contracts)
                if apply:
                    db.execute("INSERT INTO metadata VALUES (?,?)", (f"plan:{project}", encode({"sha256": plan_digest, "task_ids": [t['id'] for t in tasks]})))
                else:
                    db.execute("ROLLBACK TO plan_preview")
                db.execute("RELEASE plan_preview")
        result = {"project": project, "plan_sha256": plan_digest, "tasks": [t["id"] for t in tasks],
                  "status": "applied" if apply or already_applied else "valid_draft",
                  "staffing_proposals": plan.get("staffing_proposals", [])}
        if apply:
            # Runtime state commits atomically. Text views are reproducible;
            # repeating the same plan-apply repairs an interrupted export.
            directory = self.directory(project)
            # An applied plan may have later additive ownership extensions.
            # Never export the old plan definition over the authoritative view.
            definition = self.engine.project_definition(project)
            exports = {"project.yaml": yaml.safe_dump(definition, sort_keys=False),
                       "team.yaml": yaml.safe_dump({"employees": definition["team"]}, sort_keys=False),
                       "ownership.yaml": yaml.safe_dump({"ownership": definition["ownership"]}, sort_keys=False),
                       "requirements.md": plan["requirements"], "roadmap.md": plan["roadmap"]}
            # An approved plan is immutable, but later ownership transfers can
            # update the runtime definition of a never-started task. Export the
            # current SQLite definitions instead of reviving an obsolete owner.
            with self.engine.connection() as db:
                current_tasks = {row["id"]: json.loads(row["definition"]) for row in db.execute(
                    "SELECT id,definition FROM tasks WHERE project=?", (project,))}
            exports.update({f"tasks/{task['id']}.yaml": yaml.safe_dump(current_tasks[task['id']], sort_keys=False)
                            for task in tasks})
            exports.update({f"contracts/{path}": text for path, text in contracts.items()})
            for path, content in exports.items():
                target = contained(directory, path)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
        return result

    def submit(self, project, session_id):
        result = self.check(project)
        with self.engine.connection() as db:
            session = self.engine.session(db, session_id)
            definition = json.loads(db.execute("SELECT definition FROM projects WHERE id=?", (project,)).fetchone()[0])
            coordinator = next(x['owner'] for x in definition['ownership'] if x['component'] == PLANNING_COMPONENT)
            if session["project"] != project or session["task"] != PLAN_TASK or session["employee"] != coordinator:
                raise WorkplaceError("Only this project's active planning session may submit its plan")
        return self.engine.submit(session_id, encode({"kind": "project-plan", "plan_sha256": result["plan_sha256"],
            "tasks": result["tasks"], "validation": "Definitions, ownership, dependencies and existing staff checked; implementation not executed"}))

    def revise(self, project, reason):
        nonempty(reason, "owner revision request", 2000)
        with self.engine.connection(write=True) as db:
            if db.execute("SELECT 1 FROM metadata WHERE key=?", (f"plan:{project}",)).fetchone():
                raise WorkplaceError("An applied plan cannot be reopened with plan-revise")
            task = self.engine.task(db, project, PLAN_TASK)
            if task["status"] != "completed" or db.execute("SELECT 1 FROM tasks WHERE project=? AND id!=?", (project, PLAN_TASK)).fetchone():
                raise WorkplaceError("Only accepted, unapplied planning work with no downstream tasks can be reopened")
            db.execute("UPDATE tasks SET status='pending' WHERE project=? AND id=?", (project, PLAN_TASK))
            db.execute("INSERT INTO metadata VALUES (?,?)", (f"plan-revision:{project}:{now()}", encode({"reason": reason, "requested_by": "owner"})))
        return {"project": project, "task": PLAN_TASK, "status": "pending"}
