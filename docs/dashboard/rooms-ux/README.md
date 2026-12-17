# Responsibility rooms: UX specification (UX-ROOMS-001)

Author: Casey (emp-0012), Game UI/UX Developer. Project `virtual-workplace-v2-rooms`.
Reviewer: Oliver (emp-0001). Status: **specification for review (revision 2), not an implementation.**
The running dashboard is unchanged by this document.

Companion files in this folder:

- [`room-grouping-tabs-v2.md`](room-grouping-tabs-v2.md): the binding data and tab-state contract.
- [`derivation-examples.json`](derivation-examples.json): conformance vectors (inputs and exact expected rooms).
- [`preview.html`](preview.html): a self-contained interaction mock that runs the contract's derivation over the example data and opens the character stats pop-up. It uses fictional statuses and telemetry numbers and makes no network calls. It draws with Maya's accepted kit art.
- [`preview-assets.js`](preview-assets.js): preview-only copies of the accepted ART-ROOMS-001 kit (submission 504, commit `36f8284`, CC0), embedded as data URIs. The characters are composed by the kit's own `kit.py` from each example id, role and department. Production reads `assets/workplace/rooms` through its manifest.

## 1. Owner direction this spec answers

Benjamin accepted the revised plan (PLAN-001, submission 495) with two required changes:

1. Room tabs are **derived at runtime from the live organization's departments and roles** and never hard-coded to this organization. A cloned organization of customer representatives and website designers must automatically get Sales/Support-style tabs.
2. Characters come from an **event-driven pipeline triggered by each hire** that generates a role-appropriate sprite (SPRITE-HIRE-001). This spec only covers how those sprites appear in rooms.

The earlier open questions (confirming a fixed six-room table, an optional All tab) are closed: there is no fixed table to confirm, and an All tab is not part of this release (section 9).

### Revision 2 (2026-12-16)

Oliver returned submission 498 (review 411) because the owner expanded the scope. Benjamin approved Maya's revised kit (ART-ROOMS-001 submission 504, accepted by Casey in review 410) and asked:

> "...now pass it off to our UI/UX dev to come up with the room tab plan as well as we need to come up with a way to view their stats in a cleanly show the stats that are being defined in the virtual-workspace-telemetry project. I want to be able to see how long they predicted for the current task they are working on and then next to it how much time has elapsed since they started, in addition i'd like to see the token count for the amount they have used for the current task as well as the amount they have used total, finally I'd like to see their total accuracy score so come up with a way to show these in a clean way almost like opening the stats of a character with a little pop-up next to them."

This revision binds the room tabs to the accepted kit (section 3) and adds the **character stats pop-up** (section 6). The derivation rules in section 2 are unchanged.

## 2. How rooms are derived (summary)

The contract is authoritative; in short:

1. Take every **active** employee from the snapshot.
2. Group by **department**; if the department is missing or blank, by **role**; if both are missing, put the person in **Unassigned** (shown only when someone is in it).
3. Departments match regardless of case, extra spaces and Unicode width forms ("Support", " support ", "SUPPORT" are one room). Different spellings ("Web Design" vs "Website Designer") stay separate; merging is done by editing employee records, never code.
4. Order rooms alphabetically by their normalized name, Unassigned last. This keeps tabs from jumping between refreshes.
5. Seat people in ascending employee-id order in complete 4-desk modules; pad the last module with **Vacant** desks.

### Worked example: this organization today (illustrative only)

From the registered records on 2026-12-16 this yields **8 rooms**:

| Tab | People | From |
| --- | --- | --- |
| Animation | Morgan (emp-0009) | department |
| Art | Maya (emp-0003), Rowan (emp-0011), Sienna (emp-0013) | department |
| Audio | Ellis (emp-0010) | department |
| Design | Casey (emp-0012) | department |
| Engineering | Alex (emp-0002), Jordan (emp-0006), Sam (emp-0007) | department |
| Game Design | Avery (emp-0008), Nico (emp-0014) | department |
| Planning | Oliver (emp-0001) | department |
| Quality | Quinn (emp-0004), Riley (emp-0005) | department |

This differs from the earlier hand-made six-room proposal on purpose: the records list Animation separately from Art and Design separately from Game Design. If Benjamin wants Morgan to share the artists' room, or Casey to sit with Game Design, the change is to set those employees' `department` in their records; the dashboard follows automatically. **Open decision for the owner (data, not code):** keep the eight rooms as recorded, or edit departments.

