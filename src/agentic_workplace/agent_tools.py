"""Provider-independent tools, bound to one employee and one assignment."""

import os
from pathlib import Path

from .communication import Mail
from .memory import Memory
from .validation import WorkplaceError, contained, mapping, nonempty, relative, scope_contains
from .workspaces import changed_paths


def tool(name, description, **arguments):
    return {"name": name, "description": description,
            "parameters": {"type": "object", "properties": {key: {"type": "string", "description": desc}
                                                                      for key, desc in arguments.items()},
                           "required": list(arguments), "additionalProperties": False}}


TOOLS = [
    tool("list_files", "List at most 200 files in the worktree; no symlinks or Git metadata.", path="Relative directory; use . for the root"),
    tool("read_file", "Read a bounded UTF-8 text file in the source worktree.", path="Relative file path"),
    tool("write_file", "Write UTF-8 text only inside this task's allowed write paths.", path="Relative file path", content="Complete new text"),
    tool("search_memory", "Retrieve summaries from this employee, company, and current project.", query="Literal search words"),
    tool("read_memory", "Read a bounded personal, company, or current-project memory as revisable guidance.", path="Organization-relative memory path returned by search"),
    tool("assess_learning", "Before submitting, record no reusable learning or propose evidence-backed guidance. For none, pass empty strings for other fields. A candidate shares the selected source with an independent project teammate or owner.", outcome="none or candidate", reviewer="Reviewer employee ID or owner, or empty", scope="personal or company, or empty", title="Short title or empty", summary="Summary or empty", guidance="Actionable guidance or empty", limitations="Evidence limits or empty", evidence_ref="Own project submission:<id>, or empty for current saved checkpoint", confidence="low, medium or high, or empty"),
    tool("learning_inbox", "List learning proposals explicitly assigned to you in the current project."),
    tool("learning_inspect", "Inspect an explicitly shared learning proposal and its evidence for independent review.", author="Author employee ID", proposal="Proposal ID"),
    tool("learning_decide", "Independently accept or reject the inspected learning. Acceptance publishes reviewed guidance and refreshes the search index; retry the same decision if indexing fails.", author="Author employee ID", proposal="Proposal ID", decision="accept or reject", evidence="Review evidence", fingerprint="Inspected proposal SHA-256"),
    tool("message_inbox", "Fetch up to three unacknowledged messages in the current project; fetching records an attempt, not confirmed receipt. Repeat after acknowledging to see more."),
    tool("message_history", "Fetch up to three messages including acknowledged history in the current project.", after="Last message ID from the previous page, or empty string for the first page"),
    tool("message_read", "Fetch one message addressed to you in the current project, including acknowledged history.", message="Message ID"),
    tool("message_receipt", "Confirm receipt of a fetched message without acknowledging its contents.", message="Fetched message ID"),
    tool("message_ack", "Acknowledge a message previously fetched by this employee.", message="Delivered message ID"),
    tool("message_status", "Check receipt, acknowledgement, and replies for a message you sent in this project.", message="Sent message ID"),
    tool("message_send", "Send a project message; the message ID is a stable idempotency key. Sender and project are bound to your session.", message="Unique message ID", recipient="Recipient employee ID or owner", subject="Short subject", body="Message text", reply_to="Original message ID for a reply, or empty string"),
    tool("review_queue", "List current tasks in this project awaiting your independent review."),
    tool("review_inspect", "Inspect a submitted task in this project for which you are a designated reviewer. Evidence may reference artifacts outside this workspace; do not accept unless you can verify them.", task="Task ID"),
    tool("review_decide", "Record your independent evidence-based review of a designated task in this project. Never accept your own work.", task="Task ID", submission="Submission ID from review_inspect", decision="accept or reject", evidence="What you checked, observations, and limitations"),
    tool("save_checkpoint", "Persist concise progress for this task, including decisions and next steps.", text="Checkpoint text; at most 12000 UTF-8 bytes"),
    tool("submit_work", "Submit existing deliverables and evidence for independent review. Call alone. This never accepts the task.", evidence="Actual checks, results, deliverable paths, and limitations"),
]
TOOL_MAP = {item["name"]: item for item in TOOLS}


