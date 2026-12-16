# Employee lifecycle and ownership handoff

This is a trusted local operator interface. Employee IDs and approval YAML are
local records, not OS authentication, cryptographic proof, or a security sandbox.
SQLite is authoritative for employment status and transition history; employee
identity and knowledge files are preserved in place as the historical archive.
These operations do not hire, erase history, or launch/stop an employee process.

## Inactivate and reactivate

```powershell
workplace employee-status-change --employee emp-8002 --status inactive --reason "Owner-directed leave"
workplace employee-status-change --employee emp-8002 --status active --reason "Return from leave"
```

An active session or an execution record still marked `running` blocks
inactivation and termination. Stop any actual process, checkpoint and suspend or
submit work, and use the documented execution recovery process if its record is
orphaned. Inactive employees cannot claim or resume work and their pending tasks
are omitted from `ready`; suspended checkpoints remain intact. Reactivation
returns the same immutable employee ID to active status. Repeating a transition
to the current state does not append duplicate events. Terminated employees
cannot be reactivated through this operation.

## Transfer a component

```powershell
workplace component-transfer --project PROJECT --component COMPONENT --old-owner OLD --new-owner NEW --reason "Owner-directed handoff"
```

The new owner must already be an active member of that project. The transfer is a
single SQLite transaction that moves the component and any wholly contained,
never-started pending tasks to the new owner; it retains a separate audit record
with the old owner, task IDs and each transferred task's prior definition. It
rejects tasks that are active, suspended,
under review, span components, name the new owner as a reviewer, or have any
prior sessions. These must be explicitly resolved before transfer so checkpoints,
reviews, and attribution cannot silently move between employees. Accepted and
completed tasks retain their original owner and evidence. SQLite stores the
current definitions; the accepted plan remains immutable historical evidence.
For an applied plan, re-running `plan-apply` refreshes project and planned-task
exports from current SQLite ownership. Exported YAML can lag a committed transfer
until refreshed, and neither YAML nor this feature is an authentication boundary.
The reserved `organization-planning` component is transferred through the
organization-wide planner handoff described below, not `component-transfer`.

## Terminate

Only the owner can approve termination. First stop/recover any execution, resolve
all unfinished assignments and component ownership, preserve identity/knowledge,
and resolve external credentials and access. The runtime cannot verify or revoke
external provider keys or OS permissions. The owner must actually perform those
actions; the following field is an explicit local attestation, not evidence of an
automated revocation:

```yaml
employee: emp-8002
approved_by: owner
decision: approve
evidence: "Owner approval and supporting record"
credentials_resolved: true
```

```powershell
workplace employee-status-change --employee emp-8002 --status terminated --reason "Owner-approved departure" --approval-file approval.yaml
```

The operation rejects missing or mismatched owner approval, missing credential
attestation, running work, unfinished assigned tasks, and any remaining component
ownership. It records the approval and reason in SQLite and preserves the employee
home, identifier, task history, reviews, messages, and memories. Termination is
not a process kill, remote credential revocation, automatic reassignment, or
physical data deletion. A change request that cannot meet these preconditions
must be resolved by the operator; no identity or checkpoint is silently discarded.

## Hand off the organization planner

```powershell
workplace planner-show
workplace planner-handoff --employee NEW_PLANNER --reason "Owner-directed handoff"
```

The operator must select an existing active employee whose imported capabilities
include `plan-projects`; this operation does not hire or change an identity.
The configured planner and reserved `organization-planning` ownership in all
projects change in a single SQLite transaction. Never-started pending planning
tasks move to the successor, with each prior task definition recorded in the
same SQLite transaction; completed task owners, submissions, reviews and
accepted plan files retain their original authorship. New intake uses the
configured planner. `project-start` reports both `coordinator` and the actual
`planning_owner`; use the latter to claim a pending planning task.

A handoff rejects active or running planning sessions, suspended or in-review
planning work, previously worked pending tasks, self-review conflicts and an
accepted but unapplied plan. Resolve that work and apply accepted plans first.
The current planner cannot be inactivated or terminated before the handoff.
Other owned components and unfinished tasks still require separate resolution.
A handoff persists before writing rebuildable project/task YAML snapshots; if
`export_warnings` are returned, run `workplace project-sync --project PROJECT`
to regenerate them from SQLite. Repeating `plan-apply` preserves the original
accepted plan fingerprint and exports current runtime owners.

The `$org` skill uses `planner-show` to identify the current coordinator and checks the planning task owner before claiming work. Update the installed skill after changing its source and verify the installation before a handoff.
