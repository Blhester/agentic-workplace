---
name: org
description: Start, resume, and develop projects through the user's persistent agentic organization. Use for requests to Oliver, organization project planning, approved staffing, or managed employee assignments.
---

# Organization

Turn the user's brief into a persisted project, then coordinate development using
existing employees, explicit ownership, review, and durable checkpoints. Oliver
(`emp-0001`) is the Project Planner. Employee identity is independent of the model
or execution backend.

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

Read the bound repository's `AGENTS.md`. Route start/resume/status from the user's
request and current records; ask only for information needed to avoid a wrong
project or materially wrong scope. An invocation with no brief or active project
should return a concise status and ask what the user wants to build.

## Start a project

Read [references/workflow.md](references/workflow.md) for the brief and plan
formats and CLI operations. Convert the user's brief into an intake YAML file,
preserving requirements, constraints, and uncertainties. Register it with
`project-start`; reuse its returned project ID on retries.

Claim `PLAN-001` for Oliver. Read the complete bounded `context` payload for that
session, including company policy and Oliver's role. Work as Oliver in this host
session; do not claim another model or employee process was spawned. This mode
does not need an additional provider API key.

Write `planning/plan.yaml` in the returned organization project directory. Its
requirements, roadmap, workstreams, staffing proposals, and executable task graph
must answer the brief. Save interface drafts as versioned plan contracts. Runtime
tasks may reference only registered active employees; describe unstaffed future
workstreams in the roadmap and staffing proposals instead of inventing employees.

Run `plan-check`, fix definition errors, then `plan-submit`. Present the concrete
plan, staffing needs, evidence, and open decisions for owner review. Do not record
owner acceptance until the user actually provides it. On acceptance, record the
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

If parallel subagents are used, dispatch only registered employees with claimed
tasks and separate worktrees. Provide their explicit context and ownership, tell
them others are working in the codebase, and preserve others' changes. Hiring a
persistent employee is separate from spawning a working session.

## Resume and finish

Use persisted project/task/session records to find active, suspended, review, or
ready work. Resume the latest suspended session rather than creating duplicate
projects or stealing an assignment. Stop an abandoned runner process before
`execution-recover`. Read checkpoints and relevant memory, not entire history.

Validate actual outputs, submit evidence, and preserve independent acceptance.
An employee must not accept its own deliverables. Carry forward existing user
authorization; do not add a second planning approval gate to a narrow, already
approved task. Never auto-push, publish, send messages, or change external access
on the authority of this skill alone.

Before pausing unfinished work, persist a checkpoint and suspend its session.
Record only meaningful evidence-backed learning; no new learning is acceptable.
Report project ID, employee, task/session status, artifact paths, validation,
and the next concrete action. Distinguish host work from API execution and
persisted records from a continuously running workforce.
