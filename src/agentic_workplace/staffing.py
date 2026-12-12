"""Explicit owner-approved local hiring; API employee tools cannot invoke it."""

import hashlib
import re
from pathlib import Path

from .engine import encode
from .planning import digest
from .validation import WorkplaceError, contained, identifier, mapping, nonempty, parse_yaml, positive, read_yaml


class Staffing:
    def __init__(self, engine):
        self.engine = engine

    def candidate(self, candidate_file):
        path = Path(candidate_file).resolve()
        approved = contained(self.engine.root, "workplace/hiring-requests")
        if not path.is_relative_to(approved) or path.name != "employee.yaml":
            raise WorkplaceError("Prepare the candidate under workplace/hiring-requests/REQUEST/candidate/employee.yaml")
        definition = read_yaml(path)
        employee_id = identifier(definition.get("id"), "employee id")
        if employee_id == "owner" or definition.get("schema_version") != 1 or definition.get("status") != "active":
            raise WorkplaceError("Candidate must be an active schema-1 employee with an individual ID")
        for key in ("name", "role", "department"):
            nonempty(definition.get(key), key)
        capacity = positive(mapping(definition.get("capacity"), "capacity").get("max_concurrent_assignments"), "capacity")
        employment = mapping(definition.get("employment"), "employment")
        nonempty(employment.get("hiring_reason"), "hiring reason")
        permissions = mapping(definition.get("permissions"), "permissions")
        if any(type(value) is not bool for value in permissions.values()):
            raise WorkplaceError("Employee permissions must be booleans")
        home = path.parent
        for required in ("AGENTS.md", "identity/CORE.md", "knowledge/INDEX.md", "learnings/INDEX.md", "skills/INDEX.md"):
            if not contained(home, required).is_file():
                raise WorkplaceError(f"Candidate is missing {required}")
        files = {}
        total = 0
        for item in sorted(home.rglob("*")):
            contained(home, item.relative_to(home).as_posix())
            if item.is_symlink():
                raise WorkplaceError("Candidate bundles may not contain symlinks")
            if item.is_file():
                if item.stat().st_size > 1_000_000 - total:
                    raise WorkplaceError("Candidate bundle exceeds 1 MB")
                data = item.read_bytes()
                total += len(data)
                if total > 1_000_000 or len(files) >= 200:
                    raise WorkplaceError("Candidate bundle exceeds 1 MB or 200 files")
                files[item.relative_to(home).as_posix()] = data
        if parse_yaml(files["employee.yaml"].decode("utf-8")) != definition:
            raise WorkplaceError("Candidate metadata changed while it was being inspected; inspect again")
        fingerprint = digest({name: hashlib.sha256(data).hexdigest() for name, data in files.items()})
        return definition, capacity, files, fingerprint

    def inspect(self, candidate_file):
        definition, _, files, fingerprint = self.candidate(candidate_file)
        return {"employee": definition, "candidate_sha256": fingerprint, "files": sorted(files)}

    def hire(self, candidate_file, approval):
        definition, capacity, files, fingerprint = self.candidate(candidate_file)
        mapping(approval, "owner approval")
        if approval.get("approved_by") != "owner" or approval.get("decision") != "approve" or approval.get("candidate_sha256") != fingerprint:
            raise WorkplaceError("Owner approval must match this exact candidate bundle fingerprint")
        nonempty(approval.get("evidence"), "owner approval evidence")
        employee_id = definition["id"]
        slug = re.sub(r"[^a-z0-9]+", "-", definition["name"].lower()).strip("-")[:40] or "employee"
        relative_home = f"employees/{employee_id}-{slug}"
        home = contained(self.engine.root, relative_home)
        with self.engine.connection(write=True) as db:
            if db.execute("SELECT 1 FROM employees WHERE id=?", (employee_id,)).fetchone():
                raise WorkplaceError("Employee ID already exists and cannot be reused")
            # On an interrupted import, identical files may be retried; never
            # replace a different existing employee's home.
            if home.exists():
                existing = {p.relative_to(home).as_posix(): p.read_bytes() for p in home.rglob("*") if p.is_file() and not p.is_symlink()}
                if existing != files or any(p.is_symlink() for p in home.rglob("*")):
                    raise WorkplaceError("Existing employee home differs from the approved candidate")
            else:
                home.mkdir(parents=True)
                for name, data in files.items():
                    target = contained(home, name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
            db.execute("INSERT INTO employees VALUES (?,?,?,?,?)", (employee_id, relative_home, encode(definition), "active", capacity))
            db.execute("INSERT INTO metadata VALUES (?,?)", (f"employment:{employee_id}", encode({"candidate_sha256": fingerprint, "approval": approval})))
        return {"employee": employee_id, "home": str(home), "status": "active", "candidate_sha256": fingerprint}
