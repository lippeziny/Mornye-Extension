#!/usr/bin/env python3
"""Generate an opt-in shared catalog without changing legacy registries."""

import argparse
import json
import os
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _read_registry(root, filename):
    path = root / filename
    try:
        registry = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read valid JSON from {path}: {error}") from error
    if not isinstance(registry, dict) or not isinstance(registry.get("extensions"), list):
        raise ValueError(f"{filename} must contain an extensions array")
    return registry


def combined_registry(root=ROOT):
    javascript = _read_registry(root, "registry.json")
    python = _read_registry(root, "registry-python.json")
    entries = []
    seen = set()
    for registry, runtime in ((javascript, "javascript"), (python, "python")):
        for original in registry["extensions"]:
            if not isinstance(original, dict) or not isinstance(original.get("id"), str) or not original["id"].strip():
                raise ValueError("Every registry extension must be an object with a non-empty id")
            entry = dict(original)
            if entry["id"] in seen:
                raise ValueError("Duplicate extension id: " + entry["id"])
            if entry.get("runtime", runtime) != runtime:
                raise ValueError("Unexpected runtime for " + entry["id"])
            seen.add(entry["id"])
            entry["runtime"] = runtime
            entries.append(entry)

    # Registry versions are integers; compare explicitly rather than silently coercing strings.
    versions = (javascript.get("version"), python.get("version"))
    if any(not isinstance(version, int) or isinstance(version, bool) for version in versions):
        raise ValueError("Registry version fields must be integers")
    dates = (javascript.get("updated_at"), python.get("updated_at"))
    if any(not isinstance(date, str) or not date for date in dates):
        raise ValueError("Registry updated_at fields must be non-empty strings")
    return {
        "version": max(versions),
        "updated_at": max(dates),
        "extensions": entries,
    }


def _atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def synchronize(*, check=False, root=ROOT):
    destination = root / "registry-unified.json"
    expected = json.dumps(combined_registry(root), indent=2, ensure_ascii=False) + "\n"
    if destination.exists() and destination.read_text(encoding="utf-8") == expected:
        return
    if check:
        raise ValueError("registry-unified.json is stale; run scripts/build_unified_registry.py")
    _atomic_write(destination, expected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Verify without writing")
    args = parser.parse_args()
    try:
        synchronize(check=args.check)
    except ValueError as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
