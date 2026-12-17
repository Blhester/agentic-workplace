# Session telemetry (telemetry-records-v1)

RUNTIME-TELEMETRY-001 adds optional, additive session telemetry to the runtime.
The SQLite database stays authoritative, and schema_version stays 2. Existing tables and commands keep their behavior.

## Tables (created idempotently with CREATE TABLE IF NOT EXISTS)

| Table | Key | Purpose |
| --- | --- | --- |
| session_hosts | session | Host family (codex, grok-bot, api-runner, other), optional label (120 characters or fewer), reported_at, last_heartbeat_at, source (host-reported or api-runner-record) |
| session_predictions | session | predicted_tokens > 0, predicted_seconds > 0, committed_at, late (0 or 1). Immutable once committed. |
| session_usage_reports | id | Append-only input/output token counts (null or >= 0), completeness (observed, partial, unavailable), reported_by (always the session's employee), reported_at, note |
| session_outcomes | id | Append-only outcome (done, sent-back, rework-needed), source (review or report), recorded_at, review (the review id for review-sourced rows; an additive nullable link) |

The first telemetry write creates the tables. A review on any database also creates them, inside the review's own transaction.
Readers must treat absent tables as "no telemetry", never as zero.

## Commands

Every report is a UTF-8 YAML mapping. Unknown fields are rejected. The optional "employee" field, when present, must equal the session's employee.

    org.py session-predict        --session S --file prediction.yaml   # predicted_tokens, predicted_seconds
    org.py session-host-report    --session S --file host.yaml         # host_family, host_label (optional)
    org.py session-usage-report   --session S --file usage.yaml        # input_tokens, output_tokens, completeness, note (optional)
    org.py session-outcome-report --session S --file outcome.yaml      # status: done | rework-needed
    org.py session-telemetry      --session S                          # read-only summary

- **Predictions and host reports** require an active session.
- **Usage and outcome reports** also accept a submitted session, so final counts can be reported after submit.
- **Repeated host reports** keep the first reported_at and family; they update last_heartbeat_at and, optionally, the label. Changing the family is rejected.
- **Usage completeness:**
  - observed needs both counts.
  - partial needs at least one count.
  - unavailable must carry no counts.
- **Token counts are never estimated or inferred.**

## Late predictions

A prediction is late (late=1) when the session already shows its own work evidence:
- a submission for the session, or
- a checkpoint changed in the session.

claim and resume copy the previous session's checkpoint into the new session. That inherited text is not evidence, so a prediction committed right after a resume or a re-claim is on time. A prediction committed after the session writes its own checkpoint is late. A late prediction keeps the performance gauge incomplete (performance-metrics-v1).

## Outcomes

Engine.review records an outcome row in the same transaction, without changing review validation, results or task status:
- A reject is recorded as sent-back.
- An accept is recorded as done.

Effective outcome (telemetry.effective_outcome):
1. A review-sourced sent-back always wins; a report cannot hide a rejection.
2. Otherwise, the latest explicit report wins (for example, rework-needed for an accepted session).
3. Otherwise, the review-derived outcome is used.

Reports may not claim sent-back.

## Token source precedence (telemetry.actual_usage)

1. **API-runner sessions:** the existing executions row is the native source (input_tokens, output_tokens, usage_complete becomes observed or partial). Host usage reports for these sessions are refused. The summary attributes the host as api-runner with source api-runner-record.
2. **Other sessions:** the latest session_usage_reports row is used.
3. **No source:** completeness is unavailable, with null counts.

## Compatibility

tests/test_telemetry.py covers:
- table idempotence and unchanged existing table SQL and schema_version;
- readers on databases without the telemetry tables;
- a full claim, checkpoint, suspend, resume, predict, submit, reject, re-claim, accept lifecycle on a disposable copy of a pre-telemetry database (the original copy is left without telemetry tables);
- CLI round trips.

The live organization database is never touched by the tests.
