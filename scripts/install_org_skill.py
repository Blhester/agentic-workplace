"""Install or conservatively update the org skill with a workplace binding."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import uuid
from pathlib import Path

MANIFEST = ".org-skill-manifest.json"
JOURNAL = ".upgrade-pending"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files_under(root):
    result = {}
    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Skill source may not contain symlinks: {path}")
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if "__pycache__" in rel.parts or path.suffix == ".pyc" or rel.as_posix() in ("local.json", MANIFEST):
            continue
        result[rel.as_posix()] = path
    return result


def managed_path(root, name):
    relative = Path(name)
    if relative.is_absolute() or not relative.parts or any(part in ("", ".", "..") for part in relative.parts):
        raise ValueError("Invalid managed path")
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError(f"Refusing to replace a symlink: {cursor}")
    return cursor


def baseline_hashes(baseline):
    if not (baseline / "SKILL.md").is_file():
        raise ValueError("Baseline must be an inspected previous org skill directory")
    return {name: digest(path) for name, path in files_under(baseline).items()}


def file_hash(path):
    if not path.exists():
        return None
    if not path.is_file():
        raise ValueError(f"Expected a regular file: {path}")
    return digest(path)


def replace_from(source, destination, journal):
    """Replace one file atomically; staging lives on the destination filesystem."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = journal / ("replace-" + uuid.uuid4().hex)
    shutil.copy2(source, temporary)
    os.replace(temporary, destination)


def preserve_journal(target, journal):
    """Keep backups outside the skill discovery directory, on the same volume."""
    root = target.parent.parent / "org-skill-backups"
    root.mkdir(parents=True, exist_ok=True)
    preserved = root / (target.name + ".backup-" + uuid.uuid4().hex)
    os.replace(journal, preserved)
    return preserved


def recover(target, journal):
    metadata = journal / "recovery.json"
    if not metadata.is_file():
        raise ValueError(f"Incomplete preparation at {journal}; no managed files were changed. Inspect and remove it before retrying")
    data = json.loads(metadata.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("files"), dict):
        raise ValueError("Invalid recovery journal")
    backup = journal / "backup"
    conflicts = []
    for name, versions in data["files"].items():
        if name == "local.json":
            raise ValueError("Recovery journal must not manage the local binding")
        destination = managed_path(target, name)
        prior = managed_path(backup, name)
        old, new = versions["old"], versions["new"]
        if file_hash(prior) != old:
            raise ValueError(f"Recovery backup does not match journal: {name}")
        if file_hash(destination) not in (old, new):
            conflicts.append(name)
    if conflicts:
        raise ValueError("Recovery would overwrite local changes; preserve and merge: " + ", ".join(conflicts))
    for name, versions in data["files"].items():
        destination = managed_path(target, name)
        current = file_hash(destination)
        old, new = versions["old"], versions["new"]
        if current not in (old, new):
            raise ValueError(f"Recovery stopped because a file changed: {name}")
        if current == old:
            continue
        if old is None:
            destination.unlink()
        else:
            replace_from(managed_path(backup, name), destination, journal)
    return backup