### Worked example: a cloned organization

| Tab | People | Why |
| --- | --- | --- |
| Operations | Planner | department |
| Sales | Kim | department |
| Support | Dana, Lee | "Support" and "  support " normalize to one room |
| Web Design | Pat, Rae | "Web Design" and "Web  Design" normalize to one room |
| Website Designer | Sky | no department, so grouped by role |
| Unassigned | Tao | no department and no role |

An inactive "Customer Success" employee is not seated, so no Customer Success tab appears. No code change is involved. Edge cases (slug collisions such as "R&D" vs "R-D", a real department named "Unassigned" (the fallback tab is then labelled "No department or role"), accents, more than four members) are in `derivation-examples.json`.

### Rooms appearing and disappearing

- A hire into a new department adds a tab on the next refresh (every 5 seconds today), in alphabetical position. Nothing else moves except tabs to its right.
- When a department's last active member leaves, its tab disappears. If it was selected, the first room is selected and the polite status region says, for example: "Audio no longer has active members. Showing Animation."
- Count changes update in place; the selected tab and scroll position are kept.

## 3. Layout

### Desktop (viewport width of at least 1024 px)

```text
+--------------------------------------------------------------------------------+
| THE OFFICE                                                [LIVE · 20:41:05 ET] |
| Your workplace                                                                 |
| [ Animation 1 ][ Art 3 ][ Audio 1 ][ Design 1 ][*Engineering 3*][ Game ... ] >  |
|   1 claimed                              1 claimed · 1 review                  |
+--------------------------------------------------------------------------------+
| Engineering · 3 people · 1 claimed                                             |
|  +-------- module 1 --------+                                                  |
|  |  [desk A1]    [desk A2]  |   Each desk: complete V2 workstation, avatar,    |
|  |  Alex         Jordan     |   name, status line(s) in text + symbol.         |
|  |  > Claimed: DATA-ROOMS.. |                                                  |
|  |  [desk A3]    [desk A4]  |                                                  |
|  |  Sam          Vacant     |                                                  |
|  +--------------------------+                                                  |
+--------------------------------------------------------------------------------+
```

- The tab strip sits directly under the Office heading, inside the existing Office panel. The existing sidebar views (Office overview, History, Inbox, Learnings) are unchanged; room tabs exist only in the Office view.
- The room scene shows only the selected room. Up to **2 modules per row** (8 desks); further modules wrap below. The scene never shrinks desks to fit; it grows vertically.
- The room's backdrop is Maya's accepted brick-loft `room-shell` (448x288 native, shown at 2x). It has an exposed brick wall, arched windows, shelving, pendant lamps, plants and a plank floor. `wall-tile` and `floor-tile` repeat beyond it for wide or tall rooms. Seat rows start at native y=112, so chairs overlap the baseboard as in OFFICE-DESIGN-002. Backdrop decoration never carries meaning and never names a department.

### Tablet (600 to 1023 px)

- One module per row. Tab strip scrolls horizontally (see section 4).

### Mobile (below 600 px)

- Tab strip scrolls horizontally with the selected tab scrolled into view.
- Each module becomes a single column of desks at 2x (192 px), or 2 columns from 430 px wide. The art keeps an integer pixel scale and the name plaque keeps the status text, so nothing is reduced to an unreadable size. The backdrop drops to 1.5x of the wall band only as decoration; seat art never goes below 2x.
- No page-level horizontal overflow at 320 px.

### Sizes

- Kit native sizes (ART-ROOMS-001 504, rooms-kit-2):

  | Piece | Native size | Rendered default |
  | --- | --- | --- |
  | Room shell | 448 x 288 | 2x (896 x 576) |
  | Seat (`workstation-back`, `workstation-desk`, character) | 96 x 96 | 2x (192 x 192) on every breakpoint |
  | Vacant seat | 96 x 96 | 2x |
  | Portrait (pop-up) | 48 x 48 | 2x (96 x 96) |
  | Status icon | 16 x 16 | 1x beside text on desks, 1x in the pop-up |

- A desk is the 192 px seat art plus a name plaque (name and status lines) overlapping its bottom 6 px. Integer scaling only (`image-rendering: pixelated`).
- 16 px between desks in a module (20 px between rows) and 40 px between modules.
- Touch targets (tabs, desks, scroll buttons) at least 44 x 44 CSS px.

## 4. Tab strip

