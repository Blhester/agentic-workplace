"""Install this repository's org skill with a local workplace binding."""

import argparse
import json
import os
import shutil
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(description="Install the $org skill")
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--update", action="store_true", help="Replace this skill's existing files; retain other files")
    args = parser.parse_args(argv)
    repository = Path(__file__).resolve().parents[1]
    codex_directory = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    target = (args.destination or codex_directory / "skills/org").expanduser().resolve()
    source = repository / "skills/org"
    if target == source or source.is_relative_to(target) or target.is_relative_to(source):
        parser.error("Installation target must be separate from the canonical skill source")
    if target.exists() and not args.update:
        parser.error("Target already exists; inspect it before choosing --update")
    if target.exists() and (not (target / "SKILL.md").is_file() or "name: org" not in (target / "SKILL.md").read_text(encoding="utf-8")):
        parser.error("Refusing to replace a directory that is not an org skill")
    shutil.copytree(source, target, dirs_exist_ok=args.update)
    (target / "local.json").write_text(json.dumps({"workplace": str(repository)}, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"skill": "org", "installed": str(target), "workplace": str(repository)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
