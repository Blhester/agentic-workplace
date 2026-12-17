"""SPRITE-HIRE-001: hire-triggered sprite generation (hire-sprite-pipeline-v1).

Every test builds a disposable organization (test_workplace.Fixture) and a
temporary art directory, hires through the real Staffing.hire with a synthetic
owner approval, and never touches a live organization or the repository assets.
"""
import hashlib
import json
import os
import shutil
import threading
import sqlite3
import struct
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml

from agentic_workplace import avatar_pipeline
from agentic_workplace.avatar_pipeline import HireSpritePipeline, display_assets, kit_version, VENDORED_KIT
from agentic_workplace.avatar_workflow import AvatarWorkflow, asset_bytes
from agentic_workplace.dashboard import snapshot
from agentic_workplace.staffing import Staffing
from test_workplace import Fixture

LEGACY = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 48"><rect width="1" height="1"/></svg>'
ARTIST = "emp-fixture"


def png_size(data):
    return struct.unpack(">II", data[16:24])


class HireSpriteTests(Fixture):
    def setUp(self):
        super().setUp()
        self.assets = Path(self.temp.name) / "assets"
        (self.assets / "avatars").mkdir(parents=True)
        self.database = self.root / "orchestration/runtime/workplace.sqlite3"
        self.staffing = Staffing(self.engine)
        self.count = 0

    def hire(self, employee, role, department, name=None):
        self.count += 1
        candidate = self.root / f"workplace/hiring-requests/HIRE-{900 + self.count}/candidate"
        shutil.copytree(self.root / "employees/emp-0001-oliver", candidate)
        metadata = yaml.safe_load((candidate / "employee.yaml").read_text(encoding="utf-8"))
        metadata.update(id=employee, name=name or f"Fixture hire {self.count}", role=role, department=department)
        metadata["employment"]["hiring_reason"] = "Synthetic fixture hire for sprite pipeline tests"
        (candidate / "employee.yaml").write_text(yaml.safe_dump(metadata), encoding="utf-8")
        fingerprint = self.staffing.inspect(candidate / "employee.yaml")["candidate_sha256"]
        return self.staffing.hire(candidate / "employee.yaml", {
            "approved_by": "owner", "decision": "approve", "candidate_sha256": fingerprint,
            "evidence": "Synthetic fixture approval; not a real organizational hiring decision"})

    def pipeline(self, **options):
        return HireSpritePipeline(self.root, self.assets, artist=ARTIST, **options)

    def rows(self, sql, args=()):
        db = sqlite3.connect(self.database)
        db.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in db.execute(sql, args)]
        finally:
            db.close()

    def requests(self):
        if not self.rows("SELECT name FROM sqlite_master WHERE type='table' AND name='avatar_requests'"):
            return []
        return self.rows("SELECT * FROM avatar_requests ORDER BY id")

    def runtime_state(self):
        return (self.rows("SELECT * FROM employees ORDER BY id"), self.rows("SELECT * FROM tasks ORDER BY project, id"),
                self.rows("SELECT * FROM sessions ORDER BY id"))

    def test_hire_generates_pending_proposal_then_displays_only_after_approval(self):
        self.hire("emp-8101", "Customer Support Representative", "Support")
        self.assertEqual("placeholder", display_assets(self.root, self.assets, "emp-8101")["desk"]["kind"])
        before = self.runtime_state()
        [result] = self.pipeline().run()
        self.assertEqual(("emp-8101", "proposed"), (result["employee"], result["status"]))
        self.assertEqual(before, self.runtime_state())  # hiring, task and session state unchanged
        [job] = self.rows("SELECT * FROM hire_sprite_jobs")
        self.assertEqual(("hire", "employment:emp-8101", "rooms-kit-2", 1), (job["trigger"], job["event"], job["generator_version"], job["attempts"]))
        provenance = json.loads(job["provenance"])
        for field in ("employee", "inputs", "generator_version", "generated_at", "outputs", "license", "job_status", "kit_sha256"):
            self.assertIn(field, provenance)
        self.assertEqual({"employee_id": "emp-8101", "role": "Customer Support Representative", "department": "Support"}, provenance["inputs"])
        self.assertEqual(("CC0-1.0", "proposed", 0), (provenance["license"], provenance["job_status"], provenance["model_calls"]))
        seated = (self.assets / provenance["outputs"]["seated"]["path"]).read_bytes()
        portrait = (self.assets / provenance["outputs"]["portrait"]["path"]).read_bytes()
        self.assertEqual(((96, 96), (48, 48)), (png_size(seated), png_size(portrait)))
        self.assertEqual(hashlib.sha256(seated).hexdigest(), provenance["outputs"]["seated"]["sha256"])
        on_disk = json.loads((self.assets / "generated/emp-8101/rooms-kit-2/provenance.json").read_text(encoding="utf-8"))
        self.assertEqual(provenance["outputs"], on_disk["outputs"])
        [request] = self.requests()
        self.assertEqual((job["request"], "emp-8101", ARTIST, "onboarding", "proposed"),
                         (request["id"], request["employee"], request["artist"], request["kind"], request["status"]))
        asset_bytes(self.assets, request["asset"])  # the existing 32x48 validation accepts the proposal
        pending = display_assets(self.root, self.assets, "emp-8101")
        self.assertEqual(("placeholder", "placeholder", True), (pending["desk"]["kind"], pending["portrait"]["kind"], pending["pending"]))
        self.assertIsNone(next(e for e in snapshot(self.database)["employees"] if e["id"] == "emp-8101")["approved_avatar"])
        AvatarWorkflow(self.root, self.assets).approve(job["request"], "owner")
        shown = display_assets(self.root, self.assets, "emp-8101")
        self.assertEqual(("generated", provenance["outputs"]["seated"]["path"]), (shown["desk"]["kind"], shown["desk"]["path"]))
        self.assertEqual(("generated", [48, 48]), (shown["portrait"]["kind"], shown["portrait"]["size"]))
        self.assertEqual(job["request"], next(e for e in snapshot(self.database)["employees"] if e["id"] == "emp-8101")["approved_avatar"]["request"])

    def test_role_props_come_from_registered_role_and_department(self):
        self.hire("emp-8201", "Customer Service Representative", "Support")
        self.hire("emp-8202", "Website Designer", "Web Design")
        self.hire("emp-8203", "Website Designer", "Web Design")
        self.assertEqual({"proposed"}, {r["status"] for r in self.pipeline().run()})
        jobs = {j["employee"]: json.loads(j["provenance"]) for j in self.rows("SELECT * FROM hire_sprite_jobs")}
        self.assertIn("headset", jobs["emp-8201"]["cues"])
        self.assertIn("stylus", jobs["emp-8202"]["cues"])
        self.assertIn("stylus", jobs["emp-8203"]["cues"])
        hashes = {e: p["outputs"]["seated"]["sha256"] for e, p in jobs.items()}
        self.assertEqual(3, len(set(hashes.values())))  # generated per employee, not a preset pick

    def test_duplicate_and_concurrent_triggers_are_idempotent(self):
        self.hire("emp-8301", "Data Analyst", "Insights")
        first = self.pipeline().run()
        files = {p: p.read_bytes() for p in self.assets.rglob("*") if p.is_file()}
        self.assertEqual([], self.pipeline().run())
        self.assertFalse(self.pipeline().on_hire("emp-8301")["changed"])
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(lambda _: self.pipeline().run(), range(3)))
        self.assertEqual(1, len(first))
        self.assertEqual(1, len(self.rows("SELECT * FROM hire_sprite_jobs")))
        self.assertEqual(1, len(self.requests()))
        self.assertEqual(files, {p: p.read_bytes() for p in self.assets.rglob("*") if p.is_file()})

    def test_concurrent_first_processing_creates_one_job_and_request(self):
        self.hire("emp-8302", "QA Engineer", "Quality")
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = [r for batch in pool.map(lambda _: self.pipeline().run(), range(3)) for r in batch]
        self.assertTrue(all(r["status"] == "proposed" for r in results))
        self.assertEqual(1, len(self.rows("SELECT * FROM hire_sprite_jobs")))
        self.assertEqual(1, len(self.requests()))

    def test_failure_is_recorded_never_blocks_hiring_and_retries(self):
        broken = Path(self.temp.name) / "broken_kit.py"
        broken.write_text("GENERATOR_VERSION = 'rooms-kit-2'\nimport sys\nsys.exit('compositor unavailable')\n", encoding="utf-8")
        self.hire("emp-8401", "Sales Associate", "Sales")
        outcome = self.pipeline(kit=broken).on_hire("emp-8401")
        self.assertEqual("failed", outcome["status"])
        self.assertEqual("active", self.rows("SELECT status FROM employees WHERE id='emp-8401'")[0]["status"])
        [job] = self.rows("SELECT * FROM hire_sprite_jobs")
        self.assertEqual(("failed", 1), (job["status"], job["attempts"]))
        self.assertIn("compositor unavailable", job["last_error"])
        self.assertEqual([], self.requests())
        self.assertEqual([], self.pipeline().run())  # failed jobs are retried explicitly, not silently
        [retried] = self.pipeline().retry()
        self.assertEqual("proposed", retried["status"])
        self.assertEqual(2, self.rows("SELECT attempts FROM hire_sprite_jobs")[0]["attempts"])
        self.assertEqual([], self.pipeline(max_attempts=2).retry())

    def test_existing_approved_avatars_are_preserved_and_backfill_is_explicit(self):
        # A legacy 32x48 avatar approved through the existing workflow stays valid and is never replaced.
        self.hire("emp-8501", "Customer Support Representative", "Support")
        workflow = AvatarWorkflow(self.root, self.assets)
        workflow.request("legacy-1", "emp-8501", ARTIST, "owner", "Legacy avatar", kind="personalization")
        (self.assets / "avatars/legacy-1-idle.svg").write_bytes(LEGACY)
        workflow.fulfill("legacy-1", ARTIST, "avatars/legacy-1-idle.svg")
        workflow.approve("legacy-1", "owner")
        # emp-0001 has a valid v1 manifest avatar.
        (self.assets / "avatars/emp-0001-idle.svg").write_bytes(LEGACY)
        (self.assets / "manifest.json").write_text(json.dumps({"version": 1, "avatars": {"emp-0001": {"idle": "avatars/emp-0001-idle.svg"}}}), encoding="utf-8")
        [skipped] = self.pipeline().run()
        self.assertEqual(("skipped", "approved-avatar-exists"), (skipped["status"], skipped["reason"]))
        self.assertEqual(LEGACY, (self.assets / "avatars/legacy-1-idle.svg").read_bytes())
        self.assertFalse((self.assets / "generated/emp-8501").exists())
        legacy = display_assets(self.root, self.assets, "emp-8501")
        self.assertEqual(("placeholder", "legacy", "avatars/legacy-1-idle.svg", [32, 48]),
                         (legacy["desk"]["kind"], legacy["portrait"]["kind"], legacy["portrait"]["path"], legacy["portrait"]["size"]))
        backfill = self.pipeline().backfill()
        self.assertEqual([ARTIST], [r["employee"] for r in backfill["processed"]])  # emp-0001 and emp-8501 keep theirs
        self.assertEqual({"proposed"}, {r["status"] for r in backfill["processed"]})
        self.assertEqual({"queued": [], "processed": []}, self.pipeline().backfill())

    def test_never_overwrites_a_different_existing_file(self):
        self.hire("emp-8601", "Technical Writer", "Docs")
        target = self.assets / "generated/emp-8601/rooms-kit-2/emp-8601-seated.png"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"not mine to replace")
        [result] = self.pipeline().run()
        self.assertEqual("failed", result["status"])
        self.assertIn("Refusing to overwrite", result["error"])
        self.assertEqual(b"not mine to replace", target.read_bytes())

    def test_dashboard_rendering_never_generates(self):
        self.hire("emp-8701", "Audio Engineer", "Audio")
        calls = []
        original = HireSpritePipeline._compose
        HireSpritePipeline._compose = lambda *a, **k: calls.append(a) or original(*a, **k)
        self.addCleanup(setattr, HireSpritePipeline, "_compose", original)
        before = self.database.read_bytes()
        self.assertEqual("placeholder", display_assets(self.root, self.assets, "emp-8701")["desk"]["kind"])
        snapshot(self.database)
        self.assertEqual([], calls)
        self.assertEqual(before, self.database.read_bytes())
        self.assertFalse((self.assets / "generated").exists())


    # FIX-COPILOT-PR2-001: Copilot review findings C3 and C7 on PR 2.

    def test_overlapping_slow_failure_cannot_overwrite_a_concurrent_success(self):
        self.hire("emp-8801", "QA Engineer", "Quality")
        claimed, release = threading.Event(), threading.Event()
        original = HireSpritePipeline._compose

        def slow_failure(pipeline, employee, role, department):
            claimed.set()
            release.wait(20)
            raise avatar_pipeline.PipelineError("compositor unavailable")

        HireSpritePipeline._compose = slow_failure
        try:
            slow = {}
            worker = threading.Thread(target=lambda: slow.setdefault("result", self.pipeline().run()))
            worker.start()
            self.assertTrue(claimed.wait(20))
            # The slow worker holds the claim, so the healthy worker must not generate or finish the job.
            self.assertEqual([], self.pipeline().run())  # a job claimed by a live worker is not picked up
            blocked = self.pipeline().on_hire('emp-8801')
            self.assertEqual(("running", False), (blocked["status"], blocked["changed"]))
            self.assertEqual("running", self.rows("SELECT status FROM hire_sprite_jobs")[0]["status"])
            release.set()
            worker.join(30)
        finally:
            HireSpritePipeline._compose = original
            release.set()
        [failed] = slow["result"]
        self.assertEqual("failed", failed["status"])
        [retried] = self.pipeline().retry()
        self.assertEqual("proposed", retried["status"])
        [job] = self.rows("SELECT status, claim_token FROM hire_sprite_jobs")
        self.assertEqual(("proposed", None), (job["status"], job["claim_token"]))

    def test_stale_worker_cannot_change_a_job_another_worker_finished(self):
        self.hire("emp-8802", "QA Engineer", "Quality")
        self.pipeline().detect()
        [job_id] = [row["id"] for row in self.rows("SELECT id FROM hire_sprite_jobs")]
        claimed, release = threading.Event(), threading.Event()
        original = HireSpritePipeline._compose

        def slow_failure(pipeline, employee, role, department):
            claimed.set()
            release.wait(20)
            raise avatar_pipeline.PipelineError("compositor unavailable")

        HireSpritePipeline._compose = slow_failure
        try:
            slow = {}
            worker = threading.Thread(target=lambda: slow.setdefault("result", self.pipeline().process(job_id)))
            worker.start()
            self.assertTrue(claimed.wait(20))
            # The slow worker stopped reporting progress long ago: its lease expires and another worker takes over.
            db = sqlite3.connect(self.database)
            try:
                db.execute("UPDATE hire_sprite_jobs SET claimed_at='2000-01-01T00:00:00+00:00' WHERE id=?", (job_id,))
                db.commit()
            finally:
                db.close()
            HireSpritePipeline._compose = original
            [taken] = self.pipeline().run()
            self.assertEqual("proposed", taken["status"])
            release.set()
            worker.join(30)
        finally:
            HireSpritePipeline._compose = original
            release.set()
        self.assertEqual("proposed", slow["result"]["status"])
        self.assertTrue(slow["result"].get("stale"))
        [job] = self.rows("SELECT status, last_error, request FROM hire_sprite_jobs")
        self.assertEqual("proposed", job["status"])
        self.assertIsNone(job["last_error"])
        self.assertEqual([("proposed",)], [(r["status"],) for r in self.requests()])

    def test_interrupted_write_leaves_no_partial_asset_and_retry_succeeds(self):
        self.hire("emp-8803", "Technical Writer", "Docs")
        original = avatar_pipeline.os.fdopen
        state = {"failed": False}

        class PartialWriter:
            def __init__(self, stream):
                self.stream = stream

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                self.stream.close()
                return False

            def write(self, data):
                self.stream.write(data[:len(data) // 2])
                self.stream.flush()
                state["failed"] = True
                raise OSError("simulated crash mid-write")

        def fdopen(handle, mode="r", *args, **kwargs):
            stream = original(handle, mode, *args, **kwargs)
            if mode == "wb" and not state["failed"]:
                return PartialWriter(stream)
            return stream

        avatar_pipeline.os.fdopen = fdopen
        try:
            [first] = self.pipeline().run()
        finally:
            avatar_pipeline.os.fdopen = original
        self.assertEqual("failed", first["status"])
        self.assertIn("simulated crash", first["error"])
        leftovers = [p.name for p in self.assets.rglob("*") if p.is_file()]
        self.assertEqual([], leftovers)
        [retried] = self.pipeline().retry()
        self.assertEqual("proposed", retried["status"])
        self.assertEqual([], [p.name for p in self.assets.rglob("*.tmp")])
        target = self.assets / "generated/emp-8803/rooms-kit-2/emp-8803-seated.png"
        self.assertEqual((96, 96), png_size(target.read_bytes()))

    def test_place_keeps_identical_files_and_refuses_different_ones(self):
        folder = Path(self.temp.name) / "place"
        target = folder / "asset.bin"
        self.assertTrue(avatar_pipeline.place(target, b"same bytes"))
        self.assertFalse(avatar_pipeline.place(target, b"same bytes"))
        with self.assertRaises(avatar_pipeline.PipelineError):
            avatar_pipeline.place(target, b"other bytes")
        self.assertEqual(b"same bytes", target.read_bytes())
        self.assertEqual(["asset.bin"], sorted(p.name for p in folder.iterdir()))

    def test_jobs_table_from_before_claims_is_upgraded_and_keeps_rows(self):
        db = sqlite3.connect(self.database)
        try:
            db.execute("""CREATE TABLE hire_sprite_jobs (
                id TEXT PRIMARY KEY, employee TEXT NOT NULL, generator_version TEXT NOT NULL,
                trigger TEXT NOT NULL CHECK(trigger IN ('hire','backfill')), event TEXT,
                status TEXT NOT NULL CHECK(status IN ('queued','proposed','failed','skipped')),
                attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, request TEXT, provenance TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(employee, generator_version))""")
            db.execute("INSERT INTO hire_sprite_jobs(id,employee,generator_version,trigger,status,attempts,created_at,updated_at) "
                       "VALUES ('sprite-old','emp-0001','rooms-kit-2','hire','proposed',1,'2026-01-01','2026-01-01')")
            db.commit()
        finally:
            db.close()
        self.hire("emp-8804", "Audio Engineer", "Audio")
        results = self.pipeline().run()
        self.assertEqual(["proposed"], [r["status"] for r in results])
        jobs = {row["id"]: row for row in self.rows("SELECT * FROM hire_sprite_jobs")}
        self.assertEqual("proposed", jobs["sprite-old"]["status"])
        self.assertEqual(2, len(jobs))
        self.assertIn("claim_token", jobs["sprite-old"])


class KitPinTests(Fixture):
    def test_vendored_kit_is_mayas_rooms_kit_2_byte_for_byte(self):
        data = VENDORED_KIT.read_bytes().replace(b"\r\n", b"\n")
        blob = hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()
        self.assertEqual("9738fed4616041f6b3de8527caa4df6ae13cbc11", blob)  # ART-ROOMS-001 36f8284 source/kit.py
        self.assertEqual("rooms-kit-2", kit_version(VENDORED_KIT))
        source = Path(avatar_pipeline.__file__).read_text(encoding="utf-8")
        for forbidden in ("import urllib", "import socket", "http.client", "import requests", "openai", "anthropic"):
            self.assertNotIn(forbidden, source)
