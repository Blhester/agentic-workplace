# Repository instructions

This repository implements a persistent organization. Organizational content is
under `organization/`; the deterministic runtime is under `src/agentic_workplace/`.

- Read `docs/architecture.md` and `docs/roadmap.md` before changing runtime behavior.
- Keep hiring (persistent identity) separate from dispatch (temporary execution).
- Start with Oliver only. Examples and templates do not authorize hiring.
- SQLite owns runtime task, session, and assignment state. Markdown owns knowledge;
  YAML owns input definitions. Do not introduce competing mutable task status files.
- Treat company and employee metadata as configuration, not an OS security boundary.
- Do not claim an agent was launched, a path was sandboxed, or a cost limit was
  enforced unless an execution adapter actually provides that behavior.
- Preserve evidence and superseded memories. Never fabricate learning history.
- Keep organization-supplied startup context bounded. Fail if required context
  cannot fit; do not silently truncate instructions or omit required standards.
- Verify state transitions, concurrent claims, recovery, and memory isolation with
  `python -m unittest discover -s tests -v` when changing those behaviors.

Employee instructions in sibling directories are not automatically inherited.
The context builder must explicitly include the assigned employee's instructions.
