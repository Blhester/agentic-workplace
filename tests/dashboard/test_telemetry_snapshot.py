"""SNAPSHOT-TELEMETRY-001: additive telemetry projection in /api/snapshot."""
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from agentic_workplace.dashboard import snapshot
from agentic_workplace.dashboard import telemetry as projection
from agentic_workplace.telemetry import SCHEMA as TELEMETRY_SCHEMA, Telemetry

EXISTING_KEYS = {"generated_at", "employees", "projects", "tasks", "sessions", "executions", "activity"}
TELEMETRY_KEYS = {"telemetry", "employee_presence", "session_telemetry", "employee_usage", "employee_metrics"}
# Additive DATA-ROOMS-001 keys (room-grouping-tabs-v2.md sections 6 and 12).
ROOM_KEYS = {"rooms", "rooms_basis", "character_stats"}
CORE = """
CREATE TABLE employees(id TEXT PRIMARY KEY, definition TEXT, status TEXT);
CREATE TABLE projects(id TEXT PRIMARY KEY, definition TEXT);
CREATE TABLE tasks(project, id, owner, status, definition);
CREATE TABLE sessions(id TEXT PRIMARY KEY, project, task, employee, status, checkpoint TEXT NOT NULL DEFAULT '',
    created_at, ended_at);
CREATE TABLE executions(session TEXT PRIMARY KEY, profile, provider, model, repository, workspace, status,
    model_calls INTEGER DEFAULT 0, tool_calls INTEGER DEFAULT 0, input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0, usage_complete INTEGER NOT NULL DEFAULT 0, reason, created_at, ended_at);
CREATE TABLE submissions(id INTEGER PRIMARY KEY, session, evidence, created_at);
CREATE TABLE reviews(id INTEGER PRIMARY KEY, submission, reviewer, decision, evidence, created_at);
"""


def ago(minutes=0, seconds=0):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes, seconds=seconds)).isoformat()


def at(day, hour=12, minute=0, second=0):
    return datetime(2026, 12, day, hour, minute, second, tzinfo=timezone.utc).isoformat()


