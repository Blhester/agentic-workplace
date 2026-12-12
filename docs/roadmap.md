# Implementation status

This is an incremental implementation of the two supplied design documents.
Subsequent documents may revise the choices below.

## Implemented in the foundation

- Organization constitution, six policies, mission, values, and founding registry.
- Oliver's identity, role, indexed personal memory, experience, and state layout.
- Employee, project, task, message, and learning templates.
- SQLite initialization, validated imports, dependency readiness, transactional
  claims, capacity limits, checkpoints, suspension/resumption, evidence submission,
  and review-gated completion.
- Scoped FTS5 summaries and bounded startup context with explicit role loading.
- A planning pilot, CLI, reproducible tests, and CI.
- Provider-neutral backend interface and OpenAI/Anthropic API implementations.
- Explicit execution with isolated local Git worktrees, scoped file/memory tools,
  call/time/byte limits, token usage records, and operator recovery.
- Per-task/per-employee provider routing and provider changes on resumed sessions.
- Installed `$org` skill, portable host launcher, project intake and reviewed-plan
  import, plus exact-candidate owner-approved local hiring.

## Next: make one real project productive

1. Select an API model/profile and run a small real project after configuring the
   provider key. Offline protocol fixtures pass; a paid live run has not been made.
2. Add constrained validation commands or an OS-isolated execution environment,
   then integrate reviewed worktree results. Add process supervision and leases
   before unattended scheduling or arbitrary external agent processes.
3. Add termination and inactive/reactivation operations with preserved history;
   explicit owner-approved hiring is implemented.
4. Add immutable messages, delivery/acknowledgement state, and response wakeups.
5. Evaluate recall using an actual project's outcomes and a small fixed retrieval
   fixture. Track repeated mistakes and knowledge reuse, not document volume.

## Later phases

- Consolidation assignments, evidence-preserving supersession, and reviewed
  company-knowledge promotion.
- Multi-project scheduling, measured provider budgets, employee evaluations,
  and narrowly delegated management authority.
- Semantic retrieval only after keyword recall has a measured limitation.

No additional employees are hired. Provider profiles are present but have no
default model, credentials, or enabled default route. The initial pilot remains
a planning exercise for Oliver. Hard dollar budgets remain unimplemented.
