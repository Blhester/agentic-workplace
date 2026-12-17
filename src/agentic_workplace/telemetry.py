"""Optional session telemetry: host attribution, predictions, usage reports and outcomes.

All tables are additive and created idempotently. Existing tables, the database
schema_version and existing command behavior are unchanged. Databases without
these tables remain valid; readers must treat absent tables as unavailable data.
Nothing here estimates or infers token counts: API-runner usage comes from the
existing executions table, and host usage only from explicit reports.
"""

from .validation import WorkplaceError

HOST_FAMILIES = ("codex", "grok-bot", "api-runner", "other")
COMPLETENESS = ("observed", "partial", "unavailable")
OUTCOMES = ("done", "sent-back", "rework-needed")
REPORTABLE_OUTCOMES = ("done", "rework-needed")
TABLES = ("session_hosts", "session_predictions", "session_usage_reports", "session_outcomes")

SCHEMA = """
CREATE TABLE IF NOT EXISTS session_hosts (
    session TEXT PRIMARY KEY REFERENCES sessions(id),
    host_family TEXT NOT NULL CHECK(host_family IN ('codex','grok-bot','api-runner','other')),
    host_label TEXT, reported_at TEXT NOT NULL, last_heartbeat_at TEXT,
    source TEXT NOT NULL CHECK(source IN ('host-reported','api-runner-record'))
);
CREATE TABLE IF NOT EXISTS session_predictions (
    session TEXT PRIMARY KEY REFERENCES sessions(id),
    predicted_tokens INTEGER NOT NULL CHECK(predicted_tokens > 0),
    predicted_seconds INTEGER NOT NULL CHECK(predicted_seconds > 0),
    committed_at TEXT NOT NULL, late INTEGER NOT NULL CHECK(late IN (0,1))
);
CREATE TABLE IF NOT EXISTS session_usage_reports (
    id INTEGER PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(id),
    input_tokens INTEGER CHECK(input_tokens IS NULL OR input_tokens >= 0),
    output_tokens INTEGER CHECK(output_tokens IS NULL OR output_tokens >= 0),
    completeness TEXT NOT NULL CHECK(completeness IN ('observed','partial','unavailable')),
    reported_by TEXT NOT NULL, reported_at TEXT NOT NULL, note TEXT
);
CREATE TABLE IF NOT EXISTS session_outcomes (
    id INTEGER PRIMARY KEY, session TEXT NOT NULL REFERENCES sessions(id),
    status TEXT NOT NULL CHECK(status IN ('done','sent-back','rework-needed')),
    source TEXT NOT NULL CHECK(source IN ('review','report')),
    recorded_at TEXT NOT NULL, review INTEGER
);
"""


def ensure(db):
    """Create telemetry tables if absent (idempotent, inside the caller's transaction)."""
    for statement in SCHEMA.split(";"):
        if statement.strip():
            db.execute(statement)


def available(db):
    names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    return all(table in names for table in TABLES)


def _integer(value, label, *, minimum, allow_null=False):
    if value is None and allow_null:
        return None
    if type(value) is not int or value < minimum:
        raise WorkplaceError(f"{label} must be an integer >= {minimum}" + (" or null" if allow_null else ""))
    return value


def _text(value, label, limit):
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip() or any(ord(ch) < 32 for ch in value):
        raise WorkplaceError(f"{label} must be nonempty single-line text")
    if len(value) > limit:
        raise WorkplaceError(f"{label} exceeds {limit} characters")
    return value.strip()


def _fields(report, allowed, label):
    if not isinstance(report, dict):
        raise WorkplaceError(f"{label} must be a mapping")
    unknown = set(report) - set(allowed)
    if unknown:
        raise WorkplaceError(f"{label} has unsupported fields: {', '.join(sorted(unknown))}")


