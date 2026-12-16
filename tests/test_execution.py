import copy
import json
import urllib.error
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from agentic_workplace.agent_tools import AgentTools, TOOLS
from agentic_workplace.backends import (
    AnthropicBackend, BackendRegistry, NoRedirect, OpenAIBackend, ToolCall, Turn,
    execution_plan, post_json,
)
from agentic_workplace.engine import Engine
from agentic_workplace.execution import Runner
from agentic_workplace.memory import Memory
from agentic_workplace.validation import WorkplaceError
from agentic_workplace.workspaces import git
from test_workplace import Fixture

ENV = {"WORKPLACE_OPENAI_MODEL": "test-openai-model", "WORKPLACE_ANTHROPIC_MODEL": "test-claude-model"}
LIMITS = {"max_output_tokens": 2048, "max_request_bytes": 128000}


def call(name, **arguments):
    return Turn(calls=[ToolCall("call-" + name, name, arguments)], stop="tool_calls", input_tokens=10, output_tokens=5)


class ScriptedBackend:
    def __init__(self, turns):
        self.turns = iter(turns)
        self.histories = []

    def step(self, instructions, history, tools, *, timeout):
        self.histories.append(copy.deepcopy(history))
        result = next(self.turns)
        if isinstance(result, Exception):
            raise result
        return result


