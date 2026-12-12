# Provider-neutral employee execution

The workplace owns persistent identity, memory, assignments, tools, and review.
An execution backend supplies model turns. The supplied backends use the OpenAI
Responses API and Anthropic Messages API; additional backends implement the same
Python protocol. No Codex installation or account is required for these adapters.

## Configuration and routing

`organization/orchestration/configuration/execution.yaml` contains operator-owned
profiles. Model IDs are supplied explicitly; no changing model alias is chosen
for you. A profile may set a literal `model` or name a `model_env` variable.
API keys are read from the named `api_key_env` only when executing, never copied
into employee metadata, task definitions, context, or database records.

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

Tests use synthetic transports and temporary Git repositories. Both adapter
formats and full tool loops are exercised offline; no paid live-provider
verification has been performed.
