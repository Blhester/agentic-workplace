# Workroom redesign: visual direction

![Illustrative office concept](workroom-concept.svg)

This is an original editable SVG design study, not an implemented interface or live organization data. The art and layout are original geometric vector/pixel-inspired work, dedicated to the public domain under CC0 1.0 (https://creativecommons.org/publicdomain/zero/1.0/). No third-party assets are included. The SVG itself is the editable source; no paid software or packages are needed to render or reuse it.

## Design direction

Warm timber, muted sage walls and a calm ivory canvas retain the recognizable isometric workplace while improving hierarchy. Put generous space between desks; place a short, stable status chip under each character instead of stacking long text bubbles. Keep names and descriptions adjacent to chips in the implementation; the mockup uses illustrative anonymous figures and no employee identities. A compact team-status panel and directory provide a reliable non-spatial alternative. Design workstations as repeatable modules. For larger teams, paginate or provide scrollable department sections instead of endlessly squeezing the room. Details and full task titles appear on focus or selection, not over neighboring desks.

## Truthful state mapping

- **Claimed** (green circle): at least one persisted task has `in_progress`; a claim alone is not evidence of an executing process. Show assignment title on selection.
- **Awaiting review** (amber square): a persisted task is `in_review`; show the task and review status, not an invented discussion or action. If multiple records exist, the directory should show both counts instead of hiding a review behind a claim.
- **No claim** (gray cross): there is no recorded `in_progress` task. This says nothing about whether the employee is idle, available or offline.
- **Execution record**: where an actual execution record exists, label its recorded status and timestamp separately. Do not call it verified current liveness; old records may be stale and a claim is not a process check.
- **Unavailable / stale**: retain the last good snapshot with its timestamp and a prominently labeled disconnected state; do not animate recorded events as if live.

Shapes and words accompany colors; maintain contrast and keyboard access. Do not invent progress, thinking, chats, working animations or agent-authored speech. If snapshot data supports several states, show explicit counts and let the user inspect details. Animation is optional deterministic client-side polish; no model calls are required.

## Implementation handoff

The mockup is a visual reference only: geometry, colors and type can be rebuilt in the existing dashboard renderer. Suggested palette: deep ink `#193a32`, sage `#a5bda9`, oak `#ad7855`, canvas `#f1f3ef`, claimed `#719b70`, review `#c49c4c` and neutral `#8d9990`. Treat the room as a scrollable scene with visible labels, accessible text alternatives, and a separately navigable employee list. On narrow screens stack the office and directory, let the scene scroll horizontally, and avoid hover-only disclosure. Before implementation, check actual contrast, test with the real number of staff and verify against current snapshot fields; this design has not been integrated or tested against live data.