class Records:
    """A disposable database built from fixed, explicit records."""

    def __init__(self, folder, telemetry=True):
        self.path = Path(folder) / "workplace.sqlite3"
        self.db = sqlite3.connect(self.path)
        self.db.executescript(CORE)
        if telemetry:
            self.db.executescript(TELEMETRY_SCHEMA)
        for employee, name in (("emp-a", "Ada"), ("emp-b", "Bo"), ("emp-c", "Cy")):
            self.db.execute("INSERT INTO employees VALUES (?,?,?)",
                            (employee, json.dumps({"name": name, "role": "Engineer", "private": "x"}), "active"))
        self.db.execute("INSERT INTO projects VALUES ('p', ?)", (json.dumps({"name": "P", "objective": "O"}),))
        self.db.execute("INSERT INTO tasks VALUES ('p','T1','emp-a','pending',?)", (json.dumps({"title": "Task"}),))
        self.db.commit()

    def session(self, sid, employee, status, created, ended=None, task="T1"):
        self.db.execute("INSERT INTO sessions(id,project,task,employee,status,created_at,ended_at) VALUES (?,?,?,?,?,?,?)",
                        (sid, "p", task, employee, status, created, ended))

    def predict(self, sid, tokens, seconds, late=0, committed="2026-12-01T00:00:00+00:00"):
        self.db.execute("INSERT INTO session_predictions VALUES (?,?,?,?,?)", (sid, tokens, seconds, committed, late))

    def usage(self, sid, tokens_in, tokens_out, completeness, reported="2026-12-01T00:00:00+00:00"):
        self.db.execute("""INSERT INTO session_usage_reports(session,input_tokens,output_tokens,completeness,
            reported_by,reported_at) VALUES (?,?,?,?,?,?)""", (sid, tokens_in, tokens_out, completeness, "x", reported))

    def outcome(self, sid, status, source="review", recorded="2026-12-01T00:00:00+00:00"):
        self.db.execute("INSERT INTO session_outcomes(session,status,source,recorded_at) VALUES (?,?,?,?)",
                        (sid, status, source, recorded))

    def host(self, sid, family, reported, heartbeat=None, label=None):
        self.db.execute("INSERT INTO session_hosts VALUES (?,?,?,?,?,'host-reported')", (sid, family, label, reported, heartbeat))

    def execution(self, sid, tokens_in, tokens_out, complete, created="2026-12-01T00:00:00+00:00"):
        self.db.execute("""INSERT INTO executions(session,profile,provider,model,repository,status,input_tokens,
            output_tokens,usage_complete,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (sid, "default", "fixture-provider", "fixture-model", "repo", "submitted", tokens_in, tokens_out,
                         complete, created))

    def snapshot(self):
        self.db.commit(); self.db.close()
        before = self.path.read_bytes()
        result = snapshot(self.path)
        assert before == self.path.read_bytes(), "snapshot modified the database"
        return result


def by(items, key, value):
    return next(item for item in items if item[key] == value)


class SnapshotTelemetryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)

    def scored(self, records, sid, *, tokens=(900, 300), predicted=(1000, 600), span=660, outcome="done",
               employee="emp-a", day=10, source="review"):
        start = datetime(2026, 12, day, 9, 0, tzinfo=timezone.utc)
        records.session(sid, employee, "submitted", start.isoformat(), (start + timedelta(seconds=span)).isoformat())
        if predicted:
            records.predict(sid, *predicted)
        if tokens:
            records.usage(sid, tokens[0], tokens[1], "observed")
        if outcome:
            records.outcome(sid, outcome, source)

    # Compatibility ---------------------------------------------------------------------------------
    def test_pre_telemetry_database_is_unchanged_and_telemetry_is_honestly_empty(self):
        records = Records(self.folder.name, telemetry=False)
        records.session("s1", "emp-a", "active", ago(5))
        data = records.snapshot()
        self.assertEqual(EXISTING_KEYS | TELEMETRY_KEYS | ROOM_KEYS, set(data))
        self.assertEqual([], data["character_stats"])
        self.assertFalse(data["telemetry"]["available"])
        self.assertEqual(data["generated_at"], data["telemetry"]["view_time"])
        for key in TELEMETRY_KEYS - {"telemetry"}:
            self.assertEqual([], data[key], key)
        self.assertEqual(["s1"], [s["id"] for s in data["sessions"]])
        self.assertEqual({"id", "name", "role", "department", "status", "approved_avatar"}, set(data["employees"][0]))
        db = sqlite3.connect(records.path)
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        db.close()
        self.assertFalse(tables & set(projection.TABLES), "snapshot must not create telemetry tables")

    def test_existing_keys_are_identical_with_and_without_telemetry_tables(self):
        claimed = ago(2)

        def build(folder, telemetry):
            records = Records(folder, telemetry=telemetry)
            records.session("s1", "emp-a", "submitted", at(1), at(1, 13))
            records.session("s2", "emp-b", "active", claimed)
            records.db.execute("INSERT INTO submissions VALUES (1,'s1','e',?)", (at(1, 13),))
            if telemetry:
                records.predict("s1", 10, 10); records.outcome("s1", "done"); records.host("s2", "codex", ago(1))
            return records.snapshot()
        with tempfile.TemporaryDirectory() as other:
            legacy, current = build(other, False), build(self.folder.name, True)
        for key in EXISTING_KEYS - {"generated_at"}:
            self.assertEqual(legacy[key], current[key], key)
        self.assertTrue(current["telemetry"]["available"])

    def test_some_but_not_all_telemetry_tables_count_as_absent(self):
        records = Records(self.folder.name, telemetry=False)
        records.db.execute("CREATE TABLE session_hosts(session, host_family, host_label, reported_at, last_heartbeat_at, source)")
        records.session("s1", "emp-a", "active", ago(1))
        data = records.snapshot()
        self.assertFalse(data["telemetry"]["available"])
        self.assertEqual([], data["employee_presence"])

    def test_telemetry_contract_header(self):
        records = Records(self.folder.name)
        data = records.snapshot()
        self.assertEqual({"available": True, "view_time": data["generated_at"], "freshness_seconds": 900,
                          "weights": {"token_prediction_accuracy": 0.30, "time_prediction_accuracy": 0.25,
                                      "completion_factor": 0.30, "token_efficiency": 0.15},
                          "completion_factors": {"done": 1.0, "rework-needed": 0.8, "sent-back": 0.5}},
                         data["telemetry"])
        self.assertAlmostEqual(1.0, sum(data["telemetry"]["weights"].values()))
        self.assertEqual(["emp-a", "emp-b", "emp-c"], [p["employee"] for p in data["employee_presence"]])

    def test_reduced_legacy_table_shapes_are_tolerated(self):
        path = Path(self.folder.name) / "legacy.sqlite3"
        db = sqlite3.connect(path)
        db.executescript("""CREATE TABLE employees(id, definition, status); CREATE TABLE projects(id, definition);
            CREATE TABLE tasks(project, id, owner, status, definition);
            CREATE TABLE sessions(id, project, task, employee, status, created_at, ended_at);
            CREATE TABLE executions(session, status, created_at, ended_at);""")
        db.executescript(TELEMETRY_SCHEMA.replace("REFERENCES sessions(id)", ""))
        db.execute("INSERT INTO employees VALUES ('emp-a', '{}', 'active')")
        db.execute("INSERT INTO sessions VALUES ('s1','p','T','emp-a','submitted',?,?)", (at(1), at(1, 13)))
        db.execute("INSERT INTO executions VALUES ('s1','submitted',?,?)", (at(1), at(1, 13)))
        db.commit(); db.close()
        data = snapshot(path)
        item = data["session_telemetry"][0]
        self.assertEqual(("api-runner", None, "unavailable"), (item["source"], item["actual_tokens"], item["tokens_label"]))
        self.assertEqual("api-runner", item["host_family"])

    # Scoring ---------------------------------------------------------------------------------------
    def test_complete_four_input_composite(self):
        records = Records(self.folder.name)
        self.scored(records, "s1")
        data = records.snapshot()
        point = by(data["employee_metrics"], "employee", "emp-a")["series"][0]
        self.assertEqual(("complete", []), (point["gauge"], point["missing"]))
        self.assertEqual(0.8, point["token_prediction_accuracy"])     # 1 - |1200-1000|/1000
        self.assertEqual(0.9, point["time_prediction_accuracy"])      # 1 - |660-600|/600
        self.assertEqual(1.0, point["completion_factor"])
        self.assertEqual(0.8333, point["token_efficiency"])           # min(1, 1000/1200)
        self.assertEqual(0.89, point["composite"])                    # .3*.8+.25*.9+.3*1+.15*.8333
        self.assertEqual("done", point["completion_status"])
        item = by(data["session_telemetry"], "session", "s1")
        self.assertEqual((1000, 1200, "observed", 600, 660, "session-active-span", "done", False),
                         (item["predicted_tokens"], item["actual_tokens"], item["tokens_label"], item["predicted_seconds"],
                          item["actual_seconds"], item["time_basis"], item["outcome"], item["prediction_late"]))

    def test_size_normalization_scores_large_and_small_tasks_alike(self):
        records = Records(self.folder.name)
        self.scored(records, "small", tokens=(110, 0), predicted=(100, 100), span=110, day=2)
        self.scored(records, "large", tokens=(110000, 0), predicted=(100000, 100000), span=110000, day=3)
        series = by(records.snapshot()["employee_metrics"], "employee", "emp-a")["series"]
        small, large = series
        for name in ("token_prediction_accuracy", "time_prediction_accuracy", "token_efficiency", "composite"):
            self.assertEqual(small[name], large[name], name)
        self.assertEqual(0.9, small["token_prediction_accuracy"])
        self.assertEqual(0.9091, small["token_efficiency"])

    def test_accuracy_floors_at_zero_and_under_use_does_not_exceed_one(self):
        self.assertEqual(0.0, projection.ratio_accuracy(5000, 1000))
        self.assertEqual(1.0, projection.ratio_accuracy(1000, 1000))
        self.assertEqual(0.5, projection.ratio_accuracy(500, 1000))
        self.assertEqual(1.0, projection.token_efficiency(10, 1000))
        self.assertEqual(1.0, projection.token_efficiency(0, 1000))   # a recorded zero, not a missing value
        self.assertIsNone(projection.ratio_accuracy(None, 1000))
        self.assertIsNone(projection.token_efficiency(1000, None))
        self.assertIsNone(projection.composite({"token_prediction_accuracy": 1, "time_prediction_accuracy": 1,
                                                "completion_factor": 1, "token_efficiency": None}))

    def test_completion_penalty_multipliers(self):
        records = Records(self.folder.name)
        self.scored(records, "done", outcome="done", day=2)
        self.scored(records, "rework", outcome="rework-needed", source="report", day=3)
        self.scored(records, "rejected", outcome="sent-back", day=4)
        self.scored(records, "reject-then-report", outcome="sent-back", day=5)
        records.outcome("reject-then-report", "done", "report")
        self.scored(records, "accept-then-rework", outcome="done", day=6)
        records.outcome("accept-then-rework", "rework-needed", "report")
        series = by(records.snapshot()["employee_metrics"], "employee", "emp-a")["series"]
        got = {p["session"]: (p["completion_status"], p["completion_factor"]) for p in series}
        self.assertEqual({"done": ("done", 1.0), "rework": ("rework-needed", 0.8), "rejected": ("sent-back", 0.5),
                          "reject-then-report": ("sent-back", 0.5), "accept-then-rework": ("rework-needed", 0.8)}, got)
        composites = {p["session"]: p["composite"] for p in series}
        self.assertAlmostEqual(composites["done"] - 0.3 * 0.5, composites["rejected"], places=4)
        self.assertAlmostEqual(composites["done"] - 0.3 * 0.2, composites["rework"], places=4)

    def test_missing_inputs_make_the_gauge_incomplete_without_zeros(self):
        records = Records(self.folder.name)
        self.scored(records, "no-usage", tokens=None, day=2)
        self.scored(records, "no-outcome", outcome=None, day=3)
        self.scored(records, "no-prediction", predicted=None, day=4)
        self.scored(records, "partial", tokens=None, day=5)
        records.usage("partial", 400, None, "partial")
        self.scored(records, "unavailable-report", tokens=None, day=6)
        records.usage("unavailable-report", None, None, "unavailable")
        data = records.snapshot()
        series = {p["session"]: p for p in by(data["employee_metrics"], "employee", "emp-a")["series"]}
        expected = {"no-usage": ["actual-tokens"], "no-outcome": ["outcome"], "no-prediction": ["prediction"],
                    "partial": ["actual-tokens-partial"], "unavailable-report": ["actual-tokens"]}
        for sid, missing in expected.items():
            point = series[sid]
            self.assertEqual(("incomplete", None, missing), (point["gauge"], point["composite"], point["missing"]), sid)
        self.assertIsNone(series["no-usage"]["token_prediction_accuracy"])
        self.assertIsNone(series["no-usage"]["token_efficiency"])
        self.assertEqual(0.9, series["no-usage"]["time_prediction_accuracy"])   # available inputs are still shown
        self.assertIsNone(series["no-outcome"]["completion_factor"])
        self.assertIsNone(series["no-prediction"]["time_prediction_accuracy"])
        items = {i["session"]: i for i in data["session_telemetry"]}
        self.assertEqual((None, "unavailable", "none"), (items["no-usage"]["actual_tokens"], items["no-usage"]["tokens_label"], items["no-usage"]["source"]))
        self.assertEqual((400, "partial"), (items["partial"]["actual_tokens"], items["partial"]["tokens_label"]))
        self.assertEqual((None, "unavailable"), (items["unavailable-report"]["actual_tokens"], items["unavailable-report"]["tokens_label"]))
        self.assertNotIn(0, [p["composite"] for p in series.values()])

    def test_late_prediction_is_incomplete_even_with_all_inputs(self):
        records = Records(self.folder.name)
        self.scored(records, "late", predicted=None)
        records.predict("late", 1000, 600, late=1)
        data = records.snapshot()
        point = by(data["employee_metrics"], "employee", "emp-a")["series"][0]
        self.assertEqual(("incomplete", None, ["prediction-late"]), (point["gauge"], point["composite"], point["missing"]))
        self.assertEqual(0.8, point["token_prediction_accuracy"])
        self.assertTrue(by(data["session_telemetry"], "session", "late")["prediction_late"])

    def test_active_or_unended_sessions_have_no_elapsed_time(self):
        records = Records(self.folder.name)
        records.session("active", "emp-a", "active", ago(3)); records.predict("active", 10, 10)
        records.session("odd", "emp-a", "suspended", at(1), "not-a-time"); records.predict("odd", 10, 10)
        data = records.snapshot()
        items = {i["session"]: i for i in data["session_telemetry"]}
        self.assertEqual((None, "in-progress"), (items["active"]["actual_seconds"], items["active"]["time_basis"]))
        self.assertEqual((None, "unavailable"), (items["odd"]["actual_seconds"], items["odd"]["time_basis"]))
        series = by(data["employee_metrics"], "employee", "emp-a")["series"]
        self.assertEqual(["odd"], [p["session"] for p in series])   # active sessions are not trend points
        self.assertIn("actual-seconds", series[0]["missing"])

    # Usage sources -----------------------------------------------------------------------------------
    def test_api_runner_executions_are_native_and_override_host_reports(self):
        records = Records(self.folder.name)
        self.scored(records, "runner", tokens=None, day=2)
        records.execution("runner", 700, 500, 1)
        records.usage("runner", 1, 1, "observed")
        self.scored(records, "runner-partial", tokens=None, day=3)
        records.execution("runner-partial", 50, 0, 0)
        self.scored(records, "runner-zero", tokens=None, day=4)
        records.execution("runner-zero", 0, 0, 1)
        self.scored(records, "hosted", day=5)
        data = records.snapshot()
        items = {i["session"]: i for i in data["session_telemetry"]}
        runner = items["runner"]
        self.assertEqual(("api-runner", "fixture-provider", "fixture-model", 1200, "observed", "api-runner", "api-runner-record"),
                         (runner["source"], runner["provider"], runner["model"], runner["actual_tokens"],
                          runner["tokens_label"], runner["host_family"], runner["host_source"]))
        self.assertEqual((50, "partial"), (items["runner-partial"]["actual_tokens"], items["runner-partial"]["tokens_label"]))
        self.assertEqual((0, "observed"), (items["runner-zero"]["actual_tokens"], items["runner-zero"]["tokens_label"]))
        self.assertEqual(("host-report", None, None), (items["hosted"]["source"], items["hosted"]["provider"], items["hosted"]["host_family"]))
        series = {p["session"]: p for p in by(data["employee_metrics"], "employee", "emp-a")["series"]}
        self.assertEqual("complete", series["runner"]["gauge"])
        self.assertEqual(["actual-tokens-partial"], series["runner-partial"]["missing"])
        self.assertEqual(("complete", 0.0, 1.0), (series["runner-zero"]["gauge"], series["runner-zero"]["token_prediction_accuracy"],
                                                  series["runner-zero"]["token_efficiency"]))

    def test_employee_usage_totals_and_coverage_never_count_missing_as_zero(self):
        records = Records(self.folder.name)
        self.scored(records, "a1", tokens=(100, 50), day=2)
        self.scored(records, "a2", tokens=None, day=3); records.usage("a2", 30, None, "partial")
        self.scored(records, "a3", tokens=None, day=4)
        self.scored(records, "a4", tokens=None, day=5); records.execution("a4", 10, 5, 1)
        records.session("b1", "emp-b", "submitted", at(1), at(1, 13))
        usage = {u["employee"]: u for u in records.snapshot()["employee_usage"]}
        a = usage["emp-a"]
        self.assertEqual((4, 2, 1, 1, 3), (a["sessions"], a["observed_sessions"], a["partial_sessions"],
                                           a["unavailable_sessions"], a["reported_sessions"]))
        self.assertEqual((140, 55, 195, True), (a["input_tokens"], a["output_tokens"], a["total_tokens"], a["total_is_lower_bound"]))
        self.assertEqual({"api-runner": 1, "host-report": 2}, a["sources"])
        b = usage["emp-b"]
        self.assertEqual((1, 0, 1, None, None, None, False), (b["sessions"], b["reported_sessions"], b["unavailable_sessions"],
                                                              b["input_tokens"], b["output_tokens"], b["total_tokens"],
                                                              b["total_is_lower_bound"]))
        c = usage["emp-c"]
        self.assertEqual((0, None), (c["sessions"], c["total_tokens"]))

    # Presence ------------------------------------------------------------------------------------------
    def test_presence_states_are_computed_against_generated_at(self):
        records = Records(self.folder.name)
        records.session("fresh", "emp-a", "active", ago(40)); records.host("fresh", "grok-bot", ago(40), ago(2), "bhnode")
        records.session("stale", "emp-b", "active", ago(60)); records.host("stale", "codex", ago(60), ago(16))
        records.session("old", "emp-c", "suspended", ago(60), ago(30)); records.host("old", "codex", ago(60), ago(1))
        data = records.snapshot()
        presence = {p["employee"]: p for p in data["employee_presence"]}
        a, b, c = presence["emp-a"], presence["emp-b"], presence["emp-c"]
        self.assertEqual(("active-host-reported", "grok-bot", "bhnode", ["fresh"]), (a["state"], a["host_family"], a["host_label"], a["active_sessions"]))
        self.assertLessEqual(a["signal_age_seconds"], 15 * 60)
        self.assertEqual(("active-stale-unverified", "codex"), (b["state"], b["host_family"]))
        self.assertGreater(b["signal_age_seconds"], 15 * 60)
        self.assertEqual(("no-active-claim", None, []), (c["state"], c["host_family"], c["active_sessions"]))
        for item in presence.values():
            self.assertEqual(data["generated_at"], item["as_of"])
            self.assertIn(item["state"], projection.PRESENCE_STATES)

    def test_unreported_api_runner_and_multiple_active_sessions(self):
        records = Records(self.folder.name)
        records.db.execute("INSERT INTO tasks VALUES ('p','T2','emp-a','pending','{}')")
        records.session("unreported", "emp-b", "active", ago(5))
        records.session("runner", "emp-c", "active", ago(5)); records.execution("runner", 0, 0, 0, created=ago(4))
        records.session("one", "emp-a", "active", ago(50)); records.host("one", "codex", ago(50), ago(20))
        records.session("two", "emp-a", "active", ago(5), task="T2"); records.host("two", "grok-bot", ago(3))
        presence = {p["employee"]: p for p in records.snapshot()["employee_presence"]}
        self.assertEqual(("active-host-unreported", None, []), (presence["emp-b"]["state"], presence["emp-b"]["host_family"], presence["emp-b"]["hosts"]))
        self.assertEqual(("active-host-reported", "api-runner"), (presence["emp-c"]["state"], presence["emp-c"]["host_family"]))
        self.assertEqual("api-runner-record", presence["emp-c"]["hosts"][0]["source"])
        a = presence["emp-a"]
        self.assertEqual(("active-host-reported", "grok-bot"), (a["state"], a["host_family"]))
        self.assertEqual(["one", "two"], sorted(a["active_sessions"]))
        self.assertEqual({("one", "codex", False), ("two", "grok-bot", True)},
                         {(h["session"], h["host_family"], h["fresh"]) for h in a["hosts"]})

    def test_unparseable_host_times_are_stale_not_fresh(self):
        records = Records(self.folder.name)
        records.session("s", "emp-a", "active", ago(5)); records.host("s", "other", "yesterday-ish")
        a = by(records.snapshot()["employee_presence"], "employee", "emp-a")
        self.assertEqual(("active-stale-unverified", None, None), (a["state"], a["last_signal_at"], a["signal_age_seconds"]))

    # Trend series ----------------------------------------------------------------------------------------
    def test_series_is_chronological_with_gaps_and_no_leaderboard(self):
        records = Records(self.folder.name)
        self.scored(records, "third", day=9)
        self.scored(records, "first", day=3, employee="emp-b")
        self.scored(records, "gap", tokens=None, day=5)
        self.scored(records, "earliest", day=1, outcome="sent-back")
        records.session("legacy", "emp-a", "submitted", at(2), at(2, 13))   # no telemetry: not a trend point
        records.session("bad-time", "emp-a", "suspended", "?", "?"); records.predict("bad-time", 5, 5)
        data = records.snapshot()
        self.assertEqual(["emp-a", "emp-b", "emp-c"], [m["employee"] for m in data["employee_metrics"]])
        series = by(data["employee_metrics"], "employee", "emp-a")["series"]
        self.assertEqual(["earliest", "gap", "third", "bad-time"], [p["session"] for p in series])
        self.assertEqual([None, None], [series[1]["composite"], series[3]["composite"]])
        self.assertIsNone(series[3]["at"])
        times = [datetime.fromisoformat(p["at"]) for p in series[:3]]
        self.assertEqual(sorted(times), times)
        self.assertEqual(["first"], [p["session"] for p in by(data["employee_metrics"], "employee", "emp-b")["series"]])
        self.assertEqual([], by(data["employee_metrics"], "employee", "emp-c")["series"])
        expected = {"session", "project", "task", "at", "token_prediction_accuracy", "time_prediction_accuracy",
                    "completion_status", "completion_factor", "token_efficiency", "composite", "gauge", "missing"}
        self.assertEqual(expected, set(series[0]))
        for key in ("rank", "leaderboard", "best", "percentile"):
            self.assertNotIn(key, json.dumps(data["employee_metrics"]))

    def test_session_telemetry_contract_fields(self):
        records = Records(self.folder.name)
        self.scored(records, "s1")
        item = records.snapshot()["session_telemetry"][0]
        contract = {"session", "employee", "project", "task", "source", "provider", "model", "host_family", "host_label",
                    "host_reported_at", "last_heartbeat_at", "predicted_tokens", "actual_tokens", "tokens_label",
                    "predicted_seconds", "actual_seconds", "time_basis", "outcome", "prediction_late"}
        self.assertTrue(contract <= set(item), contract - set(item))


class EngineLifecycleSnapshotTests(unittest.TestCase):
    """Real runtime records: predict, report, submit, reject (sent-back), re-claim, accept (done)."""

    def test_review_outcomes_flow_into_the_trend_series(self):
        from test_workplace import Fixture

        class Case(Fixture):
            def runTest(self):
                pass
        case = Case(); case.setUp()
        try:
            engine = case.engine
            engine.create_task(case.task())
            telemetry = Telemetry(engine)
            data = snapshot(engine.db_path)
            self.assertFalse(data["telemetry"]["available"])
            first = case.claim()
            telemetry.predict(first, {"predicted_tokens": 1000, "predicted_seconds": 60})
            telemetry.host(first, {"host_family": "grok-bot", "host_label": "fixture host"})
            data = snapshot(engine.db_path)
            presence = by(data["employee_presence"], "employee", "emp-0001")
            self.assertEqual(("active-host-reported", "grok-bot"), (presence["state"], presence["host_family"]))
            telemetry.usage(first, {"input_tokens": 800, "output_tokens": 200, "completeness": "observed"})
            engine.submit(first, "Evidence one")
            engine.review("pilot", "TASK-001", "emp-fixture", "reject", "Needs more")
            second = case.claim()
            telemetry.predict(second, {"predicted_tokens": 500, "predicted_seconds": 60})
            engine.submit(second, "Evidence two")
            engine.review("pilot", "TASK-001", "emp-fixture", "accept", "Good")
            before = Path(engine.db_path).read_bytes()
            data = snapshot(engine.db_path)
            self.assertEqual(before, Path(engine.db_path).read_bytes())
            series = by(data["employee_metrics"], "employee", "emp-0001")["series"]
            self.assertEqual([first, second], [p["session"] for p in series])
            self.assertEqual(("sent-back", 0.5, "complete", 1.0), (series[0]["completion_status"], series[0]["completion_factor"],
                                                                   series[0]["gauge"], series[0]["token_prediction_accuracy"]))
            self.assertIsNotNone(series[0]["composite"])
            self.assertEqual(("done", "incomplete", ["actual-tokens"], None),
                             (series[1]["completion_status"], series[1]["gauge"], series[1]["missing"], series[1]["composite"]))
            presence = by(data["employee_presence"], "employee", "emp-0001")
            self.assertEqual("no-active-claim", presence["state"])
        finally:
            case.doCleanups()


if __name__ == "__main__":
    unittest.main()
