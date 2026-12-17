# Snapshot telemetry (SNAPSHOT-TELEMETRY-001)

`/api/snapshot` (`agentic_workplace.dashboard.snapshot`) now adds five keys
from `src/agentic_workplace/dashboard/telemetry.py`. The existing keys
(`generated_at`, `employees`, `projects`, `tasks`, `sessions`,
`executions` and `activity`) keep their shape and meaning.

Contracts: `telemetry-snapshot-v1.md` and `performance-metrics-v1.md`
(project virtual-workplace-telemetry). The records come from
RUNTIME-TELEMETRY-001 (`src/agentic_workplace/telemetry.py`).

## Ground rules

- **Read-only, on read.** The projection runs inside the snapshot's
  read-only (`mode=ro`, `query_only`) transaction. Scores are derived from
  SQLite records each time. Nothing is stored or written, and no tables are
  created.
- **Null means unavailable.** Missing token usage is `null`, never `0`. A
  `0` appears only when a record says 0 (for example an API-runner
  execution with zero tokens).
- **Honest empty state.** When any of the four telemetry tables
  (`session_hosts`, `session_predictions`, `session_usage_reports`,
  `session_outcomes`) is missing, `telemetry.available` is `false` and
  the four lists are empty. This holds even when `executions` has tokens,
  as the contract requires. Older databases and reduced table shapes are
  tolerated: absent columns read as `null`.
- **Fail closed.** If telemetry records cannot be read (a SQLite or data
  error), the existing keys are still returned. Telemetry is then reported as
  unavailable with `telemetry.error`.

## Keys

### telemetry

`{ available, view_time, freshness_seconds, weights, completion_factors }`

- `view_time` equals `generated_at`. Presence is computed against it.
- `freshness_seconds` is 900 (15 minutes, the proposed threshold and an
  owner decision).
- `weights` are the proposed composite weights: token prediction accuracy
  0.30, time prediction accuracy 0.25, completion 0.30 and token efficiency
  0.15.
- `completion_factors` are the proposed penalty multipliers: done 1.0,
  rework-needed 0.8 and sent-back 0.5.
- The UI should read the weights from here rather than hard-coding them.

### employee_presence (one entry per employee, ordered by employee ID)

`{ employee, active_sessions, state, host_family, host_label, last_signal_at,
signal_age_seconds, as_of, hosts }`

| state | rule |
| --- | --- |
| `active-host-reported` | At least one active session has a host signal no older than `freshness_seconds` at `view_time`. |
| `active-stale-unverified` | Active sessions have host signals, but none is fresh or none has a parseable time. |
| `active-host-unreported` | Active sessions exist, but none has a host row or an API-runner execution. |
| `no-active-claim` | The employee has no active session. A suspended or submitted session's host does not count. |

- The signal time is the later of `last_heartbeat_at` and `reported_at`
  from `session_hosts`. An API-runner session without a host row is
  attributed to `api-runner` (`source: api-runner-record`), using its
  execution's `created_at`.
- The top-level `host_family`, `host_label` and `last_signal_at` come from
  the freshest signal. `hosts` lists every active session's signal (with
  `fresh`) for "Codex +1"-style displays.
- `as_of` is `view_time`. A state is a reported signal, not proof of a live
  process.

### session_telemetry (one entry per session, newest first)

The contract fields are `session`, `employee`, `project`, `task`,
`source`, `provider`, `model`, `host_family`, `host_label`,
`host_reported_at`, `last_heartbeat_at`, `predicted_tokens`,
`actual_tokens`, `tokens_label`, `predicted_seconds`, `actual_seconds`,
`time_basis`, `outcome` and `prediction_late`. These additive fields are
also included: `status`, `input_tokens`, `output_tokens`, `host_source`
and `prediction_committed_at`.

- **Usage source.** An `executions` row is the native source (`api-runner`).
  `usage_complete = 1` reads as `observed` and `0` as `partial`. Without
  one, the latest `session_usage_reports` row is used (`host-report`).
  Otherwise the source is `none` and the usage is `unavailable`.
- **actual_tokens** is input + output. For `partial` it is the sum of the
  counts that are known, which is a lower bound. With no counts, it is
  `null` and the label is `unavailable`. An `observed` record missing one
  count is downgraded to `partial`.