- Each tab shows the room label and people count: **"Engineering 3"**. A second, smaller text line appears only when non-zero: "1 claimed", "1 review", or "1 claimed · 1 review". No color-only badges.
- Labels longer than 24 characters are truncated with an ellipsis visually; the full label is in the accessible name and a `title` tooltip.
- Selected tab: cream background, deep-teal 3 px bottom bar, bold label. Unselected: slate text on transparent. Hover: subtle sage underline. Focus: 3 px high-contrast outline offset 2 px, visible on both states.
- Overflow: when tabs exceed the width, the strip scrolls horizontally (scroll-snap to tabs), with previous/next buttons at the edges ("Previous rooms" / "Next rooms") that appear only while there is more to scroll. Arrow-key navigation scrolls the focused tab into view.
- Keyboard and screen-reader semantics are defined in contract section 8: tablist/tab/tabpanel, roving tabindex, Left/Right with wrap, Home/End, automatic activation, Enter/Space.
- URL: `#office/room=<id>`. Click/Enter push a history entry; arrow keys replace it (contract section 7). Shared links open the named room, or the first room if it no longer exists.

## 5. Desks and statuses

Each desk is one button whose accessible name summarizes the person, e.g. "Alex, Software Engineer. Claimed: Add a read-only runtime room projection. Opens details."

Visible status lines under the name, always text plus symbol:

| State | Symbol | Text | Meaning |
| --- | --- | --- | --- |
| Claimed | ▶ (play) | "Claimed: <task title>" (+N if more) | A task is recorded `in_progress`. Not proof a process is running. |
| Awaiting review | ◆ (diamond) | "Awaiting review" (+N) | A task is recorded `in_review`. |
| No claim | ○ (open circle) | "No claim" | No `in_progress` task is recorded. Never "idle". |
| Vacant seat | (none) | "Vacant" | Empty workstation, no avatar, not focusable. |

- When both Claimed and Awaiting review apply, show both lines.
- An execution record, when present, appears only in the detail panel as "Execution record: <status> since <time> (record, not verified liveness)".
- Status symbols come from Maya's kit and are always paired with the text above.

### Snapshot freshness

- **Live**: existing badge shows LIVE plus the snapshot time.
- **Stale** (refresh failed after a success): badge STALE with the last snapshot time; the room keeps rendering the last snapshot, with a one-line notice above the modules: "Showing the snapshot from 20:41:05 ET. Live updates are unavailable." Tabs still work.
- **Unavailable** (no snapshot yet or ever): no tabs and no desks; the panel says "Workplace data is unavailable. Retrying." Never sample data.
- **Empty** (snapshot has no active employees): no tabs; "No active employees are registered yet."

## 6. Selecting a person: the character stats pop-up

Clicking a seated person, or pressing Enter or Space on their desk, opens a small RPG-style **character sheet** right beside them. A second activation or Escape closes it. The full employee detail (tasks, sessions and the telemetry trend chart) stays one link away ("Full telemetry →").

### 6.1 Layout (desktop and tablet)

```text
          +----------------------------------------------+
  [seat]◄ | [portrait]  Jordan                       [×] |
          |  96x96     Multiplayer Networking Engineer   |
          |            (Engineering) (◆ Working in Codex)|
          | - - - - - - - - - - - - - - - - - - - - - - -|
          | CURRENT TASK        DATA-ROOMS-001 · Room ... |
          | +-PREDICTED-------+ +-ELAPSED---------+       |
          | | 45m             | | 32m             |       |
          | | committed before| | since claim 21:30|      |
          | [##########---------]  71% used · 13m left    |
          | TOKENS                                         |
          | +-CURRENT TASK----+ +-TOTAL-----------+        |
          | | 18,240          | | 412,960         |        |
          | | ● observed      | | all 14 observed |        |
          | TOTAL ACCURACY            average of 6 scored  |
          | +-[ 82% ] [■■■■■■■■□□] Composite 0.82 ...-+    |
          | ▸ Breakdown (four inputs, weights from data)   |
          | As of 22:41 ET · records, not live   Full →    |
          +----------------------------------------------+
```

