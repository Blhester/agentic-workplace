# Dismissing a frozen review backlog

The trusted local operator can dismiss particular current submissions without accepting or rejecting them. Prepare a JSON or YAML file with an owner-provided nonempty reason and exact `(project, task, submission)` triples. `review-queue` supplies current submission IDs. The file is the complete frozen scope; the operation never implicitly selects other submissions.

```json
{"reason":"Owner explanation", "submissions":[{"project":"example-project", "task":"QA-001", "submission":12}]}
```

Preview, then explicitly apply the same file:

```powershell
python -m agentic_workplace --root ./organization review-dismiss --file ./scope.json
python -m agentic_workplace --root ./organization review-dismiss --file ./scope.json --apply
```

The first command reads without creating a dismissal table or changing state. The second checks the entire scope in a single SQLite write transaction: each triple must still refer to the latest submission of an in-review task. A stale or duplicate scope, conflicting reason, or active/reserved supervised dispatch associated with a selected notice prevents the whole batch. Retry of the same scope/reason is idempotent. The recorded owner identity is a trusted local assertion, not authenticated approval. An interrupted transaction rolls back. Only a real separate review can accept a submission; no review or acknowledgment is manufactured.

SQLite stores an immutable dismissal record keyed to the submitted evidence. Internally the old task status remains `in_review` for compatibility with existing database schemas; supported CLI and dashboard task views present the effective status `dismissed`. This is a terminal disposition for the selected submission, not a new pending assignment. It does not meet task dependencies; downstream tasks remain blocked. `task-show` retains the original submission, evidence and any reviews and exposes the dismissal reason. Direct third-party SQL readers that ignore `review_dismissals` will still see the internal status, so update them before relying on their status displays.

Review reconciliation and the pending review queue skip dismissed submissions. Existing immutable messages, delivery records, and wakeups are retained as history, but unread and unacknowledged review lists, wakeup discovery and dispatch reservation suppress dismissed requests. No receipt or acknowledgment is inferred. Full message history remains available. Already running or reserved supervised dispatches must be resolved before dismissal; existing processes are not stopped. A later independent task/submission is not dismissed automatically. This command does not create employee sessions or send an external message.

Dismissed tasks do not block employee termination, component transfer, or planner handoff. Their historical employee attribution is preserved; dismissal never transfers the task or its evidence. These operations still enforce their other requirements, including separate ownership transfers, stopping active work, and explicit termination approval and credential attestation. Dependencies on dismissed tasks remain blocked.