- **actual_seconds** runs from the session's `created_at` to its `ended_at`
  (`time_basis: session-active-span`). Suspend ends a session and resume
  creates a new one, so this span never includes suspended time. Active
  sessions are `in-progress` and unparseable times are `unavailable`;
  both have `null` seconds.
- **outcome.** A review rejection (`sent-back`) cannot be overridden.
  Otherwise the latest explicit report (`done` or `rework-needed`) wins
  over a review acceptance (`done`). This mirrors
  `telemetry.effective_outcome`.

### employee_usage (one entry per employee)

`{ employee, sessions, observed_sessions, partial_sessions,
unavailable_sessions, reported_sessions, sources, input_tokens, output_tokens,
total_tokens, total_is_lower_bound }`

- Totals add only observed and partial sessions. A total is `null` when
  nothing was reported.
- `total_is_lower_bound` is true when any session is partial or unavailable
  ("≥ N tokens").

### employee_metrics (one entry per employee, ordered by employee ID, not by score)

`{ employee, series: [ { session, project, task, at, token_prediction_accuracy,
time_prediction_accuracy, completion_status, completion_factor,
token_efficiency, composite, gauge, missing } ] }`

- **Points.** A point is a non-active session with a committed prediction or
  a recorded outcome. Pre-telemetry sessions with neither are not points.
  Sessions with an outcome but no prediction do appear, as incomplete, so
  omitting a prediction cannot hide a result.
- **at** is the session's `ended_at`, or else its latest outcome time, or
  else `created_at`. Points are in ascending time order. Ties keep claim
  order, and points with unparseable times come last with `at: null`.
- **Inputs** (rounded to 4 decimals):
  1. `token_prediction_accuracy = max(0, 1 - |actual - predicted| / max(predicted, 1))`.
     This uses observed tokens only.
  2. `time_prediction_accuracy` is the same ratio over `actual_seconds` and
     `predicted_seconds`.
  3. `completion_factor` is 1.0, 0.8 or 0.5 from `completion_status`.
  4. `token_efficiency = min(1, predicted / max(actual, 1))`.

  Dividing by the prediction keeps large legitimate tasks comparable with
  small ones.
- **composite** is `sum(weight * input)`. It is present only when all four
  inputs exist and the prediction was not late, and then `gauge` is
  `complete`. Otherwise `composite` is `null`, `gauge` is
  `incomplete` and `missing` names the reasons:
  - `prediction`
  - `prediction-late`
  - `actual-tokens`
  - `actual-tokens-partial`
  - `actual-seconds`
  - `outcome`

  An incomplete point never has a partial or zero composite. Inputs that are
  available are still reported so the UI can plot them.
- No ranks, percentiles or cross-employee orderings are produced.

## Notes for UI-TELEMETRY-001

- Draw a gap for `composite: null`. Do not interpolate it or draw it as 0.
  Use `missing` for the "Incomplete: ..." tooltip.
- Use `telemetry.weights` for the footnote, `tokens_label` for usage
  badges, and `hosts` for multi-session presence.
- Tolerate snapshots without these keys (older servers).
- `session_telemetry` lists every session, the same as `sessions` does.
  With the live roster that is about 575 sessions. A disposable copy of the
  live database with empty telemetry tables projected in about 0.04 s.

## Tests

`tests/dashboard/test_telemetry_snapshot.py` (20 tests) covers:

- pre-telemetry and partial-table databases, unchanged existing keys, and
  reduced legacy shapes;
- contract fields, scoring math, size normalization and penalty multipliers;
- incomplete gauges (missing usage, outcome or prediction; partial usage;
  late predictions; active sessions);
- API-runner versus host-reported usage and recorded zeros;
- usage coverage and presence states against `generated_at`, including
  stale, unreported, multi-session and unparseable cases;
- chronological series with gaps and no leaderboard;
- a real engine lifecycle (predict, host, usage, submit, reject giving
  sent-back, re-claim, accept giving done).

`tests/dashboard/__init__.py` makes `python -m unittest discover -s tests`
also run the dashboard tests.

