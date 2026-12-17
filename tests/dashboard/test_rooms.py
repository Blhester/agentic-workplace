"""DATA-ROOMS-001: runtime room projection and character_stats (room-grouping-tabs-v2.md rev 2).

Vectors in rooms_vectors.json are a byte copy of UX-ROOMS-001's
docs/dashboard/rooms-ux/derivation-examples.json (commit 39761a6). Every
organization here is synthetic or a read-only copy; the live database is never opened.
"""
import json
import random
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from agentic_workplace.dashboard import rooms, snapshot
from dashboard import telemetry_fixture

HERE = Path(__file__).resolve().parent
VECTORS = json.loads((HERE / "rooms_vectors.json").read_text(encoding="utf-8"))
CASES = {case["id"]: case for case in VECTORS["cases"]}
SHAPE = ("id", "label", "source", "members", "seats")


def person(eid, department=None, role=None, status="active", name=None):
    return {"id": eid, "name": name, "department": department, "role": role, "status": status}


class RoomVectorTests(unittest.TestCase):
    def test_contract_vectors_match_exactly(self):
        self.assertEqual("department-then-role", VECTORS["basis"])
        self.assertEqual({"current-organization", "cloned-sales-support-web", "edge-cases"}, set(CASES))
        for case in VECTORS["cases"]:
            with self.subTest(case=case["id"]):
                derived = rooms.derive_rooms(case["employees"])
                self.assertEqual(case["expected_rooms"], [{k: r[k] for k in SHAPE} for r in derived])
                for room in derived:
                    self.assertEqual(len(room["members"]), room["counts"]["people"])

    def test_live_organization_mapping_vector(self):
        derived = rooms.derive_rooms(CASES["current-organization"]["employees"])
        self.assertEqual(8, len(derived))
        self.assertEqual(14, sum(r["counts"]["people"] for r in derived))
        self.assertNotIn("unassigned", [r["id"] for r in derived])

    def test_differently_structured_organization_needs_no_code_change(self):
        case = CASES["cloned-sales-support-web"]
        derived = rooms.derive_rooms(case["employees"])
        self.assertEqual([r["id"] for r in case["expected_rooms"]], [r["id"] for r in derived])
        # A brand-new department appears as its own tab purely from employee records.
        grown = case["employees"] + [person("emp-9999", department="Field Operations", role="Technician")]
        ids = [r["id"] for r in rooms.derive_rooms(grown)]
        self.assertIn("field-operations", ids)
        self.assertEqual(len(derived) + 1, len(ids))

    def test_no_hard_coded_organization_names_in_code(self):
        source = Path(rooms.__file__).read_text(encoding="utf-8")
        generic = {"unassigned", "no department or role"}
        names = set()
        for case in VECTORS["cases"]:
            for employee in case["employees"]:
                for field in ("department", "role", "name"):
                    value = employee.get(field)
                    if isinstance(value, str) and value.strip() and value.strip().casefold() not in generic:
                        names.add(value.strip())
            names.update(r["label"] for r in case["expected_rooms"] if r["label"].casefold() not in generic)
        for name in sorted(names):
            with self.subTest(name=name):
                self.assertIsNone(re.search(r"(?<![A-Za-z])" + re.escape(name) + r"(?![A-Za-z])", source, re.I))


