# V2 responsibility rooms: sprite kit (ART-ROOMS-001, rooms-kit-2)

Author: Maya (emp-0003), Pixel Artist and Animator. Project `virtual-workplace-v2-rooms`.
Reviewer: Casey (emp-0012). Status: **art for integration, not a working dashboard.**
The running dashboard and `assets/workplace/manifest.json` are unchanged.

![Kit sheet](preview/kit-sheet.png)

## Revision 2 (after owner review of submission 499)

Benjamin rejected the first kit's visual quality on 2026-12-16 ("What happened to our
original design ... revise the sprite designs to be more complex and look a lot better").
Casey's review on submission 499 listed the gaps against OFFICE-DESIGN-002. This
revision redraws every sprite as real pixel art: selective dark outlines, hue-shifted
4-tone ramps (warm highlights, cool violet shadows), dithered transitions and textures
(brick, wood grain, mesh, knit, rug weave). Seats, characters and the room are about
twice the previous resolution.

## Direction: OFFICE-DESIGN-002

The target is the V2 concept (`assets/workplace/redesign-v2/workplace-concept.png`): a
warm loft studio. The kit keeps its elements and palette (warm wood, slate, deep teal,
cream, sage, brick):

| OFFICE-DESIGN-002 | Kit |
| --- | --- |
| Exposed red brick walls, ceiling beam | `room-shell`, `wall-tile`: per-brick tone variation, mortar, chips, ambient occlusion under a wood beam, baseboard |
| Tall arched black-framed industrial windows, city and tree view, daylight on the floor | Two arched windows with mullions, glass glare, skyline with lit windows, trees, stone sills, dithered sun patches on the floor |
| Open dark-metal shelving with books, boxes, trailing plants | `decor-bookshelf`: books of varied height and colour (some leaning), storage boxes, pothos with vines |
| Dark green pendant lamps | `decor-pendant` with warm dithered glow |
| Large potted plants, framed print | `decor-plant` (monstera with leaf slits), `decor-art` landscape print, `decor-cabinet` with plant and binder |
| Warm hardwood plank floor, green rug | Plank floor with grain, seams and board tones; `decor-rug` sage rug with cream and teal border |
| Wood-top desks on black metal frames, black monitors and chairs, mugs, books, plants | 96x96 seat: grained wood desk with bevel and edge, black frame and rail, angled monitor with lit code UI and screen glow, mechanical keyboard, mouse and pad, green desk lamp with light pool, mug with steam, sticky notes, black mesh ergonomic chair with armrests, gas lift, five-star base and casters, floor shadow |
| Friendly, diverse, expressive people with headphones, beards, distinct hair | Generated seated characters: 11 hair silhouettes with shine, 7 layered tops, 4 eye, 3 brow and 4 mouth styles, blush, freckles, facial hair, glasses, 10 role cues |

**Intentional difference:** the concept is isometric. The kit uses a front three-quarter
view so that seats tile into 2x2 modules and any number of rooms and desks can be laid
out on a simple grid. Faces stay visible because people face the viewer, and monitors
are angled so the lit screen shows.

## Contents

| Path | What |
| --- | --- |
| `manifest.json` | Authoritative list of sprites (version 3) with sizes, layers, uses and SHA-256 for every PNG and SVG. |
| `sprite-kit-manifest-v2.md` | Kit contract for engineering and QA (contract revision 3). |
| `generation-rules.md` | Deterministic, role-appropriate character generation rules (art side of `hire-sprite-pipeline-v1.md`). |
| `source/kit.py` | Editable source and reference compositor (`build`, `compose`), Python standard library only. |
| `environment/` | Room shell, wall and floor tiles, decor pieces, workstation chair layer, desk layer, vacant seat. |
| `status/` | Claimed, awaiting review, no claim, stale symbols (always used with text). |
| `tabs/` | Decorative tab trim, selected bar, sprig and count badge. |
| `characters/` | Neutral seated placeholder and portrait. |
| `parts/` | `parts.json` (every option and the seed byte that picks it) and `part-sheet.png`. |
| `examples/` | Twelve fictional generated characters (seated and portrait) with provenance. |
| `preview/` | `kit-sheet.html`, its screenshot `kit-sheet.png`, `room-mockup.png` and seat previews. |
| `.gitattributes` | Text files are LF only and PNGs are binary, so Windows checkouts keep the manifest checksums valid. |

## How engineering uses it

- **UI-ROOMS-001:** draw a seat by stacking three 96x96 layers at the same origin:
  `workstation-back` (chair), `workstation-desk`, then the character. Vacant seats use
  `workstation-vacant` alone, with the text "Vacant". Place `room-shell` behind a room;
  the first seat row starts at y=112. Repeat `floor-tile` and `wall-tile` for larger
  rooms, and add decor pieces as wanted. Scale only by integers (2x minimum) with
  `image-rendering: pixelated`. Status symbols always sit next to their text.
- **SPRITE-HIRE-001:** on a recorded hire, run the same rules as
  `kit.py compose --employee-id ID --role ROLE --department DEPT --out-dir DIR`. It
  writes the seated sprite and portrait (PNG and SVG), prints their SHA-256 and refuses
  to overwrite. Record provenance and submit the output as an avatar proposal through
  the existing workflow. Generation is local and deterministic: no model or network
  calls and no cost per hire.

## Regenerate and verify

```powershell
python assets/workplace/rooms/source/kit.py build
python assets/workplace/rooms/source/kit.py compose --employee-id fixture-1 --role "Website Designer" --department "Web Design" --out-dir $env:TEMP\fixture-1
```

`build` rewrites the files in place (about 4 seconds); run it only from a task worktree and
commit the result. `preview/kit-sheet.png` is a screenshot of `preview/kit-sheet.html`
rendered by headless Microsoft Edge at 1880 px wide.

## Provenance and license

All artwork is original. It is drawn procedurally, pixel by pixel, by `source/kit.py`
(written by Maya, emp-0003, for this task). There is no third-party art, no fonts, no
traced references and no generated images. It is dedicated under CC0 1.0, matching
`assets/workplace/README.md`. The preview places the OFFICE-DESIGN-002 concept beside
the mockup for comparison only; it is not part of the kit.

## Limits and open items

- One seated idle pose; no typing, walking or standing animation yet.
- Generated people are 96x96 seated sprites with a 48x48 portrait crop, not 32x48. The
  avatar workflow's 32x48 rule (ONBOARDING) needs SPRITE-HIRE-001 to accept rooms-kit-2
  output, or to propose the portrait. Approved legacy 32x48 avatars stay valid: show
  them in the portrait frame and seat the neutral placeholder body.
- Role cues are small generic props. A role the lexicon does not know gets a neutral
  fallback cue.
- Generated appearance is seeded variety. It is not a likeness, not inferred from a
  name and not the employee's choice.
- Sizing has been checked in the kit sheet and room mockup only. Final sizing at real
  dashboard scale belongs to UI-ROOMS-001 and QA-ROOMS-001.
