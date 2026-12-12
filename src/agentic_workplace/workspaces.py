"""Isolated local Git worktrees. No remote fetch, merge, or commit is automatic."""

import os
import subprocess
from pathlib import Path

from .validation import WorkplaceError, contained


def git(repository, *args):
    env = dict(os.environ)
    # A parent Git invocation must not redirect this command into another index,
    # working tree, object database, or configuration supplied through env vars.
    for key in list(env):
        if key.startswith("GIT_"):
            env.pop(key)
    env.update(GIT_TERMINAL_PROMPT="0", GIT_CONFIG_NOSYSTEM="1")
    try:
        result = subprocess.run(["git", "-c", "core.hooksPath=", "-c", "core.fsmonitor=false",
                                 "-C", str(repository), *args], env=env, capture_output=True,
                                timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise WorkplaceError("Local Git operation failed or timed out") from None
    if result.returncode:
        # Git stderr may contain URLs with credentials; keep operational errors
        # concise and let the operator inspect their local repository directly.
        raise WorkplaceError(f"Local Git {args[0]} operation failed (exit {result.returncode})")
    return result.stdout.decode("utf-8", errors="strict").rstrip("\r\n")


def repository_root(path):
    if not isinstance(path, str) or not path.strip() or "://" in path:
        raise WorkplaceError("Execution requires a local Git repository path; remote URLs are references only")
    directory = Path(path).expanduser().resolve()
    if not directory.is_dir():
        raise WorkplaceError("Local source repository does not exist")
    actual = Path(git(directory, "rev-parse", "--show-toplevel")).resolve()
    if actual != directory:
        raise WorkplaceError("Use the source repository's top-level directory")
    git(directory, "rev-parse", "--verify", "HEAD")
    return directory


def create_worktree(engine, repository, session_id):
    path = contained(engine.root, f"orchestration/runtime/worktrees/{session_id}")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raise WorkplaceError("Execution worktree already exists; inspect and recover it before retrying")
    git(repository, "worktree", "add", "-b", f"workplace/{session_id}", str(path), "HEAD")
    return path


def validate_worktree(engine, repository, path):
    approved = contained(engine.root, "orchestration/runtime/worktrees")
    candidate = Path(path).resolve()
    if not candidate.is_relative_to(approved) or candidate == approved or not candidate.is_dir():
        raise WorkplaceError("Saved execution worktree is missing or outside the runtime directory")
    common = Path(git(candidate, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    source_common = Path(git(repository, "rev-parse", "--path-format=absolute", "--git-common-dir")).resolve()
    if common != source_common:
        raise WorkplaceError("Saved worktree belongs to a different source repository")
    return candidate


def changed_paths(workspace):
    tracked = git(workspace, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", "HEAD", "--")
    untracked = git(workspace, "ls-files", "--others", "--exclude-standard", "-z")
    ignored = git(workspace, "ls-files", "--others", "--ignored", "--exclude-standard", "-z")
    return sorted({path for value in (tracked, untracked, ignored) for path in value.split("\0") if path})