class RoomRuleTests(unittest.TestCase):
    def test_unknown_department_and_role_and_unassigned_only_when_non_empty(self):
        everyone_grouped = [person("emp-0001", "Ops"), person("emp-0002", None, "Clerk")]
        self.assertNotIn("unassigned", [r["id"] for r in rooms.derive_rooms(everyone_grouped)])
        mixed = everyone_grouped + [person("emp-0003", "  ", None), person("emp-0004", None, "")]
        derived = rooms.derive_rooms(mixed)
        self.assertEqual("unassigned", derived[-1]["id"])
        self.assertEqual("Unassigned", derived[-1]["label"])
        self.assertEqual(["emp-0003", "emp-0004"], derived[-1]["members"])
        self.assertEqual("role", next(r for r in derived if r["id"] == "clerk")["source"])

    def test_inactive_employees_are_excluded(self):
        derived = rooms.derive_rooms([person("emp-0001", "Ops"), person("emp-0002", "Ops", status="inactive"),
                                      person("emp-0003", "Lab", status="terminated")])
        self.assertEqual([("ops", ["emp-0001"])], [(r["id"], r["members"]) for r in derived])

    def test_stable_seats_and_vacancies(self):
        team = [person(f"emp-00{n:02d}", "Ops") for n in range(1, 4)]
        before = rooms.derive_rooms(team)[0]["seats"]
        self.assertEqual([None], [s["employee_id"] for s in before][3:])
        after = rooms.derive_rooms(team + [person("emp-0004", "Ops"), person("emp-0005", "Ops")])[0]["seats"]
        self.assertEqual(before[:3], after[:3])  # a new hire is appended; nobody moves
        self.assertEqual(8, len(after))
        self.assertEqual(["ops:2-1", "emp-0005"], [after[4]["seat_id"], after[4]["employee_id"]])
        self.assertEqual(3, sum(1 for s in after if s["employee_id"] is None))
        empty = rooms.seats("ops", [])
        self.assertEqual(4, len(empty))

    def test_deterministic_ordering_independent_of_input_order(self):
        employees = CASES["edge-cases"]["employees"] + CASES["cloned-sales-support-web"]["employees"]
        employees = [dict(e, id=f"{e['id']}-{i}") for i, e in enumerate(employees)]
        expected = rooms.derive_rooms(employees)
        for seed in range(5):
            shuffled = list(employees)
            random.Random(seed).shuffle(shuffled)
            self.assertEqual(expected, rooms.derive_rooms(shuffled))
        self.assertEqual("unassigned", expected[-1]["id"])

    def test_room_ids_fit_client_limit_including_collision_suffix(self):
        long_name = "a" * 161
        employees = [person("emp-0001", "b" * 160), person("emp-0002", long_name),
                     person("emp-0003", "c" * 160), person("emp-0004", "C" * 159 + "ć")]
        derived = rooms.derive_rooms(employees)
        ids = [room["id"] for room in derived]
        self.assertIn("b" * 160, ids)
        self.assertEqual(len(ids), len(set(ids)))
        for room in derived:
            self.assertRegex(room["id"], r"^[a-z0-9-]{1,160}$")
            self.assertTrue(all(seat["seat_id"].startswith(room["id"] + ":") for seat in room["seats"]))
        self.assertEqual(rooms.derive_rooms(list(reversed(employees))), derived)

    def test_final_ids_disambiguate_secondary_collisions(self):
        employees = [person("emp-0001", "Unassigned"), person("emp-0002", "unassigned-2f23e841"),
                     person("emp-0003", "unassigned-2f23e841-2"),
                     person("emp-0004")]
        derived = rooms.derive_rooms(employees)
        by_member = {room["members"][0]: room["id"] for room in derived}
        self.assertEqual("unassigned-2f23e841", by_member["emp-0002"])
        self.assertEqual("unassigned-2f23e841-3", by_member["emp-0001"])
        self.assertEqual("unassigned", by_member["emp-0004"])
        self.assertEqual(len(derived), len(set(by_member.values())))
        self.assertEqual(rooms.derive_rooms(list(reversed(employees))), derived)

    def test_long_and_empty_slug_final_collisions(self):
        long_name = "d" * 161
        initial = "d" * 151 + "-" + rooms._suffix(long_name)
        employees = [person("emp-0001", long_name), person("emp-0002", initial)]
        derived = rooms.derive_rooms(employees)
        self.assertEqual(2, len({room["id"] for room in derived}))
        self.assertTrue(all(re.fullmatch(r"[a-z0-9-]{1,160}", room["id"]) for room in derived))
        with patch.object(rooms, "_suffix", return_value="abcdef12"):
            derived = rooms.derive_rooms([person("emp-0001", "東京"), person("emp-0002", "大阪")])
        self.assertEqual(2, len({room["id"] for room in derived}))
        self.assertTrue(all(re.fullmatch(r"[a-z0-9-]{1,160}", room["id"]) for room in derived))

    def test_counts_reuse_snapshot_task_status(self):
        employees = [person("emp-0001", "Ops"), person("emp-0002", "Ops"), person("emp-0003", "Ops")]
        tasks = [{"owner": "emp-0001", "status": "in_progress"}, {"owner": "emp-0001", "status": "in_review"},
                 {"owner": "emp-0002", "status": "dismissed"}, {"owner": "emp-0003", "status": "completed"},
                 {"owner": "emp-0002", "status": "in_review"}]
        self.assertEqual({"people": 3, "claimed": 1, "awaiting_review": 2},
                         rooms.derive_rooms(employees, tasks)[0]["counts"])

    def test_module_is_read_only(self):
        source = Path(rooms.__file__).read_text(encoding="utf-8")
        for forbidden in ("sqlite3", "open(", "INSERT", "UPDATE", "DELETE", "write", "mkdir"):
            self.assertNotIn(forbidden, source)


