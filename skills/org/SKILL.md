---
name: org
description: Start, resume, and develop projects through the user's persistent agentic organization. Use for requests to Oliver, organization project planning, approved staffing, or managed employee assignments.
---

# Organization

Turn the user's brief into a persisted project, then coordinate development using
existing employees, explicit ownership, review, and durable checkpoints. Oliver
(`emp-0001`) is the founding planner; the operator can designate a different
registered coordinator. Employee identity is independent of the execution backend.

## Locate and initialize

Run `python <this-skill>/scripts/org.py status`. The helper resolves the bound
workplace repository and uses its Python environment. It works from a product
repository or any other working directory. `--workplace PATH` or
`AGENTIC_WORKPLACE_HOME` can explicitly select another workplace;
`--organization PATH` selects a separate organization tree.

If the runtime needs initialization/migration, run the helper with `init` and
retry once. If dependencies are missing, install the bound repository into its
local virtual environment as documented in its README. Do not initialize a
second organization merely because the current directory is different.

If the installation's `local.json` specifies `skill_source`, use that checkout
for every org skill install or update. If it specifies a separate `organization`,
retain that live organization directory instead of initializing a second copy.
For workplace source work, use the organization's configured canonical source
checkout and branch as the worktree base; integrate reviewed changes back there.
Do not redirect unrelated product repositories or assume that a worktree shares
uncommitted files. Preserve existing branches and evidence.

Read the bound repository's `AGENTS.md`. Route start/resume/status from the user's
request and current records; ask only for information needed to avoid a wrong
project or materially wrong scope. An invocation with no brief or active project
should return a concise status and ask what the user wants to build.

## Start a project

Read [references/workflow.md](references/workflow.md) for the brief and plan
formats and CLI operations. Convert the user's brief into an intake YAML file,
preserving requirements, constraints, and uncertainties. Register it with
`project-start`; reuse its returned project ID on retries.

Read the `project-start` result and inspect `task-show` for `PLAN-001`. For a
pending task, claim its current runtime `owner` (the returned `planning_owner` is
a starting hint); if a concurrent handoff changes it, inspect and retry. Use
`planner-show` to identify the configured coordinator, but do not assume it owns
a completed historical planning task. If work is active, suspended, or in review,
follow the existing session/review state instead of creating a duplicate claim.
Read the complete bounded `context` for the selected session, including company
policy and the assigned employee's role. Work as that employee in this host
session; do not claim another model or process was spawned. This mode does not
need an additional provider API key.

Write `planning/plan.yaml` in the returned organization project directory. Its
requirements, roadmap, workstreams, staffing proposals, and executable task graph
must answer the brief. Save interface drafts as versioned plan contracts. Runtime
tasks may reference only registered active employees; describe unstaffed future
workstreams in the roadmap and staffing proposals instead of inventing employees.

Run `plan-check`, fix definition errors, then `plan-submit`. Present the concrete
plan, staffing needs, evidence, and open decisions for owner review. Do not record
owner acceptance until the user actually provides it; honor existing explicit
owner authorization that covers the submitted plan. On acceptance, record the
owner's review with `review`, then `plan-apply`. The submitted plan fingerprint
must still match; changed plans need a new submission and review.

## Staffing and development

Prefer existing employees and reasonable cross-training. Permanent hires require
the owner's explicit approval of the proposed role and candidate. The hiring
policy is `<organization>/company/policies/hiring.md`; the candidate fingerprint
binds approval to its exact files. Prepare the request and candidate first, show
the useful role/permission details, then ask once if approval is absent. Never
fabricate approval evidence or interpret approval to create this skill as approval
to hire. See the staffing operations in the workflow reference.

For approved development, inspect `ready` and `task-show`, claim the assigned
employee, and load that session's bounded context before working. Use available
domain skills when relevant; host skills are not automatically installed in API
employee sessions. Keep one coherent employee assignment active in a host session;
checkpoint and suspend unfinished work before switching roles.

Source assignments use an isolated Git worktree. Configured API sessions can use
`execute`; host sessions can use native development tools, run real checks, and
submit evidence through the CLI. Respect task write boundaries and source repo
instructions. Keep project planning artifacts separate from source worktrees.
Do not treat organization planning tasks as source API-runner assignments.
For a host source assignment eligible for automatic task review, commit the
declared deliverables and pass the actual task worktree as `--artifact-worktree`
when submitting. This binds their exact committed contents to the submission;
the worktree must belong to the project's repository and declared files must be
clean and tracked. If binding is unavailable, submit normally and tell the
coordinator that independent review needs an accessible artifact handoff. Never
claim the review was run merely because a wakeup was queued.

