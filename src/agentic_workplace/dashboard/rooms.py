"""Read-only room and character-stats projections for /api/snapshot.

Implements room-grouping-tabs-v2.md (revision 2), sections 1-6 (``rooms``, ``rooms_basis``) and
section 12 (``character_stats``). Both are pure functions of lists the snapshot has
already read inside its read-only transaction: nothing is written, cached or
persisted, and no organization-specific department, role or room name appears
in this module.

Telemetry is optional. character_stats reads the additive telemetry keys
(telemetry, session_telemetry, employee_usage, employee_metrics) of
telemetry-snapshot-v1. When they are absent or telemetry.available is false,
character_stats is an empty list; null is never turned into zero.
"""
import hashlib
import math
import re
import unicodedata
from datetime import datetime

BASIS = "department-then-role"
UNASSIGNED_ID = "unassigned"
UNASSIGNED_LABEL = "Unassigned"
UNASSIGNED_ALT_LABEL = "No department or role"
SEATS_PER_MODULE = 4
ACCURACY_BASIS = "mean-of-complete-composites"
ELAPSED_BASIS = "session-active-span-live"
PRECISION = 4
# Accuracy input means: output name -> employee_metrics series field.
ACCURACY_INPUTS = (("token_prediction_accuracy", "token_prediction_accuracy"),
                   ("time_prediction_accuracy", "time_prediction_accuracy"),
                   ("completion", "completion_factor"),
                   ("token_efficiency", "token_efficiency"))
_SPACE = re.compile(r"\s+")
_NON_SLUG = re.compile(r"[^a-z0-9]+")
_MAX_ROOM_ID = 160


def _text(value):
    """Trimmed, whitespace-collapsed text, or None when missing or blank."""
    if not isinstance(value, str):
        return None
    collapsed = _SPACE.sub(" ", value).strip()
    return collapsed or None


def grouping(employee):
    """(source, raw, key) for one employee per contract section 2."""
    for source in ("department", "role"):
        raw = _text(employee.get(source))
        if raw is not None:
            key = _SPACE.sub(" ", unicodedata.normalize("NFKC", raw)).strip().casefold()
            if key:
                return source, raw, key
    return UNASSIGNED_ID, None, None


def slug(key):
    """NFKD with combining marks removed, lowercase, ASCII letters and digits; other runs become '-'."""
    decomposed = unicodedata.normalize("NFKD", key)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    return _NON_SLUG.sub("-", stripped).strip("-")


def _suffix(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:8]


def seats(room_id, members):
    modules = max(1, math.ceil(len(members) / SEATS_PER_MODULE))
    result = []
    for index in range(modules * SEATS_PER_MODULE):
        module, seat = divmod(index, SEATS_PER_MODULE)
        result.append({"seat_id": f"{room_id}:{module + 1}-{seat + 1}",
                       "employee_id": members[index] if index < len(members) else None})
    return result


def _member_status(tasks):
    claimed, review = set(), set()
    for task in tasks or ():
        if task.get("status") == "in_progress":
            claimed.add(task.get("owner"))
        elif task.get("status") == "in_review":  # the snapshot already reports dismissed reviews as "dismissed"
            review.add(task.get("owner"))
    return claimed, review


def _counts(members, claimed, review):
    return {"people": len(members), "claimed": sum(1 for m in members if m in claimed),
            "awaiting_review": sum(1 for m in members if m in review)}


def derive_rooms(employees, tasks=()):
    """Rooms for the active employees, ordered per section 4; inactive employees are excluded."""
    groups, unassigned = {}, []
    for employee in sorted((e for e in employees or () if e.get("status") == "active"), key=lambda e: e["id"]):
        source, raw, key = grouping(employee)
        if key is None:
            unassigned.append(employee["id"])
            continue
        group = groups.setdefault(key, {"key": key, "label": raw, "sources": set(), "members": []})
        group["sources"].add(source)
        group["members"].append(employee["id"])  # ascending ids, so the first member labels the room
    by_slug = {}
    for group in groups.values():
        group["slug"] = slug(group["key"])
        by_slug.setdefault(group["slug"], []).append(group)
    for group in groups.values():
        base = group["slug"]
        clash = not base or base == UNASSIGNED_ID or len(by_slug[base]) > 1 or len(base) > _MAX_ROOM_ID
        suffix = _suffix(group["key"])
        prefix = base[:_MAX_ROOM_ID - len(suffix) - 1]
        group["id"] = (f"{prefix}-{suffix}" if prefix else suffix) if clash else base
    reserved = {g["id"] for g in groups.values()} | {UNASSIGNED_ID}
    assigned = set()
    for group in sorted(groups.values(), key=lambda g: (g["id"] != g["slug"], g["key"])):
        candidate = group["id"]
        if candidate in assigned:
            suffix = _suffix(group["key"])
            number = 2
            while True:
                tail = f"-{suffix}-{number}"
                candidate = group["slug"][:_MAX_ROOM_ID - len(tail)] + tail
                if candidate not in reserved:
                    break
                number += 1
            reserved.add(candidate)
            group["id"] = candidate
        assigned.add(candidate)
    claimed, review = _member_status(tasks)
    ordered = sorted(groups.values(), key=lambda g: (g["key"], g["id"]))
    rooms = [{"id": g["id"], "label": g["label"],
              "source": "department" if "department" in g["sources"] else "role",
              "members": list(g["members"]), "counts": _counts(g["members"], claimed, review),
              "seats": seats(g["id"], g["members"])} for g in ordered]
    if unassigned:
        label = UNASSIGNED_ALT_LABEL if UNASSIGNED_ID in groups else UNASSIGNED_LABEL
        rooms.append({"id": UNASSIGNED_ID, "label": label, "source": UNASSIGNED_ID, "members": unassigned,
                      "counts": _counts(unassigned, claimed, review), "seats": seats(UNASSIGNED_ID, unassigned)})
    return rooms


