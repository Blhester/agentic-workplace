"""Hire-triggered, role-appropriate V2 sprite generation (hire-sprite-pipeline-v1).

A persisted successful hire is the event: Staffing.hire writes the employee row
and an `employment:<id>` metadata record in one transaction. This pipeline reads
those records (it never changes hiring, tasks or sessions), and for each new hire
runs Maya's deterministic rooms-kit compositor (`kit.py compose`) once per
employee and generator version. The 96x96 seated sprite and 48x48 portrait are
written under `<assets>/generated/` with a provenance record, and a 32x48 idle
proposal derived from the seated sprite enters the existing avatar
request -> fulfill -> approve workflow. Nothing generated is displayed until an
independent reviewer approves that request.

Cost and method: local deterministic compositor, Python standard library only,
no network and no model calls (zero tokens, a fraction of a CPU second per hire).

Guarantees:
* Idempotent: one job per (employee, generator version); duplicate triggers and
  concurrent runs reuse identical bytes and never create a second request.
* Approved avatars are never overwritten: employees with an approved avatar
  (completed avatar request or a valid v1 manifest avatar) are skipped.
* Failures are recorded on the job with an attempt count and retried
  explicitly; run(), on_hire() and backfill() never raise into hiring.
* display_assets() is read-only and never generates.
"""
import hashlib
import json
import os
import re
import secrets
import sqlite3
import struct
import subprocess
import sys
import tempfile
import zlib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..avatar_workflow import AvatarError, AvatarWorkflow, asset_bytes

PIPELINE_VERSION = "hire-sprite-pipeline-1"
LICENSE = "CC0-1.0"
HIRE_EVENT_PREFIX = "employment:"
VENDORED_KIT = Path(__file__).resolve().parent / "kit_rooms2.py"
CANONICAL_KIT = Path("assets/workplace/rooms/source/kit.py")
SEATED, PORTRAIT, IDLE = (96, 96), (48, 48), (32, 48)
IDLE_REGION = (28, 0, 40, 60)  # x, y, width, height of the seated sprite sampled into the 32x48 idle proposal
MAX_ERROR = 500
_SAFE = re.compile(r"[^A-Za-z0-9._-]")
_VERSION = re.compile(r"^GENERATOR_VERSION\s*=\s*['\"]([A-Za-z0-9._-]{1,40})['\"]", re.M)

JOBS_DDL = """CREATE TABLE IF NOT EXISTS hire_sprite_jobs (
    id TEXT PRIMARY KEY, employee TEXT NOT NULL, generator_version TEXT NOT NULL,
    trigger TEXT NOT NULL CHECK(trigger IN ('hire','backfill')), event TEXT,
    status TEXT NOT NULL CHECK(status IN ('queued','running','proposed','failed','skipped')),
    attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, request TEXT, provenance TEXT,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, claim_token TEXT, claimed_at TEXT,
    UNIQUE(employee, generator_version))"""
JOB_COLUMNS = ("id", "employee", "generator_version", "trigger", "event", "status", "attempts", "last_error",
               "request", "provenance", "created_at", "updated_at")
CLAIM_LEASE_SECONDS = 900  # a 'running' claim older than this belonged to a worker that stopped; it may be reclaimed



class PipelineError(RuntimeError):
    pass


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def job_id(employee, generator_version):
    return "sprite-" + sha256(f"{employee}|{generator_version}".encode("utf-8"))[:24]


def request_id(employee, generator_version):
    return "hire-" + sha256(f"{employee}|{generator_version}|request".encode("utf-8"))[:24]


def safe_name(employee):
    return _SAFE.sub("_", employee.strip()) or "employee"


def kit_version(kit):
    match = _VERSION.search(Path(kit).read_text(encoding="utf-8"))
    if not match:
        raise PipelineError("Compositor does not declare GENERATOR_VERSION")
    return match.group(1)


def resolve_kit(kit=None, repository=None):
    """Explicit kit, else the canonical rooms kit in the repository, else the pinned vendored copy."""
    if kit is not None:
        return Path(kit).resolve()
    root = Path(repository) if repository else Path(__file__).resolve().parents[3]
    canonical = root / CANONICAL_KIT
    return canonical.resolve() if canonical.is_file() else VENDORED_KIT


