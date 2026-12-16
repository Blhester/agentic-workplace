"""Provider-specific wire formats behind a common, injectable turn interface."""

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Protocol

from .engine import encode
from .validation import WorkplaceError, mapping, nonempty, positive, read_yaml, contained, read_configuration
from .workspaces import git


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class Turn:
    text: str = ""
    calls: list[ToolCall] = field(default_factory=list)
    native: list[dict] = field(default_factory=list)
    stop: str = "stop"
    input_tokens: int = 0
    output_tokens: int = 0
    usage_complete: bool = True


class Backend(Protocol):
    def step(self, instructions: str, history: list[dict], tools: list[dict], *, timeout: float) -> Turn:
        """Return one turn; do not execute tools or mutate organization state."""
        ...


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise WorkplaceError("Provider redirects are disabled; credentials were not forwarded")


def post_json(url, headers, payload, *, timeout, max_bytes):
    body = encode(payload).encode("utf-8")
    if len(body) > max_bytes:
        raise WorkplaceError("Provider request exceeds configured byte limit; checkpoint and resume")
    request = urllib.request.Request(url, data=body, method="POST",
                                     headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.build_opener(NoRedirect()).open(request, timeout=timeout) as response:
            data = response.read(2_000_001)
            if len(data) > 2_000_000:
                raise WorkplaceError("Provider response exceeds 2 MB")
            return mapping(json.loads(data), "provider response")
    except urllib.error.HTTPError as exc:
        # Never echo response bodies, request headers, or API keys into logs.
        status = exc.code
        exc.close()
        raise WorkplaceError(f"Provider returned HTTP {status}; request was not retried") from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise WorkplaceError("Provider connection failed; request was not retried and usage may be unknown") from None
    except (ValueError, UnicodeError):
        raise WorkplaceError("Provider returned invalid JSON; request was not retried") from None


def _usage(raw, *, anthropic=False):
    raw = raw if isinstance(raw, dict) else {}
    complete = all(type(raw.get(key)) is int and raw[key] >= 0 for key in ("input_tokens", "output_tokens"))
    input_tokens = raw.get("input_tokens", 0)
    output_tokens = raw.get("output_tokens", 0)
    if not complete:
        input_tokens = output_tokens = 0
    if anthropic:
        for key in ("cache_read_input_tokens", "cache_creation_input_tokens"):
            value = raw.get(key, 0)
            if type(value) is int and value >= 0:
                input_tokens += value
            else:
                complete = False
    return input_tokens, output_tokens, complete


def _calls(items, kind):
    calls = []
    for item in items:
        if item.get("type") != kind:
            continue
        if kind == "function_call":
            try:
                arguments = json.loads(item["arguments"])
            except (KeyError, TypeError, ValueError):
                raise WorkplaceError("Provider returned invalid function arguments") from None
            call_id = item.get("call_id")
        else:
            arguments = item.get("input")
            call_id = item.get("id")
        nonempty(call_id, "tool call ID", 256)
        nonempty(item.get("name"), "tool name", 128)
        mapping(arguments, "tool arguments")
        calls.append(ToolCall(call_id, item["name"], arguments))
    if len({call.id for call in calls}) != len(calls):
        raise WorkplaceError("Provider returned duplicate tool call IDs")
    return calls


class OpenAIBackend:
    """Responses API with explicit replay, including reasoning output items."""

    def __init__(self, model, api_key, limits, transport=post_json):
        self.model, self._key, self.limits, self.transport = model, api_key, limits, transport

    def step(self, instructions, history, tools, *, timeout):
        items = []
        for event in history:
            if event["role"] == "user":
                items.append({"role": "user", "content": event["text"]})
            elif event["role"] == "assistant":
                items.extend(event["native"])
            else:
                items.append({"type": "function_call_output", "call_id": event["call_id"], "output": event["output"]})
        payload = {"model": self.model, "instructions": instructions, "input": items,
                   "tools": [{"type": "function", "name": t["name"], "description": t["description"],
                              "parameters": t["parameters"], "strict": True} for t in tools],
                   "max_output_tokens": self.limits["max_output_tokens"], "parallel_tool_calls": False,
                   "store": False, "include": ["reasoning.encrypted_content"]}
        raw = self.transport("https://api.openai.com/v1/responses",
                             {"Authorization": "Bearer " + self._key}, payload,
                             timeout=timeout, max_bytes=self.limits["max_request_bytes"])
        output = raw.get("output", [])
        if not isinstance(output, list) or any(not isinstance(x, dict) for x in output):
            raise WorkplaceError("Invalid Responses API output")
        calls = _calls(output, "function_call")
        content = [part for item in output if item.get("type") == "message" for part in item.get("content", [])]
        text = "\n".join(part["text"] for part in content if part.get("type") == "output_text")
        stop = "tool_calls" if calls else "stop"
        if raw.get("status") != "completed":
            stop = "incomplete"
        if any(part.get("type") == "refusal" for part in content):
            stop = "refusal"
        input_tokens, output_tokens, complete = _usage(raw.get("usage"))
        return Turn(text, calls, output, stop, input_tokens, output_tokens, complete)


class AnthropicBackend:
    """Messages API with grouped client tool results and preserved content blocks."""

    def __init__(self, model, api_key, limits, transport=post_json):
        self.model, self._key, self.limits, self.transport = model, api_key, limits, transport

    def step(self, instructions, history, tools, *, timeout):
        messages = []
        for event in history:
            if event["role"] == "user":
                messages.append({"role": "user", "content": [{"type": "text", "text": event["text"]}]})
            elif event["role"] == "assistant":
                messages.append({"role": "assistant", "content": event["native"]})
            else:
                result = {"type": "tool_result", "tool_use_id": event["call_id"],
                          "content": event["output"], "is_error": event.get("is_error", False)}
                if messages and messages[-1]["role"] == "user":
                    messages[-1]["content"].append(result)
                else:
                    messages.append({"role": "user", "content": [result]})
        payload = {"model": self.model, "system": instructions, "messages": messages,
                   "max_tokens": self.limits["max_output_tokens"],
                   "tool_choice": {"type": "auto", "disable_parallel_tool_use": True},
                   "tools": [{"name": t["name"], "description": t["description"],
                              "input_schema": t["parameters"]} for t in tools]}
        raw = self.transport("https://api.anthropic.com/v1/messages",
                             {"Authorization": "Bearer " + self._key, "anthropic-version": "2026-10-21"},
                             payload, timeout=timeout, max_bytes=self.limits["max_request_bytes"])
        content = raw.get("content", [])
        if not isinstance(content, list) or any(not isinstance(x, dict) for x in content):
            raise WorkplaceError("Invalid Messages API output")
        calls = _calls(content, "tool_use")
        text = "\n".join(item["text"] for item in content if item.get("type") == "text")
        stop = {"tool_use": "tool_calls", "end_turn": "stop"}.get(raw.get("stop_reason"), "incomplete")
        input_tokens, output_tokens, complete = _usage(raw.get("usage"), anthropic=True)
        return Turn(text, calls, content, stop, input_tokens, output_tokens, complete)


class BackendRegistry:
    """Register additional runners in application code, never via YAML imports."""

    def __init__(self):
        self.factories = {"openai": OpenAIBackend, "anthropic": AnthropicBackend}

    def register(self, provider, factory):
        nonempty(provider, "provider")
        if provider in self.factories:
            raise WorkplaceError(f"Backend already registered: {provider}")
        self.factories[provider] = factory

    def create(self, plan, environ=None):
        environ = os.environ if environ is None else environ
        if plan["provider"] not in self.factories:
            raise WorkplaceError(f"Unknown execution provider: {plan['provider']}")
        key = environ.get(plan["api_key_env"], "") if plan["api_key_env"] else ""
        if plan["api_key_env"] and not key:
            raise WorkplaceError(f"Set {plan['api_key_env']} before executing this profile")
        return self.factories[plan["provider"]](plan["model"], key, plan["limits"])


def execution_plan(engine, session_id, profile=None, *, environ=None):
    environ = os.environ if environ is None else environ
    config = read_configuration(engine.root, "execution")
    if config.get("schema_version") != 1:
        raise WorkplaceError("Unsupported execution configuration schema")
    profiles = mapping(config.get("profiles"), "execution profiles")
    limits = mapping(config.get("limits"), "execution limits")
    for key in ("max_model_calls", "max_tool_calls", "max_output_tokens", "max_request_bytes",
                "max_file_bytes", "max_seconds", "request_timeout_seconds"):
        positive(limits.get(key), key)
    with engine.connection() as db:
        session = engine.session(db, session_id)
        employee = json.loads(engine.employee(db, session["employee"])["definition"])
        task = json.loads(engine.task(db, session["project"], session["task"])["definition"])
        project = json.loads(db.execute("SELECT definition FROM projects WHERE id=?", (session["project"],)).fetchone()[0])
    task_settings = mapping(task.get("execution", {}), "task execution settings")
    employee_settings = mapping(employee.get("runtime", {}), "employee runtime settings")
    employee_profiles = mapping(config.get("employee_profiles", {}), "employee profile routing")
    selected = (profile or task_settings.get("profile") or employee_profiles.get(session["employee"])
                or employee_settings.get("execution_profile") or config.get("default_profile"))
    if not isinstance(selected, str) or selected not in profiles:
        raise WorkplaceError("Select a configured execution profile with --profile, task execution.profile, employee runtime.execution_profile, or default_profile")
    settings = mapping(profiles[selected], "execution profile")
    nonempty(settings.get("provider"), "provider")
    for field in ("model_env", "api_key_env"):
        value = settings.get(field)
        if value is None and ((field == "model_env" and settings.get("model")) or
                              (field == "api_key_env" and settings["provider"] not in ("openai", "anthropic"))):
            continue
        if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
            raise WorkplaceError(f"Profile {field} must name an environment variable")
    model = settings.get("model") or environ.get(settings["model_env"])
    nonempty(model, f"model: configure profile.model or set {settings.get('model_env')}", 256)
    source_repository = project.get("source_repository")
    overrides = mapping(config.get("source_repository_overrides", {}), "source repository overrides")
    if source_repository:
        source_key = os.path.normcase(os.path.abspath(source_repository))
        matches = []
        for original, destination in overrides.items():
            nonempty(original, "source repository override")
            destination = mapping(destination, "source repository destination")
            nonempty(destination.get("path"), "source repository path")
            nonempty(destination.get("branch"), "source repository branch")
            if os.path.normcase(os.path.abspath(original)) == source_key:
                matches.append(destination)
        if len(matches) > 1:
            raise WorkplaceError("Ambiguous source repository overrides")
        if matches:
            selected_source = matches[0]
            branch = git(selected_source["path"], "branch", "--show-current")
            if branch != selected_source["branch"]:
                raise WorkplaceError("Configured source repository is not on its required branch")
            source_repository = selected_source["path"]
    return {"session": session_id, "profile": selected, "provider": settings["provider"],
            "model": model, "api_key_env": settings.get("api_key_env"), "limits": dict(limits),
            "employee": session["employee"], "project": session["project"], "task": session["task"],
            "source_repository": source_repository}
