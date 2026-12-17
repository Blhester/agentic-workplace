
# Contract: dynamic room derivation and tab state (v2, revision 2)

> Revision 2 (2026-12-16) adds section 12 (character stats projection), and section 13 binds seat rendering to the accepted ART-ROOMS-001 kit. Both are additive; sections 1-11 are unchanged.

Owner: Casey (emp-0012), UX-ROOMS-001, project `virtual-workplace-v2-rooms`.
Consumers: Alex (emp-0002) for DATA-ROOMS-001, SPRITE-HIRE-001 and UI-ROOMS-001;
Maya (emp-0003) for ART-ROOMS-001; Quinn (emp-0004) for QA-ROOMS-001.
Supersedes `room-grouping-tabs-v1.md` (a fixed room list). This file finalizes the
plan draft `room-grouping-tabs-v2.md` without changing its intent. It is a
specification, not an implementation.

The key words MUST, MUST NOT, SHOULD and MAY are used in their usual sense.

## 1. Inputs

The projection reads only the existing dashboard snapshot sources (read-only
SQLite `employees` rows plus the existing `tasks`, `sessions`, `executions`,
`avatar_requests` and `generated_at` data). For each employee it uses:

| Field | Source | Notes |
| --- | --- | --- |
| `id` | `employees.id` | Immutable, e.g. `emp-0012`. |
| `status` | `employees.status` | Only `active` employees are seated. |
| `department` | `definition.department` | Free text; may be missing, null or blank. |
| `role` | `definition.role` | Free text; fallback grouping key. |
| `name` | `definition.name` | Display only; never a grouping key. |

The projection MUST NOT read or write any other state and MUST NOT add mutable
state (no stored seat table, no room table, no cache file).

## 2. Grouping key

For each active employee:

1. `raw` = `department` if it is a string that is non-blank after trimming;
   otherwise `role` if non-blank; otherwise none.
2. `source` = `department`, `role` or `unassigned` accordingly.
3. `key` = Unicode NFKC normalization of `raw`, trimmed, internal whitespace runs
   collapsed to one space, then case-folded.

Employees with the same `key` share one room, regardless of `source` (a
department "Support" and a role-only "support" are the same room, so users never
see two tabs that look identical).

There MUST NOT be any hard-coded department names, room names, synonyms, merges
or ordering lists anywhere in code, configuration or tests other than test
fixtures. Grouping two different departments together is done by changing the
employee records, not code.

## 3. Room fields

| Field | Rule |
| --- | --- |
| `id` | `slug(key)`: Unicode NFKD decomposition with combining marks removed (so `Études` becomes `etudes`), lowercase; ASCII letters and digits kept; every other run of characters becomes `-`; leading and trailing `-` removed. If the slug is empty, equals the reserved id `unassigned`, collides with another room's slug, or exceeds 160 characters, append the first 8 hex characters of SHA-256 of the UTF-8 `key` (preceded by `-` when the slug is nonempty), shortening the slug as needed to fit 160 characters. Resolve collisions between final IDs deterministically with a numeric suffix, preserving unique initial IDs. |
| `label` | The trimmed, whitespace-collapsed `raw` text (original capitalization) of the member with the lowest employee id. |
| `source` | `department` if any member's key came from a department, otherwise `role`; `unassigned` for the fallback room. |
| `members` | Active employee ids in the room, ascending by id. |
| `seats` | See section 5. |
| `counts` | `{people, claimed, awaiting_review}`, computed from the same snapshot. |

