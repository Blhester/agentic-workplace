"""Command-line operations for a trusted local organization owner."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from .communication import Mail
from .lifecycle import Lifecycle
from .supervision import Supervisor
from .automation import Dispatcher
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
    assess = commands.add_parser('learning-assess')
    assess.add_argument('--session', required=True)
    assess.add_argument('--file', required=True, help='UTF-8 YAML or JSON assessment')
    inbox = commands.add_parser('learning-inbox')
    inbox.add_argument('--project', required=True)
    inbox.add_argument('--reviewer', required=True)
    inspect = commands.add_parser('learning-inspect')
    for name in ('project','reviewer','author','proposal'):
        inspect.add_argument('--'+name, required=True)
    decide = commands.add_parser('learning-decide')
    for name in ('project','reviewer','author','proposal','decision','fingerprint','evidence-file'):
        decide.add_argument('--'+name, required=True)
    queue = commands.add_parser("review-queue")
    queue.add_argument("--reviewer")
    commands.add_parser("review-reconcile")
    dismiss = commands.add_parser("review-dismiss")
    dismiss.add_argument("--file", required=True)
    dismiss.add_argument("--apply", action="store_true")
    handoffs = commands.add_parser("review-handoffs")
    handoffs.add_argument("--unacknowledged", action="store_true")
    for name in ("project-create", "task-create"):
        commands.add_parser(name).add_argument("--file", required=True)
    commands.add_parser("project-start").add_argument("--file", required=True)
    extend = commands.add_parser("project-extend")
    extend.add_argument("--project", required=True)
    extend.add_argument("--file", required=True)
    commands.add_parser("project-show").add_argument("--project", required=True)
    commands.add_parser("project-sync").add_argument("--project", required=True)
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
    commands.add_parser("planner-show")
    handoff = commands.add_parser("planner-handoff")
    handoff.add_argument("--employee", required=True)
    handoff.add_argument("--reason", required=True)
    lifecycle = commands.add_parser("employee-status-change")
    lifecycle.add_argument("--employee", required=True)
    lifecycle.add_argument("--status", choices=("active", "inactive", "terminated"), required=True)
    lifecycle.add_argument("--reason", required=True)
    lifecycle.add_argument("--approval-file")
    transfer = commands.add_parser("component-transfer")
    for name in ("project", "component", "old-owner", "new-owner", "reason"):
        transfer.add_argument(f"--{name}", required=True)
    send = commands.add_parser("message-send")
    send.add_argument("--file", required=True)
    inbox = commands.add_parser("message-inbox")
    inbox.add_argument("--recipient", required=True)
    inbox.add_argument("--project", required=True)
    inbox.add_argument("--unread", action="store_true")
    inbox.add_argument("--after", help="Last message ID from the preceding page")
    inbox.add_argument("--limit", type=int, default=20)
    read = commands.add_parser("message-read")
    for name in ("recipient", "project", "message"):
        read.add_argument(f"--{name}", required=True)
    receipt = commands.add_parser("message-receipt")
    for name in ("recipient", "project", "message"):
        receipt.add_argument(f"--{name}", required=True)
    ack = commands.add_parser("message-ack")
    ack.add_argument("--recipient", required=True)
    ack.add_argument("--message", required=True)
    status = commands.add_parser("message-status")
    status.add_argument("--sender", required=True)
    status.add_argument("--message", required=True)
    wakeups = commands.add_parser("message-wakeups")
    wakeups.add_argument("--recipient", required=True)
    auto_bind = commands.add_parser('dispatcher-bind')
    for name in ('message','recipient','project','task','profile','repository'):
        auto_bind.add_argument('--'+name, required=True)
    auto_bind.add_argument('--resume-session')
    auto_route = commands.add_parser('dispatcher-route')
    for name in ('parent','recipient','project','task','profile','repository'):
        auto_route.add_argument('--'+name, required=True)
    auto_route.add_argument('--resume-session')
    auto_revoke = commands.add_parser('dispatcher-revoke')
    auto_revoke.add_argument('--parent',required=True)
    auto_revoke.add_argument('--recipient',required=True)
    auto_disable = commands.add_parser('dispatcher-disable-binding')
    auto_disable.add_argument('--message',required=True)
    auto_disable.add_argument('--recipient',required=True)
    auto_run = commands.add_parser('dispatcher-run')
    auto_run.add_argument('--enable', action='store_true')
    auto_run.add_argument('--max-dispatches', type=int, required=True)
    auto_run.add_argument('--max-seconds', type=int, required=True)
    auto_run.add_argument('--poll-seconds', type=int, default=1)
    for name in ('dispatcher-status','dispatcher-stop','dispatcher-recover'):
        commands.add_parser(name)
    review_run=commands.add_parser('review-dispatch-run')
    review_run.add_argument('--enable',action='store_true')
    review_run.add_argument('--profile',required=True)
    review_run.add_argument('--max-seconds',type=int,required=True)
    review_run.add_argument('--max-dispatches',type=int,required=True)
    review_run.add_argument('--poll-seconds',type=int,default=2)
    for name in ('review-dispatch-status','review-dispatch-stop','review-dispatch-recover'):
        commands.add_parser(name)
    review_retry=commands.add_parser('review-dispatch-retry')
    review_retry.add_argument('--submission',required=True,type=int)
    review_retry.add_argument('--reviewer',required=True)
    review_retry.add_argument('--reason',required=True)
    reserve = commands.add_parser("schedule")
    for name in ("request", "project", "task", "employee"):
        reserve.add_argument(f"--{name}", required=True)
    reserve.add_argument("--wakeup-message")
    reserve.add_argument("--resume-session", help="Latest suspended session for a supervised resume")
    supervised = commands.add_parser("supervise")
    supervised.add_argument("--request", required=True)
    supervised.add_argument("--profile")
    supervised.add_argument("--repository")
    supervised.add_argument("--lease-seconds", type=int, default=30)
    show = commands.add_parser("supervisor-show")
    show.add_argument("--request", required=True)
    recovery = commands.add_parser("supervisor-recover")
    recovery.add_argument("--request", required=True)
    recovery.add_argument("--reason", required=True)
    cancel = commands.add_parser("supervisor-cancel")
    cancel.add_argument("--request", required=True)
    cancel.add_argument("--reason", required=True)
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
            command.add_argument("--artifact-worktree", help="Bind committed deliverables in this project worktree for independent automated review")
    for name in ("session-predict", "session-host-report", "session-usage-report", "session-outcome-report"):
        command = commands.add_parser(name)
        command.add_argument("--session", required=True)
        command.add_argument("--file", required=True, help="UTF-8 YAML report (see docs/telemetry/README.md)")
    commands.add_parser("session-telemetry").add_argument("--session", required=True)
    review = commands.add_parser("review")
    for name in ("project", "task", "reviewer", "evidence-file"):
        review.add_argument(f"--{name}", required=True)
    review.add_argument("--decision", choices=("accept", "reject"), required=True)
    review.add_argument("--submission", type=int, help="Reject the decision if this is no longer the current submission")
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
            command.add_argument("--lease-token", help=argparse.SUPPRESS)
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
    if command.startswith('review-dispatch-'):
        from .review_auto import ReviewDispatcher
        service=ReviewDispatcher(engine)
        if command=='review-dispatch-run':
            return service.run(enabled=args.enable,profile=args.profile,max_seconds=args.max_seconds,max_dispatches=args.max_dispatches,poll_seconds=args.poll_seconds)
        if command=='review-dispatch-status': return service.status()
        if command=='review-dispatch-stop': return {'stop_requested':service.stop()}
        if command=='review-dispatch-retry': return service.retry(args.submission,args.reviewer,args.reason)
        return service.recover()
    if command.startswith('learning-'):
        from .learning_handoff import LearningHandoff
        handoff = LearningHandoff(engine)
        if command == 'learning-assess':
            assessment=read_yaml(args.file)
            allowed={'outcome','reviewer','scope','title','summary','guidance','limitations','evidence_ref','confidence'}
            if 'outcome' not in assessment or set(assessment)-allowed:
                raise WorkplaceError('Learning assessment requires outcome and only supported fields')
            return handoff.assess(args.session, **assessment)
        if command == 'learning-inbox':
            return handoff.inbox(args.project, args.reviewer)
        if command == 'learning-inspect':
            return handoff.inspect(args.project, args.reviewer, args.author, args.proposal)
        return handoff.decide(args.project, args.reviewer, args.author, args.proposal, args.decision,
                              read_text(args.evidence_file), args.fingerprint)
    if command == "init":
        return engine.initialize()
    if command == "status":
        return engine.status()
    if command == "ready":
        return engine.ready()
    if command == "review-queue":
        return engine.review_queue(args.reviewer)
    if command == "review-reconcile":
        return engine.reconcile_review_requests()
    if command == "review-dismiss":
        return engine.dismiss_reviews(read_yaml(args.file), apply=args.apply)
    if command == "review-handoffs":
        return engine.review_handoffs(args.unacknowledged)
    if command == "execution-plan":
        return execution_plan(engine, args.session, args.profile)
    if command == "execute":
        return Runner(engine).execute(args.session, args.profile, args.repository, lease_token=args.lease_token)
    if command == "execution-show":
        return Runner(engine).inspect(args.session)
    if command == "execution-recover":
        return Runner(engine).recover(args.session, args.reason)
    if command == "project-create":
        return engine.create_project(read_yaml(args.file))
    if command == "project-extend":
        return engine.extend_project(args.project, read_yaml(args.file))
    if command == "project-show":
        return engine.project_definition(args.project)
    if command == "project-sync":
        return engine.sync_project_exports(args.project)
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
    if command == "planner-show":
        return Lifecycle(engine).planner()
    if command == "planner-handoff":
        return Lifecycle(engine).planner_handoff(args.employee, args.reason)
    if command == "employee-status-change":
        approval = read_yaml(args.approval_file) if args.approval_file else None
        return Lifecycle(engine).transition(args.employee, args.status, args.reason, approval)
    if command == "component-transfer":
        return Lifecycle(engine).transfer_component(args.project, args.component, args.old_owner, args.new_owner, args.reason)
    if command == "schedule":
        return Supervisor(engine).reserve(args.request,args.project,args.task,args.employee,args.wakeup_message,resume_session=args.resume_session)
    if command == "supervise":
        return Supervisor(engine).run(args.request,args.profile,args.repository,lease_seconds=args.lease_seconds)
    if command == "supervisor-show":
        return Supervisor(engine).inspect(args.request)
    if command == "supervisor-recover":
        return Supervisor(engine).recover(args.request,args.reason)
    if command == "supervisor-cancel":
        return Supervisor(engine).cancel(args.request,args.reason)
    if command == 'dispatcher-bind':
        return Dispatcher(engine).bind(args.message,args.recipient,args.project,args.task,args.profile,args.repository,args.resume_session)
    if command == 'dispatcher-route':
        return Dispatcher(engine).route(args.parent,args.recipient,args.project,args.task,args.profile,args.repository,args.resume_session)
    if command == 'dispatcher-revoke':
        return Dispatcher(engine).revoke(args.parent,args.recipient)
    if command == 'dispatcher-disable-binding':
        return Dispatcher(engine).disable_binding(args.message,args.recipient)
    if command == 'dispatcher-run':
        return Dispatcher(engine).run(enabled=args.enable,max_dispatches=args.max_dispatches,max_seconds=args.max_seconds,poll_seconds=args.poll_seconds)
    if command == 'dispatcher-status':
        return Dispatcher(engine).status()
    if command == 'dispatcher-stop':
        return Dispatcher(engine).stop()
    if command == 'dispatcher-recover':
        return Dispatcher(engine).recover()
    if command == "message-send":
        return Mail(engine).send(read_yaml(args.file))
    if command == "message-inbox":
        return Mail(engine).inbox(args.recipient, args.project, unread=args.unread, limit=args.limit, after=args.after)
    if command == "message-read":
        return Mail(engine).read(args.recipient, args.project, args.message)
    if command == "message-receipt":
        return Mail(engine).receipt(args.recipient, args.message, project=args.project)
    if command == "message-ack":
        return Mail(engine).acknowledge(args.recipient, args.message)
    if command == "message-status":
        return Mail(engine).status(args.sender, args.message)
    if command == "message-wakeups":
        return Mail(engine).wakeups(args.recipient)
    if command.startswith("session-"):
        from .telemetry import Telemetry
        telemetry = Telemetry(engine)
        if command == "session-telemetry":
            return telemetry.show(args.session)
        handler = {"session-predict": telemetry.predict, "session-host-report": telemetry.host,
                   "session-usage-report": telemetry.usage, "session-outcome-report": telemetry.outcome}[command]
        return handler(args.session, read_yaml(args.file))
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
        return engine.submit(args.session, read_text(args.evidence_file), artifact_worktree=args.artifact_worktree)
    if command == "review":
        return engine.review(args.project, args.task, args.reviewer, args.decision, read_text(args.evidence_file), expected_submission=args.submission)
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
