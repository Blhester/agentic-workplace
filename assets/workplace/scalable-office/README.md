# Scalable office: three studios of four

![Illustrative pixel-art concept with three connected four-workstation studios](three-pods-concept.png)

[Open the interactive concept](preview.html). It is a local, self-contained **design prototype** using fictional people and sample statuses; it does not read the organization or modify the dashboard. The image's characters and colored dots illustrate variety, not actual employee choices or live activity. The concept expands the warm, detailed four-workstation studio in [redesign v2](../redesign-v2/README.md), with a complete desk, monitor, keyboard and chair for every seat. This is a proposal for a twelve-person office, not an assignment of their real identities to seats.

## Why this layout

| Approach considered | Readability and effort |
| --- | --- |
| One ever-growing room, shrinking everyone to fit | Gives a single picture but quickly makes desks, people and labels too small or overlapping. |
| One large room with free pan and zoom | Keeps a detailed scene, but searching and keeping the whole team's status in view become harder; collision, camera and deep links add implementation effort. |
| **Connected four-seat studios plus directory** | Repeats a comfortable, complete workstation module, keeps a searchable team-wide view, and lets a person or studio be found without shrinking the art. A focused studio view can be added later. |

Choose the third option. The illustration provides the visual direction, while the prototype tests the team-wide directory and filters using twelve examples. These are distinct artifacts: **the picture is not an interactive tilemap**, and in the prototype a studio filter changes the directory only; the image stays a global overview. The zoom buttons enlarge that image and the image region can scroll. Names are selectable in the directory, where a detail card displays the example's studio and state.

## The count and growth rule

A studio holds exactly four complete workstations, laid out as two rows of two. The first arrangement is explicit:

| Studio | Four independent seats | Total so far |
| --- | --- | ---: |
| 1 | A1, A2, A3, A4 | 4 |
| 2 | B1, B2, B3, B4 | 8 |
| 3 | C1, C2, C3, C4 | 12 |

Seat codes are design identifiers, not assignments in the current database. Keep each seat large enough for a desk, a distinctive avatar and a readable status; maintain clear space between workstation footprints. Keep a stable mapping from immutable employee ID to a seat, preserve vacancies instead of reseating everyone, and use the next available seat for a hire. A thirteenth person starts a fourth four-seat studio, D1; employees 14–16 occupy D2–D4. Further hires add E1–E4, then F1–F4, and so on. This mapping and dynamic expansion are proposed behavior, not functionality in the prototype or existing runtime. Vacant seats must be visibly vacant and never represented as employees.

Keep an **All** view searchable by name, with each employee's text state and a compact team summary, independent of the currently selected studio; typing a search in the prototype returns to All. Studio filters narrow the directory to four people. For larger teams, allow the studio filter strip and directory to scroll or paginate without reducing workstation or label size; search remains organization-wide and every employee remains reachable. For production, select a person to open their recorded task and session details and locate their studio, and select a studio to show a large, complete four-desk scene. The illustration here does not implement that focused scene, actual seat persistence, status counts, or dynamic additions.

At narrow widths, put the directory before the illustration, retain a two-column list where it fits and switch to one column on very small screens; allow the illustration itself to scroll when zoomed. Use buttons, visible keyboard focus, descriptive labels, text alongside symbols and colors, and large touch targets. Do not depend on color to convey state. Check the final production implementation with keyboard, screen reader, contrast and resize testing; these have not all been established by this prototype.

## States and personal appearance

Use only data actually available from the snapshot:

- **Claimed** means at least one task is recorded `in_progress`. It does not prove that an agent or process is running.
- **Awaiting review** means a task is recorded `in_review`; show this alongside a claim when both apply, with counts or details when there are multiple tasks.
- **No claim** means the snapshot records no `in_progress` task for that person; it does not mean the person is idle.
- Execution information is a timestamped **execution record**, not verified present liveness. Do not invent thinking, conversations or actions. On failed refresh, explicitly mark the last successful snapshot as stale and show its time; if no snapshot exists, show unavailable instead of sample data.

The current dashboard's `generated_at`, tasks, sessions and executions support these distinctions, and its documented connection behavior already keeps and labels a last successful snapshot. The prototype's labels and dots are examples only; it does not connect to those records.

Character appearance must come from each employee's actual request through the existing [avatar workflow](../../../docs/avatar_workflow/README.md), not inference from their role or a figure in this artwork. Keep an approved avatar until its replacement is approved, and use an appropriate neutral fallback when no approved avatar exists. A future reusable catalog of consistent body, skin, hair, clothing and accessory layers would let an artist honor requests without inventing them. No such editor, new asset library, animation, or employee choice is included here. Browser rendering of approved local art requires no model calls.

## Provenance and validation

- `three-pods-concept.png` was generated for this task with the built-in image-generation tool, using the previously generated [four-desk concept](../redesign-v2/workplace-concept.png) as the visual reference. The [complete prompt](generation-prompt.txt) is included. The PNG is the original generated output and contains no knowingly incorporated third-party art. It is a flattened illustration, not editable layers, sprites or production-ready animation; implementation needs independently editable, consistently sized assets and documented licenses.
- `preview.html` is an original browser prototype with no network requests or external dependencies. Its twelve labels, assignments, status symbols and art are fictional. It is not integrated into the running dashboard.
- Visually inspected the illustration and screenshots of the prototype at desktop and 390×844 mobile sizes. A headless Chromium check at 1440×900 and 390×844 confirmed all 12 example records, image loading, a four-person studio filter, person selection, search including an empty result, 125% image zoom, and no page-level horizontal overflow at those sizes. A further 320-pixel check confirmed no page-level overflow, organization-wide search after choosing a studio, and retained keyboard focus after selecting a person. The prototype can scroll vertically and the enlarged image has its own scroll region.
- The check does not establish that actual employee data, seats, avatar preferences, room navigation, live statuses, screen-reader behavior, or a production build work. These require implementation and separate testing; the user's current dashboard is unchanged by this design deliverable.
