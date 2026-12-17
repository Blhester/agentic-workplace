"""Read-only V2 room art for the dashboard (UI-ROOMS-001).

Serves Maya's accepted rooms-kit-2 (ART-ROOMS-001, sprite-kit-manifest-v2.md) by
manifest file, verified against the manifest sha256, and tells the Office view which
seated sprite and portrait it may show for each employee using SPRITE-HIRE-001's
read-only display_assets(). Nothing here generates, writes or approves art:
unapproved proposals are never displayed, and anything missing, changed or
unreadable falls back to the kit's neutral placeholder.
"""
import hashlib
import json
import re
from pathlib import Path

ROOMS_KIT = Path(__file__).resolve().parents[3] / "assets/workplace/rooms"
KIT_FILE = re.compile(r"[a-z0-9_-]{1,40}/[a-z0-9_.-]{1,80}\.png")
SPRITE_KINDS = ("desk", "portrait")
MAX_BYTES = 1_000_000
_SHA = re.compile(r"[0-9a-f]{64}")
_EMPLOYEE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}")


class Unavailable(Exception):
    """A kit file or sprite cannot be served; the caller answers 404."""


def kit_manifest(kit_root=ROOMS_KIT):
    """The kit manifest as bytes plus {file: sha256} for every PNG it lists."""
    root = Path(kit_root).resolve()
    try:
        raw = (root / "manifest.json").read_bytes()
        manifest = json.loads(raw.decode("utf-8"))
        files = {entry["file"]: entry["sha256"] for entry in manifest.get("files", ())
                 if isinstance(entry, dict) and isinstance(entry.get("file"), str)
                 and KIT_FILE.fullmatch(entry["file"]) and _SHA.fullmatch(str(entry.get("sha256", "")))}
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise Unavailable("Room kit manifest unavailable") from error
    return raw, files


def kit_file(kit_root, relative):
    """Bytes of one manifest-listed PNG, verified against its manifest sha256."""
    if not isinstance(relative, str) or not KIT_FILE.fullmatch(relative):
        raise Unavailable("Not a kit file")
    _, files = kit_manifest(kit_root)
    expected = files.get(relative)
    if expected is None:
        raise Unavailable("Not listed in the kit manifest")
    root = Path(kit_root).resolve()
    target = (root / relative).resolve()
    try:
        if not target.is_relative_to(root) or not target.is_file() or target.stat().st_size > MAX_BYTES:
            raise Unavailable("Kit file unavailable")
        body = target.read_bytes()
    except OSError as error:
        raise Unavailable("Kit file unavailable") from error
    if hashlib.sha256(body).hexdigest() != expected:
        raise Unavailable("Kit file changed")
    return body


def organization_for(database):
    """The organization directory when the database sits at the runtime path, else None."""
    path = Path(database).resolve()
    if path.name == "workplace.sqlite3" and path.parent.name == "runtime" and path.parent.parent.name == "orchestration":
        return path.parents[2]
    return None


def _display(organization, assets, employee):
    from ..avatar_pipeline import display_assets  # read-only; never generates
    return display_assets(organization, assets, employee)


def _sprite_bytes(root, relative):
    if not isinstance(relative, str):
        raise Unavailable("Sprite path missing")
    target = (root / relative).resolve()
    if (not target.is_relative_to(root) or target.suffix != ".png" or not target.is_file()
            or target.stat().st_size > MAX_BYTES):
        raise Unavailable("Sprite unavailable")
    return target.read_bytes()


def room_avatar(database, assets, employee):
    """What a desk and the pop-up portrait may show, as snapshot-safe fields (no paths).

    {"desk": "generated"|"placeholder", "desk_sha256": hex|None,
     "portrait": "generated"|"legacy"|"placeholder", "portrait_sha256": hex|None, "pending": bool}
    """
    result = {"desk": "placeholder", "desk_sha256": None, "portrait": "placeholder",
              "portrait_sha256": None, "pending": False}
    organization = organization_for(database)
    if organization is None or not isinstance(employee, str) or not _EMPLOYEE.fullmatch(employee):
        return result
    try:
        shown = _display(organization, assets, employee)
        result["pending"] = bool(shown.get("pending"))
        root = Path(assets).resolve()
        portrait = shown.get("portrait") or {}
        if portrait.get("kind") == "legacy":
            result["portrait"] = "legacy"
        for kind in SPRITE_KINDS:
            entry = shown.get(kind) or {}
            if entry.get("kind") == "generated":
                body = _sprite_bytes(root, entry.get("path"))
                result[kind], result[kind + "_sha256"] = "generated", hashlib.sha256(body).hexdigest()
    except Exception:  # art is decorative: any failure keeps the neutral placeholder
        result.update(desk="placeholder", desk_sha256=None, portrait_sha256=None,
                      portrait="legacy" if result["portrait"] == "legacy" else "placeholder")
    return result


def room_sprite(database, assets, employee, kind, sha256):
    """PNG bytes of an approved generated sprite, only while it is still the displayed one."""
    if kind not in SPRITE_KINDS or not isinstance(sha256, str) or not _SHA.fullmatch(sha256):
        raise Unavailable("Invalid sprite request")
    organization = organization_for(database)
    if organization is None or not isinstance(employee, str) or not _EMPLOYEE.fullmatch(employee):
        raise Unavailable("Sprite unavailable")
    try:
        shown = _display(organization, assets, employee)
    except Exception as error:
        raise Unavailable("Sprite unavailable") from error
    entry = shown.get(kind) or {}
    if entry.get("kind") != "generated":
        raise Unavailable("No approved generated sprite")
    try:
        body = _sprite_bytes(Path(assets).resolve(), entry.get("path"))
    except OSError as error:
        raise Unavailable("Sprite unavailable") from error
    if hashlib.sha256(body).hexdigest() != sha256:
        raise Unavailable("Sprite changed")
    return body
