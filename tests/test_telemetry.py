import contextlib
import io
import shutil
import unittest

from test_workplace import Fixture

from agentic_workplace.cli import main
from agentic_workplace.engine import Engine, SCHEMA_VERSION
from agentic_workplace.memory import ContextBuilder
from agentic_workplace.telemetry import Telemetry, actual_usage, available, effective_outcome, ensure, session_summary
from agentic_workplace.validation import WorkplaceError


class TelemetryFixture(Fixture):
    def setUp(self):
        super().setUp()
        self.telemetry = Telemetry(self.engine)
        self.engine.create_task(self.task())

    def rows(self, sql, *params):
        with self.engine.connection() as db:
            return [dict(r) for r in db.execute(sql, params)]


class SchemaTests(TelemetryFixture):
    def test_tables_are_additive_idempotent_and_keep_schema_version(self):
        with self.engine.connection() as db:
            before = {r[0]: r[1] for r in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")}
            self.assertFalse(available(db))
        for _ in range(3):
            with self.engine.connection(write=True) as db:
                ensure(db)
        self.engine.initialize()
        with self.engine.connection() as db:
            after = {r[0]: r[1] for r in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table'")}
            self.assertTrue(available(db))
            version = db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()[0]
        self.assertEqual(str(SCHEMA_VERSION), version)
        for name, sql in before.items():
            self.assertEqual(sql, after[name], name)
        self.assertEqual({"session_hosts", "session_predictions", "session_usage_reports", "session_outcomes"},
                         set(after) - set(before))

    def test_readers_tolerate_databases_without_telemetry_tables(self):
        session = self.claim()
        with self.engine.connection() as db:
            summary = session_summary(db, session)
        self.assertFalse(summary["telemetry_available"])
        self.assertIsNone(summary["outcome"])
        self.assertEqual("unavailable", summary["usage"]["completeness"])


class PredictionTests(TelemetryFixture):
    def test_prediction_before_work_is_on_time_and_immutable(self):
        session = self.claim()
        result = self.telemetry.predict(session, {"predicted_tokens": 1200, "predicted_seconds": 600})
        self.assertFalse(result["late"])
        with self.assertRaisesRegex(WorkplaceError, "immutable"):
            self.telemetry.predict(session, {"predicted_tokens": 99999, "predicted_seconds": 9999})
        row = self.rows("SELECT * FROM session_predictions")[0]
        self.assertEqual((1200, 600, 0), (row["predicted_tokens"], row["predicted_seconds"], row["late"]))

    def test_prediction_after_checkpoint_in_same_session_is_late(self):
        session = self.claim()
        self.engine.checkpoint(session, "Already started")
        self.assertTrue(self.telemetry.predict(session, {"predicted_tokens": 5, "predicted_seconds": 5})["late"])

    def test_checkpoint_copied_by_resume_is_not_work_evidence(self):
        session = self.claim()
        self.engine.checkpoint(session, "Progress from the first session")
        self.engine.suspend(session)
        resumed = self.engine.resume(session)["session"]
        self.assertFalse(self.telemetry.predict(resumed, {"predicted_tokens": 10, "predicted_seconds": 10})["late"])

    def test_checkpoint_written_after_resume_makes_prediction_late(self):
        session = self.claim()
        self.engine.checkpoint(session, "First")
        self.engine.suspend(session)
        resumed = self.engine.resume(session)["session"]
        self.engine.checkpoint(resumed, "Second session progress")
        self.assertTrue(self.telemetry.predict(resumed, {"predicted_tokens": 10, "predicted_seconds": 10})["late"])

    def test_checkpoint_inherited_by_claim_after_rejection_is_not_work_evidence(self):
        session = self.claim()
        self.engine.checkpoint(session, "Attempt one")
        self.engine.submit(session, "Attempt one evidence")
        self.engine.review("pilot", "TASK-001", "emp-fixture", "reject", "Needs more")
        second = self.claim()
        self.assertFalse(self.telemetry.predict(second, {"predicted_tokens": 10, "predicted_seconds": 10})["late"])

    def test_invalid_predictions_are_rejected(self):
        session = self.claim()
        for bad in ({"predicted_tokens": 0, "predicted_seconds": 1}, {"predicted_tokens": 1, "predicted_seconds": -1},
                    {"predicted_tokens": 1.5, "predicted_seconds": 1}, {"predicted_tokens": True, "predicted_seconds": 1},
                    {"predicted_tokens": "10", "predicted_seconds": 1}, {"predicted_seconds": 1},
                    {"predicted_tokens": 1, "predicted_seconds": 1, "late": False}, ["not", "a", "mapping"]):
            with self.assertRaises(WorkplaceError, msg=repr(bad)):
                self.telemetry.predict(session, bad)
        with self.engine.connection() as db:
            self.assertFalse(available(db) and db.execute("SELECT 1 FROM session_predictions").fetchone())

    def test_predictions_require_an_active_session_of_the_same_employee(self):
        session = self.claim()
        with self.assertRaisesRegex(WorkplaceError, "own employee"):
            self.telemetry.predict(session, {"predicted_tokens": 1, "predicted_seconds": 1, "employee": "emp-fixture"})
        self.engine.suspend(session)
        with self.assertRaisesRegex(WorkplaceError, "active"):
            self.telemetry.predict(session, {"predicted_tokens": 1, "predicted_seconds": 1})
        with self.assertRaises(WorkplaceError):
            self.telemetry.predict("session-missing", {"predicted_tokens": 1, "predicted_seconds": 1})


class HostTests(TelemetryFixture):
    def test_host_report_and_heartbeat(self):
        session = self.claim()
        first = self.telemetry.host(session, {"host_family": "grok-bot", "host_label": "bhnode desktop"})
        self.assertIsNone(first["last_heartbeat_at"])
        beat = self.telemetry.host(session, {"host_family": "grok-bot"})
        self.assertIsNotNone(beat["last_heartbeat_at"])
        row = self.rows("SELECT * FROM session_hosts")[0]
        self.assertEqual(("grok-bot", "bhnode desktop", "host-reported"), (row["host_family"], row["host_label"], row["source"]))
        with self.assertRaisesRegex(WorkplaceError, "cannot change"):
            self.telemetry.host(session, {"host_family": "codex"})

    def test_host_validation(self):
        session = self.claim()
        for bad in ({"host_family": "chatgpt"}, {}, {"host_family": "codex", "host_label": "x" * 121},
                    {"host_family": "codex", "host_label": "two\nlines"}, {"host_family": "codex", "extra": 1},
                    {"host_family": "codex", "employee": "emp-fixture"}):
            with self.assertRaises(WorkplaceError, msg=repr(bad)):
                self.telemetry.host(session, bad)
        for family in ("codex", "api-runner", "other"):
            self.assertIn(family, ("codex", "grok-bot", "api-runner", "other"))


class UsageTests(TelemetryFixture):
    def test_usage_reports_are_appended_and_latest_is_used(self):
        session = self.claim()
        self.telemetry.usage(session, {"input_tokens": 100, "output_tokens": None, "completeness": "partial"})
        self.engine.submit(session, "Evidence")
        self.telemetry.usage(session, {"input_tokens": 900, "output_tokens": 300, "completeness": "observed", "note": "final"})
        self.assertEqual(2, len(self.rows("SELECT * FROM session_usage_reports")))
        with self.engine.connection() as db:
            usage = actual_usage(db, session)
        self.assertEqual(("host-report", 900, 300, "observed"),
                         (usage["source"], usage["input_tokens"], usage["output_tokens"], usage["completeness"]))
        self.assertEqual("emp-0001", self.rows("SELECT reported_by FROM session_usage_reports")[0]["reported_by"])

    def test_usage_validation(self):
        session = self.claim()
        for bad in ({"input_tokens": -1, "output_tokens": 1, "completeness": "observed"},
                    {"input_tokens": 1, "output_tokens": None, "completeness": "observed"},
                    {"input_tokens": None, "output_tokens": None, "completeness": "partial"},
                    {"input_tokens": 3, "output_tokens": None, "completeness": "unavailable"},
                    {"input_tokens": 1, "output_tokens": 1, "completeness": "estimated"},
                    {"input_tokens": 1.0, "output_tokens": 1, "completeness": "observed"},
                    {"input_tokens": 1, "output_tokens": 1, "completeness": "observed", "employee": "emp-fixture"}):
            with self.assertRaises(WorkplaceError, msg=repr(bad)):
                self.telemetry.usage(session, bad)
        self.telemetry.usage(session, {"completeness": "unavailable", "note": "host exposes no counter"})

    def test_api_runner_executions_remain_the_native_usage_source(self):
        session = self.claim()
        with self.engine.connection(write=True) as db:
            db.execute("""INSERT INTO executions(session,profile,provider,model,repository,workspace,status,
                model_calls,tool_calls,input_tokens,output_tokens,usage_complete,created_at)
                VALUES (?,?,?,?,?,?,'submitted',2,3,700,80,1,'2026-01-01T00:00:00+00:00')""",
                (session, "default", "openai", "model-x", "repo", "ws"))
        with self.assertRaisesRegex(WorkplaceError, "natively"):
            self.telemetry.usage(session, {"input_tokens": 1, "output_tokens": 1, "completeness": "observed"})
        with self.engine.connection() as db:
            summary = session_summary(db, session)
        self.assertEqual(("api-runner", 700, 80, "observed"), (summary["usage"]["source"], summary["usage"]["input_tokens"],
                                                               summary["usage"]["output_tokens"], summary["usage"]["completeness"]))
        self.assertEqual(("api-runner", "api-runner-record"), (summary["host"]["host_family"], summary["host"]["source"]))


class OutcomeTests(TelemetryFixture):
    def test_rejection_records_sent_back_without_changing_review_behavior(self):
        session = self.claim()
        self.engine.submit(session, "Evidence")
        result = self.engine.review("pilot", "TASK-001", "emp-fixture", "reject", "Missing tests")
        self.assertEqual("pending", result["status"])
        outcome = self.rows("SELECT * FROM session_outcomes")[0]
        self.assertEqual((session, "sent-back", "review"), (outcome["session"], outcome["status"], outcome["source"]))
        self.assertIsNotNone(outcome["review"])
        self.telemetry.outcome(session, {"status": "done"})  # a report cannot override a review rejection
        with self.engine.connection() as db:
            self.assertEqual("sent-back", effective_outcome(db, session))

    def test_acceptance_maps_to_done_unless_reported_rework(self):
        session = self.claim()
        self.engine.submit(session, "Evidence")
        self.engine.review("pilot", "TASK-001", "emp-fixture", "accept", "Good")
        with self.engine.connection() as db:
            self.assertEqual("done", effective_outcome(db, session))
        self.engine.create_task(self.task("TASK-002"))
        second = self.claim("TASK-002")
        self.telemetry.outcome(second, {"status": "rework-needed"})
        self.engine.submit(second, "Evidence")
        self.engine.review("pilot", "TASK-002", "emp-fixture", "accept", "Accepted after rework")
        with self.engine.connection() as db:
            self.assertEqual("rework-needed", effective_outcome(db, second))

    def test_reports_cannot_claim_sent_back_or_unknown_status(self):
        session = self.claim()
        for bad in ({"status": "sent-back"}, {"status": "great"}, {}, {"status": "done", "employee": "emp-fixture"}):
            with self.assertRaises(WorkplaceError, msg=repr(bad)):
                self.telemetry.outcome(session, bad)

    def test_review_failures_leave_no_outcome(self):
        session = self.claim()
        self.engine.submit(session, "Evidence")
        with self.assertRaisesRegex(WorkplaceError, "independent"):
            self.engine.review("pilot", "TASK-001", "emp-0001", "accept", "Self")
        with self.engine.connection() as db:
            self.assertFalse(available(db) and db.execute("SELECT 1 FROM session_outcomes").fetchone())


class CompatibilityTests(TelemetryFixture):
    def test_full_lifecycle_on_disposable_copy_of_a_pre_telemetry_database(self):
        session = self.claim()
        self.engine.checkpoint(session, "Started")
        self.engine.suspend(session)
        copy_root = self.root.parent / "copy-organization"
        shutil.copytree(self.root, copy_root)
        copy = Engine(copy_root)
        with copy.connection() as db:
            self.assertFalse(available(db))
        resumed = copy.resume(session)["session"]
        self.assertIn("Started", ContextBuilder(copy).build(resumed)["text"])
        Telemetry(copy).predict(resumed, {"predicted_tokens": 100, "predicted_seconds": 60})
        copy.checkpoint(resumed, "Continued")
        copy.submit(resumed, "Evidence")
        copy.review("pilot", "TASK-001", "owner", "reject", "Rework")
        third = copy.claim("pilot", "TASK-001", "emp-0001")["session"]
        copy.submit(third, "Evidence two")
        self.assertEqual("completed", copy.review("pilot", "TASK-001", "emp-fixture", "accept", "Done")["status"])
        inspected = copy.inspect_task("pilot", "TASK-001")
        self.assertEqual(["reject", "accept"], [r["decision"] for r in inspected["reviews"]])
        # The original disposable database never gained telemetry tables.
        with self.engine.connection() as db:
            self.assertFalse(available(db))
        self.assertEqual("suspended", self.rows("SELECT status FROM sessions WHERE id=?", session)[0]["status"])

    def cli(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return main(["--root", str(self.root), *argv])

    def test_cli_commands_round_trip(self):
        session = self.claim()
        files = {}
        for name, body in {"predict": "predicted_tokens: 50\npredicted_seconds: 30\n",
                           "host": "host_family: codex\nhost_label: laptop\n",
                           "usage": "input_tokens: 10\noutput_tokens: 5\ncompleteness: observed\n",
                           "outcome": "status: done\n"}.items():
            path = self.root.parent / f"{name}.yaml"
            path.write_text(body, encoding="utf-8")
            files[name] = str(path)
        for command, key in (("session-predict", "predict"), ("session-host-report", "host"),
                             ("session-usage-report", "usage"), ("session-outcome-report", "outcome")):
            self.assertEqual(0, self.cli(command, "--session", session, "--file", files[key]), command)
        self.assertEqual(2, self.cli("session-predict", "--session", session, "--file", files["predict"]))
        with self.engine.connection() as db:
            summary = session_summary(db, session)
        self.assertEqual(("codex", 50, 10, "done"), (summary["host"]["host_family"], summary["prediction"]["predicted_tokens"],
                                                     summary["usage"]["input_tokens"], summary["outcome"]))
        self.assertEqual(0, self.cli("session-telemetry", "--session", session))


if __name__ == "__main__":
    unittest.main()
