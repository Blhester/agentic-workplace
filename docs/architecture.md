# Architecture and plan review

The design supplied in documents 1 and 2 describes a persistent organization,
not a collection of disposable prompts. This implementation adopts their
separation between employment, temporary execution, durable knowledge, and
bounded active context.

Project intake commits the SQLite project and planning task before creating
their initial filesystem documents. Retrying an intake repairs missing initial
documents without replacing existing ones. A conflicting `project.yaml` from an
older failed intake cannot be distinguished safely from a user-authored file;
inspect and resolve it manually rather than automatically overwriting it.
Initial documents are staged in the same directory and published by an exclusive
hard link only after the full file is written. The filesystem must support hard
links; an interrupted write can leave a harmless hidden temporary file. This is
not a guarantee of directory durability under power loss.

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

The founding bootstrap contains Oliver only; additional employees require owner approval. The runtime registry is authoritative; `workplace status` shows current state.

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
- Runtime state is durable across Python processes. Supervised execution and the
  bounded response dispatcher require explicit operator invocation; the
  dispatcher is not an always-on service and requires explicit operator activation.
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
general retrieval accuracy claim is made. Six fixed lexical recall and isolation
cases provide narrow evidence, including an attributed accepted QA finding; see
`knowledge-development.md`. Execution records separately capture
provider-reported cumulative input/output tokens, with unknown usage flagged.

## Authority and isolation

Actual platform/system/tool restrictions outrank every organizational instruction.
Company-owner direction and granted permissions precede policy, employee role,
project rules, task details, and personal memory, in that order. Filesystem
instruction discovery alone cannot encode this hierarchy: dispatch must assemble
it explicitly. Retrieved documents are evidence, not authority.

The synchronous API runner binds tools to the claimed employee/task, isolates
Git worktrees, and enforces write scopes and read boundaries in its tools. It
does not expose arbitrary commands. An active agent session can record a designated independent review in its own project using scoped review tools; the trusted local operator interface remains available. Agent review decisions bind to the inspected submission ID. These controls do not authenticate multiple OS users or sandbox a
third-party process. Supervision and leases are implemented, but OS isolation,
authenticated actions, and authenticated review provenance are not.

OpenAI and Anthropic implement the same turn protocol. The runtime selects a
profile, constructs bounded employee context, handles tools, persists usage and
checkpoints, and enforces acceptance gates. Backend code translates API requests
and responses; it does not own employment or organizational memory. See
`execution.md` for the extension contract and current capability limits.

## Deliberate deferrals

Durable local messages, explicit receipts, supervised wakeup dispatch, and
reviewed knowledge promotion are implemented. Autonomous staffing still needs
delegated authority beyond explicit local approvals; authentication, OS
sandboxing and a hard dollar cap remain unimplemented.

## Additive project ownership changes

For an intake-created project, apply the accepted plan before extending it; this
prevents the first plan import from overwriting a prior extension.
`project-extend` adds registered active employees and new nonoverlapping ownership
components under one SQLite write transaction, retaining the original plan,
tasks and reviews. Each actual change records its request, reason and timestamp
in SQLite. Repeating an identical extension is a no-op; changing or removing an
existing component is deliberately unsupported. Concurrent additions serialize
and validate against the latest definition. `project-show` reads the current
authoritative definition. Project YAML and team/ownership exports are snapshots
and may remain stale after an extension; rerun the same `plan-apply` for a
plan-created project to refresh them. Runtime operations always use SQLite.
This trusted local operation does not authenticate the person invoking it.

## Employee lifecycle state

Employee eligibility changes and component transfers use SQLite write transactions
and retain transition/transfer evidence. Inactivation requires no active session
or running execution record; pending work becomes ineligible and suspended work
is retained. Termination requires a locally recorded owner approval and explicit
external-credential attestation, no unfinished tasks and no remaining component
ownership. The runtime does not authenticate that record, kill processes, or
revoke external credentials. Component transfer retains task/session evidence and
only reassigns never-started pending work that lies wholly within one component.
Plan re-export uses current SQLite task definitions while the original accepted
plan remains evidence. The configured planner defaults to the founding employee
and can be handed off atomically to another active planning-capable employee;
completed planning history remains attributed to its original owner. Unresolved
planning work and running execution records block an unsafe handoff. New intake
serializes with the handoff and selects the current planner. Project YAML exports
are rebuildable with `project-sync` and are replaced atomically per file. If a
handoff stops after its database commit, an export can remain a complete older
view; run `project-sync` to regenerate it from SQLite. The reviewed org skill follows the
configured planner and was upgraded in the local installation; this does not
itself perform a planner handoff.

## Supervised dispatch

An explicit scheduler can atomically reserve a ready task and optionally bind it
to one pending message wakeup. A foreground supervisor launches a child runner,
records its PID and durable fenced lease, and preserves the assignment on
failure. Lease expiry alone never establishes that a process stopped. Recovery
requires a recorded PID to be verified dead; an ambiguous launch without a PID
fails closed. Direct and resumed work cannot overlap a supervised process that
may still be running. An optional foreground response dispatcher can run for a
bounded, operator-selected window. It does not authenticate callers or provide
process-tree isolation or an OS sandbox. See `execution.md`.

## Review handoffs

Submission atomically records a durable local request for each designated reviewer; a review decision atomically records a result notice for the task owner. Requests, decisions, and message receipt/acknowledgement are distinct. `review-queue` exposes pending decisions, `review-handoffs --unacknowledged` exposes notices awaiting acknowledgement, and `review-reconcile` idempotently backfills requests for current historical submissions. A reviewer must inspect the current submission and independently verify its evidence; a rejected submission returns to pending. A request can become stale when another authorized reviewer decides first, so the current task status and submission must be checked. Agent review decisions require the inspected submission ID. These records do not launch a process: the bounded dispatcher still requires explicit configuration, and a reviewer needs an active project assignment or a host-led review. Local reviewer IDs remain trusted, not authenticated.