def decode_png(data):
    """RGBA rows of an 8-bit RGBA, non-interlaced PNG (all five filter types)."""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise PipelineError("Not a PNG")
    pos, idat, header = 8, b"", None
    while pos < len(data):
        length, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            idat += body
        pos += 12 + length
    if not header or header[2:] != (8, 6, 0, 0, 0):
        raise PipelineError("Unsupported PNG format")
    width, height = header[:2]
    raw, stride, rows, prev = zlib.decompress(idat), width * 4, [], bytearray(width * 4)
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - 4] if i >= 4 else 0
            b = prev[i]
            c = prev[i - 4] if i >= 4 else 0
            if kind == 1:
                line[i] = (line[i] + a) & 255
            elif kind == 2:
                line[i] = (line[i] + b) & 255
            elif kind == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif kind == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
            elif kind != 0:
                raise PipelineError("Invalid PNG filter")
        rows.append(bytes(line))
        prev = line
    return width, height, rows


def idle_svg(seated_png, label):
    """Legacy-compatible 32x48 proposal (svg/rect only) sampled from the seated sprite."""
    width, height, rows = decode_png(seated_png)
    if (width, height) != SEATED:
        raise PipelineError("Seated sprite must be 96x96")
    x0, y0, w, h = IDLE_REGION
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 48" width="32" height="48" role="img" aria-label="%s">' % label]
    for y in range(IDLE[1]):
        sy = y0 + (y * h) // IDLE[1]
        x = 0
        while x < IDLE[0]:
            def colour(px):
                sx = x0 + (px * w) // IDLE[0]
                r, g, b, a = rows[sy][sx * 4:sx * 4 + 4]
                return None if a < 128 else "#%02x%02x%02x" % (r, g, b)
            fill = colour(x)
            end = x + 1
            while fill and end < IDLE[0] and colour(end) == fill:
                end += 1
            if fill:
                out.append('<rect x="%d" y="%d" width="%d" height="1" fill="%s"/>' % (x, y, end - x, fill))
            x = end
    out.append("</svg>")
    return ("\n".join(out) + "\n").encode("utf-8")


