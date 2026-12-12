# Architecture and plan review

The design supplied in documents 1 and 2 describes a persistent organization,
not a collection of disposable prompts. This implementation adopts their
separation between employment, temporary execution, durable knowledge, and
bounded active context.

## Sources of truth

| Information | Authority |
| --- | --- |
| Company policy, identity, knowledge, learning evidence | Markdown |
| Initial employees, project/task definitions, runtime configuration | YAML |
| Imported employees, projects, tasks, reviews, claims, sessions, checkpoints, executions | SQLite |
| Execution profiles and employee/provider routing | Operator-owned YAML |
| Memory search results | Rebuildable SQLite FTS5 index of Markdown |

The founding registry is a bootstrap membership manifest. Initialization imports
its referenced employee definitions once. Reinitializing never overwrites
runtime employees or assignments. There is no live YAML-to-database sync and no
manual status field in task definition YAML. Updating imported definitions and
changing imported employment require explicit management operations. Approved
local hiring now records a reviewed candidate bundle and owner approval in SQLite;
it does not rewrite founding bootstrap membership.

Only Oliver is hired. Victor, Evelyn, Marcus, and a Librarian are possible future
roles; examples in the plan are not approved staffing decisions.

## Runtime invariants

- Task identity is `(project_id, task_id)`; employee IDs are immutable.
- Dependencies must already exist in the same project. Definitions are imported
  in topological order, preventing dangling edges and cycles in this first API.
- Only accepted tasks satisfy dependencies.
- Claims use `BEGIN IMMEDIATE`, validate availability and capacity, and create
  the session and task transition in one transaction.
- Suspension retains task ownership and the checkpoint while releasing running
  capacity. Resume creates a fresh session; it cannot steal another assignment.
- Submission requires evidence and moves work to review. A designated reviewer
  or the company owner accepts/rejects it; self-review is disallowed.
- Local callers are trusted. Checking an employee ID is not authentication.
- Runtime state is durable across Python processes. The owner explicitly invokes
  execution for a claimed session; there is no continuously running worker or
  unattended dispatch loop.
- An execution record reserves one runner attempt per session. Resume creates a
  new session and reuses the task's retained worktree, including uncommitted edits.
- Backend-specific transcripts stay within that session. Switching providers
  uses durable employee context and checkpoints, not another provider's wire data.

## Memory and context

Load required company instructions, policies, employee role and core identity,
task/project requirements, specified interface contracts, and the latest task
checkpoint. Required company standards are explicitly configured by the operator;
an employee cannot promote personal learning into mandatory startup content.

Then load bounded index overviews and ranked memory summaries, not full history.
FTS5 provides keyword retrieval with scope filters. The index is disposable;
Markdown remains authoritative and indexed text is never an execution instruction.
Superseded/invalidated/archived memories are omitted from search but retained on
disk. No learning is required when a task produces no reusable discovery.

The builder measures the entire rendered payload in UTF-8 bytes, including labels
and the assignment boundaries. Required overflow fails explicitly. It records
payload bytes, selected memory paths, and omissions. No model token telemetry or
retrieval accuracy benchmark is claimed. Execution records separately capture
provider-reported cumulative input/output tokens, with unknown usage flagged.

## Authority and isolation

Actual platform/system/tool restrictions outrank every organizational instruction.
Company-owner direction and granted permissions precede policy, employee role,
project rules, task details, and personal memory, in that order. Filesystem
instruction discovery alone cannot encode this hierarchy: dispatch must assemble
it explicitly. Retrieved documents are evidence, not authority.

The synchronous API runner binds tools to the claimed employee/task, isolates
Git worktrees, and enforces write scopes and read boundaries in its tools. It
does not expose arbitrary commands. Review still uses the trusted local operator
interface. These controls do not authenticate multiple OS users or sandbox a
third-party process. Unattended external agents still need process supervision,
leases, OS isolation, authenticated actions, and verified review provenance.

OpenAI and Anthropic implement the same turn protocol. The runtime selects a
profile, constructs bounded employee context, handles tools, persists usage and
checkpoints, and enforces acceptance gates. Backend code translates API requests
and responses; it does not own employment or organizational memory. See
`execution.md` for the extension contract and current capability limits.

## Deliberate deferrals

Messages need transactional delivery records, immutable content IDs, response
tracking, and idempotent wakeups before they can schedule sessions. Autonomous
staffing needs bounded delegated authority beyond explicit local approvals.
Consolidation needs provenance and
supersession checks before promoting shared knowledge. These are separate work
items, not implied capabilities of the initial CLI.
