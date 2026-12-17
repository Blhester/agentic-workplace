# Organization operations

Run commands through `python <skill>/scripts/org.py ...`. Paths below refer to
the organization resolved by that helper, not the host chat's current directory.
Inspect the returned absolute paths; never construct sensitive state with raw SQL.

## Intake and planning

Write the user's brief to `<organization>/workplace/proposals/<project>-brief.yaml`:

```yaml
id: habit-tracker
name: Habit tracker
objective: Build a local habit tracker with a weekly progress view.
source_repository: null
requirements:
  - Track habits and daily completion.
constraints:
  - Keep user data local.
acceptance_criteria:
  - A user can create a habit and record daily completion.
  - Weekly progress survives an application restart.
```

This is an illustrative brief; use the user's actual scope. Source repository
may remain unset during planning. Resolve an explicitly selected product repo
to its local absolute path before starting development.

```text
planner-show
project-start --file ABSOLUTE_BRIEF_PATH
task-show --project PROJECT --task PLAN-001
claim --project PROJECT --task PLAN-001 --employee PENDING_TASK_OWNER
context --session SESSION
```

The planning workspace is `<organization>/projects/PROJECT`, with allowed writes
under `planning/`. It is not a source worktree. `project-start` is recoverable:
the same brief/ID reuses the same project/task; a different brief under that ID
is rejected. Read `planning_owner` from the start result and use `task-show` to
confirm the current pending owner before claiming; it can change during an
operator-managed handoff. `coordinator` identifies current project coordination,
not necessarily the owner of an already completed historical planning task. If
a claim races a handoff, inspect the task and retry with its current owner.
Inspect `status` to reuse an active session or `resume` a suspended session.
Never claim an in-review or completed task or steal an assignment.

Write the resulting plan to the returned `planning/plan.yaml` path:

```yaml
schema_version: 1
project: habit-tracker
requirements: |
  # Requirements
  State the agreed behavior, acceptance criteria, constraints and open questions.
roadmap: |
  # Roadmap
  Describe milestones, integration and validation, including any staffing gaps.
team: [PLANNER_ID]
ownership:
  - component: discovery
    owner: PLANNER_ID
    paths: [docs/discovery/**]
contracts: {}
staffing_proposals: []
tasks:
  - schema_version: 1
    id: TASK-001
    project: habit-tracker
    title: Document the data model and acceptance examples
    owner: PLANNER_ID
    dependencies: [PLAN-001]
    contracts: []
    allowed_write_paths: [docs/discovery/**]
    deliverables: [docs/discovery/data-model.md]
    acceptance_criteria:
      - Persistence and restart behavior have concrete examples.
    reviewers: [owner]
    tags: [design, persistence]
```

Choose actual work and existing staff; do not copy this example as a completed
plan; substitute the actual registered coordinator for `PLANNER_ID`.
`ownership` describes source-repository paths. The runtime separately retains
the project's configured planner's `planning/**` coordination ownership. Each task must depend on
`PLAN-001`; additional dependencies may reference other tasks in the plan. Input
order is arbitrary; the importer validates and orders the DAG. Use concrete
worktree-relative deliverables. Every task needs an independent reviewer.

`contracts` maps versioned Markdown paths to text, for example
`equipment-v1.md: | ...`. Task contract references use those same paths.
Existing different contract contents must use a new version/path. A staffing
proposal is `{role: Software Engineer, justification: ...}`; include alternatives,
recurring demand, initial work, and cost considerations as useful additional
fields. Unapproved people must not appear in runtime team/task ownership. Scope
the initial executable tasks to current staff, or obtain the staffing approval
and hire before finalizing the plan.

```text
plan-check --project PROJECT
plan-submit --project PROJECT --session SESSION
```

Show the saved plan to the owner. If they accept it, save their actual acceptance
as review evidence and run:

```text
review --project PROJECT --task PLAN-001 --reviewer owner --decision accept --evidence-file ACTUAL_OWNER_REVIEW
plan-apply --project PROJECT
ready
```

`plan-submit` binds submission to the plan fingerprint. `plan-apply` requires
acceptance of that exact submission, then atomically imports team, ownership,
and tasks into SQLite. Repeating the identical apply repairs exported views
without duplicating tasks. A changed accepted plan is rejected. If the owner asks
to revise an accepted plan before applying it, use
`plan-revise --project PROJECT --reason OWNER_REQUEST`, claim a new planning
session, revise, and submit again. An already applied plan cannot be reopened
through this command. For rejected
work, record the owner's rejection, claim a new planning session, revise, and
resubmit. Do not fabricate a review because a definition check passed.

## Approved hiring

Read `<organization>/company/policies/hiring.md`. Evaluate current capacity,
cross-training, and temporary assistance before proposing a permanent position.
Prepare a request and a complete employee candidate home at
`workplace/hiring-requests/REQUEST/candidate/`, using `templates/employee/`.
Fill employee metadata, role-specific `AGENTS.md`, bounded `identity/CORE.md`,
and the three personal indexes. Do not invent experience or acquired skills.
Use a new immutable ID and show role, responsibilities, permissions, and why
the position is justified.

```text
employee-check --candidate ABSOLUTE_CANDIDATE_EMPLOYEE_YAML
```

After explicit owner approval, write the approval YAML with `approved_by: owner`,
`decision: approve`, the returned `candidate_sha256`, and `evidence` recording
the actual approval. This is a trusted local approval record, not authentication
or a cryptographic signature from the user. Do not grant yourself approval.

