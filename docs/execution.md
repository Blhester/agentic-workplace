# Provider-neutral employee execution

The workplace owns persistent identity, memory, assignments, tools, and review.
An execution backend supplies model turns. The supplied backends use the OpenAI
Responses API and Anthropic Messages API; additional backends implement the same
Python protocol. No Codex installation or account is required for these adapters.

## Configuration and routing

`organization/orchestration/configuration/execution.local.yaml` contains operator-owned
profiles. Model IDs are supplied explicitly; no changing model alias is chosen
for you. A profile may set a literal `model` or name a `model_env` variable.
API keys are read from the named `api_key_env` only when executing, never copied
into employee metadata, task definitions, context, or database records.

On Windows, variables added to the User environment after a host process starts
are not automatically inherited by that existing process. Launch from a
refreshed environment, or have a short-lived child securely receive the User-scope
values without displaying them. Do not write credentials to YAML or files.

Routing precedence is:

1. CLI `--profile` override.
2. Imported task `execution.profile`.
3. Operator `employee_profiles` mapping.
4. Imported employee `runtime.execution_profile`.
5. Organization `default_profile`.

For example, route Oliver to an Anthropic profile without changing his identity:

```yaml
default_profile: null
employee_profiles:
  emp-0001: anthropic
```

This snippet updates the corresponding fields in the existing configuration;
keep `schema_version`, `profiles`, and `limits`. Task and employee metadata are
imported snapshots, so editing their original YAML after import does not update
runtime state. The operator routing mapping provides a live configuration path.
Only configured profiles are eligible; no automatic fallback to another provider
occurs on failure. Persistent identity and authority are independent of provider.

`execution-plan --session ID --profile anthropic` resolves routing and limits
without reading the API key, creating a worktree, or making a provider request.
The model must be configured for this preview. `execute` is the explicit live
action and sends the assembled employee context and subsequent tool results to
the selected provider. Use source repositories and memory appropriate for that
provider.

## Running a session

Claim a ready task, then invoke:

```powershell
.venv\Scripts\workplace execute --session SESSION_ID --profile anthropic --repository D:\projects\product
```

Alternatively set `source_repository` in the project definition before import.
Execution currently needs a local Git repository with at least one commit. Remote
URLs remain references and are not automatically cloned. The worktree starts at
committed `HEAD`; uncommitted changes in the original checkout are not included.
Task deliverables must be concrete repository-relative file paths within the
assignment's allowed write paths.

Each initial task execution creates branch `workplace/SESSION_ID` and a worktree
under `orchestration/runtime/worktrees/`. It does not commit, stage, merge, push,
or remove the worktree. Resuming/reworking the same task reuses its prior worktree
so uncommitted edits survive. If that worktree is missing or belongs to another
source repository, execution fails explicitly instead of discarding progress.
The assigned source repository cannot change during recovery.

## Shared tools

| Tool | Behavior |
| --- | --- |
| `list_files` | Up to 200 source file paths; skips Git metadata, symlinks, common dependency directories |
| `read_file` | Bounded UTF-8 source file read within the worktree |
| `write_file` | Bounded UTF-8 write within task scopes; checks requested and resolved paths |
| `search_memory` | Summary search over personal, company, and assigned-project memory |
| `read_memory` | Bounded scoped full-document retrieval; superseded evidence may be read intentionally |
| `save_checkpoint` | Persists progress for the current task |
| `submit_work` | Checks declared deliverable files and changed-path boundaries, then submits for review |

Tools reject path traversal, symlink escapes, Git metadata, and environment files.
If the source repo contains the controlling organization directory, source file
tools exclude that subtree; organization context and memory still use scoped
workplace operations. These are tool-level boundaries, not OS isolation against
a malicious local process. Do not run untrusted backend extension code.

No shell, dependency installer, arbitrary subprocess, test execution, hiring,
policy approval, or task-acceptance tool is offered to the model. Submission
records the model's evidence and runtime-observed file changes, explicitly stating
that the runtime did not run tests. Independent review remains required.

## Limits, usage, and interruption

Limits cover model calls, tool calls across turns, response output tokens,
serialized request bytes, file bytes, and elapsed time. Request timeouts are
bounded by the remaining execution time. Elapsed-time checks run between bounded
operations; they are not a hard OS process deadline. The final provider request
is also checked after provider-specific serialization.

Limits suspend the assignment and retain its worktree, checkpoint, and events.
An ordinary text response without `submit_work`, refusal, or incomplete output
also suspends rather than claiming success. Incomplete turns execute no tools.

Provider-reported input/output tokens are accumulated per execution. Anthropic
input accounting includes reported cache-read/write tokens; OpenAI input usage
already includes its cached input. Missing usage, timeouts, and crashes are
flagged as incomplete accounting. No automatic HTTP retry is made. A session can
attempt execution once; recovering into a new session is an explicit operator
choice. This avoids silently repeating a potentially billed request.

