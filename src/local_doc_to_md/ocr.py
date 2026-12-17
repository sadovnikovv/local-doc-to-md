"""Tesseract wrapper. Tesseract is optional: everything that does not need OCR must keep working
when it is absent. Every call is counted so reports can state how much OCR was actually done."""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from .config import Settings

_KNOWN_LOCATIONS = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    "/usr/bin/tesseract",
    "/usr/local/bin/tesseract",
    "/opt/homebrew/bin/tesseract",
)


class OCRUnavailable(RuntimeError):
    """Raised when OCR is requested but Tesseract cannot be found or does not work."""


@dataclass
class OCRStatus:
    available: bool
    executable: str | None
    version: str
    languages: list[str]
    tessdata_dir: str | None
    error: str


def find_tesseract(settings: Settings) -> str | None:
    if settings.tesseract_cmd:
        p = settings.tesseract_cmd
        if os.path.isfile(p):
            return p
        found = shutil.which(p)
        return found
    found = shutil.which("tesseract")
    if found:
        return found
    for cand in _KNOWN_LOCATIONS:
        if os.path.isfile(cand):
            return cand
    return None


def _env(settings: Settings, tessdata_dir: str | None = None) -> dict[str, str]:
    env = os.environ.copy()
    data_dir = tessdata_dir or settings.tessdata_dir
    if data_dir:
        env["TESSDATA_PREFIX"] = data_dir
    env["OMP_THREAD_LIMIT"] = "1"
    return env


def _parse_langs(output: str) -> list[str]:
    langs = []
    for line in output.splitlines():
        s = line.strip()
        if not s or s.lower().startswith("list of available"):
            continue
        langs.append(s)
    return langs


def _run_langs(exe: str, settings: Settings) -> tuple[list[str], str]:
    try:
        proc = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, timeout=30,
                              env=_env(settings), errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover - depends on environment
        return [], str(exc)
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    return _parse_langs(out), proc.stderr.strip()[-300:]


def check(settings: Settings) -> OCRStatus:
    exe = find_tesseract(settings)
    if not exe:
        return OCRStatus(False, None, "", [], settings.tessdata_dir, "tesseract executable not found")
    try:
        ver = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30,
                             errors="replace").stdout.strip().splitlines()
    except (OSError, subprocess.SubprocessError) as exc:
        return OCRStatus(False, exe, "", [], settings.tessdata_dir, str(exc))
    langs, err = _run_langs(exe, settings)
    version = ver[0] if ver else ""
    wanted = [s.strip() for s in settings.ocr_languages.split("+") if s.strip()]
    missing = [w for w in wanted if w not in langs]
    if langs and missing:
        return OCRStatus(False, exe, version, langs, settings.tessdata_dir,
                         "language model(s) not found: %s (run `tesseract --list-langs`)" % ", ".join(missing))
    return OCRStatus(True, exe, version, langs, settings.tessdata_dir, "")


class OCR:
    """Thin Tesseract client with call accounting."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.calls = 0
        self.errors: list[str] = []
        self._status: OCRStatus | None = None

    @property
    def status(self) -> OCRStatus:
        if self._status is None:
            self._status = check(self.settings)
        return self._status

    @property
    def available(self) -> bool:
        return self.status.available

    def recognize(self, image_path: str | Path, lang: str | None = None, psm: int = 3) -> str:
        """Run Tesseract on an image file and return raw text.

        Raises OCRUnavailable when Tesseract (or a language model) is missing and
        subprocess errors are collected in `errors` (returning "").
        """
        from . import pdf as _pdf  # late import: test hook lives with the PDF logic

        if _pdf.OCR_OVERRIDES:
            self.calls += 1
            return _pdf.OCR_OVERRIDES.get(os.path.basename(str(image_path)), _pdf.OCR_OVERRIDES.get("*", ""))
        st = self.status
        if not st.available:
            raise OCRUnavailable(st.error)
        exe = st.executable
        assert exe is not None
        languages = self.settings.ocr_languages if lang is None else lang
        # Make sure every requested language exists for this Tesseract install.
        missing = [w.strip() for w in languages.split("+") if w.strip() and w.strip() not in st.languages]
        if st.languages and missing:
            raise OCRUnavailable("language model(s) not installed: %s" % ", ".join(missing))
        out_base = os.path.join(tempfile.gettempdir(), "ldm_ocr_%d_%d" % (os.getpid(), self.calls))
        self.calls += 1
        try:
            proc = subprocess.run(
                [exe, str(image_path), out_base, "-l", languages, "--oem", "1", "--psm", str(psm)],
                capture_output=True, text=True, timeout=600, env=_env(self.settings), errors="replace")
        except (OSError, subprocess.SubprocessError) as exc:
            self.errors.append(str(exc))
            return ""
        out_file = out_base + ".txt"
        try:
            if os.path.exists(out_file):
                with open(out_file, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            else:
                self.errors.append((proc.stderr or "").strip()[-300:] or "tesseract produced no output")
                text = ""
        finally:
            for leftover in glob.glob(out_base + ".*"):
                try:
                    os.remove(leftover)
                except OSError:
                    pass
        return text


def clean_ocr(text: str, keep_page_numbers: bool = True) -> str:
    """Normalise whitespace only. Never drop short lines, numbers or dates."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\f", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    if not keep_page_numbers:
        lines = [ln for ln in lines if not _looks_like_page_number(ln)]
    text = "\n".join(lines)
    text = "".join(ch for ch in text if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip("\n")


def _looks_like_page_number(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    if s.isdigit() and len(s) <= 4:
        return True
    stripped = s.strip("-–— ").strip()
    return len(stripped) <= 4 and stripped.isdigit() and len(stripped) < len(s)
