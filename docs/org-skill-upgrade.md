# Updating the installed org skill

The repository skill follows the runtime's configured planning coordinator. A
new intake returns `planning_owner` and `coordinator`; the former identifies the
owner of `PLAN-001` and can differ from the latter for completed historical work.
Check the current task before claiming and load that employee's complete bounded
context. The reviewed source was integrated and the local installed copy was
upgraded after verified baseline preflight; the prior installation was backed up.
Future updates still require inspection and the checks below.

## Fresh install and managed upgrades

Run `python scripts/install_org_skill.py --destination PATH` for a fresh install.
The installer writes a manifest of its managed files and a local workplace
binding. A later `--update --check` compares the installed managed files to the
manifest without mutating the installation. `--update` refuses to replace a
locally edited or missing managed file, or a conflicting previously unmanaged
file. It preserves `local.json` and unrelated files, and creates a full sibling
backup of the previous installation before writing. It does not delete files
removed from the source. Before replacing files it writes a sibling recovery
journal with old and staged new hashes; each individual replacement is atomic.
If an update is interrupted, first ensure no installer is still running, then
run `python scripts/install_org_skill.py --destination PATH --recover`. Recovery
restores only managed files and the old manifest; it preserves the current
`local.json` and unrelated files. It refuses to overwrite a managed file whose
contents match neither recorded version. Preserve and manually resolve any
such conflict before retrying recovery. Recovery itself can be interrupted and
retried. A full backup remains after success or recovery.

Do not concurrently edit the installation or run multiple installers: checks
and per-file replacement cannot atomically exclude an unrelated writer. If
preparation stops before the recovery journal is complete, no managed files
were changed; after confirming the installer is stopped, inspect and remove the
reported `.upgrade-pending` directory before retrying. The journal and backup
must remain intact until recovery or successful completion. Filesystem and
power-loss durability beyond atomic rename is not guaranteed.

Legacy installations have no manifest. `--update` refuses them unless supplied
with `--baseline PATH`, a separately verified directory containing the exact
bytes of the prior managed skill. The baseline must not be inside the installed
skill. The installer compares the baseline's managed files byte for byte before
proceeding. If any file differs, preserve and manually merge the changes; do not
claim it is an unmodified prior installation. `--check` runs the same conflict
preflight without modifying files. A legacy install can be inspected or a new
candidate can be installed to a separate directory before any update.