These limits are not a hard dollar cap or exact startup token budget. Provider
spending controls and pricing-aware scheduling remain separate future work.
`execution-show` returns durable usage, worktree paths, status, and tool/model
events. Tool responses can contain source text, so protect the runtime backup as
you would the source repository.

If a process crashes, stop it before recovering:

```powershell
.venv\Scripts\workplace execution-show --session OLD_SESSION
.venv\Scripts\workplace execution-recover --session OLD_SESSION --reason "Stopped crashed runner process"
.venv\Scripts\workplace resume --session OLD_SESSION
.venv\Scripts\workplace execute --session NEW_SESSION --profile openai --repository D:\projects\product
```

Recovery marks the abandoned record and frees capacity. It does not terminate a
process itself. A resumed session may choose another provider, receiving fresh
bounded employee context, previous execution details, review feedback, and its
checkpoint. Provider-native conversation blocks are not transferred across models.

## Backend extension contract

`backends.Backend` defines `step(instructions, history, tools, timeout=...) -> Turn`.
A `Turn` contains text, normalized tool calls, an opaque provider replay payload,
a stop classification, and reported usage. A backend translates formats; the
shared runner executes tools and changes organization state.

Register a backend factory in trusted application code with
`BackendRegistry.register("provider-name", factory)`, then pass that registry to
`Runner`. The factory receives `(model, api_key, limits)`. Non-API backends may
omit `api_key_env`; the supplied API providers require it. YAML never dynamically
imports executable plugins. A process-based runner could be added here later,
with its own process supervision and OS sandbox requirements.

