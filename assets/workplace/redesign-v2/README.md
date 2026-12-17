# Workplace redesign v2: concept and avatar direction

![Illustrative concept: four complete workstations](workplace-concept.png)

## What changed

The earlier design feedback was that the previous concept had incomplete desks and generic people. This revision shows four separate, fully furnished workstations: each has a full desk, visible legs, monitor, keyboard and chair. Distinct illustrative people show different hair, skin tones, clothes and accessories. Warm wood, deep green and teal, soft daylight and visible negative space create a more professional, lived-in pixel-art studio. The four figures are examples only; they are not real employees or choices the employees have made. Colored dots are placeholders, not live employee state.

This is a **visual concept**, not an implemented dashboard, tileset, animation or finished avatar system. The PNG is a flattened generated reference, not separately editable game assets. An implementation would need original independently editable layers and consistent reusable sprites; use the picture for artistic direction rather than attempting to animate the flattened scene. It has not been tested at actual dashboard scale or with nine people.

## An employee's choice

The existing request-and-review workflow in `docs/avatar_workflow/README.md` can record an employee's actual submitted preferences for an artist to fulfill; it is manual and has no visual editor. Do not invent a person's appearance from their name, role or the examples above. Offer a neutral placeholder while awaiting a real response, and retain the approved current avatar until a replacement is approved. A future lightweight catalog could offer these independent layers, each in the same camera direction and proportions:

- Body and inclusive skin tones; hair silhouette, length and color.
- Tops, bottoms and shoes; a modest choice of palettes.
- Optional glasses, headphones, hats and other accessories that fit the sprite bounds.
- Optional workstation details such as mugs or plants, without obstructing status labels.

Present a clear preview and ask each employee for explicit preferences via their actual organization channel or the existing documented request mechanism. Save only a real response; have an artist create/adjust the artwork and obtain independent approval. Document unsupported requests rather than claiming they were applied. The image examples illustrate variety, not a completed selector, asset library, or employee vote. No additional model calls are required to render approved assets.

## Honest state and layout

Each occupant's full desk must remain readable at the intended viewport; repeat complete workstation modules and add department pages or panning as headcount grows rather than shrinking everyone. Use visible text plus distinct symbols, not color alone: **Claimed** for a persisted in-progress task, **Awaiting review** for recorded review state, and **No claim** for no recorded claim. Show both statuses when both apply. A claim is not proof that a process is running. Any execution record must be timestamped and labelled as a record, not verified liveness. Present stale/disconnected data clearly. Status markers in this concept are purely decorative examples.

## Provenance and editable handoff

`workplace-concept.png` was generated using the built-in image-generation tool specifically for this brief; no third-party art was knowingly incorporated. Prompt summary (full prompt: `generation-prompt.txt`):

> Create a polished original high-quality 2D pixel-art concept for a professional virtual workplace dashboard: wide isometric cutaway of a warm modern creative studio, exactly four clearly separated complete workstations with desk surfaces, legs, monitors, keyboards and chairs, and four distinct illustrative characters with varied appearance. Use warm wood, slate, deep teal, cream and sage, crisp pixel edges, architectural windows and subtle plants; small illustrative status dots. No text, logos, copyrighted characters, extra people or incomplete desks. Concept only, not live activity.

The generated raster is the deliverable and the prompt is the editable conceptual source; it is not a layered production source or a verified animation kit. Before implementation, an artist must produce editable source sprites and document their provenance and any third-party licenses. The current dashboard remains unchanged.