VIEW = "2026-12-17T03:41:05+00:00"


def item(session, task, status, **values):
    base = {"session": session, "employee": "emp-0006", "project": "p", "task": task, "status": status,
            "predicted_seconds": None, "prediction_late": None, "actual_seconds": None,
            "actual_tokens": None, "input_tokens": None, "output_tokens": None, "tokens_label": "unavailable"}
    base.update(values)
    return base


def keys(items=(), usage=(), metrics=(), available=True):
    return {"telemetry": {"available": available, "view_time": VIEW}, "session_telemetry": list(items),
            "employee_usage": list(usage), "employee_metrics": list(metrics)}


class CharacterStatsTests(unittest.TestCase):
    employees = [person("emp-0006", "Eng"), person("emp-0002", "Eng"), person("emp-0099", "Eng", status="inactive")]
    sessions = [  # newest rowid first, like snapshot()
        {"id": "s3", "project": "p", "task": "T", "employee": "emp-0006", "status": "active",
         "created_at": "2026-12-17T03:09:05+00:00", "ended_at": None},
        {"id": "s2", "project": "p", "task": "T", "employee": "emp-0006", "status": "suspended",
         "created_at": "2026-12-16T20:00:00+00:00", "ended_at": "2026-12-16T21:00:00+00:00"},
        {"id": "s1", "project": "p", "task": "T", "employee": "emp-0006", "status": "suspended",
         "created_at": "2026-12-16T18:00:00+00:00", "ended_at": "2026-12-16T18:05:00+00:00"},
    ]

    def stats(self, telemetry, sessions=None):
        result = rooms.character_stats(self.employees, self.sessions if sessions is None else sessions, telemetry)
        self.assertEqual(["emp-0002", "emp-0006"], [s["employee"] for s in result])  # active only, by id
        return {s["employee"]: s for s in result}

    def test_absent_or_unavailable_telemetry_degrades_to_empty(self):
        self.assertEqual([], rooms.character_stats(self.employees, self.sessions, None))
        self.assertEqual([], rooms.character_stats(self.employees, self.sessions, {}))
        self.assertEqual([], rooms.character_stats(self.employees, self.sessions, keys(available=False)))

    def test_this_session_prediction_live_elapsed_earlier_time_and_tokens(self):
        telemetry = keys([item("s3", "T", "active", predicted_seconds=2700, prediction_late=False, actual_tokens=1000,
                               input_tokens=800, output_tokens=200, tokens_label="observed"),
                          item("s2", "T", "suspended", actual_seconds=3600, actual_tokens=500, input_tokens=400,
                               output_tokens=100, tokens_label="observed", predicted_seconds=9999),
                          item("s1", "T", "suspended", actual_seconds=300, actual_tokens=50, input_tokens=50,
                               output_tokens=None, tokens_label="partial")],
                         usage=[{"employee": "emp-0006", "total_tokens": 1550, "total_is_lower_bound": True, "sessions": 3,
                                 "observed_sessions": 2, "partial_sessions": 1, "unavailable_sessions": 0}])
        stats = self.stats(telemetry)
        current = stats["emp-0006"]["current_task"]
        self.assertEqual(VIEW, stats["emp-0006"]["as_of"])
        self.assertEqual((2700, "this-session", False), (current["predicted_seconds"], current["prediction_source"],
                                                         current["prediction_late"]))
        self.assertEqual((1920, "session-active-span-live"), (current["elapsed_seconds"], current["elapsed_basis"]))
        self.assertEqual((3900, 2, False), (current["earlier_sessions_seconds"], current["earlier_sessions"],
                                            current["earlier_sessions_is_lower_bound"]))
        self.assertEqual({"total_tokens": 1550, "input_tokens": 1250, "output_tokens": 300, "label": "partial",
                          "is_lower_bound": True, "sessions_counted": 3, "sessions_on_task": 3}, current["tokens"])
        self.assertEqual(0, current["more_active_tasks"])
        self.assertEqual(1550, stats["emp-0006"]["usage_total"]["total_tokens"])
        self.assertTrue(stats["emp-0006"]["usage_total"]["total_is_lower_bound"])
        self.assertIsNone(stats["emp-0002"]["current_task"])
        self.assertIsNone(stats["emp-0002"]["usage_total"])

    def test_prediction_falls_back_to_newest_earlier_session_and_nulls_stay_null(self):
        telemetry = keys([item("s3", "T", "active"),
                          item("s2", "T", "suspended", predicted_seconds=1800, prediction_late=True),
                          item("s1", "T", "suspended", predicted_seconds=600, prediction_late=False)])
        current = self.stats(telemetry)["emp-0006"]["current_task"]
        self.assertEqual((1800, "earlier-session", True), (current["predicted_seconds"], current["prediction_source"],
                                                           current["prediction_late"]))
        self.assertIsNone(current["tokens"])  # nothing reported: null, never 0
        self.assertIsNone(current["earlier_sessions_seconds"])  # ended sessions without spans: unknown, not 0
        self.assertTrue(current["earlier_sessions_is_lower_bound"])
        none = self.stats(keys([item("s3", "T", "active")]), sessions=self.sessions[:1])["emp-0006"]["current_task"]
        self.assertEqual((None, None, None), (none["predicted_seconds"], none["prediction_source"], none["prediction_late"]))
        self.assertEqual((0, 0), (none["earlier_sessions_seconds"], none["earlier_sessions"]))

    def test_unparseable_start_and_multiple_active_sessions(self):
        sessions = [dict(self.sessions[0], id="s4", task="U", created_at="2026-12-17T03:30:00+00:00")] + self.sessions
        current = self.stats(keys(), sessions=sessions)["emp-0006"]["current_task"]
        self.assertEqual(("s4", "U", 1, 665), (current["session"], current["task"], current["more_active_tasks"],
                                               current["elapsed_seconds"]))
        broken = [dict(self.sessions[0], created_at="not-a-time")]
        current = self.stats(keys(), sessions=broken)["emp-0006"]["current_task"]
        self.assertEqual((None, "unavailable"), (current["elapsed_seconds"], current["elapsed_basis"]))

    def test_accuracy_is_mean_of_complete_composites(self):
        def point(at, composite, gauge, **inputs):
            return {"at": at, "composite": composite, "gauge": gauge, **inputs}
        series = [point("2026-01-01T00:00:00+00:00", 0.9, "complete", token_prediction_accuracy=0.8,
                        time_prediction_accuracy=1.0, completion_factor=1.0, token_efficiency=0.7),
                  point("2026-01-02T00:00:00+00:00", None, "incomplete", token_prediction_accuracy=None),
                  point("2026-01-03T00:00:00+00:00", 0.7, "complete", token_prediction_accuracy=0.6,
                        time_prediction_accuracy=0.5, completion_factor=0.8, token_efficiency=0.9)]
        stats = self.stats(keys(metrics=[{"employee": "emp-0006", "series": series},
                                         {"employee": "emp-0002", "series": [series[1]]}]))
        accuracy = stats["emp-0006"]["accuracy"]
        self.assertEqual({"score": 0.8, "basis": "mean-of-complete-composites", "scored_points": 2,
                          "incomplete_points": 1, "latest_score": 0.7, "latest_at": "2026-01-03T00:00:00+00:00",
                          "inputs": {"token_prediction_accuracy": 0.7, "time_prediction_accuracy": 0.75,
                                     "completion": 0.9, "token_efficiency": 0.8}}, accuracy)
        pending = stats["emp-0002"]["accuracy"]
        self.assertEqual((None, 0, 1, None), (pending["score"], pending["scored_points"], pending["incomplete_points"],
                                              pending["inputs"]))