If parallel subagents are used, dispatch only registered employees with claimed
tasks and separate worktrees. Provide their explicit context and ownership, tell
them others are working in the codebase, and preserve others' changes. Hiring a
persistent employee is separate from spawning a working session.

When employees coordinate with one another on a project, prefer the durable
project inbox so the owner can inspect the exchange. If a host collaboration
tool is needed for prompt delivery, also record the actual coordination message
once in the project inbox using its real sender, recipient and a stable message
ID. Do not claim that the two deliveries are the same, infer receipt, fabricate
past messages, or copy private model reasoning. This depends on participating
host sessions; the organization cannot intercept arbitrary collaboration calls.
Ordinary messages do not authorize automatic responses or new assignments.

## Performance telemetry: predictions, read budget and reporting

Every claimed or resumed assignment is scored from four recorded inputs
(predicted vs actual tokens, predicted vs actual elapsed time, completion status
and token efficiency); see the project's `performance-metrics-v1` contract.
A score is shown only when all four inputs exist, so record them honestly.

- **Commit predictions before work.** After `claim` or `resume` and reading
  `context`, and before editing files or running substantive tools, commit a
  token prediction and a duration prediction with `session-predict`. Base
  them on the task's scope, not on what is easy to hit. Committed predictions
  are immutable; a prediction recorded after work began is flagged late and
  leaves the score incomplete. Never revise a prediction to match actuals.
- **Three-file-read token budget.** During initial investigation, after three
  file reads either commit to the work (record predictions and proceed) or
  write an explicit justification for each additional read in the session
  checkpoint. This is a workflow rule: the runtime does not observe host file
  reads, so compliance is visible only through checkpoints and evidence, not
  technically enforced.
- **Report host identity and usage honestly.** API-runner sessions record
  per-call model tokens natively in `executions`. Host sessions (Codex,
  Grok Bot or another host) do not expose per-call tokens to the runtime;
  report host identity with `session-host-report` and usage with
  `session-usage-report` only when the host actually exposes counts, labeled
  `observed` or `partial`. Otherwise report `unavailable`. Never estimate,
  invent or round token counts.
- **Outcome.** Review rejections are recorded as `sent-back` automatically.
  Use `session-outcome-report` only for an explicit `done` or
  `rework-needed` outcome that the review record does not already capture.
- **Availability.** These commands are added by the telemetry runtime work. If
  `org.py` reports an unknown command, the runtime has not been updated yet:
  write the predictions, read justifications and any host-exposed usage in the
  checkpoint instead, and do not claim they were recorded in SQLite.

## Resume and finish

Use persisted project/task/session records to find active, suspended, review, or
ready work. Resume the latest suspended session rather than creating duplicate
projects or stealing an assignment. Stop an abandoned runner process before
`execution-recover`. Read checkpoints and relevant memory, not entire history.

Check `review-queue` and unread project messages at handoff and resumption. Use `review-reconcile` to create missing requests for currently in-review submissions. Reviewers read and acknowledge requests, verify the current submission and accessible evidence, and record an independent decision; task owners read and acknowledge results and address rejections. The coordinator follows up on unacknowledged requests and results. A wakeup does not start a process; schedule or conduct review in an authorized session, and escalate inaccessible evidence. Do not fabricate an owner decision.

Validate actual outputs, submit evidence, and preserve independent acceptance.
An employee must not accept its own deliverables. Carry forward existing user
authorization; do not add a second planning approval gate to a narrow, already
approved task. Never auto-push, publish, send messages, or change external access
on the authority of this skill alone.

Before pausing unfinished work, persist a checkpoint and suspend its session.
Record only meaningful evidence-backed learning; no new learning is acceptable.
Before submitting an assignment, assess whether reusable evidence-backed guidance
was learned. If the configured handoff applies, use `learning-assess` for this
session: record `outcome: none` when there is no qualifying learning, or save an
accurate checkpoint and propose a candidate with explicit scope, confidence, limitations and
the configured project planner as reviewer when independent and on the project.
If the planner is the author or unavailable, choose an independent qualified
project specialist or the owner; do not automatically assign learning reviews
to QA. The reviewer receives the selected evidence snapshot;
do not include material they may not see. Check `learning-inbox` at handoff,
inspect the exact proposal and evidence, then independently accept or reject via
`learning-decide`. Acceptance publishes and indexes the approved guidance; retry
the same decision if indexing fails. A notice does not launch a reviewer. See
the bound workplace's `docs/memory-handoff.md` for commands and scope rules.
Report project ID, employee, task/session status, artifact paths, validation,
and the next concrete action. Distinguish host work from API execution and
persisted records from a continuously running workforce.