# Dashboard UI (UI-TELEMETRY-001)

The Office view now shows host presence, token usage and per-employee
performance trend lines from the keys above. It implements Casey's accepted
specification (UX-TELEMETRY-001, `docs/dashboard/telemetry-ux/README.md` on
`telemetry/ux-telemetry-001`). The changes are in `dashboard/index.html`,
`dashboard/app.js` and `dashboard/style.css`. The server and snapshot code are unchanged.

## Where things appear

- **Desks** (isometric scene): one compact host badge under the "Claimed
  task" line, showing "◆ Codex", "◆ Codex +1", "◇ Host not reported",
  "◈ Stale" or "– Idle". The desk's accessible name adds the full presence
  sentence. Desks never show usage or scores.
- **Team directory chips**: the presence symbol before the name. The full
  text is in the chip's title and accessible name.
- **Scene footer**: a symbol key (shown only when telemetry is available).
  The text now reads "Claimed does not mean executing · host badges are
  reported records, not live process checks".
- **Employee detail pane**, in this order: profile, Presence, Token usage,
  Performance over time, then the existing assigned work and sessions.
- **Overview cards**: unchanged at three. The optional "USAGE REPORTED" card
  was not built, because the owner has not asked for it.

## States and wording

The wording and symbols follow the specification exactly.

- **Presence** (`employee_presence`):
  - ◆ "Working in {family}" (with " +N" for more active sessions), then
    "{host_label, cut at 40 characters with …} · reported {age} ago".
  - ◇ "Working · host not reported".
  - ◈ "Working · last report {age} ago", dimmed, then "Report older than
    15 minutes; activity not verified". The window comes from
    `freshness_seconds`.
  - – "No active claim".
  - Every badge's title ends "As of {view_time, local with zone}. Based on
    records, not a live process check."
  - When there are several active hosts, the detail pane shows one badge
    per family, built from `hosts`.
  - Family names are Codex, Grok Bot, API runner and Other host.
- **Usage** (`tokens_label` and `employee_usage`):
  - Observed (●) shows "12,480 tokens", plus "in · out" when both are known.
  - Partial (◐) shows "≥ 4,100 tokens (partial)".
  - Not reported (○) shows "Usage not reported", never 0.
  - "0 tokens (observed)" appears only when a record says 0.
  - The source line reads "From API runner records" or "Reported by {family}"
    ("Reported by a host" when no host row exists).
  - The employee total reads "≥ N tokens across K reported sessions" when
    coverage is incomplete, with "Observed for X of Y sessions · P partial ·
    U not reported".
  - Values of 100,000 and above may read "128k", with the full value in the
    title.
  - The pane lists the five most recent sessions, each with its prediction
    versus actual and "Late prediction: committed after work began" when
    flagged.