The fallback room has `id: "unassigned"`, `label: "Unassigned"` (or `"No department or role"` when a real room's key is `unassigned`, so two tabs never share a label),
`source: "unassigned"` and exists only when at least one active employee has
neither a department nor a role.

## 4. Room order

Rooms are ordered by `key` using a locale-independent code-point comparison, then
by `id`. The `unassigned` room is always last. Order MUST NOT depend on
dictionary iteration order, database row order or the time of the request.

## 5. Seats

- A workstation module holds exactly 4 seats (2 x 2). A room has
  `max(1, ceil(people / 4))` modules.
- Members fill seats in ascending employee-id order: module 1 seats 1-4, then
  module 2, and so on. `seat_id` = `<room id>:<module number>-<seat number>`, for
  example `engineering:1-3`.
- Remaining seats in the last module are vacant: `employee_id: null`. Vacant seats
  MUST render as an empty complete workstation labelled "Vacant" and MUST NOT
  look like a person.
- Stability: employee ids are immutable and assigned in increasing order, so a
  new hire is appended after existing members of their room without moving
  anyone. When an employee leaves a room (inactive, or department changed), later
  members in that room move up one seat. This reflow is an accepted limitation:
  persisting seats would require new mutable state, which section 1 forbids.

## 6. Projection shape

Added to the snapshot response (field name `rooms`), alongside the existing
fields:

```json
{
  "rooms": [
    {
      "id": "engineering",
      "label": "Engineering",
      "source": "department",
      "members": ["emp-0002", "emp-0006", "emp-0007"],
      "counts": {"people": 3, "claimed": 1, "awaiting_review": 0},
      "seats": [
        {"seat_id": "engineering:1-1", "employee_id": "emp-0002"},
        {"seat_id": "engineering:1-2", "employee_id": "emp-0006"},
        {"seat_id": "engineering:1-3", "employee_id": "emp-0007"},
        {"seat_id": "engineering:1-4", "employee_id": null}
      ]
    }
  ],
  "rooms_basis": "department-then-role"
}
```

`claimed` counts members with at least one task recorded `in_progress`;
`awaiting_review` counts members with at least one task recorded `in_review`
(not dismissed). A member can count in both. If the snapshot cannot be read, no
`rooms` array is invented; the existing unavailable/stale handling applies.

## 7. Tab state (client)

- Exactly one selected room id at a time, kept in the URL hash as
  `#office/room=<room id>` (room id is URL-safe by construction).
- On load and on `hashchange`, select the room named in the hash. If it is missing,
  unknown or no longer present, select the first room in order and rewrite the
  hash with `history.replaceState`.
- Clicking a tab or pressing Enter/Space on it uses `history.pushState`, so
  Back/Forward move between rooms the user chose. Moving with arrow keys,
  Home or End selects the tab immediately (automatic activation) and uses
  `history.replaceState`, so arrowing through tabs does not flood the history.
- Tabs are re-rendered from `rooms` on every snapshot refresh (currently every 5
  seconds). The selected room is kept if it still exists. If it disappeared,
  select the first room, move keyboard focus to that tab if focus was on the
  removed tab, and announce the change in a polite live region.
- When there are no rooms (no active employees), render no tablist and show the
  empty state described in the UX specification.

## 8. Tab semantics

- Container: `role="tablist"`, `aria-label="Office rooms"`.
- Each tab: a `button` with `role="tab"`, `id="room-tab-<room id>"`,
  `aria-controls="room-panel"`, `aria-selected` true or false, roving `tabindex`
  (0 on the selected tab, -1 on others). Accessible name: `<label>, <people>
  people`, plus `, <n> claimed` and `, <n> awaiting review` when non-zero.
- Keys: Left/Right move to the previous/next tab and wrap; Home/End go to the
  first/last tab; Enter/Space activate; Tab leaves the tablist and enters the
  panel.
- Panel: one element, `id="room-panel"`, `role="tabpanel"`,
  `aria-labelledby` set to the selected tab's id, `tabindex="-1"`.

## 9. Status and avatar semantics (unchanged meaning)

- Claimed = at least one task recorded `in_progress`; not proof a process runs.
- Awaiting review = at least one task recorded `in_review`.
- No claim = no task recorded `in_progress`; never shown as "idle".
- Both Claimed and Awaiting review are shown when both apply.
- Status is always visible text plus a distinct symbol, never color alone.
- Avatar shown at a seat: the approved avatar if one exists; otherwise the neutral
  placeholder. A generated hire-time sprite that is still awaiting approval MUST
  NOT be shown at the desk.

## 10. Conformance vectors

`derivation-examples.json` in this folder holds input employee lists and the exact
expected `rooms` (ids, labels, sources, members, seats). DATA-ROOMS-001 SHOULD use
them as test vectors; QA-ROOMS-001 SHOULD check them. They include this
organization's current records and a differently structured organization of
customer representatives and website designers.

## 11. Change control

Changing any rule above requires a new contract version (`room-grouping-tabs-v3.md`)
reviewed by the consumers. Visual tuning that does not change the data shape,
ordering, ids or tab semantics MAY be made in the UX specification.

## 12. Character stats projection (revision 2, additive)

Added 2026-12-16 after the owner expanded UX-ROOMS-001 (Benjamin: "...how long they predicted for the current task ... how much time has elapsed since they started ... the token count ... for the current task as well as ... total ... their total accuracy score ... almost like opening the stats of a character with a little pop-up next to them").

This section is additive. Sections 1-11 keep their shape and meaning, so existing consumers are unaffected. The data comes from the virtual-workplace-telemetry snapshot keys (`telemetry-snapshot-v1.md`, `performance-metrics-v1.md`, SNAPSHOT-TELEMETRY-001 at `4e61984`, UI-TELEMETRY-001 at `d8c50f4`).

### 12.1 Shape

DATA-ROOMS-001 adds `character_stats` to the snapshot. It has one entry per active employee, ordered by employee id, and is never sorted by any stat. Like the telemetry keys, it is derived on read inside the same read-only transaction.

```json
{
  "character_stats": [
    {
      "employee": "emp-0006",
      "as_of": "2026-12-17T03:41:05Z",
      "current_task": {
        "project": "virtual-workplace-v2-rooms", "task": "DATA-ROOMS-001", "session": "session-...",
        "started_at": "2026-12-17T02:30:00Z",
        "predicted_seconds": 2700, "prediction_source": "this-session", "prediction_late": false,
        "elapsed_seconds": 1920, "elapsed_basis": "session-active-span-live",
        "earlier_sessions_seconds": 0, "earlier_sessions": 0,
        "tokens": {"total_tokens": 18240, "input_tokens": 15110, "output_tokens": 3130,
                   "label": "observed", "is_lower_bound": false, "sessions_counted": 1, "sessions_on_task": 1},
        "more_active_tasks": 0
      },
      "usage_total": {"total_tokens": 412960, "total_is_lower_bound": false, "sessions": 14,
                      "observed_sessions": 14, "partial_sessions": 0, "unavailable_sessions": 0},
      "accuracy": {"score": 0.8214, "basis": "mean-of-complete-composites", "scored_points": 6,
                   "incomplete_points": 1, "latest_score": 0.88, "latest_at": "2026-12-15T20:02:11Z",
                   "inputs": {"token_prediction_accuracy": 0.79, "time_prediction_accuracy": 0.84,
                              "completion": 0.93, "token_efficiency": 0.71}}
    }
  ]
}
```

`current_task` is `null` when the employee has no active session. When telemetry is unavailable (`telemetry.available` is false, or the key is absent on an older server), `character_stats` is omitted or empty. The pop-up then shows its unavailable states and never shows zeros.

### 12.2 Field mapping to virtual-workplace-telemetry

| Pop-up field | Source (snapshot path) | Exists verbatim? | Rule |
| --- | --- | --- | --- |
| Portrait, name, role, room | `employees[]` (`name`, `role`, `department`), `rooms[]` (section 6), kit `portrait_box` | yes | Approved avatar, else neutral placeholder portrait (section 9). |
| Presence pill | `employee_presence[]` (`state`, `host_family`, `signal_age_seconds`, `hosts`) | yes | UI-TELEMETRY-001 wording and symbols (◆ ◇ ◈ –). |
| Current task identity | `sessions[]` where `employee` matches and `status == "active"` (newest `created_at`), plus `tasks[]` for the title | yes | Two or more active sessions: show the newest and set `more_active_tasks` ("+1 more active task"). |
| **Predicted** | `session_telemetry[session].predicted_seconds` and `prediction_late` | yes, per session | If the active session has none, use the newest earlier session of the same employee and task that has one (`prediction_source: "earlier-session"`). Otherwise `null` and "No prediction". |
| **Elapsed** | `telemetry.view_time` minus `sessions[active].created_at` | **no: derive `elapsed_seconds`** | `session_telemetry.actual_seconds` is `null` while a session is `in-progress`, so DATA-ROOMS-001 computes the live span at `view_time`. This is the same basis (`session-active-span`) that time accuracy uses later. Unparseable times give `null` and "Unavailable". |
| Earlier time on the task | Sum of `session_telemetry.actual_seconds` for this employee's ended sessions on the same project and task | **no: derive `earlier_sessions_seconds`** | Shown as a secondary line ("+ 1h 05m in 2 earlier sessions"). It excludes suspended time, because resume creates a new session. |
| **Current-task tokens** | `session_telemetry[]` for this employee, project and task: `actual_tokens`, `input_tokens`, `output_tokens`, `tokens_label` | per session only: **derive the task sum `current_task.tokens`** | Sum only `observed` and `partial` sessions. `is_lower_bound` is true if any is `partial` or `unavailable`. If none reported, `null` and "Usage not reported". |
| **Total tokens** | `employee_usage[]` (`total_tokens`, `total_is_lower_bound`, `sessions`, `observed_sessions`, `partial_sessions`, `unavailable_sessions`) | yes | Shown as "≥ N" when `total_is_lower_bound`. `null` gives "Usage not reported", never 0. |
| **Total accuracy** | `employee_metrics[].series[]` (`composite`, `gauge`, `missing`, the four inputs) | **no: derive `accuracy`** | `score` = arithmetic mean of `composite` over points with `gauge == "complete"`, rounded to 4 decimals. Incomplete points are excluded and counted in `incomplete_points`. `latest_score` is the newest complete point. `inputs` are per-input means over the same complete points. No complete points gives `null` and "Pending". |
| Breakdown weights | `telemetry.weights` | yes | Never hard-coded. |
| As-of line | `telemetry.view_time` (= `generated_at`) | yes | "As of {local time with zone}. Records, not live process checks." |

### 12.3 Display rules (binding)

- Null is never 0. Partial is a lower bound ("≥", "(partial)"). Nothing in the pop-up claims a live process.
- The accuracy score, current-task tokens and total tokens appear **only inside the opened pop-up** (and the existing employee detail). They never appear on desks, tabs, the directory or the overview cards, and no list is ever ordered by them (UX-TELEMETRY-001 principle 4: no ranks or leaderboards). The single per-person accuracy number is an owner-requested addition, shown only in that person's own pop-up.
- The pop-up is a non-modal `role="dialog"` with `aria-labelledby` set to the name and `aria-describedby` set to the as-of line. The desk button has `aria-haspopup="dialog"`, `aria-expanded` and `aria-controls`. Escape, the close button or an outside click closes it and returns focus to the desk.

## 13. Rendering with the accepted kit (ART-ROOMS-001 submission 504, rooms-kit-2)

- Seat: 96x96 native. Stack `workstation-back`, `workstation-desk`, then the character, all at the same origin. Vacant seats use `workstation-vacant` with the text "Vacant". Render at integer scales only, 2x (192 CSS px) by default.
- Room backdrop: `room-shell` (448x288, floor at y=132), with `wall-tile` (64x132) repeated horizontally and `floor-tile` (48x32) repeated beyond it. The first seat row sits at native y=112 (desktop CSS padding-top 200 px at 2x).
- Portrait: 48x48, the crop (24,0,48,48) of the seated sprite, shown at 2x (96 px) in the pop-up frame.
- Status symbols: 16x16 kit icons, always next to their text.
- Legacy approved 32x48 avatars: show them in the portrait frame and use the neutral seated placeholder at the desk until a rooms-kit-2 sprite is approved through the avatar workflow (see SPRITE-HIRE-001).
