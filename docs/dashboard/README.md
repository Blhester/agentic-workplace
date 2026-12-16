# Local workplace dashboard

Run `python -m agentic_workplace.dashboard --organization PATH` from the repository to open the local read-only dashboard. Use `--help` for options. It displays recorded employee, task, session and execution state; a session is not proof that an agent process is running. The server uses the generic artwork under `assets/workplace` until approved custom art is available.

The dashboard reads sensitive local organization metadata. Keep it bound to a trusted local interface and do not treat it as authenticated multi-user access.

The overview shows open work; task history shows recorded submissions,
checkpoints and reviews. The team inbox groups persisted employee and
coordination messages. Learnings displays scoped proposals, assessments and
company knowledge, with personal content redacted. These views reflect the
available records rather than private reasoning or live process guarantees.

The server reconstructs the latest available snapshot without starting an
employee or consuming model tokens. Use `python -m unittest discover -s
tests/dashboard -v` to run dashboard tests. Set `WORKPLACE_TEST_BROWSER` to
a local Chromium-compatible executable to enable the isolated headless browser
test. The optional Playwright script requires a separate synthetic fixture
server supplied through `LEARNINGS_URL`; never point tests at live data.

## Preserving existing artwork during an upgrade

The public `assets/workplace/manifest.json` contains only generic fallback
artwork. Before switching an existing installation to a new source checkout,
copy its current complete workplace asset directory, including its manifest and
avatar files, to a private directory outside the public repository. Keep an
independent backup. Point both the dashboard and avatar-management commands at
that private directory, for example:

```text
python -m agentic_workplace.dashboard --organization ORGANIZATION_PATH --assets PRIVATE_ASSET_ROOT
python -m agentic_workplace.avatar_workflow --organization ORGANIZATION_PATH --assets PRIVATE_ASSET_ROOT --help
```

Use actual local paths for the placeholders, then verify existing artwork and
the fallback in the dashboard. Keep the existing live organization and SQLite
database; copying source or artwork does not migrate them. The private manifest
and artwork can identify employees and must not be committed. Approved artwork
records in SQLite still require their corresponding unchanged files. Restart the
dashboard only at a convenient time; the dashboard is independent of employee
work. If private artwork is unavailable, the generic fallback is shown.