class WireFormatTests(unittest.TestCase):
    def test_openai_replays_reasoning_calls_and_tool_results_without_storage(self):
        captured = []
        reasoning = {"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "opaque"}
        function = {"type": "function_call", "call_id": "fc_1", "name": "read_file", "arguments": '{"path":"README.md"}'}

        def transport(url, headers, payload, **kwargs):
            captured.append((url, headers, copy.deepcopy(payload)))
            return {"status": "completed", "output": [reasoning, function],
                    "usage": {"input_tokens": 30, "output_tokens": 7}}

        backend = OpenAIBackend("configured-model", "secret-test-key", LIMITS, transport)
        first = backend.step("instructions", [{"role": "user", "text": "context"}], TOOLS, timeout=5)
        self.assertEqual("read_file", first.calls[0].name)
        history = [{"role": "user", "text": "context"}, {"role": "assistant", "native": first.native},
                   {"role": "tool", "call_id": "fc_1", "output": '{"content":"hello"}'}]
        backend.step("instructions", history, TOOLS, timeout=5)
        payload = captured[1][2]
        self.assertEqual("https://api.openai.com/v1/responses", captured[0][0])
        self.assertFalse(payload["store"])
        self.assertIn(reasoning, payload["input"])
        self.assertEqual("function_call_output", payload["input"][-1]["type"])
        self.assertTrue(payload["tools"][0]["strict"])
        self.assertEqual((30, 7), (first.input_tokens, first.output_tokens))

    def test_anthropic_groups_parallel_results_and_counts_cached_tokens(self):
        captured = []
        content = [{"type": "text", "text": "Inspecting files"},
                   {"type": "tool_use", "id": "a", "name": "read_file", "input": {"path": "a.md"}},
                   {"type": "tool_use", "id": "b", "name": "read_file", "input": {"path": "b.md"}}]

        def transport(url, headers, payload, **kwargs):
            captured.append((url, headers, copy.deepcopy(payload)))
            return {"content": content, "stop_reason": "tool_use", "usage": {
                "input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 20,
                "cache_creation_input_tokens": 30}}

        backend = AnthropicBackend("configured-model", "secret-test-key", LIMITS, transport)
        first = backend.step("instructions", [{"role": "user", "text": "context"}], TOOLS, timeout=5)
        history = [{"role": "user", "text": "context"}, {"role": "assistant", "native": first.native},
                   {"role": "tool", "call_id": "a", "output": "A"},
                   {"role": "tool", "call_id": "b", "output": "B", "is_error": True}]
        backend.step("instructions", history, TOOLS, timeout=5)
        payload = captured[1][2]
        self.assertEqual(3, len(payload["messages"]))
        self.assertEqual(2, len(payload["messages"][-1]["content"]))
        self.assertTrue(payload["messages"][-1]["content"][-1]["is_error"])
        self.assertEqual(content, payload["messages"][1]["content"])
        self.assertEqual(60, first.input_tokens)
        self.assertEqual("2026-10-21", captured[0][1]["anthropic-version"])

    def test_incomplete_response_never_looks_like_a_normal_tool_turn(self):
        backend = OpenAIBackend("model", "key", LIMITS,
            lambda *a, **kw: {"status": "incomplete", "output": [{"type": "function_call",
                "call_id": "x", "name": "write_file", "arguments": "{}"}], "usage": {}})
        turn = backend.step("instructions", [], TOOLS, timeout=5)
        self.assertEqual("incomplete", turn.stop)
        self.assertFalse(turn.usage_complete)

    def test_request_size_is_checked_before_network_and_redirects_are_blocked(self):
        with patch("urllib.request.build_opener") as opener:
            with self.assertRaisesRegex(WorkplaceError, "byte limit"):
                post_json("https://api.openai.com/v1/responses", {}, {"large": "x" * 100}, timeout=5, max_bytes=10)
            opener.assert_not_called()
        with self.assertRaisesRegex(WorkplaceError, "redirects"):
            NoRedirect().redirect_request(None, None, 302, "Redirect", {}, "https://other.invalid")

    def test_http_error_does_not_echo_credentials_or_error_body(self):
        error = urllib.error.HTTPError("https://api.openai.com", 401, "secret-test-key", {}, None)
        with patch("urllib.request.build_opener") as opener:
            opener.return_value.open.side_effect = error
            with self.assertRaisesRegex(WorkplaceError, "HTTP 401") as raised:
                post_json("https://api.openai.com/v1/responses", {"Authorization": "secret-test-key"}, {}, timeout=5, max_bytes=100)
        self.assertNotIn("secret-test-key", str(raised.exception))


class ExecutionTests(Fixture):
    def setUp(self):
        super().setUp()
        self.repository = Path(self.temp.name) / "source"
        self.repository.mkdir()
        git(self.repository, "init", "--initial-branch=main")
        (self.repository / "README.md").write_text("# Source fixture\n", encoding="utf-8")
        git(self.repository, "add", "--", "README.md")
        git(self.repository, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "Initial fixture")
        self.engine.create_task(self.task(deliverables=["planning/TASK-001/plan.md"]))
        self.session = self.claim()
        self.runner = Runner(self.engine)

    def config(self, **updates):
        path = self.root / "orchestration/configuration/execution.yaml"
        value = yaml.safe_load(path.read_text(encoding="utf-8"))
        value.update(updates)
        path.write_text(yaml.safe_dump(value), encoding="utf-8")
        return value

    def execute(self, turns, **kwargs):
        return self.runner.execute(self.session, "openai", str(self.repository),
                                   backend=ScriptedBackend(turns), environ=ENV, **kwargs)

    def test_api_can_assess_no_learning_and_submit_under_gate(self):
        self.engine.config['learning_handoff_required_since']='2000-01-01T00:00:00+00:00'
        result=self.execute([
            call('write_file',path='planning/TASK-001/plan.md',content='Fixture deliverable'),
            Turn(calls=[ToolCall('assessment','assess_learning',dict(outcome='none',reviewer='',scope='',title='',summary='',guidance='',limitations='',evidence_ref='',confidence='')),
                        ToolCall('submission','submit_work',{'evidence':'Fixture evidence'})],stop='tool_calls')])
        self.assertEqual('submitted',result['status'],result)
        self.assertEqual(2,result['model_calls'])

    def test_failed_bundled_assessment_skips_submission(self):
        self.engine.config['learning_handoff_required_since']='2000-01-01T00:00:00+00:00'
        result=self.execute([
            call('write_file',path='planning/TASK-001/plan.md',content='Fixture deliverable'),
            Turn(calls=[ToolCall('assessment','assess_learning',dict(outcome='none',reviewer='',scope='',title='',summary='',guidance='',limitations='',evidence_ref='',confidence='high')),
                        ToolCall('submission','submit_work',{'evidence':'Fixture evidence'})],stop='tool_calls'),
            Turn(text='Assessment needs correction')])
        self.assertEqual('suspended',result['status'])
        self.assertEqual([],self.engine.inspect_task('pilot','TASK-001')['submissions'])

    def test_candidate_checkpoint_assessment_and_submission_fit_one_turn(self):
        self.engine.config['learning_handoff_required_since']='2000-01-01T00:00:00+00:00'
        args=dict(outcome='candidate',reviewer='emp-fixture',scope='personal',title='Fixture boundary',
            summary='Fixture boundary observation',guidance='Check the fixture boundary.',limitations='Fixture only',evidence_ref='',confidence='low')
        result=self.execute([
            call('write_file',path='planning/TASK-001/plan.md',content='Fixture deliverable'),
            Turn(calls=[ToolCall('checkpoint','save_checkpoint',{'text':'Observed fixture boundary in the test.'}),
                        ToolCall('assessment','assess_learning',args),
                        ToolCall('submission','submit_work',{'evidence':'Fixture evidence'})],stop='tool_calls')])
        self.assertEqual('submitted',result['status'],result)
        self.assertEqual(2,result['model_calls'])

    def test_failed_bundled_checkpoint_skips_assessment_and_submission(self):
        self.engine.config['learning_handoff_required_since']='2000-01-01T00:00:00+00:00'
        args=dict(outcome='candidate',reviewer='emp-fixture',scope='personal',title='Fixture boundary',
            summary='Fixture observation',guidance='Check boundary.',limitations='Fixture only',evidence_ref='',confidence='low')
        result=self.execute([
            call('write_file',path='planning/TASK-001/plan.md',content='Fixture deliverable'),
            Turn(calls=[ToolCall('checkpoint','save_checkpoint',{'text':''}),ToolCall('assessment','assess_learning',args),
                        ToolCall('submission','submit_work',{'evidence':'Fixture evidence'})],stop='tool_calls'),
            Turn(text='Checkpoint needs correction')])
        self.assertEqual('suspended',result['status'])
        self.assertEqual([],self.engine.inspect_task('pilot','TASK-001')['submissions'])
        self.assertFalse((self.root/'employees/emp-0001-oliver/knowledge-assessments'/f'{self.session}.md').exists())

    def test_tools_produce_deliverable_in_worktree_and_submit_without_accepting(self):
        result = self.execute([
            call("write_file", path="planning/TASK-001/plan.md", content="# Verified fixture plan\n"),
            call("submit_work", evidence="Synthetic fixture: file written; no tests executed by agent."),
        ])
        self.assertEqual("submitted", result["status"], result)
        self.assertEqual((2, 2, 20, 10), (result["model_calls"], result["tool_calls"], result["input_tokens"], result["output_tokens"]))
        self.assertTrue((Path(result["workspace"]) / "planning/TASK-001/plan.md").is_file())
        self.assertFalse((self.repository / "planning").exists())
        self.assertEqual("in_review", self.engine.inspect_task("pilot", "TASK-001")["status"])
        self.assertIn("tests_executed_by_runtime", self.engine.inspect_task("pilot", "TASK-001")["submissions"][0]["evidence"])
        self.assertEqual("", git(self.repository, "status", "--porcelain"))

    def test_writes_outside_assignment_fail_and_model_receives_tool_error(self):
        backend = ScriptedBackend([
            call("write_file", path="README.md", content="Wrong owner"),
            Turn(text="Blocked; need coordination"),
        ])
        result = self.runner.execute(self.session, "openai", str(self.repository), backend=backend, environ=ENV)
        self.assertEqual("suspended", result["status"])
        self.assertTrue(backend.histories[1][-1]["is_error"])
        self.assertEqual("# Source fixture\n", (Path(result["workspace"]) / "README.md").read_text(encoding="utf-8"))

    def test_resume_can_switch_provider_without_losing_checkpoint_or_work(self):
        first = self.execute([
            call("write_file", path="planning/TASK-001/plan.md", content="Progress survives provider switch"),
            call("save_checkpoint", text="Next: verify the plan and hand off"),
            Turn(text="Paused for review of approach"),
        ])
        self.assertEqual("suspended", first["status"])
        new_session = self.engine.resume(self.session)["session"]
        backend = ScriptedBackend([call("read_file", path="planning/TASK-001/plan.md"),
                                    call("submit_work", evidence="Synthetic fixture: resumed and inspected file")])
        second = self.runner.execute(new_session, "anthropic", str(self.repository), backend=backend, environ=ENV)
        self.assertEqual("submitted", second["status"], second)
        self.assertEqual(first["workspace"], second["workspace"])
        self.assertEqual("anthropic", second["provider"])
        self.assertIn("Next: verify the plan", backend.histories[0][0]["text"])
        self.assertIn("Progress survives provider switch", backend.histories[1][-1]["output"])

    def test_duplicate_execution_does_not_make_a_second_provider_call(self):
        self.execute([Turn(text="Pause")])
        with self.assertRaises(WorkplaceError):
            self.execute([Turn(text="Should not run")])
        self.assertEqual(1, self.runner.inspect(self.session)["model_calls"])

    def test_model_call_limit_suspends_with_durable_progress(self):
        value = self.config()
        value["limits"]["max_model_calls"] = 1
        self.config(**value)
        result = self.execute([call("save_checkpoint", text="Resume from this known point")])
        self.assertEqual("suspended", result["status"])
        self.assertEqual("Model-call limit reached", result["reason"])
        self.assertEqual(1, result["model_calls"])
        new_session = self.engine.resume(self.session)["session"]
        with self.engine.connection() as db:
            self.assertEqual("Resume from this known point", self.engine.session(db, new_session)["checkpoint"])

    def test_failed_provider_request_records_unknown_usage_and_retains_worktree(self):
        result = self.execute([WorkplaceError("Provider returned HTTP 429; request was not retried")])
        self.assertEqual("failed", result["status"])
        self.assertEqual(1, result["model_calls"])
        self.assertFalse(result["usage_complete"])
        self.assertTrue(Path(result["workspace"]).is_dir())
        self.assertEqual("suspended", self.engine.status()["tasks"][0]["status"])

    def test_incomplete_turn_executes_no_tools(self):
        turn = call("write_file", path="planning/TASK-001/plan.md", content="Must not execute")
        turn.stop = "incomplete"
        result = self.execute([turn])
        self.assertEqual("suspended", result["status"])
        self.assertEqual(0, result["tool_calls"])
        self.assertFalse((Path(result["workspace"]) / "planning").exists())

    def test_missing_deliverable_cannot_be_submitted(self):
        result = self.execute([call("submit_work", evidence="Claimed work with no file"), Turn(text="Need implementation")])
        self.assertEqual("suspended", result["status"])
        self.assertEqual([], self.engine.inspect_task("pilot", "TASK-001")["submissions"])

    def test_profile_precedence_and_preview_need_no_api_key(self):
        self.config(default_profile="openai", employee_profiles={"emp-0001": "anthropic"})
        self.assertEqual("anthropic", execution_plan(self.engine, self.session, environ=ENV)["provider"])
        self.assertEqual("openai", execution_plan(self.engine, self.session, "openai", environ=ENV)["provider"])
        self.engine.create_task(self.task("TASK-002", execution={"profile": "openai"}))
        self.engine.suspend(self.session)
        other = self.claim("TASK-002")
        self.assertEqual("openai", execution_plan(self.engine, other, environ=ENV)["provider"])
        self.assertNotIn("api_key", execution_plan(self.engine, other, environ=ENV))
        with self.assertRaisesRegex(WorkplaceError, "OPENAI_API_KEY"):
            self.runner.execute(other, "openai", str(self.repository), environ=ENV)
        with self.engine.connection() as db:
            self.assertEqual(0, db.execute("SELECT count(*) FROM executions").fetchone()[0])

    def test_source_override_uses_required_branch_and_preserves_other_repositories(self):
        with self.engine.connection(write=True) as db:
            row = db.execute("SELECT definition FROM projects WHERE id='pilot'").fetchone()
            definition = json.loads(row[0])
            definition['source_repository'] = str(self.repository)
            db.execute("UPDATE projects SET definition=? WHERE id='pilot'", (json.dumps(definition),))
        self.config(source_repository_overrides={str(self.repository): {'path': str(self.repository), 'branch': 'main'}})
        with patch.dict('os.environ', {'GIT_DIR': str(self.repository / 'not-a-git-dir')}):
            self.assertEqual(str(self.repository), execution_plan(self.engine, self.session, 'openai', environ=ENV)['source_repository'])
        self.config(source_repository_overrides={str(self.repository): {'path': str(self.repository), 'branch': 'other'}})
        with self.assertRaisesRegex(WorkplaceError, 'required branch'):
            execution_plan(self.engine, self.session, 'openai', environ=ENV)
        self.config(source_repository_overrides={str(self.repository / 'unrelated'): {'path': str(self.repository), 'branch': 'other'}})
        self.assertEqual(str(self.repository), execution_plan(self.engine, self.session, 'openai', environ=ENV)['source_repository'])

    def test_additional_backend_can_register_without_api_credentials(self):
        configuration = self.config()
        configuration["profiles"]["offline-fixture"] = {"provider": "offline-fixture", "model": "synthetic"}
        self.config(**configuration)
        registry = BackendRegistry()
        registry.register("offline-fixture", lambda model, key, limits: ScriptedBackend([Turn(text="Synthetic offline fixture")]))
        result = Runner(self.engine, registry).execute(self.session, "offline-fixture", str(self.repository), environ={})
        self.assertEqual("offline-fixture", result["provider"])
        self.assertEqual("suspended", result["status"])
        with self.assertRaisesRegex(WorkplaceError, "already registered"):
            registry.register("offline-fixture", lambda *args: None)

    def test_tool_call_limit_applies_across_a_batch(self):
        value = self.config()
        value["limits"]["max_tool_calls"] = 1
        self.config(**value)
        turn = Turn(calls=[ToolCall("a", "save_checkpoint", {"text": "First checkpoint"}),
                           ToolCall("b", "write_file", {"path": "planning/TASK-001/plan.md", "content": "Should not execute"})],
                    stop="tool_calls")
        result = self.execute([turn])
        self.assertEqual(1, result["tool_calls"])
        self.assertEqual("suspended", result["status"])
        self.assertFalse((Path(result["workspace"]) / "planning/TASK-001/plan.md").exists())

    def test_history_limit_suspends_before_a_provider_request(self):
        value = self.config()
        value["limits"]["max_request_bytes"] = 100
        self.config(**value)
        backend = ScriptedBackend([])
        result = self.runner.execute(self.session, "openai", str(self.repository), backend=backend, environ=ENV)
        self.assertEqual("suspended", result["status"])
        self.assertEqual(0, result["model_calls"])
        self.assertTrue(result["usage_complete"])
        self.assertEqual([], backend.histories)

    def test_real_openai_adapter_runs_tool_loop_with_offline_transport(self):
        responses = iter([
            {"status": "completed", "output": [{"type": "function_call", "call_id": "write", "name": "write_file",
              "arguments": json.dumps({"path": "planning/TASK-001/plan.md", "content": "Synthetic offline fixture"})}],
             "usage": {"input_tokens": 10, "output_tokens": 3}},
            {"status": "completed", "output": [{"type": "function_call", "call_id": "submit", "name": "submit_work",
              "arguments": json.dumps({"evidence": "Synthetic fixture: existence check only"})}],
             "usage": {"input_tokens": 12, "output_tokens": 4}},
        ])
        backend = OpenAIBackend("test-model", "secret-test-key", LIMITS, lambda *args, **kwargs: next(responses))
        result = self.runner.execute(self.session, "openai", str(self.repository), backend=backend, environ=ENV)
        self.assertEqual("submitted", result["status"])
        self.assertEqual(22, result["input_tokens"])
        self.assertNotIn("secret-test-key", json.dumps(result))

    def test_real_anthropic_adapter_runs_tool_loop_with_offline_transport(self):
        responses = iter([
            {"stop_reason": "tool_use", "content": [{"type": "tool_use", "id": "write", "name": "write_file",
              "input": {"path": "planning/TASK-001/plan.md", "content": "Synthetic offline fixture"}}],
             "usage": {"input_tokens": 10, "output_tokens": 3}},
            {"stop_reason": "tool_use", "content": [{"type": "tool_use", "id": "submit", "name": "submit_work",
              "input": {"evidence": "Synthetic fixture: existence check only"}}],
             "usage": {"input_tokens": 12, "output_tokens": 4}},
        ])
        backend = AnthropicBackend("test-model", "secret-test-key", LIMITS, lambda *args, **kwargs: next(responses))
        result = self.runner.execute(self.session, "anthropic", str(self.repository), backend=backend, environ=ENV)
        self.assertEqual("submitted", result["status"])
        self.assertEqual(22, result["input_tokens"])
        self.assertNotIn("secret-test-key", json.dumps(result))

    def test_manual_recovery_marks_orphan_and_allows_fresh_session(self):
        # Simulate process death after reservation, before any network request.
        with self.engine.connection(write=True) as db:
            db.execute("""INSERT INTO executions(session,profile,provider,model,repository,status,created_at)
                VALUES (?,'openai','openai','fixture',?,'running','fixture')""", (self.session, str(self.repository)))
        result = self.runner.recover(self.session, "Fixture process has been stopped")
        self.assertEqual("suspended", result["status"])
        self.assertNotEqual(self.session, self.engine.resume(self.session)["session"])

    def test_scoped_memory_tool_cannot_read_another_employee(self):
        self.memory_file("employees/emp-0001-oliver/learnings/own.md", "# Useful\nOwn evidence")
        self.memory_file("employees/emp-fixture/learnings/private.md", "# Private\nOther employee")
        memory = Memory(self.engine)
        self.assertIn("Own evidence", memory.read("emp-0001", "employees/emp-0001-oliver/learnings/own.md")["content"])
        with self.assertRaisesRegex(WorkplaceError, "permitted scopes"):
            memory.read("emp-0001", "employees/emp-fixture/learnings/private.md")

    def test_symlinks_cannot_redirect_writes_to_another_owned_component(self):
        workspace = Path(self.temp.name) / "tools-fixture"
        workspace.mkdir()
        (workspace / "planning/TASK-001").mkdir(parents=True)
        (workspace / "quality").mkdir()
        target = workspace / "quality/private.md"
        target.write_text("Original", encoding="utf-8")
        try:
            (workspace / "planning/TASK-001/link.md").symlink_to(target)
        except OSError:
            self.skipTest("Symlink creation is unavailable")
        tools = AgentTools(self.engine, self.session, workspace,
                           self.task(deliverables=["planning/TASK-001/plan.md"]), "emp-0001", 16000)
        with self.assertRaisesRegex(WorkplaceError, "allowed paths"):
            tools.call("write_file", {"path": "planning/TASK-001/link.md", "content": "Must not write"})
        self.assertEqual("Original", target.read_text(encoding="utf-8"))

    def test_source_tools_reject_metadata_devices_and_control_tree(self):
        workspace = Path(self.temp.name) / "protected-tools-fixture"
        workspace.mkdir()
        tools = AgentTools(self.engine, self.session, workspace, self.task(), "emp-0001", 16000, ["organization"])
        for path in (".git", ".env", ".env.local", "planning/TASK-001/NUL", "planning/TASK-001/alias.",
                     "planning/TASK-001/file.md:stream", "organization/employees/emp-fixture/private.md"):
            with self.subTest(path=path), self.assertRaises(WorkplaceError):
                tools.path(path)

    def test_schema_one_migration_keeps_existing_tasks(self):
        with self.engine.connection(write=True) as db:
            db.execute("DROP TABLE execution_events")
            db.execute("DROP TABLE executions")
            db.execute("UPDATE metadata SET value='1' WHERE key='schema_version'")
        self.engine.initialize()
        self.assertEqual("in_progress", self.engine.inspect_task("pilot", "TASK-001")["status"])
        with self.engine.connection() as db:
            self.assertEqual("2", db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()[0])


if __name__ == "__main__":
    unittest.main()
