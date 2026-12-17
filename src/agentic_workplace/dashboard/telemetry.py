"""Read-only telemetry projection for /api/snapshot (telemetry-snapshot-v1, performance-metrics-v1).

Everything here is computed on read from SQLite records inside the caller's
read-only transaction. Nothing is written, estimated or inferred:

* Null means unavailable. Missing token usage is never serialized as 0; a 0 is
  shown only when a record says 0.
* A composite score exists only when all four inputs are present and the
  prediction was committed before work began; otherwise the gauge is
  "incomplete" and the composite is null (never partial, never zero).
* When the additive telemetry tables are absent, telemetry.available is false
  and every telemetry list is empty, so older databases are unchanged.

Semantics mirror agentic_workplace.telemetry (RUNTIME-TELEMETRY-001): API-runner
executions are the native usage source, then the latest host usage report; a
review rejection (sent-back) cannot be overridden, otherwise the latest explicit
report overrides a review acceptance. The readers below tolerate older or
reduced table shapes by checking columns first.
"""
from datetime import datetime

TABLES = ("session_hosts", "session_predictions", "session_usage_reports", "session_outcomes")
FRESHNESS_SECONDS = 15 * 60
WEIGHTS = {"token_prediction_accuracy": 0.30, "time_prediction_accuracy": 0.25,
           "completion_factor": 0.30, "token_efficiency": 0.15}
COMPLETION_FACTORS = {"done": 1.0, "rework-needed": 0.8, "sent-back": 0.5}
PRESENCE_STATES = ("active-host-reported", "active-host-unreported", "active-stale-unverified", "no-active-claim")
PRECISION = 4