def main(argv=None):
    parser = argparse.ArgumentParser(description="Install or conservatively update the $org skill")
    parser.add_argument("--destination", type=Path)
    parser.add_argument("--update", action="store_true", help="Update unmodified managed files after checking their baseline")
    parser.add_argument("--baseline", type=Path, help="Verified previous skill directory for a legacy installation without a manifest")
    parser.add_argument("--check", action="store_true", help="Validate and report the proposed operation without changing files")
    parser.add_argument("--recover", action="store_true", help="Restore managed files after an interrupted update")
    args = parser.parse_args(argv)
    repository = Path(__file__).resolve().parents[1]
    codex_directory = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    requested = (args.destination or codex_directory / "skills/org").expanduser().absolute()
    if requested.is_symlink():
        parser.error("Installation target must not be a symlink")
    target = requested.resolve()
    source = repository / "skills/org"
    journal = target.with_name(target.name + JOURNAL)
    binding_path = target / "local.json"
    if binding_path.is_file():
        try:
            binding = json.loads(binding_path.read_text(encoding="utf-8"))
            pinned = binding.get("skill_source")
            if pinned and Path(pinned).expanduser().resolve() != repository:
                parser.error("This installation is pinned to a different skill source; use the configured repository")
            if pinned and binding.get("skill_branch"):
                git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
                git_env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1")
                current = subprocess.run(["git", "-C", str(repository), "branch", "--show-current"],
                                         env=git_env, capture_output=True, text=True, check=True, timeout=30).stdout.strip()
                if current != binding["skill_branch"]:
                    parser.error("The configured skill source is not on its required branch")
        except (OSError, ValueError, TypeError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
            parser.error(f"Invalid local skill binding: {exc}")
    if target == source or source.is_relative_to(target) or target.is_relative_to(source):
        parser.error("Installation target must be separate from the canonical skill source")
    if args.baseline and not args.update:
        parser.error("--baseline requires --update")
    if args.recover and (args.update or args.check or args.baseline):
        parser.error("--recover cannot be combined with update, check, or baseline")
    if args.recover:
        try:
            if not target.is_dir() or not journal.is_dir():
                raise ValueError("No interrupted update journal exists for this installation")
            backup = recover(target, journal)
            # Retain the full backup outside the journal after a successful recovery.
            preserved = preserve_journal(target, journal)
            print(json.dumps({"operation": "recover", "installed": str(target), "backup": str(preserved / 'backup')}, indent=2))
            return 0
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
            parser.error(str(exc))
    if journal.exists():
        parser.error(f"Interrupted update at {journal}; run --recover after ensuring no installer is running")
    if target.exists() and not args.update:
        parser.error("Target already exists; inspect it before choosing --update")
    if args.update and not target.is_dir():
        parser.error("Update target must already exist; use a fresh install otherwise")
    backup = None
    try:
        incoming = files_under(source)
        if not (source / "SKILL.md").is_file():
            raise ValueError("Canonical org skill is missing SKILL.md")
        previous = {}
        checked_manifest = None
        if args.update:
            skill_file = managed_path(target, "SKILL.md")
            if not skill_file.is_file() or "name: org" not in skill_file.read_text(encoding="utf-8"):
                raise ValueError("Refusing to replace a directory that is not an org skill")
            manifest = managed_path(target, MANIFEST)
            checked_manifest = file_hash(manifest)
            if manifest.is_file():
                data = json.loads(manifest.read_text(encoding="utf-8"))
                if not isinstance(data, dict) or data.get("schema_version") != 1 or not isinstance(data.get("files"), dict):
                    raise ValueError("Invalid installation manifest")
                previous = data["files"]
            elif args.baseline:
                baseline = args.baseline.expanduser().resolve()
                if baseline == target or baseline.is_relative_to(target):
                    raise ValueError("Baseline must be a separately verified previous skill directory")
                previous = baseline_hashes(baseline)
            else:
                raise ValueError("Legacy installation has no manifest; inspect it and supply --baseline with a verified previous skill directory")
            conflicts = []
            for name, source_file in incoming.items():
                destination = managed_path(target, name)
                if name in previous:
                    if not destination.is_file() or digest(destination) != previous[name]:
                        conflicts.append(name)
                elif destination.exists() and (not destination.is_file() or digest(destination) != digest(source_file)):
                    conflicts.append(name)
            if conflicts:
                raise ValueError("Local changes would be overwritten; preserve and merge these files: " + ", ".join(conflicts))
        proposal = {"skill": "org", "installed": str(target), "workplace": str(repository),
                    "operation": "update" if args.update else "install", "files": sorted(incoming)}
        if args.check:
            print(json.dumps({**proposal, "checked": True}, indent=2))
            return 0
        if args.update:
            journal.mkdir(parents=True, exist_ok=False)
            backup = journal / "backup"
            shutil.copytree(target, backup, symlinks=True)
            staged = journal / "incoming"
            staged.mkdir()
            for name, source_file in incoming.items():
                staged_file = managed_path(staged, name)
                staged_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_file, staged_file)
            (staged / MANIFEST).write_text(json.dumps({"schema_version": 1, "files": {name: digest(staged / name) for name in incoming}}, indent=2) + "\n", encoding="utf-8")
            versions = {}
            for name in [*incoming, MANIFEST]:
                original = managed_path(backup, name)
                destination = managed_path(target, name)
                old = file_hash(original)
                if file_hash(destination) != old:
                    raise ValueError(f"Installation changed during preparation: {name}")
                if name == MANIFEST and old != checked_manifest:
                    raise ValueError("Installation manifest changed after preflight")
                # The copied backup must still match the earlier preflight baseline.
                if name in incoming and name in previous and old != previous[name]:
                    raise ValueError(f"Installation changed after preflight: {name}")
                if name in incoming and name not in previous and old is not None and old != digest(staged / name):
                    raise ValueError(f"Installation changed after preflight: {name}")
                versions[name] = {"old": old, "new": digest(staged / name)}
            temporary = journal / "recovery.tmp"
            temporary.write_text(json.dumps({"schema_version": 1, "files": versions}, indent=2), encoding="utf-8")
            os.replace(temporary, journal / "recovery.json")
            for name, version in versions.items():
                destination = managed_path(target, name)
                if file_hash(destination) != version["old"]:
                    raise ValueError(f"Installation changed during update: {name}")
                replace_from(managed_path(staged, name), destination, journal)
            preserved = preserve_journal(target, journal)
            backup = preserved / "backup"
        else:
            target.mkdir(parents=True, exist_ok=False)
            for name, source_file in incoming.items():
                destination = managed_path(target, name)
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source_file, destination)
            (target / MANIFEST).write_text(json.dumps({"schema_version": 1, "files": {name: digest(target / name) for name in incoming}}, indent=2) + "\n", encoding="utf-8")
            (target / "local.json").write_text(json.dumps({"workplace": str(repository)}, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({**proposal, "backup": str(backup) if backup else None}, indent=2))
        return 0
    except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
        suffix = f"; backup preserved at {backup}" if backup and backup.exists() else ""
        parser.error(str(exc) + suffix)


if __name__ == "__main__":
    raise SystemExit(main())
