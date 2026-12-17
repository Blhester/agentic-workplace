# Telemetry UX specification: usage, host visibility and performance trend lines

Status: **SPECIFICATION ONLY, NOT AN IMPLEMENTATION.** This document defines what the dashboard must show and say. UI-TELEMETRY-001 implements it against telemetry-snapshot-v1 and performance-metrics-v1. No code, styles or assets ship with this task.

Author: Casey (emp-0012), UX-TELEMETRY-001, virtual-workplace-telemetry.

## 1. Principles

1. **Records, not guesses.** Every value comes from /api/snapshot. Null means unavailable, and it is never drawn as 0.
2. **Text first.** Every state is conveyed by words plus a symbol. Color is supplementary, and every symbol has a text equivalent for assistive technology.
3. **No liveness claims.** Host presence is what was reported to the records, as of view time. It is never shown as "online", "running" or "connected".
4. **Growth, not competition.** Performance is shown as each person's own trend over time. No ranks, leaderboards, sorted score tables, "top performer" labels or cross-employee single-number comparisons appear anywhere.

## 2. Per-employee token usage

Source: snapshot employee_usage, with session_telemetry tokens_label per session.

### 2.1 Labels and exact wording

| Completeness | Badge text | Symbol | Value shown | Tooltip / screen-reader text |
| --- | --- | --- | --- | --- |
| observed | Observed | ● | "12,480 tokens" (input + output, with "in 10,200 · out 2,280" on detail) | "Observed usage: 12,480 tokens recorded by {source}." |
| partial | Partial | ◐ | "≥ 4,100 tokens (partial)" | "Partial usage: at least 4,100 tokens recorded; some counts are missing." |
| unavailable | Not reported | ○ | "Usage not reported" (never "0") | "No token usage has been reported for this work. This is not zero." |

- **Source line** under the value: "From API runner records" (executions) or "Reported by {host family}" (host report).
- **A recorded zero** is shown as "0 tokens (observed)" only when a record explicitly says 0.
- **Coverage on employee totals** comes from the employee_usage coverage counts, worded as "Observed for 3 of 5 sessions · 1 partial · 1 not reported". A total never sums unavailable sessions as zero. When coverage is incomplete, the total reads "≥ 18,200 tokens across 4 reported sessions".
- **Number format:** thousands separators. Never abbreviate below 100,000 (100,000 and above may show "128k" with the full value in the tooltip).
- **When telemetry is absent** (telemetry.available false), one panel notice reads "Usage telemetry is not enabled for this organization yet." There are no per-person zeros.

## 3. Host visibility at view time

Source: employee_presence. Freshness is relative to telemetry.view_time and telemetry.freshness_seconds.

| State | Badge text | Symbol | Secondary line |
| --- | --- | --- | --- |
| active-host-reported | Working in {Host family} | ◆ | "{host_label} · reported {relative time} ago" |
| active-host-unreported | Working · host not reported | ◇ | "Claimed task; no host has reported for this session" |
| active-stale-unverified | Working · last report {relative time} ago | ◈ (dimmed) | "Report older than {freshness}; activity not verified" |
| no-active-claim | No active claim | – | "No claimed task right now" |

- **Host family display names:** "Codex", "Grok Bot", "API runner", "Other host". host_label is shown verbatim, truncated at 40 characters with an ellipsis, and given in full in the tooltip.
- **"As of" timestamp:** every badge has the tooltip "As of {view_time, local time with zone}. Based on records, not a live process check." The panel footer keeps the existing "Recorded events · not live process checks" wording.
- **Multiple active sessions:** "Working in Codex +1" (one badge per family in the detail pane).
- **Forbidden words:** "Online", "Live", "Running now", "Connected", and green pulsing dots for host presence.

## 4. Performance trend line

Source: employee_metrics[].series, ordered by time ascending.

### 4.1 Chart

- **Placement:** in the employee detail pane only, under "Performance over time". It is never on the overview grid.
- **Axes:** the x-axis is session completion time (date labels). The y-axis runs 0–1, labeled "0", "0.5" and "1" (shown as 0–100%).
- **Series:**
  - **Composite:** a solid line, 2 px, and the primary series.
  - **The four inputs:** thin dashed lines with distinct dash patterns and symbols: token prediction accuracy (▲), time prediction accuracy (■), completion factor (●) and token efficiency (◆).
  - **Legend:** a toggle legend shows the inputs. The composite is always on. Inputs are off by default on mobile.
