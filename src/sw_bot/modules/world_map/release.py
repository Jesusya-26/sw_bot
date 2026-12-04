"""Load the server-only atlas release packaged with the application."""

import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path

RELEASE_PATH = Path(__file__).with_name("data") / "release.json"
SCHEMA_VERSION = 1
MAP_ID = re.compile(r"[a-zA-Z0-9_-]{1,60}")
_PLAN_DIGEST = re.compile(r"[0-9a-f]{64}")


def content_revision(world: dict, interiors: dict) -> str:
    """Name a release by its projected render data, independent of editor notes."""
    canonical = json.dumps([world, interiors], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"v{SCHEMA_VERSION}-{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


def interior_path(manifest: Path, village_id: str, digest: str) -> Path:
    """Resolve an immutable village plan next to its release manifest."""
    if not MAP_ID.fullmatch(village_id) or not _PLAN_DIGEST.fullmatch(digest):
        raise ValueError("Invalid village plan reference")
    return manifest.with_name("villages") / f"{village_id}-{digest}.json"


def current_release() -> dict:
    """Read the packaged snapshot, reloading after an atomic replacement."""
    stat = RELEASE_PATH.stat()
    return _read_release(RELEASE_PATH, stat.st_ino, stat.st_mtime_ns, stat.st_size)


def read_interior(village_id: str, digest: str) -> dict:
    """Read the plan referenced for an authorized village in the current manifest."""
    return _read_interior(interior_path(RELEASE_PATH, village_id, digest), digest)


@lru_cache(maxsize=1)
def _read_release(path: Path, *_file_version: int) -> dict:
    """Reuse parsed data while the file identity and modification time are stable."""
    release = json.loads(path.read_bytes())
    if release["schemaVersion"] != SCHEMA_VERSION or release["revision"] != content_revision(
        release["world"], release["interiors"]
    ):
        raise ValueError("Invalid world map release")
    return release


@lru_cache(maxsize=32)
def _read_interior(path: Path, digest: str) -> dict:
    """Verify a plan matches the manifest before caching its immutable contents."""
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Invalid village plan content")
    return json.loads(data)
