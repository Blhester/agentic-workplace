"""Portable launcher for the installed $org skill. Uses only the stdlib."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def main(argv=None):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--workplace")
    parser.add_argument("--organization")
    options, commands = parser.parse_known_args(argv)
    skill = Path(__file__).resolve().parents[1]
    bound = skill / "local.json"
    try:
        configured = json.loads(bound.read_text(encoding="utf-8")).get("workplace") if bound.is_file() else None
        location = options.workplace or os.environ.get("AGENTIC_WORKPLACE_HOME") or configured or str(skill.parents[1])
        repository = Path(location).expanduser().resolve()
        if not (repository / "src/agentic_workplace/cli.py").is_file():
            raise ValueError("Set AGENTIC_WORKPLACE_HOME or pass --workplace with the agentic-workplace repository")
        organization = Path(options.organization).resolve() if options.organization else repository / "organization"
        venv = repository / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        interpreter = str(venv) if venv.is_file() else sys.executable
        env = dict(os.environ)
        env["PYTHONPATH"] = str(repository / "src") + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        result = subprocess.run([interpreter, "-m", "agentic_workplace", "--root", str(organization), *(commands or ["--help"])],
                                cwd=repository, env=env, check=False)
        return result.returncode
    except (OSError, ValueError) as exc:
        print(f"org: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