class Telemetry:
    def __init__(self, engine):
        self.engine = engine

    def _session(self, db, session_id, report, statuses=("active",)):
        row = db.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()
        if row is None or row["status"] not in statuses:
            raise WorkplaceError("Telemetry requires an existing " + " or ".join(statuses) + " session")
        claimed = report.get("employee")
        if claimed is not None and claimed != row["employee"]:
            raise WorkplaceError("Reports are accepted only for the session's own employee")
        return row

    @staticmethod
    def work_started(db, session):
        """True when this session already shows work evidence of its own.

        claim() and resume() copy the previous session's checkpoint into the new
        session, so an inherited checkpoint is not evidence of work in this
        session. Only a checkpoint changed in this session, or a submission, is.
        """
        if db.execute("SELECT 1 FROM submissions WHERE session=?", (session["id"],)).fetchone():
            return True
        previous = db.execute("""SELECT checkpoint FROM sessions WHERE project=? AND task=? AND rowid <
            (SELECT rowid FROM sessions WHERE id=?) ORDER BY rowid DESC LIMIT 1""",
            (session["project"], session["task"], session["id"])).fetchone()
        inherited = previous[0] if previous else ""
        return session["checkpoint"] != inherited

    def predict(self, session_id, report):
        _fields(report, ("predicted_tokens", "predicted_seconds", "employee"), "Prediction")
        tokens = _integer(report.get("predicted_tokens"), "predicted_tokens", minimum=1)
        seconds = _integer(report.get("predicted_seconds"), "predicted_seconds", minimum=1)
        from .engine import now
        with self.engine.connection(write=True) as db:
            ensure(db)
            session = self._session(db, session_id, report)
            if db.execute("SELECT 1 FROM session_predictions WHERE session=?", (session_id,)).fetchone():
                raise WorkplaceError("A prediction is already committed for this session; predictions are immutable")
            late = 1 if self.work_started(db, session) else 0
            committed = now()
            db.execute("INSERT INTO session_predictions VALUES (?,?,?,?,?)", (session_id, tokens, seconds, committed, late))
        return {"session": session_id, "predicted_tokens": tokens, "predicted_seconds": seconds,
                "committed_at": committed, "late": bool(late)}

    def host(self, session_id, report):
        _fields(report, ("host_family", "host_label", "employee"), "Host report")
        family = report.get("host_family")
        if family not in HOST_FAMILIES:
            raise WorkplaceError("host_family must be one of: " + ", ".join(HOST_FAMILIES))
        label = _text(report.get("host_label"), "host_label", 120)
        from .engine import now
        with self.engine.connection(write=True) as db:
            ensure(db)
            self._session(db, session_id, report)
            existing = db.execute("SELECT host_family FROM session_hosts WHERE session=?", (session_id,)).fetchone()
            timestamp = now()
            if existing is None:
                db.execute("INSERT INTO session_hosts VALUES (?,?,?,?,NULL,'host-reported')", (session_id, family, label, timestamp))
                result = {"reported_at": timestamp, "last_heartbeat_at": None}
            else:
                if existing[0] != family:
                    raise WorkplaceError("A session's host family cannot change after it is reported")
                db.execute("UPDATE session_hosts SET host_label=COALESCE(?,host_label), last_heartbeat_at=? WHERE session=?",
                           (label, timestamp, session_id))
                result = {"last_heartbeat_at": timestamp}
        return {"session": session_id, "host_family": family, "host_label": label, **result}

    def usage(self, session_id, report):
        _fields(report, ("input_tokens", "output_tokens", "completeness", "note", "employee"), "Usage report")
        completeness = report.get("completeness")
        if completeness not in COMPLETENESS:
            raise WorkplaceError("completeness must be one of: " + ", ".join(COMPLETENESS))
        tokens_in = _integer(report.get("input_tokens"), "input_tokens", minimum=0, allow_null=True)
        tokens_out = _integer(report.get("output_tokens"), "output_tokens", minimum=0, allow_null=True)
        present = [value is not None for value in (tokens_in, tokens_out)]
        if completeness == "observed" and not all(present):
            raise WorkplaceError("observed usage requires both input_tokens and output_tokens")
        if completeness == "partial" and not any(present):
            raise WorkplaceError("partial usage requires at least one token count")
        if completeness == "unavailable" and any(present):
            raise WorkplaceError("unavailable usage must not include token counts")
        note = _text(report.get("note"), "note", 500)
        from .engine import now
        with self.engine.connection(write=True) as db:
            ensure(db)
            session = self._session(db, session_id, report, statuses=("active", "submitted"))
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='executions'").fetchone() and \
                    db.execute("SELECT 1 FROM executions WHERE session=?", (session_id,)).fetchone():
                raise WorkplaceError("API-runner sessions record usage natively in executions; host usage reports are not accepted")
            timestamp = now()
            cursor = db.execute("""INSERT INTO session_usage_reports(session,input_tokens,output_tokens,completeness,
                reported_by,reported_at,note) VALUES (?,?,?,?,?,?,?)""",
                (session_id, tokens_in, tokens_out, completeness, session["employee"], timestamp, note))
        return {"session": session_id, "report": cursor.lastrowid, "input_tokens": tokens_in,
                "output_tokens": tokens_out, "completeness": completeness, "reported_at": timestamp}

    def outcome(self, session_id, report):
        _fields(report, ("status", "employee"), "Outcome report")
        status = report.get("status")
        if status not in REPORTABLE_OUTCOMES:
            raise WorkplaceError("Reported outcome must be done or rework-needed; sent-back comes from review rejections")
        from .engine import now
        with self.engine.connection(write=True) as db:
            ensure(db)
            self._session(db, session_id, report, statuses=("active", "submitted"))
            timestamp = now()
            cursor = db.execute("INSERT INTO session_outcomes(session,status,source,recorded_at) VALUES (?,?,'report',?)",
                                (session_id, status, timestamp))
        return {"session": session_id, "outcome": cursor.lastrowid, "status": status, "source": "report", "recorded_at": timestamp}

    def show(self, session_id):
        with self.engine.connection() as db:
            if db.execute("SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone() is None:
                raise WorkplaceError("Unknown session")
            return session_summary(db, session_id)


def record_review_outcome(db, submission_id, review_id, decision):
    """Record the review-derived outcome for the submitting session (same transaction as the review)."""
    row = db.execute("SELECT session, created_at FROM submissions WHERE id=?", (submission_id,)).fetchone()
    if row is None:
        return None
    ensure(db)
    status = "done" if decision == "accept" else "sent-back"
    from .engine import now
    db.execute("INSERT INTO session_outcomes(session,status,source,recorded_at,review) VALUES (?,?,'review',?,?)",
               (row[0], status, now(), review_id))
    return status


def effective_outcome(db, session_id):
    """A review rejection (sent-back) cannot be overridden; otherwise an explicit report overrides review acceptance."""
    if not available(db):
        return None
    rows = db.execute("SELECT status, source FROM session_outcomes WHERE session=? ORDER BY id", (session_id,)).fetchall()
    if any(r["status"] == "sent-back" and r["source"] == "review" for r in rows):
        return "sent-back"
    reports = [r["status"] for r in rows if r["source"] == "report"]
    if reports:
        return reports[-1]
    reviews = [r["status"] for r in rows if r["source"] == "review"]
    return reviews[-1] if reviews else None


def actual_usage(db, session_id):
    """API-runner executions are the native source; otherwise the latest host report; otherwise unavailable."""
    names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "executions" in names:
        row = db.execute("""SELECT input_tokens, output_tokens, usage_complete, provider, model
            FROM executions WHERE session=?""", (session_id,)).fetchone()
        if row is not None:
            return {"source": "api-runner", "input_tokens": row[0], "output_tokens": row[1],
                    "completeness": "observed" if row[2] else "partial", "provider": row[3], "model": row[4]}
    if "session_usage_reports" in names:
        row = db.execute("""SELECT input_tokens, output_tokens, completeness FROM session_usage_reports
            WHERE session=? ORDER BY id DESC LIMIT 1""", (session_id,)).fetchone()
        if row is not None:
            return {"source": "host-report", "input_tokens": row[0], "output_tokens": row[1],
                    "completeness": row[2], "provider": None, "model": None}
    return {"source": "none", "input_tokens": None, "output_tokens": None,
            "completeness": "unavailable", "provider": None, "model": None}


def session_summary(db, session_id):
    result = {"session": session_id, "telemetry_available": available(db), "host": None, "prediction": None,
              "usage": actual_usage(db, session_id), "outcome": effective_outcome(db, session_id)}
    if result["telemetry_available"]:
        host = db.execute("SELECT * FROM session_hosts WHERE session=?", (session_id,)).fetchone()
        prediction = db.execute("SELECT * FROM session_predictions WHERE session=?", (session_id,)).fetchone()
        result["host"] = dict(host) if host else None
        if prediction:
            result["prediction"] = {**dict(prediction), "late": bool(prediction["late"])}
    if result["host"] is None and result["usage"]["source"] == "api-runner":
        result["host"] = {"session": session_id, "host_family": "api-runner", "host_label": None,
                          "reported_at": None, "last_heartbeat_at": None, "source": "api-runner-record"}
    return result
