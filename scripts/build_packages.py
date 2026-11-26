#!/usr/bin/env python3
"""Build reproducible source-backed extensions and refresh registry digests."""

import argparse
import hashlib
import io
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile, ZipInfo

from build_unified_registry import synchronize


ROOT = Path(__file__).resolve().parents[1]
SAFE_FILENAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SHA256 = re.compile(r"^[a-f0-9]{64}$")


def read_json(path):
    """Read JSON with a useful path in parse and I/O errors."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"Cannot read valid JSON from {path}: {error}") from error


def atomic_write(path, data):
    """Replace a file atomically so interrupted builds cannot truncate artifacts."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("wb", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def package(source):
    manifest_path = source / "manifest.json"
    manifest = read_json(manifest_path)
    if not isinstance(manifest, dict):
        raise ValueError(f"{manifest_path} must contain a JSON object")
    for field in ("name", "version"):
        value = manifest.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{manifest_path}: {field} must be a non-empty string")

    filenames = ["manifest.json", "index.js"]
    licenses = ["LICENSE", "COPYING", "NOTICE"]
    icon = manifest.get("icon")
    if icon:
        if (not isinstance(icon, str) or not SAFE_FILENAME.fullmatch(icon)
                or Path(icon).name != icon or icon in (".", "..", *licenses)):
            raise ValueError("Bundled icons must be a safe filename inside the provider source directory")
        if icon not in filenames:
            filenames.append(icon)

    missing = [name for name in filenames + licenses if not (ROOT / name if name in licenses else source / name).is_file()]
    if missing:
        raise ValueError(f"{source.name}: missing required package files: {', '.join(missing)}")

    buffer = io.BytesIO()
    with ZipFile(buffer, "w") as archive:
        for filename in filenames + licenses:
            entry = ZipInfo(filename, date_time=(2020, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            archive.writestr(
                entry, ((ROOT if filename in licenses else source) / filename).read_bytes(),
                compress_type=ZIP_STORED if source.name == "amazon" else ZIP_DEFLATED,
                compresslevel=9,
            )
    return buffer.getvalue()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("providers", nargs="*", help="Source directory names (default: all)")
    parser.add_argument("--check", action="store_true", help="Verify without writing")
    args = parser.parse_args()
    providers = args.providers or sorted(
        path.name for path in (ROOT / "sources").iterdir() if path.is_dir()
    )
    registry_path = ROOT / "registry.json"
    registry = read_json(registry_path)
    if not isinstance(registry, dict) or not isinstance(registry.get("extensions"), list):
        parser.error("registry.json must contain an extensions array")

    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
    changed = False
    stale = []
    builds = []
    output_paths = set()

    # Validate every selected source and destination before writing any artifact.
    for provider in dict.fromkeys(providers):
        if not SAFE_FILENAME.fullmatch(provider) or provider in (".", ".."):
            parser.error(f"Invalid provider directory: {provider}")
        source = ROOT / "sources" / provider
        if not source.is_dir():
            parser.error(f"Unknown provider directory: {provider}")
        try:
            manifest = read_json(source / "manifest.json")
            matches = [entry for entry in registry["extensions"] if entry.get("id") == manifest.get("name")]
            if len(matches) != 1:
                raise ValueError(f"Expected one registry entry for {manifest.get('name')}")
            entry = matches[0]
            download_url = entry.get("download_url", "")
            parsed = urlparse(download_url)
            filename = Path(parsed.path).name
            if parsed.scheme != "https" or not parsed.netloc or not filename.endswith(".sflx") or not SAFE_FILENAME.fullmatch(filename):
                raise ValueError(f"Invalid HTTPS .sflx download URL for {provider}")
            destination = ROOT / "extensions" / filename
            if destination in output_paths:
                raise ValueError(f"Multiple providers target the same package: {filename}")
            output_paths.add(destination)
            builds.append((provider, manifest, entry, destination, package(source)))
        except (OSError, ValueError, KeyError, TypeError) as error:
            parser.error(f"{provider}: {error}")

    for provider, manifest, entry, destination, data in builds:
        digest = hashlib.sha256(data).hexdigest()
        if not SHA256.fullmatch(digest):  # Defensive invariant for registry serialization.
            parser.error(f"Could not calculate a valid SHA-256 digest for {provider}")
        archive_matches = destination.is_file() and destination.read_bytes() == data
        registry_matches = entry.get("version") == manifest["version"] and entry.get("sha256") == digest
        if not archive_matches or not registry_matches:
            if args.check:
                stale.append(provider)
                continue
            atomic_write(destination, data)
            entry.update(version=manifest["version"], sha256=digest, updated_at=timestamp)
            changed = True
        print(f"{provider} {manifest['version']} {digest}")

    if stale:
        parser.exit(1, "Stale packages or registry entries: " + ", ".join(stale) + "\n")
    if changed:
        registry["updated_at"] = timestamp
        atomic_write(registry_path, (json.dumps(registry, indent=2, ensure_ascii=False) + "\n").encode())
    try:
        synchronize(check=args.check)
    except ValueError as error:
        parser.exit(1, str(error) + "\n")


if __name__ == "__main__":
    main()
