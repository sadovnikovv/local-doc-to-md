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

# 2: 0.1.1 - notes/status semantics changed, `environment` block added, keep_page_numbers in the key
SCHEMA_VERSION = 2
HASH_CHUNK = 1 << 20
QUICK_BYTES = 4 * 1024 * 1024      # --quick-hash window: first 4 MiB


def sha256_file(path: Path, full: bool = True) -> str:
    """Full SHA-256 of the file, or hash of the first 4 MiB only (quick mode: size is compared separately)."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        if full:
            for chunk in iter(lambda: fh.read(HASH_CHUNK), b""):
                h.update(chunk)
            return "sha256:" + h.hexdigest()
        remaining = QUICK_BYTES
        while remaining > 0:
            chunk = fh.read(min(HASH_CHUNK, remaining))
            if not chunk:
                break
            h.update(chunk)
            remaining -= len(chunk)
    return "quick:" + h.hexdigest()


@dataclass
class Fingerprint:
    source: str            # "sha256:..." (whole file) or "quick:..." (first 4 MiB)
    size: int
    mtime_ns: int

    def to_dict(self) -> dict[str, Any]:
        # mtime is deliberately not stored: copying a file elsewhere changes it, the content hash does not
        return {"source": self.source, "size": self.size}


def fingerprint(path: Path, settings: Settings | None = None, full_hash: bool = True,
                stat_result: os.stat_result | None = None) -> Fingerprint:
    st = stat_result if stat_result is not None else path.stat()
    return Fingerprint(source=sha256_file(path, full=full_hash), size=st.st_size, mtime_ns=st.st_mtime_ns)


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
                   full_hash: bool = True, report_path: Path | None = None,
                   environment: dict[str, Any] | None = None) -> Existing:
    """Decide whether an earlier conversion can be reused.

    Reused only when ALL of these hold: the metadata and the per-file report are readable JSON,
    the schema is current, converter version, settings fingerprint, environment (OCR/ pdftotext
    availability, language models) and source fingerprint (hash + size) match, the Markdown and
    report files exist and are not empty, and the previous run did not end with an error.
    A missing or damaged file means the previous write was interrupted: convert again.
    """
    if not meta_path.exists() or not md_path.exists():
        return Existing(False, "no previous output or interrupted write")
    if md_path.stat().st_size == 0:
        return Existing(False, "markdown output is empty")
    if report_path is None:
        report_path = meta_path.with_name(meta_path.name.replace(".meta.json", ".report.json"))
    if not report_path.exists() or report_path.stat().st_size == 0:
        return Existing(False, "report file is missing or empty")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        file_report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return Existing(False, "damaged metadata or report: %s" % exc)
    if not isinstance(meta, dict) or not isinstance(file_report, dict):
        return Existing(False, "damaged metadata: not an object")
    if meta.get("schema") != SCHEMA_VERSION:
        return Existing(False, "format changed")
    if meta.get("settings_key") != settings_key(settings):
        return Existing(False, "settings changed")
    if bool(meta.get("quick_hash", False)) != (not full_hash):
        return Existing(False, "hash mode changed")
    if meta.get("converter", {}).get("version") != __version__:
        return Existing(False, "converter version changed")
    if environment is not None and meta.get("environment", {}) != environment:
        return Existing(False, "environment changed (OCR languages/pdftotext availability)")
    prev = meta.get("source", {})
    if prev.get("size") != fp.size or prev.get("source") != fp.source:
        return Existing(False, "source file changed")
    report = meta.get("report", {})
    if report != file_report:
        return Existing(False, "report does not match metadata")
    if report.get("status") == "error":
        return Existing(False, "previous run ended with an error")
    return Existing(True, "up to date", report)
