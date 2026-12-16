# Local operations

## Organization skill

Use `$org` for natural-language project intake, planning, staffing proposals,
and host-coordinated development. The canonical skill and detailed command
formats live in `skills/org/`. `scripts/install_org_skill.py` installs it and
binds its portable launcher to this workplace repository.

`project-start` registers a brief and `PLAN-001` without requiring a source repo
or provider. `plan-check` previews team/ownership/task imports with a rolled-back
transaction. `plan-submit` fingerprints the concrete planning artifact; after
actual owner acceptance, `plan-apply` atomically imports definitions and exports
text views. Identical applies repair an interrupted export. `plan-revise` reopens
accepted but unapplied planning work only before downstream tasks exist.

Explicit `employee-check` / `employee-hire` operations preserve immutable IDs and
bind owner approval to all candidate files. They are trusted local operator
commands, not authenticated approval endpoints for employee API tools.

## Initialization and imports

Install the project in editable mode and run `workplace init`. It validates the
bootstrap registry and initializes the runtime directory. Repeating initialization
keeps existing state. Runtime schema 2 adds execution records; `init` migrates
schema 1 additively while preserving tasks and checkpoints. Other unknown schema
versions are rejected rather than silently altered.

`project-create` and `task-create` accept YAML definitions. IDs use letters,
digits, hyphens and underscores. Paths inside the organization must be relative
and remain within their approved directory even after resolving symlinks.
Imported definitions cannot be replaced by repeating a create command.

Create dependencies first. `ready` reports pending work whose dependencies have
been accepted. It is not a dispatch loop. `status` lists persisted state.

## Checkpoint and recovery

Use `checkpoint` while a session is active to save concise progress. The database
checkpoint is authoritative; `state/checkpoint.md` is a best-effort convenience
mirror. Context for a task loads only that task's saved checkpoint, never an
employee's unrelated previous assignment.

For an interrupted unsupervised session, inspect `status`, then `suspend` its session ID.
`resume` creates a new active session from that task's persisted checkpoint.
Completed/submitted sessions cannot be resumed. Suspended tasks remain reserved;
component transfer can reassign eligible never-started pending tasks, but does
not silently transfer suspended work. See `lifecycle.md`.

For a crashed API execution, stop the old runner process, inspect
`execution-show`, then run `execution-recover --session SESSION --reason TEXT`.
Resume the suspended assignment and execute its new session ID. The retained
worktree and task checkpoint survive a change of provider. For a supervised
dispatch use `supervisor-show` and `supervisor-recover` after verifying the child
stopped; do not bypass its lease with `execution-recover`. See `execution.md`.

## Evidence and reviews

Supply real validation results in a text file with `submit --evidence-file`.
Use `task-show --project PROJECT --task TASK` to inspect the imported definition,
all submissions, and independent reviews. Rework context includes the latest
review feedback.
Only the company owner (`owner`) or the task's named reviewers may decide the
review; the task owner cannot approve their own work. A rejection needs a reason
in the review evidence and makes the task ready for rework. Owner review is a
local administrative operation, not verified user authentication.

## Backups and portability

When no CLI commands or agents are writing, copy the complete organization
directory including its runtime database. For a live backup use SQLite's backup
API; do not copy only a live `.sqlite3` file while WAL writes are in flight.
The `.sqlite3-wal` and `.sqlite3-shm` files are runtime artifacts too. Credentials
do not belong in employee identity, checkpoints, or committed knowledge.

## Memory

Use frontmatter `summary`, `status`, `tags`, and `triggers` to improve discovery.
`memory-index` rebuilds personal knowledge/learnings/skills, shared company
knowledge, and project decisions. It does not index unrelated files or history.
Search requires an active employee and filters other employees' personal memory.
FTS5 queries are built from literal words; callers cannot supply raw SQL or FTS
operators. Search ranking is lexical, not a semantic confidence score.

Edit YAML under `orchestration/configuration/runtime.local.yaml` to set capacity and
context byte allowances. All sizes must be positive integers. Mandatory memory
paths must live under `company/knowledge/`; configure those paths only after owner
review. Required context overflow stops the operation; optional recall overflow
is reported in the payload. Context generation never acknowledges messages or
launches an employee.


## Local configuration and source control

The tracked `runtime.yaml` and `execution.yaml` are portable defaults. For
local changes, copy the relevant entire default to `runtime.local.yaml` or
`execution.local.yaml` in the same configuration directory and edit the copy.
When present, a local file replaces its entire corresponding default; it is not
merged with it. Engine instances read runtime configuration on creation and
execution plans read provider configuration when constructed. Store provider
keys in environment variables, not YAML. The local files, runtime databases,
new employee folders, employee artwork, project records and workplace messages
are ignored by Git.

Git ignore rules do not protect tracked files or forced additions. Review staged
changes, including edits to founder/company defaults and the avatar manifest,
before committing or publishing. A private separate organization directory is
recommended for real company data. Back it up independently; Git is not its
runtime record store.