- **Frame:** a 344 px card with a parchment fill and a double wood border (the kit palette: wood, deep wood, cream, teal, amber), plus a 10 px pointer toward the seat. There is no animation. Numbers use tabular figures.
- **Header:** a 48x48 portrait at 2x in a framed slot, the name, the role, a room badge (the tab label) and the presence pill. The pill uses UI-TELEMETRY-001 wording and symbols: ◆ "Working in Codex", ◇ "Working · host not reported", ◈ "Working · report stale", – "No active claim". The pill's title adds "Based on records, not a live process check."
- **Current task time (side by side):** a **Predicted** tile and an **Elapsed** tile, then a static progress bar of elapsed over predicted, with a text line:
  - under the prediction: "71% of prediction used · 13m left";
  - over the prediction: a terracotta bar and "▲ 17m over prediction (157%)". The meaning is in the text, not only the colour.
  - Notes: "committed before work", "late: committed after work began" (`prediction_late`) or "from earlier session". Elapsed shows "since claim at 21:30 ET" and, when present, "+ 1h 05m in 2 earlier sessions".
  - Empty states: "No prediction" (no bar), "No active task" in both tiles, and "Unavailable" when times can't be read.
- **Tokens (side by side):** a **Current task** tile (summed over this person's sessions on the task) and a **Total** tile.
  - Current-task notes: "● observed · 15,110 in · 3,130 out", "◐ partial (lower bound)" with "≥ 9,880", or "Usage not reported" with "○ not reported, never shown as 0".
  - Total notes: "all 14 sessions observed", or "≥ 233,400" with "observed 8 of 11 sessions".
  - Values are shown in full with thousands separators. From 1,000,000 up, the tile may abbreviate (for example "1.2M") with the full value in the title.
- **Total accuracy:** one prominent tile. It shows the score as a percentage (82%), a static 10-segment pixel meter, and "Composite 0.82 · latest 0.88 · 1 incomplete not counted".
  - The heading note reads "average of 6 scored tasks".
  - If no point is complete it shows **Pending**: "N tasks incomplete (missing prediction or usage). Scores appear once a prediction is committed before work and the work is reviewed." With no points at all it says "No scored tasks yet."
  - A collapsed **Breakdown** disclosure lists the four input averages with weights read from `telemetry.weights`.
  - The score is never shown on desks, tabs, the directory or the overview cards, and nothing is sorted or ranked by it.
- **Footer:** "As of {view_time} · records, not live process checks", and "Full telemetry →", which opens the existing employee detail with the trend chart.

### 6.2 Placement

- The pop-up anchors to the seat art. It prefers the **right** side (14 px gap), vertically centred on the upper part of the seat.
- If it would cross the right edge of the viewport (with an 8 px margin), it **flips left**. If neither side fits (narrow tablet), it goes **below** the seat, aligned to the seat's left edge.
- It is then **clamped** vertically and horizontally inside the viewport with 8 px margins, and the pointer follows the seat.
- It repositions on scroll and resize. It closes when the room tab changes, the example organization changes, or the person leaves the room on refresh. On refresh with the person still present, it stays open and updates in place.
- **Mobile (below 600 px):** a **bottom sheet**, full width, up to 78% of the viewport height, scrolling internally, with a grab handle. The page never scrolls sideways.

### 6.3 Keyboard and screen readers

- Each seated desk is a `button` with `aria-haspopup="dialog"`, `aria-expanded` and `aria-controls="pop"`. Its accessible name ends "Opens character stats."
- Opening moves focus to the pop-up's close button. Tab and Shift+Tab cycle through the pop-up's controls (close, Breakdown, Full telemetry).
- **Escape**, the close button or a click outside closes the pop-up and returns focus to the same desk.
- The pop-up is `role="dialog"` with `aria-modal="false"`, `aria-labelledby` set to the name heading and `aria-describedby` set to the as-of line. Each section is a labelled region ("Current task time", "Token usage", "Total accuracy score").
- Every state is words plus a symbol, and symbols are decorative. Text contrast is at least 4.5:1 on parchment and tiles. Targets are at least 44 px (the close button) or 32 px tall (the disclosure). The focus ring is 3 px black plus a white halo.
- There is no motion. The bar and meter are static, and `prefers-reduced-motion` is honoured.

### 6.4 Data and honesty rules

Every field maps to the virtual-workplace-telemetry snapshot (contract section 12.2). The values that aren't in the snapshot verbatim are small additive projections that DATA-ROOMS-001 computes on read (`character_stats`):

- `current_task.elapsed_seconds`: `view_time` minus the active session's `created_at`, because `actual_seconds` is `null` while a session is in progress;
- `current_task.earlier_sessions_seconds`;
- `current_task.tokens`: the per-task sum over `session_telemetry`, with a lower-bound flag;
- `accuracy`: the mean of complete composites, counts, the latest score and input means.

Null is never 0, partial is "≥", and no ranking or ordering by any stat exists.

The total accuracy number is an owner-requested addition to UX-TELEMETRY-001's "own trend, no single summary score" guidance. It is allowed only inside the person's own pop-up and detail, never as a comparison.

## 7. Avatars and hire-time sprites in rooms

- A desk shows the employee's **approved** rooms-kit-2 seated sprite if one exists, otherwise the kit's **neutral seated placeholder**. A legacy approved 32x48 avatar is shown in the pop-up portrait frame, while the desk keeps the placeholder body until a rooms-kit-2 sprite is approved. Never infer appearance from name or role at render time.
- SPRITE-HIRE-001 generates a role-appropriate sprite when someone is hired and submits it as an avatar proposal. **While that proposal is awaiting approval the desk keeps the placeholder** (or the earlier approved avatar). The detail panel may say "New avatar awaiting approval" when the snapshot exposes that state.
- After approval, the next refresh shows the new avatar. Approved avatars are never replaced automatically.
- Rendering never triggers generation and makes no model calls.

## 8. Accessibility checklist for UI-ROOMS-001 and QA-ROOMS-001

- Text contrast at least 4.5:1; symbols, focus outlines and the selected-tab bar at least 3:1 against their background.
- Every state is readable without color.
- Full keyboard path: sidebar → tabs (arrow keys) → Tab into the panel → desks in reading order (row by row, module by module) → detail → Escape back.
- Live region (polite) announces only room removals and stale/unavailable transitions, not every 5-second refresh.
- Respect `prefers-reduced-motion`: no tab-switch slide; any idle animation in the scene stops.
- Zoom to 200% and 400% keeps the tab strip usable (scrolls) and desks readable (mobile layout).
- Screen reader check (NVDA or Narrator on Windows): tab names include counts; selected state announced; panel labelled by the selected tab.

## 9. Not in this release

- **All / overview tab and person search:** not required by the owner; rooms keep the dashboard uncluttered. If later wanted, add as a separate first tab with a searchable list; the contract would get a new version.
- Drag-to-reassign seats or editing departments from the dashboard (the dashboard stays read-only).
- Room-specific decorations by department name (would require hard-coding names).

## 10. Handoff notes

- **Alex (DATA-ROOMS-001):** implement contract sections 1-6 and use `derivation-examples.json` as test vectors. The current snapshot already exposes `department`, `role`, `status` and `approved_avatar` per employee. Also add the additive `character_stats` projection (contract section 12), read-only and on read, with tests for: no active task, no prediction, an earlier-session prediction, partial and unavailable usage, two active sessions, no complete composite, telemetry unavailable, and an older snapshot without telemetry keys.
- **Maya (ART-ROOMS-001):** accepted (submission 504, review 410). The rooms use her manifest ids as listed in section 3.
- **Alex (UI-ROOMS-001):** sections 3-8 here plus contract sections 7-9, 12.3 and 13. Build the pop-up with DOM nodes and `textContent` (no `innerHTML`), reuse the telemetry helpers for presence and usage wording, and read the weights from `telemetry.weights`.
- **Quinn (QA-ROOMS-001):** verify the vectors, the cloned-organization case on a fixture organization, the keyboard path, the four freshness states, and 320/390/768/1440 px widths. For the pop-up, also check placement (right, left flip, below, clamp), the mobile sheet, Escape and outside-click focus return, every empty and partial state from section 6.1, and that no stat appears on desks or tabs.

## 11. Evidence and limits of this specification

- Derivation rules were checked by a reference script that generated `derivation-examples.json` and asserted, for every case, that each active employee is seated exactly once and room ids are unique. The script is not part of the deliverable.
- `preview.html` was checked in headless Microsoft Edge at 1440x900, 1024x700 and 390x844 (20 checks; see the submission evidence). It is an interaction mock with fictional statuses and telemetry numbers that uses the accepted kit art. It is not the production UI.
- Seat and room sizes are now measured against the accepted kit (section 3). The pop-up's colours and spacing are starting values for UI-ROOMS-001 to confirm at real scale.
- The telemetry field mapping was taken from the completed telemetry worktrees (SNAPSHOT-TELEMETRY-001 `4e61984`, UI-TELEMETRY-001 `d8c50f4`, UX-TELEMETRY-001 `50f75f6`), read only. QA-TELEMETRY-001 was still in progress, so field names should be re-checked if it changes them.