class AgentTools:
    def __init__(self, engine, session_id, workspace, task, employee, max_file_bytes, protected_prefixes=(), lease_guard=None):
        self.engine, self.session_id, self.workspace = engine, session_id, Path(workspace).resolve()
        self.task, self.employee, self.max_file_bytes = task, employee, max_file_bytes
        self.protected_prefixes = protected_prefixes
        self.lease_guard = lease_guard

    def _guard(self):
        if self.lease_guard is not None:
            self.lease_guard()

    def validate(self, name, arguments):
        if name not in TOOL_MAP:
            raise WorkplaceError(f"Unknown assignment tool: {name}")
        mapping(arguments, "tool arguments")
        required = TOOL_MAP[name]["parameters"]["required"]
        if set(arguments) != set(required) or any(not isinstance(value, str) for value in arguments.values()):
            raise WorkplaceError(f"Invalid arguments for {name}")

    def path(self, value, *, write=False):
        relative(value)
        parts = value.split("/")
        devices = {"CON", "PRN", "AUX", "NUL", *[f"{prefix}{n}" for prefix in ("COM", "LPT") for n in range(1, 10)]}
        if any(part.endswith((".", " ")) or part.split(".")[0].upper() in devices for part in parts):
            raise WorkplaceError("Source paths cannot use Windows device names or trailing dot/space aliases")
        if any(char in value for char in '<>"|*?'):
            raise WorkplaceError("Source file paths must be literal portable paths")
        if any(part.lower() == ".git" or part.lower() == ".env" or part.lower().startswith(".env.") for part in parts):
            raise WorkplaceError("Git metadata and environment files are not exposed to agent tools")
        path = contained(self.workspace, value)
        resolved_value = path.relative_to(self.workspace).as_posix()
        for prefix in self.protected_prefixes:
            if any(target == prefix or target.startswith(prefix + "/") for target in (value, resolved_value)):
                raise WorkplaceError("Organizational control records are accessed through scoped context and memory tools")
        resolved_parts = resolved_value.split("/")
        if any(part.lower() == ".git" or part.lower() == ".env" or part.lower().startswith(".env.") for part in resolved_parts):
            raise WorkplaceError("Symlink target is protected Git metadata or an environment file")
        if write:
            # Check both the requested path and its resolved destination.
            # An in-tree symlink cannot redirect a write to a different owner.
            resolved = path.relative_to(self.workspace).as_posix()
            if not all(any(scope_contains(allowed, target) for allowed in self.task["allowed_write_paths"])
                       for target in (value, resolved)):
                raise WorkplaceError("Write is outside this task's allowed paths")
        return path

    def call(self, name, arguments):
        self.validate(name, arguments)
        self._guard()
        with self.engine.connection() as db:
            self.engine.session(db, self.session_id)
        if name == "read_file":
            path = self.path(arguments["path"])
            with path.open("rb") as file:
                data = file.read(self.max_file_bytes + 1)
            if len(data) > self.max_file_bytes:
                raise WorkplaceError("File exceeds the configured read limit")
            return {"path": arguments["path"], "content": data.decode("utf-8")}
        if name == "write_file":
            path = self.path(arguments["path"], write=True)
            content = arguments["content"]
            if len(content.encode("utf-8")) > self.max_file_bytes:
                raise WorkplaceError("File exceeds the configured write limit")
            self._guard()
            path.parent.mkdir(parents=True, exist_ok=True)
            self._guard()
            path.write_text(content, encoding="utf-8", newline="\n")
            return {"path": arguments["path"], "bytes": len(content.encode("utf-8"))}
        if name == "list_files":
            base = self.workspace if arguments["path"] == "." else self.path(arguments["path"])
            if not base.is_dir():
                raise WorkplaceError("List target must be a directory")
            files = []
            for directory, subdirs, names in os.walk(base, followlinks=False):
                subdirs[:] = sorted(name for name in subdirs if name not in (".git", ".venv", "node_modules")
                                    and not (Path(directory) / name).is_symlink())
                for name in sorted(names):
                    candidate = Path(directory) / name
                    value = candidate.relative_to(self.workspace).as_posix()
                    if candidate.is_symlink():
                        continue
                    try:
                        self.path(value)
                    except WorkplaceError:
                        continue
                    files.append(value)
                    if len(files) == 200:
                        return {"files": files, "possibly_truncated": True}
            return {"files": files, "possibly_truncated": False}
        if name == "search_memory":
            return Memory(self.engine).search(self.employee, arguments["query"], self.task["project"])
        if name == "read_memory":
            return Memory(self.engine).read(self.employee, arguments["path"], self.task["project"], self.max_file_bytes)
        if name in ('assess_learning', 'learning_inbox', 'learning_inspect', 'learning_decide'):
            from .learning_handoff import LearningHandoff
            handoff = LearningHandoff(self.engine)
            if name == 'assess_learning':
                self._guard()
                return handoff.assess(self.session_id, **arguments)
            if name == 'learning_inbox':
                return {'proposals': handoff.inbox(self.task['project'], self.employee)}
            if name == 'learning_inspect':
                result = handoff.inspect(self.task['project'], self.employee, arguments['author'], arguments['proposal'])
                import json
                if len(json.dumps(result, ensure_ascii=False).encode('utf-8')) > self.max_file_bytes:
                    raise WorkplaceError('Learning evidence exceeds configured read limit; request operator assistance')
                return result
            self._guard()
            return handoff.decide(self.task['project'], self.employee, **arguments)
        if name == "message_inbox":
            self._guard()
            return {"messages": Mail(self.engine).inbox(self.employee, self.task["project"], unread=True, limit=3),
                    "note": "Fetching records an attempt, not receipt. Confirm receipt or acknowledge each message; fetch again after acknowledgement to see more."}
        if name == "message_receipt":
            self._guard()
            return Mail(self.engine).receipt(self.employee, arguments["message"], project=self.task["project"])
        if name == "message_history":
            self._guard()
            return {"messages": Mail(self.engine).inbox(self.employee, self.task["project"], limit=3, after=arguments["after"] or None)}
        if name == "message_read":
            self._guard()
            return Mail(self.engine).read(self.employee, self.task["project"], arguments["message"])
        if name == "message_ack":
            self._guard()
            return Mail(self.engine).acknowledge(self.employee, arguments["message"], project=self.task["project"])
        if name == "message_status":
            self._guard()
            result = Mail(self.engine).status(self.employee, arguments["message"])
            if result["project"] != self.task["project"]:
                raise WorkplaceError("Message is outside the current project")
            return result
        if name == "message_send":
            self._guard()
            return Mail(self.engine).send({"id": arguments["message"], "project": self.task["project"],
                "sender": self.employee, "recipients": [arguments["recipient"]],
                "subject": arguments["subject"], "body": arguments["body"],
                "reply_to": arguments["reply_to"] or None})
        if name == "review_queue":
            return {"reviews": [item for item in self.engine.review_queue(self.employee) if item["project"] == self.task["project"]]}
        if name == "review_inspect":
            task = self.engine.inspect_task(self.task["project"], arguments["task"])
            if self.employee == task["owner"] or self.employee not in task["definition"].get("reviewers", ["owner"]):
                raise WorkplaceError("Only a designated independent reviewer may inspect this review")
            if task["status"] != "in_review":
                raise WorkplaceError("Task is no longer in review")
            import json
            if len(json.dumps(task, ensure_ascii=False).encode("utf-8")) > self.max_file_bytes:
                raise WorkplaceError("Review evidence exceeds configured read limit; request operator assistance")
            return task
        if name == "review_decide":
            self._guard()
            return self.engine.review(self.task["project"], arguments["task"], self.employee,
                                      arguments["decision"], arguments["evidence"], expected_submission=arguments["submission"])
        if name == "save_checkpoint":
            self._guard()
            return self.engine.checkpoint(self.session_id, arguments["text"])
        if name == "submit_work":
            nonempty(arguments["evidence"], "submission evidence")
            from datetime import datetime
            required_since = self.engine.config.get('learning_handoff_required_since')
            with self.engine.connection() as db:
                session = self.engine.session(db, self.session_id)
                if required_since and datetime.fromisoformat(session['created_at']) >= datetime.fromisoformat(required_since):
                    home = self.engine.employee(db, self.employee)['home']
                    if not contained(self.engine.root, f'{home}/knowledge-assessments/{self.session_id}.md').is_file():
                        raise WorkplaceError('Call assess_learning before submitting')
            for value in self.task["deliverables"]:
                if not self.path(value, write=True).is_file():
                    raise WorkplaceError(f"Declared deliverable is missing: {value}")
            changes = changed_paths(self.workspace)
            for value in changes:
                self.path(value, write=True)
            return {"evidence": arguments["evidence"], "changed_paths": changes}
        raise WorkplaceError("Unsupported tool")