The OpenAI adapter preserves reasoning items and function call IDs for replay
and requests `store: false`. The Anthropic adapter preserves content blocks and
groups consecutive tool results into a user message. Protocol references:
[OpenAI function calling](https://developers.openai.com/api/docs/guides/function-calling),
[OpenAI reasoning](https://developers.openai.com/api/docs/guides/reasoning), and
[Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create).

Tests use synthetic transports and temporary Git repositories. Both adapter formats and tool loops are exercised offline. These checks do not establish production provider behavior.

## Explicit scheduling and process supervision

The operator can reserve a specific ready task with a stable request ID. This
is a durable claim and session reservation, not a process launch:

```powershell
workplace schedule --request REQUEST_ID --project PROJECT --task TASK --employee EMPLOYEE
workplace supervisor-show --request REQUEST_ID
workplace supervise --request REQUEST_ID --profile PROFILE --repository SOURCE_REPOSITORY
```

A repeated reservation with the same request and parameters returns the same
session; conflicting reuse is rejected. Dependencies, employee eligibility,
capacity and write boundaries are checked transactionally. If a message wakeup
is involved, add `--wakeup-message MESSAGE_ID`; it must be unacknowledged and
addressed to this employee in this project. One wakeup can be mapped to only
one durable dispatch, including after cancellation or failure. The operator
chooses the task; a reservation does not infer tasks or start a dispatcher.
Cancel an unlaunched reservation with
`supervisor-cancel --request REQUEST_ID --reason "..."`; the retained session
is suspended and can be resumed under supervision by making a new reservation:

```powershell
workplace schedule --request NEW_REQUEST --project PROJECT --task TASK --employee EMPLOYEE --resume-session OLD_SESSION
```

The supplied session must be the latest suspended assignment for that employee
and task. The new reservation and replacement session are created atomically;
retries reuse them. A prior running execution or supervised process blocks the
resume, and execution reuses its retained task worktree and checkpoint. A new
request does not reuse the prior wakeup association.

Employee and global capacity count the union of active sessions and launching
or running supervised dispatches. A submitted or suspended session still uses
its slot until its supervised child has stopped or has been safely recovered.

`supervise` validates a configured profile, model and provider credential before
launch. It starts one actual child interpreter, registers its PID and fenced
lease in SQLite, and waits while periodically extending the lease. Windows
virtual-environment redirectors are avoided so the monitored PID is the actual
Python interpreter; the runtime and venv dependency paths are passed to that
interpreter. The worker registers its own PID before executing; the supervisor
also records it to reduce the uncertain launch window. On the configured elapsed
time plus a 30-second setup grace, the supervisor requests termination and waits
for the direct child. If it cannot confirm the child stopped, it retains the
lease and reports failure. This is a foreground supervisor, not an unattended
service or process-tree sandbox. Child output is not captured by the supervisor;
inspect `execution-show` for recorded execution events and use `execution-plan`
to diagnose configuration before launch. A child that exits before creating an
execution record is reported as a failed dispatch and its session is suspended.

Lease expiry fences new provider calls, returned tool actions and submission;
it **never allows a second runner**. Heartbeats cannot renew an expired lease.
SQLite-backed agent actions check the lease inside their write transaction at
the start and before commit. Filesystem and external effects do not share that
transaction: an operation that already passed its check can finish after expiry.
This is not an OS-level or distributed fencing guarantee. A provider response arriving after expiry is
not allowed to trigger new tool actions; observed usage is retained. If a
supervisor is interrupted or crashes, inspect the recorded PID and verify the
child is stopped before running:

```powershell
workplace supervisor-show --request REQUEST_ID
workplace supervisor-recover --request REQUEST_ID --reason "Verified child stopped"
```

Recovery refuses a PID that is alive or cannot be checked. A reused PID may
therefore cause a conservative block. If the supervisor crashes after launching
but before either side records a PID, the launch state is ambiguous and recovery
fails closed; an operator must investigate rather than launch a replacement.
This version provides no automatic override for that case. Once a recorded child
is verified dead, recovery atomically marks an orphaned execution failed with
incomplete usage, suspends an active session, and retains its checkpoint and
worktree for explicit resumption. A direct `execution-recover` cannot bypass a
live supervised dispatch. Submitting a session does not free overlapping project
write paths while its supervised child is still running.

These mechanisms do not authenticate local users, verify remote process trees,
provide OS sandboxing, or guarantee external effects can be replayed safely.
Only process and token/time limits actually implemented here are enforced; no
hard dollar cap is claimed. API credentials and model variables must be supplied
by the operator; no real provider run is claimed by the offline tests.

## Opt-in bounded response dispatcher

The dispatcher never starts automatically. An operator may preauthorize a
one-shot route from an existing sent message to the sender's existing pending
task, or to its latest suspended session. The first eligible unacknowledged
reply in the same project is bound to that task. The route does not create work,
change ownership, or accept a task; existing dependency, employee, capacity,
workspace and independent review checks remain in force. A route can be set up
before the response arrives:

The dispatcher does not start automatically; enable it explicitly when needed.

```powershell
workplace dispatcher-route --parent SENT_MESSAGE --recipient EMPLOYEE --project PROJECT --task TASK --profile PROFILE --repository REPOSITORY
workplace dispatcher-run --enable --max-dispatches 1 --max-seconds 600
workplace dispatcher-status
```

For a suspended task, include `--resume-session SESSION` on the route. The
session must still be the latest suspended assignment at reservation. An operator
can instead explicitly map an existing reply with `dispatcher-bind --message
REPLY --recipient EMPLOYEE --project PROJECT --task TASK --profile PROFILE
--repository REPOSITORY [--resume-session SESSION]`. Routes are one-shot. An
unbound route can be disabled with `dispatcher-revoke --parent SENT_MESSAGE
--recipient EMPLOYEE`; its record is retained. Binding and route status contain
IDs and process state, not message bodies. The local operator is trusted; these
IDs are not authentication, and the provider receives the selected employee's
normal bounded assignment context if execution starts.

`--enable`, a maximum of 1–10 attempted dispatches, and a runtime limit of
1–3600 seconds are mandatory. Polling is sequential, at an explicit interval
between 1 and 60 seconds. A worker starts only if its configured maximum runtime
plus the supervisor's 30-second setup grace fits within the remaining window.
The deadline is checked between operations, so database waits and process
scheduling can extend wall-clock shutdown; it is not an OS-enforced deadline.
Per-worker model, tool, output-token and timeout limits still apply. These are
not a hard dollar or organization-wide token cap. The counter records launch
attempts, not evidence that a worker or provider ran; inspect the supervised
dispatch and execution records for actual PID, model calls, and usage.

`dispatcher-stop` requests a graceful stop: it prevents further selection once
observed and waits for any currently selected or running supervisor; it does not
kill an in-flight child. An unlaunched reservation can remain after a stop,
insufficient remaining time, or preflight failure; inspect it and use
`supervisor-cancel` if appropriate. An acknowledged reply cannot launch a
reserved worker. To prevent a bound response from being selected in a later run,
use `dispatcher-disable-binding --message REPLY --recipient EMPLOYEE`; cancel an
unlaunched reservation or recover a stopped child first. Acknowledgement,
revocation and stopping cannot be made atomic
with a process launch once its final checks have already passed.

Singleton ownership, route bindings, attempt counts and run history are stored
in SQLite. A dispatcher that crashes must be explicitly recovered; expiry alone
never transfers ownership. `dispatcher-recover` requires its recorded PID to be
verified dead and refuses while a related supervised dispatch is launching or
running. First inspect and, only after the child is verified stopped, use
`supervisor-recover --request REQUEST --reason "..."`; then use
`dispatcher-recover`. A launch without a recorded PID or an unknown/reused PID
fails closed. Completed, cancelled or recovered wakeup dispatches are not
automatically retried; a failed provider call or ambiguous process state requires
operator inspection. SQLite binding/reservation is idempotent, but the system
does not promise exactly-once external effects, OS isolation or remote identity.

## Review handoffs

An active project assignment can use `review_queue`, `review_inspect`, and `review_decide` for tasks designating that employee as independent reviewer. Decisions bind to the inspected submission ID. Source artifacts outside the assigned workspace may require an operator-led review; unavailable evidence must be escalated. Submission and decision notices are durable project messages and wakeups, with separate acknowledgement; they do not launch an employee. The coordinator uses `review-queue`, `review-handoffs --unacknowledged`, and `review-reconcile` to track outstanding work and backfill current requests. The dispatcher is not automatically started or routed by these notices.
