# Runtime room projection and character stats (DATA-ROOMS-001)

Implements `room-grouping-tabs-v2.md` revision 2 (UX-ROOMS-001, commit `39761a6`), sections 1-6 and 12, for the dashboard snapshot. Code: `src/agentic_workplace/dashboard/rooms.py`. Tests: `tests/dashboard/test_rooms.py`.

## What the snapshot gains

`GET /api/snapshot` (and `agentic_workplace.dashboard.snapshot()`) adds three keys. Every existing key keeps its shape and meaning.

| Key | Shape | Source |
| --- | --- | --- |
| `rooms` | `[{id, label, source, members, counts{people, claimed, awaiting_review}, seats[{seat_id, employee_id}]}]` | The `employees` and `tasks` lists the snapshot has already read |
| `rooms_basis` | `"department-then-role"` | Constant |
| `character_stats` | `[{employee, as_of, current_task, usage_total, accuracy}]`, one per active employee, ordered by id | `sessions` plus the telemetry keys (`telemetry`, `session_telemetry`, `employee_usage`, `employee_metrics`) |

## Rooms (sections 1-6)

- **Grouping.** Each active employee is grouped by their registered `department`. A blank or missing department falls back to the `role`. The key is NFKC-normalized, trimmed, whitespace-collapsed and case-folded, so a department "Support" and a role-only "support" share one room.
- **Room fields.**
  - `id` is the NFKD ASCII slug, limited to 160 characters. Empty, reserved (`unassigned`), colliding or overlong slugs get the first 8 hex characters of SHA-256 of the key as a suffix; the slug is shortened if necessary. Final ID collisions are resolved deterministically with a numeric suffix, preserving unique initial IDs.
  - `label` is the lowest-id member's original text.
  - `source` is `department` if any member grouped by department, otherwise `role`.
- **Order.** Rooms are ordered by key code point, then id. `unassigned` is always last.
- **Unassigned room.** It exists only when someone has neither a department nor a role. Its label becomes "No department or role" when a real room's key is `unassigned`.
- **Seats.** Each module has four seats, and there are `max(1, ceil(people/4))` modules. Members fill seats in ascending id order, and `seat_id` is `<room id>:<module>-<seat>`. Remaining seats are explicit vacancies (`employee_id: null`). A new hire (with a higher id) is appended without moving anyone.
- **Counts.** `claimed` and `awaiting_review` reuse the snapshot's task status: `in_progress` and `in_review`, with dismissed reviews already reported as `dismissed`. No new state is created.
- **No hard-coded names.** No department, role or room name appears in code; a test scans the module for every name in the vectors. Inactive employees are excluded.

## Character stats (section 12)

| Field | Rule |
| --- | --- |
| `current_task` | `null` without an active session. Otherwise the newest active session (`created_at`, then snapshot order); `more_active_tasks` counts the others. |
| `predicted_seconds`, `prediction_source`, `prediction_late` | From the active session's `session_telemetry` row (`this-session`). Otherwise from the newest earlier session of the same employee and task with a prediction (`earlier-session`). Otherwise all `null`. |
| `elapsed_seconds` | `telemetry.view_time` minus the active session's `created_at` (`elapsed_basis: session-active-span-live`). If either time is unparseable, or the start is after the view time, it is `null` with basis `unavailable`. |
| `earlier_sessions_seconds`, `earlier_sessions` | The sum of `actual_seconds` over this employee's ended sessions on the same project and task. It is `0`/`0` when there are none, and `null` when sessions exist but none has a span. The additive `earlier_sessions_is_lower_bound` flags missing spans. |
| `tokens` | Sums `actual_tokens`, `input_tokens` and `output_tokens` over the task's `observed` and `partial` sessions. `is_lower_bound` (and `label: partial`) is set when any session on the task is partial or unavailable. It is `null` when nothing was reported. |
| `usage_total` | Copied from `employee_usage`: `total_tokens`, `total_is_lower_bound` and the session counts. It is `null` when the employee has no entry. |
| `accuracy` | `score` is the mean of `composite` over `employee_metrics` points with `gauge == "complete"`, rounded to 4 decimals. `incomplete_points` counts the excluded points, and `latest_score`/`latest_at` come from the newest complete point. `inputs` holds the per-input means (`token_prediction_accuracy`, `time_prediction_accuracy`, `completion` from `completion_factor`, and `token_efficiency`). With no complete points, `score`, `latest_*` and `inputs` are `null`. |

**Degradation.** When telemetry tables are absent, `telemetry.available` is false (or the keys are missing on an older server). In that case `character_stats` is `[]` and nothing is shown as zero. A recorded zero stays zero, and a missing value stays `null`.

**Display.** Stats are only ever shown in the pop-up and are never ranked; see UX-ROOMS-001 README section 6. This projection never sorts by a stat.

## Read-only guarantee

`rooms.py` imports no database or file API. `snapshot()` calls it inside the existing read-only (`mode=ro`, `query_only`) transaction, after the telemetry projection. Tests assert that the database bytes are unchanged with and without telemetry tables.

## Tests

`tests/dashboard/test_rooms.py` (17 tests) covers:
- All three contract vectors (`current-organization`, `cloned-sales-support-web`, `edge-cases`; `rooms_vectors.json` is a byte copy from `39761a6`), plus a new department appearing without code changes.
- The hard-coded-name scan.
- Unknown department and role, the unassigned room, inactive exclusion, stable seats and vacancies, shuffled-input determinism, and counts.
- `character_stats` with telemetry present (synthetic data and the UI-TELEMETRY fixture), absent and unavailable.
- Snapshot integration on a database without telemetry tables.

Run it with `PYTHONPATH=src python -B -m unittest discover -s tests`.