def parse_time(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _mean(values):
    return round(sum(values) / len(values), PRECISION) if values else None


def _sum_known(items, name):
    known = [item[name] for item in items if item.get(name) is not None]
    return sum(known) if known else None


def _newest_active(employee_id, sessions):
    active = [(position, s) for position, s in enumerate(sessions or ())
              if s.get("employee") == employee_id and s.get("status") == "active"]
    if not active:
        return None, 0

    def order(pair):  # newest created_at first; snapshot sessions are newest-rowid first for ties
        parsed = parse_time(pair[1].get("created_at"))
        return (parsed is None, -parsed.timestamp() if parsed else 0.0, pair[0])
    return sorted(active, key=order)[0][1], len(active)


def _current_task(employee_id, sessions, by_session, items, view):
    session, active_count = _newest_active(employee_id, sessions)
    if session is None:
        return None
    project, task, sid = session.get("project"), session.get("task"), session.get("id")
    on_task = [item for item in items if item.get("employee") == employee_id
               and item.get("project") == project and item.get("task") == task]
    own = by_session.get(sid) or {}
    predicted, source, late = own.get("predicted_seconds"), None, None
    if predicted is not None:
        source, late = "this-session", own.get("prediction_late")
    else:  # session_telemetry is newest first: the first match is the newest earlier prediction
        earlier = next((item for item in on_task if item.get("session") != sid
                        and item.get("predicted_seconds") is not None), None)
        if earlier is not None:
            predicted, source, late = earlier["predicted_seconds"], "earlier-session", earlier.get("prediction_late")
    start = parse_time(session.get("created_at"))
    elapsed = (int(round((view - start).total_seconds()))
               if start is not None and view is not None and view >= start else None)
    ended = [item for item in on_task if item.get("session") != sid and item.get("status") != "active"]
    known = [item["actual_seconds"] for item in ended if item.get("actual_seconds") is not None]
    reported = [item for item in on_task if item.get("tokens_label") in ("observed", "partial")
                and item.get("actual_tokens") is not None]
    tokens = None
    if reported:
        lower = any(item.get("tokens_label") != "observed" or item.get("actual_tokens") is None for item in on_task)
        tokens = {"total_tokens": _sum_known(reported, "actual_tokens"),
                  "input_tokens": _sum_known(reported, "input_tokens"),
                  "output_tokens": _sum_known(reported, "output_tokens"),
                  "label": "partial" if lower else "observed", "is_lower_bound": lower,
                  "sessions_counted": len(reported), "sessions_on_task": len(on_task)}
    return {"project": project, "task": task, "session": sid, "started_at": session.get("created_at"),
            "predicted_seconds": predicted, "prediction_source": source, "prediction_late": late,
            "elapsed_seconds": elapsed, "elapsed_basis": ELAPSED_BASIS if elapsed is not None else "unavailable",
            "earlier_sessions_seconds": sum(known) if known or not ended else None,
            "earlier_sessions": len(ended), "earlier_sessions_is_lower_bound": len(known) < len(ended),
            "tokens": tokens, "more_active_tasks": active_count - 1}


def _usage_total(entry):
    if not entry:
        return None
    return {name: entry.get(name) for name in ("total_tokens", "total_is_lower_bound", "sessions",
                                               "observed_sessions", "partial_sessions", "unavailable_sessions")}


def _accuracy(series):
    series = list(series or ())
    complete = [p for p in series if p.get("gauge") == "complete" and p.get("composite") is not None]
    result = {"score": None, "basis": ACCURACY_BASIS, "scored_points": len(complete),
              "incomplete_points": len(series) - len(complete), "latest_score": None, "latest_at": None,
              "inputs": None}
    if complete:
        latest = complete[-1]  # employee_metrics series are ordered oldest to newest
        result.update(score=_mean([p["composite"] for p in complete]), latest_score=latest["composite"],
                      latest_at=latest.get("at"),
                      inputs={name: _mean([p[field] for p in complete if p.get(field) is not None])
                              for name, field in ACCURACY_INPUTS})
    return result


def character_stats(employees, sessions, telemetry_keys):
    """Section 12 projection, one entry per active employee by id; [] when telemetry is unavailable."""
    meta = (telemetry_keys or {}).get("telemetry")
    if not isinstance(meta, dict) or not meta.get("available"):
        return []
    view_time = meta.get("view_time")
    view = parse_time(view_time)
    items = list(telemetry_keys.get("session_telemetry") or ())
    by_session = {item.get("session"): item for item in items}
    usage = {entry.get("employee"): entry for entry in telemetry_keys.get("employee_usage") or ()}
    metrics = {entry.get("employee"): entry.get("series") for entry in telemetry_keys.get("employee_metrics") or ()}
    return [{"employee": e["id"], "as_of": view_time,
             "current_task": _current_task(e["id"], sessions, by_session, items, view),
             "usage_total": _usage_total(usage.get(e["id"])),
             "accuracy": _accuracy(metrics.get(e["id"]))}
            for e in sorted((e for e in employees or () if e.get("status") == "active"), key=lambda e: e["id"])]


def project(employees, tasks, sessions, telemetry_keys=None):
    """Additive snapshot keys: rooms, rooms_basis and character_stats."""
    return {"rooms": derive_rooms(employees, tasks), "rooms_basis": BASIS,
            "character_stats": character_stats(employees, sessions, telemetry_keys)}
