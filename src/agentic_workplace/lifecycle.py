"""Employee lifecycle transitions for the trusted local operator."""
import json
from .engine import encode, now, task_dismissal
from .planning import current_planner, PLANNING_COMPONENT
from .validation import WorkplaceError, identifier, mapping, nonempty, scope_contains, scopes_overlap

DDL = """CREATE TABLE IF NOT EXISTS employee_lifecycle_events (
 id INTEGER PRIMARY KEY, employee TEXT NOT NULL REFERENCES employees(id),
 from_status TEXT NOT NULL, to_status TEXT NOT NULL, reason TEXT NOT NULL,
 approval TEXT, created_at TEXT NOT NULL)"""


class Lifecycle:
    def __init__(self, engine):
        self.engine = engine

    def transition(self, employee, target, reason, approval=None):
        identifier(employee, 'employee')
        nonempty(reason, 'reason', 2000)
        if target not in ('active', 'inactive', 'terminated'):
            raise WorkplaceError('Invalid lifecycle target')
        if target == 'terminated':
            mapping(approval, 'owner approval')
            if approval.get('approved_by') != 'owner' or approval.get('decision') != 'approve' or approval.get('employee') != employee:
                raise WorkplaceError('Termination requires approval for this employee by the owner')
            nonempty(approval.get('evidence'), 'owner approval evidence', 8000)
            if approval.get('credentials_resolved') is not True:
                raise WorkplaceError('Owner must attest that external credentials and access have been resolved')
        elif approval is not None:
            raise WorkplaceError('Approval document is only used for termination')
        with self.engine.connection(write=True) as db:
            row = db.execute('SELECT status FROM employees WHERE id=?', (employee,)).fetchone()
            if not row:
                raise WorkplaceError('Unknown employee')
            old = row['status']
            if old == target:
                return {'employee': employee, 'status': target, 'changed': False}
            if old == 'terminated':
                raise WorkplaceError('Terminated employees cannot be reactivated')
            if target == 'active' and old != 'inactive':
                raise WorkplaceError('Only an inactive employee can be reactivated')
            if target in ('inactive', 'terminated') and current_planner(db) == employee:
                raise WorkplaceError('Hand off the organization planner before changing eligibility')
            if target in ('inactive', 'terminated') and db.execute(
                    "SELECT 1 FROM sessions WHERE employee=? AND status='active'", (employee,)).fetchone():
                raise WorkplaceError('Stop and checkpoint active sessions before changing eligibility')
            if target in ('inactive', 'terminated') and db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_auto_attempts'").fetchone() and db.execute("SELECT 1 FROM review_auto_attempts WHERE reviewer=? AND status='running'",(employee,)).fetchone():
                raise WorkplaceError('Stop active review execution before changing eligibility')
            if target in ('inactive', 'terminated') and db.execute(
                    "SELECT 1 FROM executions e JOIN sessions s ON s.id=e.session "
                    "WHERE s.employee=? AND e.status='running'", (employee,)).fetchone():
                raise WorkplaceError('Stop and recover running executions before changing eligibility')
            if target == 'terminated':
                unfinished = db.execute("SELECT project,id,status FROM tasks WHERE owner=? AND status!='completed'", (employee,)).fetchall()
                if any(task['status'] != 'in_review' or not task_dismissal(db,task['project'],task['id']) for task in unfinished):
                    raise WorkplaceError('Resolve all unfinished assignments before termination')
                for project in db.execute('SELECT id,definition FROM projects'):
                    definition = json.loads(project['definition'])
                    if any(item['owner'] == employee for item in definition['ownership']):
                        raise WorkplaceError(f"Transfer project ownership before termination: {project['id']}")
            db.execute(DDL)
            db.execute('UPDATE employees SET status=? WHERE id=?', (target, employee))
            db.execute('INSERT INTO employee_lifecycle_events(employee,from_status,to_status,reason,approval,created_at) VALUES (?,?,?,?,?,?)',
                       (employee, old, target, reason, encode(approval) if approval else None, now()))
        return {'employee': employee, 'status': target, 'changed': True}

    def transfer_component(self, project, component, old_owner, new_owner, reason):
        """Transfer one component and its never-started pending tasks atomically."""
        for value, label in ((project, 'project'), (component, 'component'),
                             (old_owner, 'old owner'), (new_owner, 'new owner')):
            identifier(value, label)
        nonempty(reason, 'reason', 2000)
        if old_owner == new_owner:
            raise WorkplaceError('Component owners must be different')
        if component == PLANNING_COMPONENT:
            raise WorkplaceError('Use planner-handoff to transfer the reserved planning component')
        with self.engine.connection(write=True) as db:
            self.engine.employee(db, new_owner)
            row = db.execute('SELECT definition FROM projects WHERE id=?', (project,)).fetchone()
            if not row:
                raise WorkplaceError('Unknown project')
            definition = json.loads(row['definition'])
            if new_owner not in definition['team']:
                raise WorkplaceError('New owner must already be on the project team')
            item = next((x for x in definition['ownership'] if x['component'] == component), None)
            if not item or item['owner'] != old_owner:
                raise WorkplaceError('Component is not owned by the specified employee')
            scopes = item['paths']
            transfers = []
            for task in db.execute("SELECT * FROM tasks WHERE project=? AND owner=? AND status!='completed'", (project,old_owner)).fetchall():
                if task['status'] == 'in_review' and task_dismissal(db,project,task['id']):
                    continue  # Retain historical attribution; it is no longer actionable work.
                task_def = json.loads(task['definition'])
                paths = task_def['allowed_write_paths']
                if not any(scopes_overlap(scope, path) for scope in scopes for path in paths):
                    continue
                if task['status'] != 'pending' or not all(any(scope_contains(scope, path) for scope in scopes) for path in paths):
                    raise WorkplaceError('Resolve active, suspended, reviewed or cross-component tasks before transfer')
                if db.execute('SELECT 1 FROM sessions WHERE project=? AND task=?', (project,task['id'])).fetchone():
                    raise WorkplaceError('A task with prior sessions requires explicit resolution before transfer')
                if new_owner in task_def.get('reviewers', []):
                    raise WorkplaceError('New owner cannot be a reviewer for a transferred task')
                transfers.append((task['id'], task_def))
            original = dict(item)
            item['owner'] = new_owner
            self.engine.validate_project(definition)
            db.execute("""CREATE TABLE IF NOT EXISTS ownership_transfers (id INTEGER PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id), component TEXT NOT NULL, old_owner TEXT NOT NULL, new_owner TEXT NOT NULL, reason TEXT NOT NULL, before_definition TEXT NOT NULL, tasks TEXT NOT NULL, created_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS ownership_transfer_tasks (
                transfer INTEGER NOT NULL REFERENCES ownership_transfers(id), task TEXT NOT NULL,
                before_definition TEXT NOT NULL, PRIMARY KEY(transfer,task))""")
            event = db.execute('INSERT INTO ownership_transfers(project,component,old_owner,new_owner,reason,before_definition,tasks,created_at) VALUES (?,?,?,?,?,?,?,?)',
                               (project,component,old_owner,new_owner,reason,encode(original),encode([x[0] for x in transfers]),now())).lastrowid
            db.execute('UPDATE projects SET definition=? WHERE id=?', (encode(definition),project))
            for task_id, task_def in transfers:
                db.execute('INSERT INTO ownership_transfer_tasks(transfer,task,before_definition) VALUES (?,?,?)',
                           (event,task_id,encode(task_def)))
                task_def['owner'] = new_owner
                db.execute('UPDATE tasks SET owner=?,definition=? WHERE project=? AND id=?',
                           (new_owner, encode(task_def), project, task_id))
        return {'project': project, 'component': component, 'old_owner': old_owner,
                'new_owner': new_owner, 'transferred_tasks': [x[0] for x in transfers]}

    def planner_handoff(self, new_planner, reason):
        """Atomically hand off the planner and all reserved project components.

        Completed task/session history stays attributed to the original planner.
        Only never-started pending work may change owner; unresolved prior work
        must first be completed or independently reviewed.
        """
        identifier(new_planner, 'new planner')
        nonempty(reason, 'reason', 2000)
        with self.engine.connection(write=True) as db:
            old = current_planner(db)
            employee = self.engine.employee(db, new_planner)
            if 'plan-projects' not in json.loads(employee['definition']).get('capabilities', []):
                raise WorkplaceError('New planner must have the plan-projects capability')
            if old == new_planner:
                return {'old_planner': old, 'new_planner': new_planner, 'changed': False, 'projects': []}
            updates = []
            projects = db.execute('SELECT id,definition FROM projects ORDER BY id').fetchall()
            for row in projects:
                definition = json.loads(row['definition'])
                component = next((x for x in definition['ownership'] if x['component'] == PLANNING_COMPONENT), None)
                if not component:
                    continue
                if component['owner'] != old:
                    raise WorkplaceError('Existing project has a different planning coordinator')
                task_changes = []
                for task in db.execute("SELECT * FROM tasks WHERE project=? AND owner=?", (row['id'], old)).fetchall():
                    task_def = json.loads(task['definition'])
                    paths = task_def['allowed_write_paths']
                    if not any(scopes_overlap(scope, path) for scope in component['paths'] for path in paths):
                        continue
                    if db.execute("""SELECT 1 FROM sessions s LEFT JOIN executions e ON e.session=s.id
                                     WHERE s.project=? AND s.task=?
                                     AND (s.status='active' OR e.status='running') LIMIT 1""", (row['id'], task['id'])).fetchone():
                        raise WorkplaceError('Stop and recover running planning sessions before handoff')
                    if task['status'] == 'completed':
                        continue
                    if task['status'] == 'in_review' and task_dismissal(db,row['id'],task['id']):
                        continue  # Preserve dismissed planning history under its original owner.
                    if task['status'] != 'pending' or not all(any(scope_contains(scope, path) for scope in component['paths']) for path in paths):
                        raise WorkplaceError('Resolve active, suspended, in-review or cross-component planning work before handoff')
                    if db.execute('SELECT 1 FROM sessions WHERE project=? AND task=?', (row['id'],task['id'])).fetchone():
                        raise WorkplaceError('Resolve planning tasks with prior sessions before handoff')
                    if new_planner in task_def.get('reviewers', []):
                        raise WorkplaceError('New planner cannot review their own transferred task')
                    task_changes.append((task['id'],task_def))
                # An accepted but unapplied plan must be imported first. Its
                # immutable team snapshot may not contain the incoming planner.
                planning = db.execute("SELECT status FROM tasks WHERE project=? AND id='PLAN-001'", (row['id'],)).fetchone()
                applied = db.execute('SELECT 1 FROM metadata WHERE key=?', (f"plan:{row['id']}",)).fetchone()
                if planning and planning['status'] == 'completed' and not applied:
                    raise WorkplaceError('Apply the accepted planning project before handoff')
                component['owner'] = new_planner
                if new_planner not in definition['team']:
                    definition['team'].append(new_planner)
                self.engine.validate_project(definition)
                updates.append((row['id'], definition, task_changes))
            db.execute("""CREATE TABLE IF NOT EXISTS planner_handoffs (
                id INTEGER PRIMARY KEY, old_planner TEXT NOT NULL, new_planner TEXT NOT NULL,
                reason TEXT NOT NULL, projects TEXT NOT NULL, created_at TEXT NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS planner_handoff_tasks (
                handoff INTEGER NOT NULL REFERENCES planner_handoffs(id), project TEXT NOT NULL,
                task TEXT NOT NULL, before_definition TEXT NOT NULL,
                PRIMARY KEY(handoff,project,task))""")
            names = [project for project, _, _ in updates]
            event = db.execute('INSERT INTO planner_handoffs(old_planner,new_planner,reason,projects,created_at) VALUES (?,?,?,?,?)',
                               (old,new_planner,reason,encode(names),now())).lastrowid
            for project, definition, tasks in updates:
                db.execute('UPDATE projects SET definition=? WHERE id=?', (encode(definition),project))
                for task_id, task_def in tasks:
                    db.execute('INSERT INTO planner_handoff_tasks(handoff,project,task,before_definition) VALUES (?,?,?,?)',
                               (event,project,task_id,encode(task_def)))
                    task_def['owner'] = new_planner
                    db.execute('UPDATE tasks SET owner=?,definition=? WHERE project=? AND id=?',
                               (new_planner, encode(task_def), project, task_id))
            db.execute("INSERT INTO metadata(key,value) VALUES ('planner:current',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (new_planner,))
        # Exports are rebuildable views and cannot be committed atomically with
        # SQLite. Record any failures and allow an explicit project-sync retry.
        warnings = []
        for project in names:
            try:
                self.engine.sync_project_exports(project)
            except (OSError, WorkplaceError) as exc:
                warnings.append({'project': project, 'error': str(exc)})
        return {'old_planner': old, 'new_planner': new_planner, 'changed': True,
                'projects': names, 'export_warnings': warnings}

    def planner(self):
        with self.engine.connection() as db:
            return {'planner': current_planner(db)}
