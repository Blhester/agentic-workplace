# V2 rooms Office view (UI-ROOMS-001)

The Office panel of the local dashboard now shows the workplace as **tabbed rooms**.
Every tab comes from `snapshot.rooms` (DATA-ROOMS-001, `room-grouping-tabs-v2.md`); the
browser never hard-codes a department, role or room name, so a new department appears as a
new tab on the next refresh and a room that empties disappears.

Each room is drawn with Maya's accepted brick-loft kit (ART-ROOMS-001, `assets/workplace/rooms`):
a 2x pixel-art stage, workstation modules of 96x96 seats, a plaque per seat with the recorded
status (Claimed, Awaiting review, No claim) and the reporting host, and dashed **Vacant**
plaques for the free seats of a module. Selecting a seated teammate opens the
**character stats** pop-up beside the seat (a bottom sheet under 600 px wide):

- **Current task: Predicted vs Elapsed** - the committed prediction, the time since the claim
  and a progress bar (terracotta and "over prediction" once elapsed passes the prediction).
- **Tokens: Current task vs Total** - observed or partial ("≥", lower bound) usage for the
  current claim and across reported sessions.
- **Total Accuracy** - the composite average of scored tasks with a four-input breakdown
  (weights from `snapshot.telemetry.weights`).
- Anything not recorded shows **—** with a short "unavailable / not reported / no prediction"
  note; null is never shown as zero and nothing is ranked.
- "Full telemetry →" moves focus to the existing details pane.

Statuses and host badges are **recorded**, not live process checks; "Claimed does not mean
executing" stays in the legend.

## Launch

```powershell
$env:PYTHONPATH = 'src'
python -B -m agentic_workplace.dashboard --organization <organization-dir> [--assets <workplace-assets-dir>] [--port 8765]
```

Open `http://127.0.0.1:8765/#office`. The selected room is kept in the URL as
`#office/room=<room-id>`, so reloads and shared links restore it; an unknown room falls back
to the first tab (the URL is replaced), and a room that empties while selected is announced
in the live region before the view moves to the first tab. A failed refresh keeps the last
snapshot with a "Live updates are unavailable" notice.

The kit is served read-only from the repository (`/assets/rooms/manifest.json` and
`/assets/rooms/<dir>/<file>.png`); only PNGs listed in the kit manifest whose sha256 still
matches are served. Approved generated seat sprites and portraits (SPRITE-HIRE-001
`display_assets()`) are served from `/api/room-sprite/<employee>/(desk|portrait)/<sha256>.png`
only while they are the displayed, approved art; pending proposals are never shown. Anything
missing, changed or unreadable falls back to the kit's neutral placeholder character.

## Keyboard and accessibility

- Tabs follow the ARIA tab pattern: Left/Right/Home/End move between rooms (replacing the
  history entry), Enter/Space or click selects (pushing one), Tab moves into the room.
- Seats are buttons (`aria-haspopup="dialog"`) whose accessible name carries name, role,
  status lines and the presence sentence. The pop-up is a non-modal dialog: Escape or × closes
  it and returns focus to the seat; Tab cycles inside it; clicking outside closes it.
- Room changes are announced in a polite live region. No animation is used; reduced-motion
  users also lose smooth tab scrolling.

## Tests

```powershell
$env:PYTHONPATH = 'src'; python -B -m unittest discover -s tests
```

- `tests/dashboard/test_rooms_ui.py` - static contract checks (no hard-coded room names, no
  markup strings, dialog/tab markup, still pixel art), kit and sprite routes (sha checks,
  404s, tampered kit), placeholder fallbacks.
- `tests/dashboard/test_rooms_browser.py` + `rooms_headless_check.cjs` - headless
  Chromium/Edge checks on two disposable fixture organizations (`rooms_fixture.py`): tabs
  equal `snapshot.rooms`, keyboard, URL restore, rooms appearing/disappearing on refresh,
  stale/unavailable data, pop-up content and placement, mobile sheet, many tabs, no page
  overflow at 1440, 768, 390 and 320 px wide. Skipped when no headless browser or Node is installed.
  Set `WORKPLACE_ROOMS_SCREENSHOTS=<dir>` to keep screenshots.
- The existing dashboard and telemetry browser checks were updated for the new Office markup
  (seats are `.rm-seat`; a seat with no claim shows "No claim" instead of a host badge).

## Limitations

- Seats reflow by module order from `rooms[].seats`; there is no drag-to-rearrange.
- Truncated task titles on plaques show their full text in the pop-up and the accessible
  name, not a hover tooltip.
- Only approved generated sprites are shown; until a hire's sprite is approved the seat uses
  the kit placeholder (and the pop-up a legacy avatar when one exists).
- Statuses, elapsed time and token counts are recorded values refreshed with the snapshot
  (every few seconds), not live process checks.
- Developed on an integration base that merges the accepted DATA-ROOMS-001, SPRITE-HIRE-001,
  ART-ROOMS-001 and UX-ROOMS-001 commits; this task's own diff touches only its allowed paths.
