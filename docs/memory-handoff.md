# Evidence-backed learning handoff

Employees assess an assignment before submission. They either record that no
reusable learning was found or explicitly propose a concise candidate grounded
in a saved checkpoint or one of their own submitted tasks in the same project.
The author chooses a personal or company scope and an independent reviewer under
the organization's knowledge policy. Prefer the configured
project planner when independent and on the project; otherwise
choose a qualified independent project specialist or the owner. QA is not the
default learning reviewer. The source snapshot is intentionally shared with
that reviewer; do not put private material in evidence that reviewer may not see.
No claim is extracted automatically, no model is invoked, and a checkpoint is
not automatically treated as a validated learning.

The reviewed candidate, evidence snapshot and decision are preserved as Markdown.
A review is bound to the exact proposal fingerprint and evidence must still match
the recorded source. Acceptance publishes scoped Markdown and refreshes the
rebuildable search index; retry the *same* decision and evidence if refresh or
notification fails after review. Rejected and unreviewed proposals never enter
recall. Personal guidance is visible only to its author; company guidance can be
retrieved by other employees. Neither is a mandatory instruction. Semantic truth
still requires human/employee judgment; local employee IDs are not authentication.
Exact handoff lessons with the same title, summary, guidance and limitations
and confidence reuse the existing promoted memory within the same company or individual-personal
scope. The new proposal, evidence and review remain in the author's workflow
folder with a link to the reused record. This is exact matching, not semantic
duplicate detection, and never searches another employee's personal records.

## Host workflow

Commands below use the installed `org.py` helper. First save a factual checkpoint
or choose an existing own submission from the same project. For no learning,
create a UTF-8 YAML file containing only `outcome: none`. For a candidate:

```yaml
outcome: candidate
reviewer: emp-reviewer
scope: personal
confidence: low
title: Short specific title
summary: Bounded summary used in recall
guidance: Apply the observed procedure.
limitations: State where the evidence may not apply.
```

Optionally add `evidence_ref: 'submission:123'`. Omit it to share the
current session's saved checkpoint. Replace example values with real evidence;
never invent a claim. Then:

```text
org.py learning-assess --session SESSION --file ASSESSMENT.yaml
org.py learning-inbox --project PROJECT --reviewer REVIEWER
org.py learning-inspect --project PROJECT --reviewer REVIEWER --author AUTHOR --proposal PROPOSAL
org.py learning-decide --project PROJECT --reviewer REVIEWER --author AUTHOR --proposal PROPOSAL --decision accept --fingerprint INSPECTED_SHA256 --evidence-file REVIEW.txt
```

Use `reject` where evidence does not support the proposal. The reviewer must
actually inspect the snapshot and preserve their own evidence. A local durable
request is queued to the chosen reviewer; a decision notice is queued to the
author. Receipts and acknowledgements remain explicit; neither a notice nor a
wakeup starts an employee. The inbox lists interrupted reviewed handoffs as
`finish_handoff`; repeat the original decision and evidence to finish promotion,
indexing and notice delivery. The host operator may inspect the generated
proposal and review in the employee's `knowledge-workflows` folder.

For API sessions the tools `assess_learning`, `learning_inbox`,
`learning_inspect` and `learning_decide` provide the same scoped operations.
The model decides whether a real lesson exists. It may call `assess_learning`
followed by `submit_work` in the same tool turn, so assessment does not require
a separate provider call. If the candidate needs a new checkpoint, it may call
`save_checkpoint`, `assess_learning`, then `submit_work` in one ordered turn.
An error in a prerequisite skips the remaining calls. Other tool calls
cannot be bundled with submission. The owner receives a notice but no employee
wakeup; owner review is a trusted operator action. Retrieval uses existing `search_memory`,
`read_memory`, and bounded context construction.

## Enabling for future assignments

The trusted operator can set `learning_handoff_required_since` in the live
`organization/orchestration/configuration/runtime.local.yaml` to an ISO-8601 UTC
timestamp, for example `"2026-12-14T15:00:00+00:00"`. Sessions created at or
after the timestamp must have a valid assessment before submission; earlier
sessions are unaffected. The gate applies to host and API submission. A missing
or altered checkpoint/proposal fails closed. Do not change an existing session's
checkpoint after proposing; if it changes, the original evidence no longer
matches and the candidate is not reviewable. A session can record one immutable
assessment; if a candidate needs a different reviewer or evidence, preserve it,
checkpoint before assessment where possible, suspend and resume the assignment,
and make a new assessment in the resumed session. Take a SQLite backup and verify operator configurations before
activation. Only a configured timestamp turns on the gate; unconfigured legacy
organizations continue to work. Suspension and failed sessions are not gated;
their checkpoints remain available, but no learning assessment is inferred.
Runtime processes read configuration when their `Engine` is created; restart
long-lived workers and operator processes after enabling the gate so future
sessions use the updated setting. Do not stop active work without coordination.

SQLite remains authoritative for sessions, checkpoint and submission evidence.
Markdown remains authoritative for assessment, candidate and promoted knowledge;
the search index is rebuildable. A failed indexed refresh leaves the accepted
record and independent review intact for retry. File and database operations are
not a general distributed transaction; retry an identical assessment to reconcile
an interrupted notification. No OS security sandbox, external message delivery,
continuous dispatch, universal recall accuracy or independent process liveness is
claimed.
