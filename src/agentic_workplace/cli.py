"""Command-line operations for a trusted local organization owner."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .engine import Engine
from .backends import execution_plan
from .execution import Runner
from .planning import Planning
from .staffing import Staffing
from .memory import ContextBuilder, Memory
from .validation import WorkplaceError, read_yaml


def parser():
    root = argparse.ArgumentParser(description="Persistent employee workplace (local control plane)")
    root.add_argument("--root", default="organization", help="Organization directory (default: organization)")
    commands = root.add_subparsers(dest="command", required=True)
    for name in ("init", "status", "ready", "memory-index"):
        commands.add_parser(name)
    for name in ("project-create", "task-create"):
        commands.add_parser(name).add_argument("--file", required=True)
    commands.add_parser("project-start").add_argument("--file", required=True)
    for name in ("plan-check", "plan-submit", "plan-apply", "plan-revise"):
        command = commands.add_parser(name)
        command.add_argument("--project", required=True)
        if name == "plan-submit":
            command.add_argument("--session", required=True)
        if name == "plan-revise":
            command.add_argument("--reason", required=True)
    for name in ("employee-check", "employee-hire"):
        command = commands.add_parser(name)
        command.add_argument("--candidate", required=True)
        if name == "employee-hire":
            command.add_argument("--approval-file", required=True)
    claim = commands.add_parser("claim")
    for name in ("project", "task", "employee"):
        claim.add_argument(f"--{name}", required=True)
    inspect = commands.add_parser("task-show")
    inspect.add_argument("--project", required=True)
    inspect.add_argument("--task", required=True)
    for name in ("suspend", "resume", "context", "checkpoint", "submit"):
        command = commands.add_parser(name)
        command.add_argument("--session", required=True)
        if name == "context":
            command.add_argument("--output", help="New UTF-8 context file; existing files are preserved")
        elif name == "checkpoint":
            command.add_argument("--file", required=True)
        elif name == "submit":
            command.add_argument("--evidence-file", required=True)
    review = commands.add_parser("review")
    for name in ("project", "task", "reviewer", "evidence-file"):
        review.add_argument(f"--{name}", required=True)
    review.add_argument("--decision", choices=("accept", "reject"), required=True)
    search = commands.add_parser("memory-search")
    search.add_argument("--employee", required=True)
    search.add_argument("--query", required=True)
    search.add_argument("--project")
    search.add_argument("--limit", type=int)
    for name in ("execution-plan", "execute", "execution-show", "execution-recover"):
        command = commands.add_parser(name)
        command.add_argument("--session", required=True)
        if name in ("execution-plan", "execute"):
            command.add_argument("--profile")
        if name == "execute":
            command.add_argument("--repository", help="Local Git repository; overrides project source_repository")
        if name == "execution-recover":
            command.add_argument("--reason", required=True, help="Stop any old runner process before recovering its record")
    return root


def read_text(path):
    path = Path(path)
    if path.stat().st_size > 65536:
        raise WorkplaceError("Input text exceeds 65536 bytes")
    return path.read_text(encoding="utf-8")


def run(args):
    engine = Engine(args.root)
    command = args.command
    if command == "init":
        return engine.initialize()
    if command == "status":
        return engine.status()
    if command == "ready":
        return engine.ready()
    if command == "execution-plan":
        return execution_plan(engine, args.session, args.profile)
    if command == "execute":
        return Runner(engine).execute(args.session, args.profile, args.repository)
    if command == "execution-show":
        return Runner(engine).inspect(args.session)
    if command == "execution-recover":
        return Runner(engine).recover(args.session, args.reason)
    if command == "project-create":
        return engine.create_project(read_yaml(args.file))
    if command == "project-start":
        return Planning(engine).start(read_yaml(args.file))
    if command == "plan-check":
        return Planning(engine).check(args.project)
    if command == "plan-submit":
        return Planning(engine).submit(args.project, args.session)
    if command == "plan-apply":
        return Planning(engine).check(args.project, apply=True)
    if command == "plan-revise":
        return Planning(engine).revise(args.project, args.reason)
    if command == "employee-check":
        return Staffing(engine).inspect(args.candidate)
    if command == "employee-hire":
        return Staffing(engine).hire(args.candidate, read_yaml(args.approval_file))
    if command == "task-create":
        return engine.create_task(read_yaml(args.file))
    if command == "claim":
        return engine.claim(args.project, args.task, args.employee)
    if command == "task-show":
        return engine.inspect_task(args.project, args.task)
    if command == "checkpoint":
        return engine.checkpoint(args.session, read_text(args.file))
    if command == "suspend":
        return engine.suspend(args.session)
    if command == "resume":
        return engine.resume(args.session)
    if command == "submit":
        return engine.submit(args.session, read_text(args.evidence_file))
    if command == "review":
        return engine.review(args.project, args.task, args.reviewer, args.decision, read_text(args.evidence_file))
    if command == "memory-index":
        return Memory(engine).index()
    if command == "memory-search":
        return Memory(engine).search(args.employee, args.query, args.project, args.limit)
    if command == "context":
        result = ContextBuilder(engine).build(args.session)
        if args.output:
            with Path(args.output).open("x", encoding="utf-8", newline="\n") as output:
                output.write(result["text"])
            return {"output": str(Path(args.output).resolve()), **result["metrics"]}
        return result
    raise WorkplaceError(f"Unknown command: {command}")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = run(args)
    except (WorkplaceError, OSError, sqlite3.Error, UnicodeError) as exc:
        print(f"workplace: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 2 if isinstance(result, dict) and result.get("status") == "failed" else 0


if __name__ == "__main__":
    raise SystemExit(main())
