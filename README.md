# Agentic Workplace

A persistent organization of agent employees: identities, ownership, knowledge,
and experience survive individual working sessions and projects.

The local orchestration core provides transactional task claims, messaging,
review-gated completion, supervised sessions, employee lifecycle operations,
and bounded memory retrieval. A provider-neutral runner supports OpenAI and
Anthropic API sessions using scoped tools and local Git worktrees. An optional
bounded response dispatcher requires explicit operator enablement.

## Use `$org` in chat

The organization skill starts or resumes projects from a natural-language brief.
It uses the configured planning coordinator and can use available host skills
without requiring another API connection for planning.

For a fresh installation, bind the skill to this repository:

```powershell
.venv\Scripts\python scripts/install_org_skill.py
```

Then invoke, for example:

```text
$org Start a local habit tracker. Keep data on my computer and show weekly progress.
$org Resume the habit-tracker project.
$org Show project status and what needs my review.
```

The configured planner registers the brief, writes requirements/roadmap/staffing/task definitions,
and submits the concrete plan for review. Acceptance imports the exact reviewed
plan, then development proceeds through claimed employee assignments. New hires
require explicit owner approval of their candidate bundle. API employee runners
remain optional and do not automatically inherit host skills.

The maintained source is [skills/org/SKILL.md](skills/org/SKILL.md). The local
installation can be updated safely; inspect the [upgrade procedure](docs/org-skill-upgrade.md)
before any future update.

## Quick start