- **Incomplete points** (gauge incomplete or composite null):
  - The composite line breaks with a visible gap; it is never interpolated or drawn as 0.
  - A hollow marker "○ Incomplete" sits on the x position at the baseline.
  - The tooltip lists what is missing, for example: "Incomplete: actual tokens not reported" or "Incomplete: prediction committed after work began (late)".
  - Available inputs are still plotted on their own dashed lines.
- **Point tooltip:** "{project} / {task} · {date}", then "Composite 0.82", then each input with its value or "not available", then the completion status in words ("Done", "Rework needed", "Sent back").
- **Accessible alternative:** a "Show as table" toggle renders the same series as a chronological table (date, task, composite, four inputs, gauge) with no sorting by score.
- **Empty state:** "No scored sessions yet. Scores appear after a prediction is committed before work and the work is reviewed."
- **Weights:** a footnote reads "Composite = 30% token prediction accuracy + 25% time prediction accuracy + 30% completion + 15% token efficiency". The weights come from telemetry.weights, never hard-coded in copy.

### 4.2 Explicit exclusions

- No leaderboard, ranking, "best/worst", percentile or cross-employee comparison chart.
- No single summary score on desk badges, the directory or the overview metrics cards.
- The table view is not sortable by score. The default and only order is chronological.

## 5. Fit with the current Office and planned V2 rooms

### 5.1 Current Office (dashboard/index.html)

- **Desk in the isometric scene** (desks, .desk): add one compact host badge under the existing "Claimed task" line, as a symbol plus a short form ("◆ Codex", "◇ Host not reported", "◈ Stale", "– Idle"). The usage badge is not shown on desks, to avoid clutter. The desk aria-label appends the full presence sentence from section 3.
- **Team directory chips** (people, .person): the presence symbol before the name, with full text in the title and aria-label.
- **Employee detail pane** (details), in this order:
  1. Profile.
  2. "Presence": the full badge and as-of line.
  3. "Token usage": the total with coverage, then per-session rows showing usage label, source and prediction (predicted vs actual, and "Late prediction" text when flagged).
  4. "Performance over time": the trend line and table toggle.
  5. Existing assignments.
- **Overview metrics cards:** no new score card. An optional fourth card, "USAGE REPORTED", shows "{n} of {m} recent sessions" (coverage only).
- **Activity list:** usage and prediction events may appear as records, using the same wording.

### 5.2 Planned V2 responsibility rooms (virtual-workplace-v2-rooms)

- Room tabs (runtime-derived departments) do not show scores. A tab may show "{k} working" from presence counts (active-* states).
- Each V2 workstation seat shows the same compact host badge as a pixel-style plaque under the monitor. A vacant seat shows no badge.
- Selecting a seated character opens the same detail pane content as 5.1. The trend line lives only there.

### 5.3 Desktop and mobile

- **Desktop (above 900 px):** the detail pane sits beside the scene. The trend chart is full pane width with a height of about 180 px, with the legend inline above it.
- **Mobile (900 px and below, matching the existing breakpoint):**
  - The sidebar is hidden.
  - The detail pane stacks below the scene. Badges keep their symbol plus a short word, never a symbol alone.
  - The trend chart is full width with a height of about 160 px. It shows the composite only, with an "Inputs" toggle, and tap-to-inspect tooltips.
  - The table toggle is shown prominently.
- **Touch targets:** at least 44 px for badges, toggles and chart points.
- **Reduced motion:** no animated line drawing.

## 6. Acceptance checklist for UI-TELEMETRY-001

- Unavailable usage is never rendered as 0. Partial usage is marked with "≥" and "(partial)".
- All four presence states use the exact text above plus a symbol. No liveness words appear.
- Incomplete trend points are gapped and marked. Late predictions are named.
- No ranking or leaderboard UI exists anywhere.
- Badges fit the desk, directory chips, detail pane and V2 seats on desktop and mobile.