def parse_time(value):
    """Timezone-aware datetime for an ISO-8601 timestamp, or None when unusable."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def ratio_accuracy(actual, predicted):
    """max(0, 1 - |actual - predicted| / max(predicted, 1)): normalized by the predicted scale."""
    if actual is None or predicted is None:
        return None
    return round(max(0.0, 1.0 - abs(actual - predicted) / max(predicted, 1)), PRECISION)


def token_efficiency(actual, predicted):
    """min(1, predicted / max(actual, 1)): rewards staying within the committed budget."""
    if actual is None or predicted is None:
        return None
    return round(min(1.0, predicted / max(actual, 1)), PRECISION)


def composite(inputs):
    """Weighted composite, or None unless every weighted input is present."""
    values = [inputs.get(name) for name in WEIGHTS]
    if any(value is None for value in values):
        return None
    return round(sum(WEIGHTS[name] * inputs[name] for name in WEIGHTS), PRECISION)


def _tables(db):
    return {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}


def _columns(db, table):
    return {row[1] for row in db.execute(f"PRAGMA table_info({table})")}


def _select(db, table, wanted, order="rowid"):
    """Rows of the wanted columns; absent columns read as None."""
    present = _columns(db, table)
    parts = [name if name in present else f"NULL AS {name}" for name in wanted]
    return [dict(row) for row in db.execute(f"SELECT {', '.join(parts)} FROM {table} ORDER BY {order}")]


def empty(view_time):
    return {"telemetry": {"available": False, "view_time": view_time, "freshness_seconds": FRESHNESS_SECONDS,
                          "weights": dict(WEIGHTS), "completion_factors": dict(COMPLETION_FACTORS)},
            "employee_presence": [], "session_telemetry": [], "employee_usage": [], "employee_metrics": []}


def _usage(execution, report):
    """Usage for one session: executions first, then the latest host report, else unavailable."""
    if execution is not None:
        tokens_in, tokens_out = execution["input_tokens"], execution["output_tokens"]
        label = "observed" if execution["usage_complete"] else "partial"
        source = "api-runner"
    elif report is not None:
        tokens_in, tokens_out, label = report["input_tokens"], report["output_tokens"], report["completeness"]
        source = "host-report"
    else:
        return {"source": "none", "input_tokens": None, "output_tokens": None, "actual_tokens": None,
                "tokens_label": "unavailable"}
    known = [value for value in (tokens_in, tokens_out) if value is not None]
    if not known:
        label = "unavailable"
    elif label == "observed" and len(known) < 2:
        label = "partial"
    elif label not in ("observed", "partial"):
        label = "unavailable"
    return {"source": source, "input_tokens": tokens_in, "output_tokens": tokens_out,
            "actual_tokens": sum(known) if known else None, "tokens_label": label}


def _outcome(rows):
    if any(r["status"] == "sent-back" and r["source"] == "review" for r in rows):
        return "sent-back"
    reports = [r["status"] for r in rows if r["source"] == "report"]
    if reports:
        return reports[-1]
    reviews = [r["status"] for r in rows if r["source"] == "review"]
    return reviews[-1] if reviews else None


def _elapsed(session):
    """Seconds between this session's claim/resume and its end.

    suspend ends a session and resume creates a new one, so a session span never
    contains suspended time. Active or unparseable sessions are unavailable.
    """
    start, end = parse_time(session["created_at"]), parse_time(session["ended_at"])
    if session["status"] == "active" or end is None:
        return None, "in-progress" if session["status"] == "active" else "unavailable"
    if start is None or end < start:
        return None, "unavailable"
    return int(round((end - start).total_seconds())), "session-active-span"


def project(db, generated_at):
    """Additive telemetry keys for snapshot(); db is the snapshot's read-only connection."""
    view = parse_time(generated_at)
    tables = _tables(db)
    if not all(table in tables for table in TABLES) or view is None:
        return empty(generated_at)
    sessions = _select(db, "sessions", ("id", "project", "task", "employee", "status", "created_at", "ended_at"))
    for position, session in enumerate(sessions):
        session["_position"] = position
    employees = [row[0] for row in db.execute("SELECT id FROM employees ORDER BY id")] if "employees" in tables else []
    executions = {}
    if "executions" in tables:
        for row in _select(db, "executions", ("session", "provider", "model", "input_tokens", "output_tokens",
                                               "usage_complete", "created_at", "ended_at")):
            executions.setdefault(row["session"], row)
    hosts = {row["session"]: row for row in _select(db, "session_hosts", (
        "session", "host_family", "host_label", "reported_at", "last_heartbeat_at", "source"))}
    predictions = {row["session"]: row for row in _select(db, "session_predictions", (
        "session", "predicted_tokens", "predicted_seconds", "committed_at", "late"))}
    reports = {}
    for row in _select(db, "session_usage_reports", ("id", "session", "input_tokens", "output_tokens",
                                                     "completeness", "reported_at"), "id"):
        reports[row["session"]] = row
    outcomes = {}
    for row in _select(db, "session_outcomes", ("id", "session", "status", "source", "recorded_at"), "id"):
        outcomes.setdefault(row["session"], []).append(row)

    session_telemetry, metric_points, by_employee = [], {}, {}
    for session in sessions:
        sid = session["id"]
        execution = executions.get(sid)
        usage = _usage(execution, reports.get(sid))
        host = hosts.get(sid)
        if host is not None:
            host_info = {"host_family": host["host_family"], "host_label": host["host_label"],
                         "host_reported_at": host["reported_at"], "last_heartbeat_at": host["last_heartbeat_at"],
                         "host_source": host["source"] or "host-reported"}
        elif execution is not None:
            host_info = {"host_family": "api-runner", "host_label": None, "host_reported_at": execution["created_at"],
                         "last_heartbeat_at": None, "host_source": "api-runner-record"}
        else:
            host_info = {"host_family": None, "host_label": None, "host_reported_at": None,
                         "last_heartbeat_at": None, "host_source": None}
        prediction = predictions.get(sid)
        actual_seconds, time_basis = _elapsed(session)
        outcome_rows = outcomes.get(sid, [])
        outcome = _outcome(outcome_rows)
        item = {"session": sid, "employee": session["employee"], "project": session["project"],
                "task": session["task"], "status": session["status"], "source": usage["source"],
                "provider": execution["provider"] if execution else None,
                "model": execution["model"] if execution else None, **host_info,
                "predicted_tokens": prediction["predicted_tokens"] if prediction else None,
                "input_tokens": usage["input_tokens"], "output_tokens": usage["output_tokens"],
                "actual_tokens": usage["actual_tokens"], "tokens_label": usage["tokens_label"],
                "predicted_seconds": prediction["predicted_seconds"] if prediction else None,
                "actual_seconds": actual_seconds, "time_basis": time_basis, "outcome": outcome,
                "prediction_committed_at": prediction["committed_at"] if prediction else None,
                "prediction_late": bool(prediction["late"]) if prediction else None}
        session_telemetry.append(item)
        by_employee.setdefault(session["employee"], []).append((session, item))
        if session["status"] != "active" and (prediction is not None or outcome_rows):
            metric_points.setdefault(session["employee"], []).append(_point(session, item, outcome_rows))

    session_telemetry.reverse()  # newest first, like snapshot sessions
    roster = list(employees) + sorted(set(by_employee) - set(employees))
    return {"telemetry": {"available": True, "view_time": generated_at, "freshness_seconds": FRESHNESS_SECONDS,
                          "weights": dict(WEIGHTS), "completion_factors": dict(COMPLETION_FACTORS)},
            "employee_presence": [_presence(employee, by_employee.get(employee, []), view, generated_at)
                                  for employee in roster],
            "session_telemetry": session_telemetry,
            "employee_usage": [_usage_totals(employee, by_employee.get(employee, [])) for employee in roster],
            "employee_metrics": [{"employee": employee, "series": _ordered(metric_points.get(employee, []))}
                                 for employee in roster]}


