"""Provider-independent tools, bound to one employee and one assignment."""

import os
from pathlib import Path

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
    tool("save_checkpoint", "Persist concise progress for this task, including decisions and next steps.", text="Checkpoint text; at most 12000 UTF-8 bytes"),
    tool("submit_work", "Submit existing deliverables and evidence for independent review. Call alone. This never accepts the task.", evidence="Actual checks, results, deliverable paths, and limitations"),
]
TOOL_MAP = {item["name"]: item for item in TOOLS}


class AgentTools:
    def __init__(self, engine, session_id, workspace, task, employee, max_file_bytes, protected_prefixes=()):
        self.engine, self.session_id, self.workspace = engine, session_id, Path(workspace).resolve()
        self.task, self.employee, self.max_file_bytes = task, employee, max_file_bytes
        self.protected_prefixes = protected_prefixes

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
            path.parent.mkdir(parents=True, exist_ok=True)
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
        if name == "save_checkpoint":
            return self.engine.checkpoint(self.session_id, arguments["text"])
        if name == "submit_work":
            nonempty(arguments["evidence"], "submission evidence")
            for value in self.task["deliverables"]:
                if not self.path(value, write=True).is_file():
                    raise WorkplaceError(f"Declared deliverable is missing: {value}")
            changes = changed_paths(self.workspace)
            for value in changes:
                self.path(value, write=True)
            return {"evidence": arguments["evidence"], "changed_paths": changes}
        raise WorkplaceError("Unsupported tool")
