# Character generation rules (rooms-kit-2)

Owner: Maya (emp-0003), ART-ROOMS-001. These are the art rules of
`hire-sprite-pipeline-v1.md`. SPRITE-HIRE-001 (Alex) owns the hire trigger, job
records, approval routing and failure handling. The reference compositor is
`source/kit.py compose`; `parts/parts.json` records every option and its seed byte.

## What the generator does

For one employee it **draws a new character** from independent parts. It never picks
a finished character from a fixed set. The parts are skin tone, hair silhouette (11),
hair colour (12), top style (7), top colour (12), accent, trouser colour, shoes, eyes
(4), brows (3), mouth (4), iris, blush, freckles, facial hair, glasses (style and
colour), and one or two role cues. That gives well over 10^9 combinations before role
cues. Every part is drawn with a selective outline and a 4-tone hue-shifted ramp, so
all combinations share one consistent style.

Inputs, all from the hire record:

| Input | Use |
| --- | --- |
| `employee_id` | Seeds appearance, so two people with the same role still look different. |
| `role` (recorded text) | Chooses role cues; also part of the seed. |
| `department` (recorded text) | Secondary source of role cues; also part of the seed. |
| `generator_version` | `rooms-kit-2`; part of the seed, so a new kit version is a deliberate change. |

The name is not an input. Appearance is never inferred from a name, and the figure is
not presented as a likeness or as the employee's own choice.

## Determinism

`seed_input = employee_id + "|" + norm(role) + "|" + norm(department) + "|" + generator_version`,
where `norm` is NFKC, trimmed, whitespace collapsed and case-folded. Then
`digest = SHA-256(seed_input)`, and each choice uses one byte (the table in
`parts.json` `seed_bytes`):

| Byte | Choice |
| --- | --- |
| 0 | skin tone (8, light to deep) |
| 1 | hair silhouette: afro, bob, bun, buzz, curly, long, ponytail, puffs, short, sidepart, spiky |
| 2 | hair colour (12). If it is too close to the skin tone (luma difference under 45), step forward to the next colour that contrasts. |
| 3 | top: blazer, cardigan, collared, hoodie, sweater, tee, turtleneck |
| 4, 9 | top colour and a different accent colour |
| 5, 6 | trouser colour, shoes |
| 10 | fallback cue (only when no lexicon cue matches) |
| 11-15 | eyes, brows, mouth, blush (1 in 3), freckles (1 in 6) |
| 16 | facial hair: none (5/9), beard, stubble, mustache, goatee. Dyed or very light hair uses a natural brown for facial hair. |
| 17, 18, 20 | glasses: 1 in 6 people, or always with the glasses cue; square or round; black, tortoise or gold |
| 19 | iris colour |

The same inputs always produce byte-identical PNG and SVG files. A rerun or a duplicate
trigger yields the same files and hashes, which SPRITE-HIRE-001 uses as its idempotency
check. The 2000-hire stress check confirms this, and confirms that every output stays
inside the seat layering rules.

## Role cues

Cues are small props that read as a profession at desk scale. Each cue occupies one
slot (ears, face, torso, right hand, left arm), and at most two cues are drawn, in
different slots.

| Cue | Slot | Drawing | Example words |
| --- | --- | --- | --- |
| headset | ears | band, ear pad, boom mic | support, customer, service, representative, helpdesk, success |
| tie | torso | knot and tapered tie | sales, account, business, marketing, finance, legal, executive |
| magnifier | right hand | lens with glint and wooden handle | qa, quality, test, tester, verification, audit |
| headphones | ears | padded over-ear headphones | sound, audio, music, composer, podcast, voice |
| stylus | right hand | pencil stylus held over the desk | design, designer, artist, art, illustrator, animator, ux, ui, web, graphic, pixel |
| badge | torso | lanyard and ID card | engineer, developer, programmer, software, network, devops, technician |
| clipboard | left arm | clipboard with paper, tucked under the arm | planner, manager, coordinator, lead, director, producer, operations, project |
| notebook | left arm | teal notebook under the arm | writer, editor, content, documentation, author |
| glasses | face | glasses | data, analyst, research, scientist, economist, systems |

The lexicon (`CUE_RULES` in kit.py and `cue_rules` in parts.json) maps **generic
profession words** to cues. It is not a list of this organization's departments.

1. Split the role into lowercase words. Walk the rules in the order above and take each
   matching cue whose slot is still free. Stop at two.
2. If fewer than two were found, repeat with the department's words.
3. If nothing matched, use one neutral fallback cue (badge, notebook or glasses, by
   digest byte 10) and record `cue_source: "fallback"`.

Examples: "Customer Support Representative" gives headset. "Game UI/UX Developer" gives
stylus and badge. "Lead Game Designer" gives stylus and clipboard. "Pastry Chef" has no
lexicon match, so it gets a neutral fallback cue.

## Layer order (96 x 96 seat grid)

back hair, left-arm cue, shins and shoes (shaded, under the desk), hood, neck, top and
arms with hands on the keyboard, torso cue, ears, head, face, facial hair, front hair,
brows, glasses, ear cue, right-hand cue. The character layer draws nothing in the desk
band (rows 53-62) so it can sit above the desk layer: only the hands and held cues
overlap the desk top. The portrait is the crop (24, 0, 48, 48) of the seated sprite.

## Output rules (what SPRITE-HIRE-001 must keep)

- `<id>-seated.png` and `.svg` (96 x 96), `<id>-portrait.png` and `.svg` (48 x 48).
  PNGs are 8-bit RGBA with only IHDR, IDAT and IEND chunks. SVGs use only `<rect>`
  and one comment: no scripts, no styles, no external references, no fonts, no
  embedded rasters.
- `role="img"` and an `aria-label` that names no inferred traits.
- A comment recording the generator version and part choices. Provenance also goes in
  the pipeline's job record: employee id, inputs, generator version, timestamp, output
  SHA-256 values and licence `CC0-1.0`.
- The output is a **proposal** for the existing avatar workflow. It is shown only after
  independent approval, and it never replaces an approved avatar automatically.
- If an employee later sends real personalization requests, Maya follows the avatar
  workflow (ONBOARDING.md). Generated art is a starting point, not a substitute for
  their choice.

## Limits

- Cues are intentionally small and generic. A role the lexicon does not know gets a
  neutral cue, not a bespoke prop.
- Skin, hair and clothing are seeded choices for variety. They say nothing about the
  real person.
- One seated idle pose only; typing and walking poses are future work.