def _point(session, item, outcome_rows):
    predicted_tokens, predicted_seconds = item["predicted_tokens"], item["predicted_seconds"]
    observed = item["tokens_label"] == "observed"
    actual_tokens = item["actual_tokens"] if observed else None
    inputs = {"token_prediction_accuracy": ratio_accuracy(actual_tokens, predicted_tokens),
              "time_prediction_accuracy": ratio_accuracy(item["actual_seconds"], predicted_seconds),
              "completion_factor": COMPLETION_FACTORS.get(item["outcome"]),
              "token_efficiency": token_efficiency(actual_tokens, predicted_tokens)}
    missing = []
    if predicted_tokens is None:
        missing.append("prediction")
    elif item["prediction_late"]:
        missing.append("prediction-late")
    if item["tokens_label"] == "partial":
        missing.append("actual-tokens-partial")
    elif actual_tokens is None:
        missing.append("actual-tokens")
    if item["actual_seconds"] is None:
        missing.append("actual-seconds")
    if item["outcome"] is None:
        missing.append("outcome")
    score = None if missing else composite(inputs)
    # The point sits at the session's completion time; fall back to the latest
    # recorded outcome, then the claim time. Unparseable times sort last.
    recorded = [(parse_time(r["recorded_at"]), r["recorded_at"]) for r in outcome_rows]
    recorded = [pair for pair in recorded if pair[0] is not None]
    if parse_time(session["ended_at"]) is not None:
        at = session["ended_at"]
    elif recorded:
        at = max(recorded, key=lambda pair: pair[0])[1]
    else:
        at = session["created_at"] if parse_time(session["created_at"]) else None
    return {"session": session["id"], "project": session["project"], "task": session["task"], "at": at,
            **inputs, "completion_status": item["outcome"], "composite": score,
            "gauge": "complete" if score is not None else "incomplete", "missing": missing,
            "_position": session["_position"]}


def _ordered(points):
    def key(point):
        parsed = parse_time(point["at"])
        return (parsed is None, parsed.timestamp() if parsed else 0.0, point["_position"])
    ordered = sorted(points, key=key)
    for point in ordered:
        del point["_position"]
    return ordered


def _presence(employee, pairs, view, generated_at):
    active = [(session, item) for session, item in pairs if session["status"] == "active"]
    result = {"employee": employee, "active_sessions": [session["id"] for session, _ in active],
              "state": "no-active-claim", "host_family": None, "host_label": None, "last_signal_at": None,
              "signal_age_seconds": None, "as_of": generated_at, "hosts": []}
    if not active:
        return result
    signals = []
    for session, item in active:
        if item["host_family"] is None:
            continue
        candidates = [(parse_time(value), value) for value in (item["last_heartbeat_at"], item["host_reported_at"])]
        candidates = [pair for pair in candidates if pair[0] is not None]
        latest = max(candidates, key=lambda pair: pair[0]) if candidates else None
        age = max(0, int((view - latest[0]).total_seconds())) if latest else None
        fresh = age is not None and age <= FRESHNESS_SECONDS
        signals.append({"session": session["id"], "host_family": item["host_family"], "host_label": item["host_label"],
                        "source": item["host_source"], "last_signal_at": latest[1] if latest else None,
                        "signal_age_seconds": age, "fresh": fresh})
    result["hosts"] = signals
    if not signals:
        result["state"] = "active-host-unreported"
        return result
    ranked = sorted(signals, key=lambda s: (s["fresh"], s["signal_age_seconds"] is not None,
                                            -(s["signal_age_seconds"] or 0)), reverse=True)
    best = ranked[0]
    result.update(state="active-host-reported" if best["fresh"] else "active-stale-unverified",
                  host_family=best["host_family"], host_label=best["host_label"],
                  last_signal_at=best["last_signal_at"], signal_age_seconds=best["signal_age_seconds"])
    return result


def _usage_totals(employee, pairs):
    counts = {"observed": 0, "partial": 0, "unavailable": 0}
    sources = {"api-runner": 0, "host-report": 0}
    totals = {"input_tokens": [], "output_tokens": [], "actual_tokens": []}
    for _, item in pairs:
        counts[item["tokens_label"]] += 1
        if item["source"] in sources:
            sources[item["source"]] += 1
        if item["tokens_label"] != "unavailable":
            for name in totals:
                if item[name] is not None:
                    totals[name].append(item[name])
    reported = counts["observed"] + counts["partial"]
    return {"employee": employee, "sessions": len(pairs), "observed_sessions": counts["observed"],
            "partial_sessions": counts["partial"], "unavailable_sessions": counts["unavailable"],
            "reported_sessions": reported, "sources": sources,
            "input_tokens": sum(totals["input_tokens"]) if totals["input_tokens"] else None,
            "output_tokens": sum(totals["output_tokens"]) if totals["output_tokens"] else None,
            "total_tokens": sum(totals["actual_tokens"]) if totals["actual_tokens"] else None,
            "total_is_lower_bound": reported > 0 and (counts["partial"] > 0 or counts["unavailable"] > 0)}