def place(target, data):
    """Write once; an existing file must already hold identical bytes (never overwrite).

    The bytes are written and flushed to a temporary file in the same directory, then published
    with a hard link, which fails if the target already exists. An interrupted write therefore
    never leaves a partial file at the final name, so a retry can still succeed.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=target.parent)
    temporary = Path(temporary)
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temporary, target)
            return True
        except FileExistsError:
            if target.read_bytes() != data:
                raise PipelineError(f"Refusing to overwrite a different existing file: {target.name}")
            return False
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


class HireSpritePipeline:
    def __init__(self, organization, assets, *, artist, kit=None, python=None, timeout=120, max_attempts=5):
        self.root = Path(organization).resolve()
        self.database = self.root / "orchestration/runtime/workplace.sqlite3"
        self.assets = Path(assets).resolve()
        self.workflow = AvatarWorkflow(self.root, self.assets)
        self.artist = artist
        self.kit = resolve_kit(kit)
        self.python = python or sys.executable
        self.timeout = timeout
        self.max_attempts = max_attempts

    @contextmanager
    def transaction(self):
        if not self.database.is_file():
            raise PipelineError("Organization database does not exist")
        db = sqlite3.connect(self.database.as_uri() + "?mode=rw", uri=True, timeout=10, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE")
            self._ensure_jobs_table(db)
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _ensure_jobs_table(db):
        """Create the jobs table, upgrading an earlier table that has no 'running' claim state."""
        db.execute(JOBS_DDL)
        columns = {row[1] for row in db.execute("PRAGMA table_info(hire_sprite_jobs)")}
        if {"claim_token", "claimed_at"} <= columns:
            return
        # SQLite cannot alter a CHECK constraint: rebuild the table and keep every row.
        db.execute("ALTER TABLE hire_sprite_jobs RENAME TO hire_sprite_jobs_before_claims")
        db.execute(JOBS_DDL)
        names = ", ".join(JOB_COLUMNS)
        db.execute(f"INSERT INTO hire_sprite_jobs({names}) SELECT {names} FROM hire_sprite_jobs_before_claims")
        db.execute("DROP TABLE hire_sprite_jobs_before_claims")

    def _lease_cutoff(self):
        return (datetime.now(timezone.utc) - timedelta(seconds=CLAIM_LEASE_SECONDS)).isoformat()

    def generator_version(self):
        return kit_version(self.kit)

    # ------------------------------------------------------------------ triggers
    def detect(self):
        """Queue a 'hire' job for every persisted successful hire that has no job yet."""
        version, created = self.generator_version(), []
        with self.transaction() as db:
            hires = db.execute("SELECT key FROM metadata WHERE key LIKE ? ORDER BY key", (HIRE_EVENT_PREFIX + "%",)).fetchall()
            for row in hires:
                employee = row["key"][len(HIRE_EVENT_PREFIX):]
                active = db.execute("SELECT 1 FROM employees WHERE id=? AND status='active'", (employee,)).fetchone()
                if active and self._queue(db, employee, version, "hire", row["key"]):
                    created.append(job_id(employee, version))
        return created

    def backfill(self):
        """Explicit, idempotent: queue and process active employees without an approved avatar or a job."""
        version, created = self.generator_version(), []
        with self.transaction() as db:
            for row in db.execute("SELECT id FROM employees WHERE status='active' ORDER BY id").fetchall():
                if not self._approved(db, row["id"]) and self._queue(db, row["id"], version, "backfill", None):
                    created.append(job_id(row["id"], version))
        return {"queued": created, "processed": [self.process(job) for job in created]}

    def on_hire(self, employee):
        """Event hook for one persisted hire; never raises, so it cannot block hiring."""
        try:
            self.detect()
            return self.process(job_id(employee, self.generator_version()))
        except Exception as exc:  # recorded by process() when a job exists
            return {"employee": employee, "status": "failed", "error": str(exc)[:MAX_ERROR]}

    def run(self):
        """Detect new hires and process every queued job. Never raises for a single job."""
        self.detect()
        with self.transaction() as db:
            queued = [r["id"] for r in db.execute(
                "SELECT id FROM hire_sprite_jobs WHERE status='queued' OR (status='running' AND (claimed_at IS NULL OR claimed_at<?)) "
                "ORDER BY created_at, id", (self._lease_cutoff(),))]
        return [self.process(job) for job in queued]

    def retry(self):
        """Explicitly retry failed jobs that have attempts left."""
        with self.transaction() as db:
            failed = [r["id"] for r in db.execute("SELECT id FROM hire_sprite_jobs WHERE status='failed' AND attempts<? "
                                                  "ORDER BY created_at, id", (self.max_attempts,))]
        return [self.process(job) for job in failed]

    def jobs(self):
        with self.transaction() as db:
            return [dict(r) for r in db.execute("SELECT * FROM hire_sprite_jobs ORDER BY created_at, id")]

    # ------------------------------------------------------------------ internals
    def _queue(self, db, employee, version, trigger, event):
        if db.execute("SELECT 1 FROM hire_sprite_jobs WHERE employee=? AND generator_version=?", (employee, version)).fetchone():
            return False
        now = timestamp()
        db.execute("INSERT INTO hire_sprite_jobs(id,employee,generator_version,trigger,event,status,created_at,updated_at) "
                   "VALUES (?,?,?,?,?,'queued',?,?)", (job_id(employee, version), employee, version, trigger, event, now, now))
        return True

    def _approved(self, db, employee):
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "avatar_requests" in tables and db.execute(
                "SELECT 1 FROM avatar_requests WHERE employee=? AND status='completed'", (employee,)).fetchone():
            return True
        try:
            manifest = json.loads((self.assets / "manifest.json").read_text(encoding="utf-8"))
            entry = manifest.get("avatars", {}).get(employee) if manifest.get("version") == 1 else None
            if isinstance(entry, dict):
                asset_bytes(self.assets, entry.get("idle"))
                return True
        except (OSError, ValueError, AttributeError, AvatarError):
            pass
        return False

    def _finish(self, job, status, claim, **values):
        """Record the outcome only while this worker still holds the job's claim. Returns False for a stale worker."""
        with self.transaction() as db:
            changed = db.execute("UPDATE hire_sprite_jobs SET status=?, attempts=attempts+1, last_error=?, request=COALESCE(?,request), "
                                 "provenance=COALESCE(?,provenance), updated_at=?, claim_token=NULL, claimed_at=NULL "
                                 "WHERE id=? AND status='running' AND claim_token=?",
                                 (status, values.get("error"), values.get("request"),
                                  json.dumps(values["provenance"], sort_keys=True) if values.get("provenance") else None,
                                  timestamp(), job, claim)).rowcount
            return changed == 1

    def _current(self, job, employee):
        with self.transaction() as db:
            row = db.execute("SELECT status FROM hire_sprite_jobs WHERE id=?", (job,)).fetchone()
        return {"job": job, "employee": employee, "status": row["status"] if row else "missing", "changed": False, "stale": True}

    def process(self, job):
        """Generate and propose one job. Failures are recorded on the job, never raised."""
        with self.transaction() as db:
            row = db.execute("SELECT * FROM hire_sprite_jobs WHERE id=?", (job,)).fetchone()
            if row is None:
                return {"job": job, "status": "missing"}
            row = dict(row)
            if row["status"] in ("proposed", "skipped"):
                return {"job": job, "employee": row["employee"], "status": row["status"], "changed": False}
            # Claim the job before releasing the write lock so an overlapping run(), on_hire() or retry()
            # cannot generate the same job. A 'running' claim is taken over only after its lease expires.
            claim, now = secrets.token_hex(16), timestamp()
            claimed = db.execute(
                "UPDATE hire_sprite_jobs SET status='running', claim_token=?, claimed_at=?, updated_at=? WHERE id=? AND "
                "(status IN ('queued','failed') OR (status='running' AND (claimed_at IS NULL OR claimed_at<?)))",
                (claim, now, now, job, self._lease_cutoff())).rowcount
            if claimed != 1:
                return {"job": job, "employee": row["employee"], "status": row["status"], "changed": False, "reason": "claimed-by-another-worker"}
            person = db.execute("SELECT definition, status FROM employees WHERE id=?", (row["employee"],)).fetchone()
            approved = self._approved(db, row["employee"])
        try:
            if person is None or person["status"] != "active":
                if not self._finish(job, "skipped", claim, error="employee-not-active"):
                    return self._current(job, row["employee"])
                return {"job": job, "employee": row["employee"], "status": "skipped", "reason": "employee-not-active"}
            if approved:
                if not self._finish(job, "skipped", claim, error="approved-avatar-exists"):
                    return self._current(job, row["employee"])
                return {"job": job, "employee": row["employee"], "status": "skipped", "reason": "approved-avatar-exists"}
            definition = json.loads(person["definition"])
            provenance = self._generate(row, definition)
            request = provenance["request"]
            self.workflow.request(request, row["employee"], self.artist, "owner", provenance["notes"], kind="onboarding")
            self.workflow.fulfill(request, self.artist, provenance["outputs"]["idle"]["path"])
            provenance["job_status"] = "proposed"
            if not self._finish(job, "proposed", claim, request=request, provenance=provenance):
                return self._current(job, row["employee"])
            return {"job": job, "employee": row["employee"], "status": "proposed", "request": request, "changed": True}
        except Exception as exc:
            message = f"{type(exc).__name__}: {exc}"[:MAX_ERROR]
            try:
                if not self._finish(job, "failed", claim, error=message):
                    return self._current(job, row["employee"])
            except Exception:
                pass
            return {"job": job, "employee": row["employee"], "status": "failed", "error": message}

    def _compose(self, employee, role, department):
        """Run kit.py compose in a scratch directory; returns {name: bytes} and the kit's report."""
        with tempfile.TemporaryDirectory(dir=self.assets) as scratch:
            command = [self.python, "-B", str(self.kit), "compose", "--employee-id", employee,
                       "--role", role, "--department", department, "--out-dir", scratch]
            env = {k: v for k, v in os.environ.items() if k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "HOME", "USERPROFILE")}
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            done = subprocess.run(command, capture_output=True, text=True, timeout=self.timeout, env=env)
            if done.returncode != 0:
                raise PipelineError(f"Compositor failed ({done.returncode}): {done.stderr.strip()[-300:]}")
            report = json.loads(done.stdout.strip().splitlines()[-1])
            blobs = {}
            for name, digest in report["files"].items():
                data = (Path(scratch) / name).read_bytes()
                if sha256(data) != digest:
                    raise PipelineError("Compositor output hash mismatch")
                blobs[name] = data
        return blobs, report

    def _generate(self, row, definition):
        employee, version = row["employee"], row["generator_version"]
        role = definition.get("role") if isinstance(definition.get("role"), str) else ""
        department = definition.get("department") if isinstance(definition.get("department"), str) else ""
        blobs, report = self._compose(employee, role, department)
        if report.get("generator_version") != version:
            raise PipelineError("Compositor version changed while the job was queued")
        name, folder = safe_name(employee), Path("generated") / safe_name(employee) / version
        seated, portrait = blobs[f"{name}-seated.png"], blobs[f"{name}-portrait.png"]
        for blob_name, data in blobs.items():
            place(self.assets / folder / blob_name, data)
        request = request_id(employee, version)
        idle = idle_svg(seated, "Generated workplace character (proposal)")
        idle_path = f"avatars/{request}-idle.svg"
        place(self.assets / idle_path, idle)
        outputs = {"seated": {"path": (folder / f"{name}-seated.png").as_posix(), "sha256": sha256(seated), "size": list(SEATED)},
                   "seated_svg": {"path": (folder / f"{name}-seated.svg").as_posix(), "sha256": sha256(blobs[f"{name}-seated.svg"])},
                   "portrait": {"path": (folder / f"{name}-portrait.png").as_posix(), "sha256": sha256(portrait), "size": list(PORTRAIT)},
                   "portrait_svg": {"path": (folder / f"{name}-portrait.svg").as_posix(), "sha256": sha256(blobs[f"{name}-portrait.svg"])},
                   "idle": {"path": idle_path, "sha256": sha256(idle), "size": list(IDLE)}}
        notes = (f"Hire-time generated V2 sprite proposal ({PIPELINE_VERSION}, {version}) for job {row['id']}. "
                 f"Seated {outputs['seated']['path']} sha256 {outputs['seated']['sha256']}; "
                 f"portrait {outputs['portrait']['path']} sha256 {outputs['portrait']['sha256']}. "
                 "Approving this request approves the seated sprite, portrait and idle proposal together.")
        provenance = {"employee": employee, "inputs": {"employee_id": employee, "role": role, "department": department},
                      "generator": "rooms-kit compose", "generator_version": version, "pipeline_version": PIPELINE_VERSION,
                      "kit_sha256": sha256(self.kit.read_bytes().replace(b"\r\n", b"\n")), "cues": report.get("cues"), "cue_source": report.get("cue_source"),
                      "trigger": row["trigger"], "event": row["event"], "job": row["id"], "request": request,
                      "outputs": outputs, "license": LICENSE, "model_calls": 0, "method": "local deterministic compositor",
                      "generated_at": timestamp(), "notes": notes}
        record = self.assets / folder / "provenance.json"
        if record.exists():  # an earlier attempt already recorded the same outputs; keep its timestamp
            earlier = json.loads(record.read_text(encoding="utf-8"))
            if earlier.get("outputs") != outputs:
                raise PipelineError("Existing provenance describes different outputs")
            provenance["generated_at"] = earlier.get("generated_at", provenance["generated_at"])
        else:
            place(record, (json.dumps({k: v for k, v in provenance.items() if k != "notes"}, indent=1, sort_keys=True) + "\n").encode("utf-8"))
        return provenance


