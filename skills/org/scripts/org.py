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
        binding = json.loads(bound.read_text(encoding="utf-8")) if bound.is_file() else {}
        configured = binding.get("workplace")
        location = options.workplace or os.environ.get("AGENTIC_WORKPLACE_HOME") or configured or str(skill.parents[1])
        repository = Path(location).expanduser().resolve()
        if not (repository / "src/agentic_workplace/cli.py").is_file():
            raise ValueError("Set AGENTIC_WORKPLACE_HOME or pass --workplace with the agentic-workplace repository")
        default_binding = not options.workplace and not os.environ.get("AGENTIC_WORKPLACE_HOME")
        if default_binding and binding.get("skill_source"):
            if repository != Path(binding["skill_source"]).expanduser().resolve():
                raise ValueError("The configured workplace and skill source do not match")
            if binding.get("skill_branch"):
                git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
                git_env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1")
                branch = subprocess.run(["git", "-C", str(repository), "branch", "--show-current"],
                                        env=git_env, capture_output=True, text=True, check=True, timeout=30).stdout.strip()
                if branch != binding["skill_branch"]:
                    raise ValueError("The configured workplace is not on its required branch")
        organization_path = options.organization or (binding.get("organization") if default_binding else None)
        organization = Path(organization_path).expanduser().resolve() if organization_path else repository / "organization"
        venv = repository / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        configured_python = binding.get("python") if default_binding else None
        interpreter = str(Path(configured_python).expanduser().resolve()) if configured_python else (str(venv) if venv.is_file() else sys.executable)
        env = dict(os.environ)
        env["PYTHONPATH"] = str(repository / "src") + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        result = subprocess.run([interpreter, "-m", "agentic_workplace", "--root", str(organization), *(commands or ["--help"])],
                                cwd=repository, env=env, check=False)
        return result.returncode
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"org: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
