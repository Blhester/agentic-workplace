"""Small, strict validators shared by definition imports and memory reads."""

import re
from pathlib import Path, PureWindowsPath

import yaml


class WorkplaceError(ValueError):
    """A user-correctable definition or state-transition error."""


class UniqueKeyLoader(yaml.SafeLoader):
    pass


def _mapping(loader, node, deep=False):
    result = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if not isinstance(key, str) or key in result:
            raise WorkplaceError("YAML keys must be unique strings")
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _mapping)


def parse_yaml(text):
    try:
        value = yaml.load(text, Loader=UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise WorkplaceError(f"Invalid YAML: {exc}") from exc
    if not isinstance(value, dict):
        raise WorkplaceError("Expected a YAML mapping")
    return value


def read_yaml(path):
    path = Path(path)
    if path.stat().st_size > 1_000_000:
        raise WorkplaceError(f"Definition exceeds 1 MB: {path}")
    return parse_yaml(path.read_text(encoding="utf-8"))


def mapping(value, label):
    if not isinstance(value, dict):
        raise WorkplaceError(f"{label} must be a mapping")
    return value


def identifier(value, label="id"):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", value):
        raise WorkplaceError(f"Invalid {label}: use 1-80 letters, digits, hyphens or underscores")
    return value


def nonempty(value, label, max_bytes=65536):
    if not isinstance(value, str) or not value.strip():
        raise WorkplaceError(f"{label} must be nonempty text")
    if len(value.encode("utf-8")) > max_bytes:
        raise WorkplaceError(f"{label} exceeds {max_bytes} UTF-8 bytes")
    return value


def positive(value, label):
    if type(value) is not int or value < 1:
        raise WorkplaceError(f"{label} must be a positive integer")
    return value


def strings(value, label, *, required=False):
    if not isinstance(value, list) or any(not isinstance(x, str) or not x.strip() for x in value):
        raise WorkplaceError(f"{label} must be a list of nonempty strings")
    if required and not value:
        raise WorkplaceError(f"{label} cannot be empty")
    if len(value) != len(set(value)):
        raise WorkplaceError(f"{label} contains duplicates")
    return value


def relative(value):
    nonempty(value, "relative path", 1024)
    # Check both host and Windows forms, even when running on Linux in CI.
    if "\\" in value or ":" in value or PureWindowsPath(value).drive or value.startswith("/"):
        raise WorkplaceError(f"Path must be relative with forward slashes: {value}")
    if any(ord(char) < 32 for char in value):
        raise WorkplaceError("Path contains control characters")
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise WorkplaceError(f"Unsafe relative path: {value}")
    return value


def contained(base, value):
    relative(value)
    base = Path(base).resolve()
    path = (base / value).resolve()
    if not path.is_relative_to(base) or path == base:
        raise WorkplaceError(f"Path escapes its approved directory: {value}")
    return path


def read_configuration(root, name):
    """Read a complete local override when present, otherwise the tracked default."""
    if name not in ("runtime", "execution"):
        raise WorkplaceError("Unknown configuration")
    directory = "orchestration/configuration"
    local = contained(root, f"{directory}/{name}.local.yaml")
    default = contained(root, f"{directory}/{name}.yaml")
    return read_yaml(local if local.exists() else default)


def scope(value):
    relative(value)
    plain = value[:-3] if value.endswith("/**") else value
    if any(char in plain for char in "*?[]:"):
        raise WorkplaceError("Write scopes support exact paths or a trailing /** only")
    return value


def scope_contains(outer, inner):
    if outer == inner:
        return True
    return outer.endswith("/**") and inner.startswith(outer[:-3] + "/")


def scopes_overlap(left, right):
    return scope_contains(left, right) or scope_contains(right, left)