```text
employee-hire --candidate ABSOLUTE_CANDIDATE_EMPLOYEE_YAML --approval-file ACTUAL_APPROVAL_YAML
```

The fingerprint covers all candidate files; changing a candidate invalidates
approval. Employee IDs cannot be reused. Hiring records membership in SQLite
and preserves the approval; the founding bootstrap manifest is not edited.

## Development and recovery

Use `task-show --project PROJECT --task TASK`, `claim`, and `context` before
implementation. For an API employee, select a configured profile and invoke
`execute --session SESSION --repository LOCAL_SOURCE_REPOSITORY` as described
in the bound repository's `docs/execution.md`.

For host development, use a Git worktree and record its absolute path in the
checkpoint. If no worktree exists, create a task-specific branch/worktree from
the chosen committed source state with the available Git tools. Preserve any
existing source changes. Inspect source `AGENTS.md` instructions inside it and
work within `allowed_write_paths`. Use suitable host skills/tools and run real
validation; API employees do not automatically inherit host skills or tools.

```text
checkpoint --session SESSION --file CHECKPOINT
submit --session SESSION --evidence-file VALIDATION_EVIDENCE
task-show --project PROJECT --task TASK
```

Use an independent reviewer when available. The owner may accept a task using
`review` with their actual review evidence. Self-evaluation by the task's employee
is not independent acceptance. Accepted dependencies release subsequent tasks.
For a committed host source worktree, append `--artifact-worktree ABSOLUTE_PATH`
to `submit` so the runtime can bind each declared deliverable to the exact Git
commit for review. A dirty, untracked or unavailable deliverable refuses the
bound submission without changing task status. Existing unbound submissions need
manual review; do not invent a source path from free-form evidence. See
`docs/automatic-task-review.md` for the separate opt-in review service.

If unfinished, checkpoint then `suspend --session SESSION`. Resume the latest
suspended ID and use its returned new ID. `status` and `task-show` provide progress.
Recovery of a crashed API process uses `execution-show` and `execution-recover`
only after the old process has stopped. Never resume two runners against the
same task worktree.

## Performance telemetry

Telemetry commands are additive and optional for existing workflows; existing
commands and arguments are unchanged. Each takes a UTF-8 YAML or JSON file.
Reports are accepted only for the session's own employee.

Before starting work on a claimed or resumed session (after `context`):

```text
session-predict --session SESSION --file PREDICTION_YAML
```

```yaml
predicted_tokens: 60000        # predict-tokens: positive integer, whole session
predicted_seconds: 2700        # predict-duration: positive integer seconds
```

Predictions are immutable. One recorded after a checkpoint or submission for
the session is flagged `late`, which makes that session's score incomplete.

Three-file-read guardrail: after three file reads during investigation, run
`session-predict` and proceed, or record in `checkpoint --session SESSION
--file CHECKPOINT` why each further read is needed. The runtime cannot see
host file reads; reviewers verify compliance from checkpoints and evidence.

Optional host and usage reports:

```text
session-host-report --session SESSION --file HOST_YAML
session-usage-report --session SESSION --file USAGE_YAML
session-outcome-report --session SESSION --file OUTCOME_YAML
```

```yaml
# HOST_YAML
host_family: grok-bot          # codex | grok-bot | api-runner | other
host_label: desktop-chat       # optional, <= 120 chars, no secrets
# USAGE_YAML
input_tokens: null             # integer >= 0 only if the host exposed it
output_tokens: null
completeness: unavailable      # observed | partial | unavailable
# OUTCOME_YAML
status: done                   # done | rework-needed (sent-back comes from review)
```

API-runner sessions (`execute`) record per-call `input_tokens`,
`output_tokens` and `usage_complete` in `executions` automatically and need
no usage report. Host sessions report only counts the host actually exposes;
`observed` requires both counts, and missing counts stay `unavailable`, never
zero. Do not paste prompts, responses or private reasoning into reports.

Scores combine token and time prediction accuracy (normalized by the predicted
size), completion status (`sent-back` and `rework-needed` apply penalty
multipliers) and token efficiency. A composite exists only when all four
inputs are recorded; otherwise the dashboard shows it as incomplete. Scores
appear per employee as a trend over time, not as a ranking.

If these commands are not yet available in the bound runtime, record the same
facts in the checkpoint and say so in submission evidence.

## Review handoffs

`review-handoffs --unacknowledged` identifies notices awaiting acknowledgement. `review-queue [--reviewer ID]` lists current submissions awaiting independent review; `review-reconcile` idempotently creates requests for outstanding historical submissions. Submission and review decisions atomically create local messages and wakeups. Read with `message-inbox`, then explicitly use `message-receipt` or `message-ack`. Inspect `task-show` to confirm a request is still current and obtain evidence. The designated reviewer records an evidence-backed `review --submission ID` using the inspected submission ID, so a newer submission cannot be accepted by mistake; a rejected task returns to pending and its owner must address the feedback. An acknowledgement is not a decision. A stale request is historical; do not review an already decided submission. Review notifications do not start sessions or configure the dispatcher. Agent review tools require an active assignment in the same project and only permit designated independent reviewers. If evidence is inaccessible, escalate instead of accepting. The coordinator is responsible for following up on unacknowledged or undecided handoffs.
