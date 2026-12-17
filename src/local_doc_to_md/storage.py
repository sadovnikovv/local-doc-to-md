"""On-disk layout, atomic writes and the source fingerprint used by --resume."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import __version__
from .config import Settings

SCHEMA_VERSION = 1
HASH_CHUNK = 1 << 20
SAMPLE = 1 << 20


def sha256_file(path: Path, full: bool = True) -> str:
    h = hashlib.sha256()
    size = path.stat().st_size
    with open(path, "rb") as fh:
        if full or size <= 2 * SAMPLE:
            for chunk in iter(lambda: fh.read(HASH_CHUNK), b""):
                h.update(chunk)
        else:
            h.update(fh.read(SAMPLE))
            h.update(b"|%d|" % size)
            fh.seek(size - SAMPLE)
            h.update(fh.read(SAMPLE))
    return "sha256:" + h.hexdigest()


@dataclass
class Fingerprint:
    source: str            # "sha256:..." (whole file) or "quick:..."
    size: int
    mtime_ns: int

    def to_dict(self) -> dict[str, Any]:
        # mtime is deliberately not stored: copying a file elsewhere changes it, the content hash does not
        return {"source": self.source, "size": self.size}


def fingerprint(path: Path, settings: Settings, full_hash: bool = True) -> Fingerprint:
    st = path.stat()
    if full_hash:
        digest = sha256_file(path, full=True)
    else:
        h = hashlib.sha256()
        h.update(path.read_bytes()[: 4 * 1024 * 1024])
        digest = "quick:" + h.hexdigest()
    return Fingerprint(source=digest, size=st.st_size, mtime_ns=st.st_mtime_ns)


def settings_key(settings: Settings) -> str:
    payload = json.dumps(settings.fingerprint(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def atomic_write_text(path: Path, text: str | None = None, *, chunks=None) -> None:
    """Write via a temporary file in the same folder and os.replace. If `chunks` is given it is an
    iterable of strings streamed to the temporary file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".part", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            if chunks is not None:
                for chunk in chunks:
                    fh.write(chunk)
            else:
                fh.write(text or "")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


@dataclass
class Existing:
    up_to_date: bool
    reason: str
    report: dict[str, Any] | None = None


def check_existing(meta_path: Path, md_path: Path, fp: Fingerprint, settings: Settings,
                   full_hash: bool = True) -> Existing:
    """Decide whether an earlier conversion can be reused.

    Reused only when: settings fingerprint, source fingerprint (size + hash) and the converter
    version all match, the output file exists and is not empty, and the report is not an error.
    """
    if not meta_path.exists() or not md_path.exists() or md_path.stat().st_size == 0:
        return Existing(False, "no previous output")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return Existing(False, "unreadable meta: %s" % exc)
    if meta.get("schema") != SCHEMA_VERSION:
        return Existing(False, "format changed")
    if meta.get("settings_key") != settings_key(settings):
        return Existing(False, "settings changed")
    if bool(meta.get("quick_hash", False)) != (not full_hash):
        return Existing(False, "hash mode changed")
    if meta.get("converter", {}).get("version") != __version__:
        return Existing(False, "converter version changed")
    prev = meta.get("source", {})
    if prev.get("size") != fp.size or prev.get("source") != fp.source:
        return Existing(False, "source file changed")
    report = meta.get("report", {})
    if report.get("status") == "error":
        return Existing(False, "previous run ended with an error")
    return Existing(True, "up to date", report)
