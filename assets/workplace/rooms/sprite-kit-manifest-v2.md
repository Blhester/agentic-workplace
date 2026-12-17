# Contract: V2 rooms sprite kit and generation parts (revision 3, rooms-kit-2)

Owner: Maya (emp-0003), ART-ROOMS-001, project `virtual-workplace-v2-rooms`.
Consumers: Alex (emp-0002) for UI-ROOMS-001 and SPRITE-HIRE-001, Casey (emp-0012) for
UX review, Quinn (emp-0004) for QA-ROOMS-001. Revision 3 replaces revision 2 (submission
499, rejected for visual quality). The file name is unchanged because the plan
references it. Ids are kept where the meaning is the same; sizes, seat composition and
the generator version changed, as the change-control rule requires.

## Manifest

`assets/workplace/rooms/manifest.json` (version 3) is authoritative. Each `files[]` entry
has `id`, `file` (PNG, relative to `assets/workplace/rooms`), `width`, `height`
(native px), `kind`, `use` and `sha256`. Sprites up to 128x128 also have `svg` and
`svg_sha256` (the same pixels as rects). Seat layers have `layer`. Consumers MUST look
files up by `id` and SHOULD verify `sha256`.

## Required sprites (all present)

| id | Size | Purpose |
| --- | --- | --- |
| `room-shell` | 448 x 288 | Brick loft backdrop: beam, arched windows, shelving, print, cabinet, plants, pendants, plank floor with sun patches. Floor starts at y=132; first seat row at y=112. |
| `wall-tile` | 64 x 132 | Repeating brick wall band with beam and baseboard. |
| `floor-tile` | 48 x 32 | Repeating plank floor. |
| `decor-window`, `decor-bookshelf`, `decor-pendant`, `decor-plant`, `decor-art`, `decor-cabinet`, `decor-rug` | various | Optional decor for wider rooms; `decor-rug` (208 x 120) is a module underlay. |
| `workstation-back` | 96 x 96 | Seat layer 1: chair, base, desk rail, floor shadow. |
| `workstation-desk` | 96 x 96 | Seat layer 2: desk, frame, lit monitor, keyboard, mouse, lamp, mug, notes. |
| `workstation-vacant` | 96 x 96 | Complete empty seat: monitor and lamp off, chair tucked in. |
| `status-claimed`, `status-awaiting-review`, `status-no-claim`, `status-stale` | 16 x 16 | Status symbols. |
| `tab-trim`, `tab-selected`, `tab-sprig`, `tab-count` | small | Decorative tab styling. |
| `character-placeholder` / `character-placeholder-portrait` | 96 x 96 / 48 x 48 | Neutral placeholder. |

`workstation-front` (revision 2) is removed: the desk is now layer 2, under the character.
No sprite contains text or a department name. Rooms are department-agnostic; the UI
supplies the room name. No sprite's meaning depends on colour alone; status symbols
MUST always be rendered next to their text label.

## Seat composition

A seat is 96 x 96 native px. Stack `workstation-back`, `workstation-desk`, then the
character (seated sprite), all at the same origin. Vacant seats use `workstation-vacant`
alone. A module is 2 x 2 seats at offsets (0,0), (100,0), (0,104), (100,104). Scale only
by integers, with `image-rendering: pixelated`; 2x minimum (192 px per seat), which
meets the UX minimum desk sizes.

## Character generation

`generation-rules.md` defines the deterministic generation; `source/kit.py compose` is
the reference implementation. It writes the seated sprite (96 x 96) and portrait (48 x 48)
as PNG and SVG. `parts/parts.json` lists every option (palettes, 11 hair silhouettes,
7 tops, faces, facial hair, glasses, cue slots, cue lexicon) with its seed byte and the
layer order. Shapes are code in `kit.py`, not finished preset characters.

## Editable sources and provenance

- Source of truth: `source/kit.py` (Python standard library only). `kit.py build`
  regenerates every file, `parts.json`, the examples, the previews and the manifest.
- `preview/kit-sheet.png` and `preview/room-mockup.png` are for review only and not used at
  runtime.
- License: CC0 1.0. No third-party art, fonts or references are embedded.
- `.gitattributes` keeps text files LF and PNGs binary so checksums survive Windows
  checkouts.

## Change control

Changing ids, sizes, seat composition, parts.json structure or the generation rules
requires a new contract revision, and a new `generator_version` when any generated output
would change.