- **Performance over time** (`employee_metrics[].series`):
  - The chart is an inline SVG. The y-axis runs 0 to 1, labeled 0, 0.5 and 1.
    The x-axis shows points in chronological order, evenly spaced, with
    completion dates on the first, middle and last ticks.
  - The composite is a solid 2 px line. It breaks at every incomplete point,
    is never interpolated and is never drawn as 0. A hollow "○" marker sits
    at the baseline for each incomplete point.
  - The four inputs are dashed lines with ▲ ■ ● ◆ markers. They are on by
    default on desktop, and the mobile default is the composite only (the
    "Inputs" toggle shows them). Each input can be toggled on its own.
  - Point tooltips (SVG `<title>`, plus a live "inspect" panel for tap,
    click and keyboard focus) read:
    - "{project} / {task} · {date}"
    - "Composite 0.82", or "Incomplete: …" built from `missing` (for example
      "prediction committed after work began (late)" or "actual tokens not
      reported")
    - each input's value or "not available"
    - "Done", "Rework needed" or "Sent back"
  - "Show as table" renders the same series as a chronological table that
    cannot be sorted.
  - The footnote is built from `telemetry.weights` ("Composite = 30% token prediction
    accuracy + …"). No weight is hard-coded.
  - With no points, the empty state reads "No scored sessions yet. …".
  - There is no single-number summary, rank or leaderboard anywhere.
- **Unavailable telemetry**: a single notice replaces the three sections.
  - When `telemetry.error` is set, it reads "Usage telemetry could not be
    read from the records: {error}".
  - Otherwise (including older servers whose snapshots lack the telemetry
    keys entirely, or malformed values), it reads "Usage telemetry is not
    enabled for this organization yet."
  - Desks and chips then show no presence badge, and no per-person zeros
    appear.
  - A display error in the telemetry code is caught, so it can never break
    the Office, History, Inbox or Learnings views.

## Reuse by the V2 responsibility rooms

`app.js` exposes a frozen `window.WorkplaceTelemetry`. It needs only
`document`, no app globals, and every element it builds uses `tm-*` classes:

- `read(snapshot)` and `notice(view)` / `noticeElement(view)` normalize a snapshot.
- `presenceInfo(presence, view)`, `presenceBadge(info, {compact})` and
  `presenceSection` cover presence. A V2 seat plaque is
  `presenceBadge(info, {compact: true})`, and a room tab can count `active-*` states.
- `usageInfo(item)`, `usageBadge`, `usageSummary(usage)` and `usageSection` cover usage.
- `trendChart(employeeId, series, view, {mobile, name})` and
  `detailSections(employee, view)` build the same detail content as the Office pane.
- `missingText`, `weightsText`, `pointLines` and `guard` are helpers.

Toggle states (inputs, hidden inputs, table and inspected point) persist per
employee across the five-second refresh.

## Accessibility, layout and motion

- Every state is shown in words plus a symbol, and symbols are
  `aria-hidden`.
- The chart is labeled and described (point counts, the number of gaps, the
  0–100% scale), and its points are keyboard-focusable buttons.
- Toggles use `aria-pressed` or `aria-expanded`, and focus is restored after a
  refresh.
- Toggles, directory chips and chart points are at least 44 px. There is no
  animation, and a `prefers-reduced-motion` rule pins this.
- Desktop (above 900 px): the pane sits beside the scene, and the chart is
  about 180 px high.
- Mobile (900 px and below): the pane stacks below the scene and the chart is
  about 160 px high. "Show as table" is a full-width control, and the table
  scrolls inside its own wrapper, so the page never scrolls sideways.

## UI verification

- `tests/dashboard/test_telemetry_ui.py` (7 tests) covers:
  - the exported helpers and the exact specification wording and symbols;
  - no liveness words, ranking or sorting, and no `innerHTML`;
  - weights that are not hard-coded, three overview cards with no "USAGE
    REPORTED" card, and the CSS rules for 44 px targets, the 900 px
    breakpoint and reduced motion;
  - a contract test that the snapshot supplies every field the UI reads,
    using the shared synthetic fixture.
- `tests/dashboard/test_telemetry_browser.py` (2 tests) uses the same mechanism as
  `test_browser.py`:
  - the real dashboard handler serves a disposable fixture
    (`tests/dashboard/telemetry_fixture.py`);
  - a headless Edge/Chromium runs with a temporary profile and
    `CREATE_NO_WINDOW`;
  - the dependency-free DevTools script
    `tests/dashboard/telemetry_headless_check.cjs` runs under
    `node --experimental-websocket`;
  - it skips cleanly when the browser, Node or art fixture is missing;
  - `WORKPLACE_DASHBOARD_SCREENSHOTS` saves desktop and mobile screenshots,
    including the detail pane and the trend chart.
  - **Layout pass:** 38 checks at 1440x900 and then 390x844, covering:
    - desk, chip and detail wording; gap geometry (two composite segments
      over four complete points and three baseline markers); tooltips; the
      weights footnote; the table and toggles surviving a refresh;
    - no ranking, liveness words or animation, and the other views still
      navigating;
    - on mobile: no page overflow, the pane stacking, the 160 px
      composite-only chart, 44 px targets, the full-width table toggle and
      tap-to-inspect.
  - **Fallback pass:** 11 checks covering the helper wording for every state,
    snapshots without telemetry keys, `available: false`, `telemetry.error`,
    malformed values, and recovery.
- The full suite is
  `PYTHONPATH=src;tests python -B -m unittest discover -s tests`. See the
  UI-TELEMETRY-001 submission for the recorded counts and timings.