def display_assets(organization, assets, employee):
    """Read-only: what the office may show for an employee. Never generates and never writes.

    desk: the approved generated 96x96 seated sprite, else the neutral seated placeholder
    (legacy approved 32x48 avatars stay valid and are shown in the portrait frame).
    portrait: the approved generated 48x48 portrait, else the approved legacy avatar, else the placeholder.
    """
    database = Path(organization).resolve() / "orchestration/runtime/workplace.sqlite3"
    root = Path(assets).resolve()
    result = {"employee": employee, "desk": {"kind": "placeholder"}, "portrait": {"kind": "placeholder"}, "pending": False}
    if not database.is_file():
        return result
    db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=5)
    db.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        approved = None
        if "avatar_requests" in tables:
            approved = db.execute("SELECT id, asset, asset_sha256 FROM avatar_requests WHERE employee=? AND status='completed' "
                                  "ORDER BY approved_at DESC, rowid DESC LIMIT 1", (employee,)).fetchone()
            result["pending"] = db.execute("SELECT 1 FROM avatar_requests WHERE employee=? AND status IN ('pending','proposed')",
                                           (employee,)).fetchone() is not None
        job = None
        if approved is not None and "hire_sprite_jobs" in tables:
            job = db.execute("SELECT provenance FROM hire_sprite_jobs WHERE employee=? AND request=? AND provenance IS NOT NULL",
                             (employee, approved["id"])).fetchone()
    finally:
        db.close()
    if approved is None:
        return result
    if job is not None:
        outputs = json.loads(job["provenance"]).get("outputs", {})
        try:
            verified = (outputs["idle"]["sha256"] == approved["asset_sha256"] and all(
                sha256((root / outputs[k]["path"]).read_bytes()) == outputs[k]["sha256"] for k in ("seated", "portrait")))
        except (KeyError, OSError):
            verified = False
        if verified:
            result["desk"] = {"kind": "generated", "path": outputs["seated"]["path"], "size": list(SEATED)}
            result["portrait"] = {"kind": "generated", "path": outputs["portrait"]["path"], "size": list(PORTRAIT)}
            return result
    result["portrait"] = {"kind": "legacy", "path": approved["asset"], "size": list(IDLE)}
    return result