Requires Python 3.11+ with SQLite FTS5 (the standard Python distribution includes
it on many platforms). Run these commands from this repository's root:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e .
.venv\Scripts\workplace init
.venv\Scripts\workplace status
.venv\Scripts\workplace project-create --file examples/project.yaml
.venv\Scripts\workplace task-create --file examples/task-plan.yaml
.venv\Scripts\workplace task-create --file examples/task-review.yaml
.venv\Scripts\workplace ready
.venv\Scripts\workplace claim --project workplace-pilot --task TASK-001 --employee emp-0001
```

Use the returned session ID to assemble startup context:

```powershell
.venv\Scripts\workplace context --session SESSION_ID --output startup.md
.venv\Scripts\workplace checkpoint --session SESSION_ID --file examples/checkpoint.md
.venv\Scripts\workplace suspend --session SESSION_ID
.venv\Scripts\workplace resume --session SESSION_ID
```

Suspension frees capacity, retains the task reservation, and saves progress.
Resuming creates a new session for the same employee and task. Use that new ID
for subsequent commands. An interrupted active session can be suspended by the
operator; there is no unattended timeout recovery yet.

After producing actual deliverables, submit evidence and have the owner review:

```powershell
.venv\Scripts\workplace submit --session SESSION_ID --evidence-file path/to/evidence.md
.venv\Scripts\workplace task-show --project workplace-pilot --task TASK-001
.venv\Scripts\workplace review --project workplace-pilot --task TASK-001 --reviewer owner --decision accept --evidence-file path/to/review.md
```

Submission ends the working session and holds the task for review. Acceptance
completes it and releases dependent tasks; rejection returns it for rework.
Evidence is a durable record, not an automated assertion that criteria passed.

## Memory

Markdown is the source of truth. Rebuild the disposable search index after edits:

```powershell
.venv\Scripts\workplace memory-index
.venv\Scripts\workplace memory-search --employee emp-0001 --query "ownership dependencies" --project workplace-pilot
```

Search returns bounded summaries from that employee, company knowledge, and the
specified project. It excludes superseded, invalidated, and archived documents.
Startup includes required instructions and relevant task context, then adds only
optional summaries that fit. The initial hard limit is **24,000 UTF-8 bytes**,
with a 6,000-byte recall allowance. These are measurable byte limits, not a claim
about a model's token count. A model-specific tokenizer belongs in the execution
adapter. Required content that exceeds the limit causes an explicit error.

## Provider-neutral execution

Choose a configured profile for a claimed session. No provider is selected by
default, and no API calls occur during initialization or context generation.
Set the selected provider's model and key in the current process environment:

```powershell
$env:WORKPLACE_ANTHROPIC_MODEL = "YOUR_TOOL_CAPABLE_MODEL_ID"
# Supply ANTHROPIC_API_KEY through your environment or secret manager.
.venv\Scripts\workplace execution-plan --session SESSION_ID --profile anthropic
.venv\Scripts\workplace execute --session SESSION_ID --profile anthropic --repository D:\path\to\product-repository
.venv\Scripts\workplace execution-show --session SESSION_ID
```

For OpenAI, use profile `openai`, `WORKPLACE_OPENAI_MODEL`, and `OPENAI_API_KEY`.
Profiles, per-employee routing, and call/time/byte limits are configured in
`organization/orchestration/configuration/execution.local.yaml`. A task can select
`execution.profile`; a CLI profile overrides it. See [execution](docs/execution.md)
for routing precedence, tools, recovery, and adding another backend.

The runner submits existing deliverables for independent review; it cannot
accept its own work. It has file and memory tools, but no shell or test runner.
Changes remain in the execution worktree for inspection and integration.

## Layout and limits

`organization/` is independent of any product repository. Project YAML can point
to a separate source repository. `examples/` contains a small planning pilot;
it creates no extra employees and makes no changes in a product repository.

Runtime state lives in `organization/orchestration/runtime/workplace.sqlite3`
and is ignored by Git. Back it up together with organization files when the
workplace is in use. Git alone does not back up active tasks and checkpoints.
Use `--root PATH` before any subcommand for another organization directory.

This release is a **trusted local operator tool**, not a multi-user service.
Employee IDs and review identities are checked against records, but callers are
not authenticated. The API tool loop enforces allowed file writes in a worktree;
it is not an OS sandbox for arbitrary external agents. Provider token usage is
recorded when available, with unknown usage explicitly flagged after failures.
Durable local messaging and explicit receipt/acknowledgment are implemented;
see [communication](docs/communication.md). Hard dollar budgets, authenticated
multi-user operations, automatic source integration, and autonomous hiring are
not implemented. Explicit local owner-approved hiring is supported; approval
records are not user authentication.

The bootstrap starts with Oliver only; examples do not authorize hiring. Check `workplace status` for the current runtime registry. The response dispatcher runs only after explicit operator enablement and preauthorization.

See [architecture](docs/architecture.md), [implementation status](docs/roadmap.md),
and [operations](docs/operations.md). Run the meaningful runtime checks with:

```powershell
.venv\Scripts\python -m unittest discover -s tests -v
.venv\Scripts\python -m unittest discover -s tests/dashboard -v
.venv\Scripts\python -m unittest discover -s tests/avatar_workflow -v
.venv\Scripts\python assets/workplace/test_fulfill_avatar.py -v
```

### Add employees and ownership to an existing project

For a project created through intake, first apply its accepted plan. After owner
authorization, create a YAML extension such as this fictional example:

```yaml
team: [emp-8002]
ownership:
  - component: engineering
    owner: emp-8002
    paths: [src/dashboard/**]
reason: Owner approved engineering work.
```

Run `python -m agentic_workplace project-extend --project PROJECT --file extension.yaml`,
then `python -m agentic_workplace project-show --project PROJECT` to inspect the
current SQLite definition. Only active employees and new nonoverlapping scopes
are accepted. Extensions cannot change existing components or task definitions.
Project YAML exports can lag; for an applied plan, rerun the same `plan-apply`
to refresh them. A failed export does not roll back SQLite; repeat that command.
Local callers are trusted; this is not an authentication boundary.

## Employee lifecycle operations

The trusted operator can inactivate, reactivate and, with recorded owner approval,
terminate employees. Active executions and unresolved assignments are never
silently discarded. Use `component-transfer` to hand off a component and eligible
never-started tasks, and `employee-status-change` to change eligibility. See
[lifecycle operations](docs/lifecycle.md) for approval, credential, history and
recovery limitations.

### Supervised execution

The local operator can reserve and supervise one task with `schedule` and
`supervise`. Wakeup-linked reservations, no-steal lease behavior, process
recovery, prerequisites and limitations are documented in
[execution](docs/execution.md#explicit-scheduling-and-process-supervision).
