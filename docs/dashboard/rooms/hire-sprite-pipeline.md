# Hire-time sprite pipeline (SPRITE-HIRE-001)

This implements `hire-sprite-pipeline-v1.md` with Maya's rooms kit (`sprite-kit-manifest-v2.md`, ART-ROOMS-001 `36f8284`).
- Code: `src/agentic_workplace/avatar_pipeline/`
- Tests: `tests/avatar_pipeline/test_hire_sprites.py`

## Trigger (event-driven, hiring unchanged)

The event is a persisted, successful hire. `Staffing.hire` inserts the `employees` row and the `employment:<id>` metadata record in one transaction, and the pipeline reads those records.

- `HireSpritePipeline.detect()` queues one job per hired, active employee and generator version. The job id is `sprite-<sha256(employee|version)>`, which is the idempotency key.
- `on_hire(employee)` is the event hook. It detects and processes that hire and never raises, so it cannot block or fail a hire.
- `run()` drains any hires not handled yet.

The pipeline never edits hiring, task, session or employment records. Its only runtime state is the additive `hire_sprite_jobs` table (`CREATE TABLE IF NOT EXISTS`), the avatar workflow's own `avatar_requests` rows, and files under the art directory.

**Wiring.** `cli.py` and `staffing.py` are outside this task's write scope. After a hire, the owner or the host runs:

```
python -m agentic_workplace.avatar_pipeline --organization <org> --assets assets/workplace --artist <art owner id> on-hire --employee <id>
```

`run` catches up on every pending hire. A one-line call to `on_hire` after `employee-hire` succeeds can be added at integration (HANDOFF-ROOMS-001) without changing hiring semantics.

## Generation

The pipeline runs Maya's compositor, `kit.py compose --employee-id --role --department --out-dir`, as a subprocess with a timeout, in a scratch folder.
- **Kit used.** It runs the canonical `assets/workplace/rooms/source/kit.py` when the ART branch is merged. Otherwise it runs `avatar_pipeline/kit_rooms2.py`, a byte-for-byte copy of Maya's `36f8284` file pinned to blob `9738fed`; a test checks that pin.
- **Outputs.** Per employee, it writes `generated/<id>/<generator_version>/` containing `<id>-seated.png/.svg` (96x96), `<id>-portrait.png/.svg` (48x48) and `provenance.json`.
- **Not preset characters.** Each character is newly composed from parts. The seed is SHA-256 of the id, normalized role, normalized department and generator version. Role props come from the kit's lexicon: customer or support work gets a headset, and design or web work gets a stylus.
- **Determinism.** The same inputs always produce the same bytes.
- **Cost.** It is a local, deterministic compositor using the Python standard library only. It makes no network or model calls, uses zero tokens, and takes under a second of CPU per hire.

**Provenance** is stored on the job and in `provenance.json`. It records:
- the employee and inputs (id, role, department)
- generator, `generator_version`, `pipeline_version` and the kit SHA-256
- role cues
- trigger and event
- `generated_at` (the first generation is kept on retry)
- each output's path and SHA-256
- license `CC0-1.0`, `model_calls: 0`, and the job status

## Approval (the existing avatar workflow)

The generated set enters the existing workflow unchanged:
- **Request and fulfill.** The pipeline creates an `onboarding` request `hire-<hash>` for the configured `--artist` (requester `owner`). It derives a legacy-compatible 32x48 `avatars/hire-<hash>-idle.svg` (svg/rect only) from the seated sprite, then calls `fulfill`. The request is now `proposed`.
- **Approval.** An independent reviewer (owner or a non-artist employee) runs the existing `approve`. The request notes bind the seated and portrait hashes, so approving the request approves the whole set.
- **Display rule** (`display_assets`, read-only, never generates):
  - The desk shows the generated 96x96 seated sprite only after approval, and only if all stored hashes still verify. Otherwise it shows the neutral placeholder.
  - Pending or proposed sprites are never shown.
  - Legacy approved 32x48 avatars stay valid. They show in the portrait frame while the desk uses the placeholder (UX contract section 13).
- **Overwrites.** Approved avatars are never overwritten. Employees with a completed avatar request, or a valid v1 manifest avatar, are skipped (`approved-avatar-exists`). Files are written with exclusive create, so an existing file must already hold identical bytes; otherwise the job fails and leaves the file in place.

## Failure, retry and backfill

- **Failures.** A failure is stored on the job: `status: failed`, `attempts` and `last_error`. Hiring is unaffected.
- **Retry.** `retry()` explicitly retries failed jobs that have attempts left (`max_attempts`, default 5). `run()` does not silently retry them.
- **Backfill.** `backfill()` is explicit and idempotent. It queues and processes active employees that have no approved avatar and no job.
- **Dashboard.** Rendering only reads. Neither `snapshot()` nor `display_assets()` calls the compositor.

## Commands

```
python -m agentic_workplace.avatar_pipeline --organization ORG --assets ASSETS --artist EMP run|retry|backfill|jobs
python -m agentic_workplace.avatar_pipeline --organization ORG --assets ASSETS --artist EMP on-hire --employee ID
python -m agentic_workplace.avatar_pipeline --organization ORG --assets ASSETS show --employee ID
```

## Tests

The tests use disposable organizations (`test_workplace.Fixture`), real `Staffing.hire` calls, and temporary art directories. They cover:
- A hire in a differently structured org (Support, Web Design, Insights), going from generation to pending (never displayed) to approved display.
- Role props (headset, stylus) and a unique sprite per employee.
- Duplicate and concurrent triggers.
- Failure and retry.
- Preservation of approved avatars (legacy 32x48 and manifest) and backfill.
- Refusal to overwrite.
- No generation during dashboard rendering.
- The pinned kit.