class SnapshotIntegrationTests(unittest.TestCase):
    def test_snapshot_without_telemetry_tables_is_read_only_and_degrades(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "org.sqlite3"
            db = sqlite3.connect(path)
            db.executescript('''CREATE TABLE employees(id,definition,status); CREATE TABLE projects(id,definition);
                CREATE TABLE tasks(project,id,owner,status,definition);
                CREATE TABLE sessions(id,project,task,employee,status,created_at,ended_at,checkpoint);
                CREATE TABLE executions(session,status,created_at,ended_at);''')
            for eid, definition, status in (
                    ("emp-0001", {"name": "A", "role": "Customer Representative", "department": "Support"}, "active"),
                    ("emp-0002", {"name": "B", "role": "Website Designer", "department": "Web Design"}, "active"),
                    ("emp-0003", {"name": "C", "role": "Website Designer"}, "active"),
                    ("emp-0004", {"name": "D", "role": "Customer Representative", "department": "Support"}, "inactive")):
                db.execute("INSERT INTO employees VALUES (?,?,?)", (eid, json.dumps(definition), status))
            db.execute("INSERT INTO tasks VALUES ('p','t1','emp-0001','in_progress',?)", (json.dumps({"title": "x"}),))
            db.execute("INSERT INTO sessions VALUES ('s1','p','t1','emp-0001','active','2026-12-16T10:00:00+00:00',NULL,NULL)")
            db.commit(); db.close()
            before = path.read_bytes()
            data = snapshot(path)
            self.assertEqual(before, path.read_bytes())
            self.assertEqual("department-then-role", data["rooms_basis"])
            self.assertEqual([("support", ["emp-0001"], 1), ("web-design", ["emp-0002"], 0),
                              ("website-designer", ["emp-0003"], 0)],
                             [(r["id"], r["members"], r["counts"]["claimed"]) for r in data["rooms"]])
            self.assertFalse(data["telemetry"]["available"])
            self.assertEqual([], data["character_stats"])

    def test_snapshot_with_telemetry_fixture(self):
        with tempfile.TemporaryDirectory() as folder:
            path = telemetry_fixture.build(Path(folder) / "telemetry.sqlite3")
            before = path.read_bytes()
            data = snapshot(path)
            self.assertEqual(before, path.read_bytes())
            self.assertTrue(data["telemetry"]["available"])
            stats = {s["employee"]: s for s in data["character_stats"]}
            self.assertEqual(["emp-0001", "emp-8002", "emp-8003", "emp-8004"], [s["employee"] for s in data["character_stats"]])
            self.assertIsNone(stats["emp-0001"]["current_task"])
            alex = stats["emp-8002"]
            self.assertEqual(data["telemetry"]["view_time"], alex["as_of"])
            self.assertEqual(("a2", 1), (alex["current_task"]["session"], alex["current_task"]["more_active_tasks"]))
            self.assertIsNone(alex["current_task"]["predicted_seconds"])
            self.assertIsNone(alex["current_task"]["tokens"])
            self.assertAlmostEqual(3 * 3600, alex["current_task"]["elapsed_seconds"], delta=120)
            self.assertEqual({"score": 0.8808, "scored_points": 4, "incomplete_points": 3, "latest_score": 1.0},
                             {k: alex["accuracy"][k] for k in ("score", "scored_points", "incomplete_points", "latest_score")})
            usage = next(u for u in data["employee_usage"] if u["employee"] == "emp-8002")
            self.assertEqual((usage["total_tokens"], usage["total_is_lower_bound"]),
                             (alex["usage_total"]["total_tokens"], alex["usage_total"]["total_is_lower_bound"]))
            self.assertEqual(0, stats["emp-8003"]["usage_total"]["total_tokens"])  # a recorded zero stays zero
            self.assertEqual(1, len(data["rooms"]))  # fixture people share a role and have no department
            self.assertEqual("role", data["rooms"][0]["source"])


if __name__ == "__main__":
    unittest.main()
