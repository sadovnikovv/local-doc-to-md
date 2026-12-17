"""Tesseract wrapper. Tesseract is optional: everything that does not need OCR must keep working
when it is absent. Every call is counted so reports can state how much OCR was actually done."""

from __future__ import annotations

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
    # why OCR is unavailable: "not-found" | "exec-error" | "langs-unknown" | "missing-langs" | ""
    reason: str = ""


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


def _first_line(text: str | None, limit: int = 200) -> str:
    for line in (text or "").strip().splitlines():
        line = line.strip()
        if line:
            return line[:limit]
    return ""


def _parse_langs(output: str) -> list[str]:
    """Language codes from `tesseract --list-langs` stdout: one code per line, after the header line.
    Anything else (warnings, error text) is not a language."""
    langs = []
    for line in output.splitlines():
        s = line.strip()
        if not s or s.lower().startswith("list of available"):
            continue
        if re.fullmatch(r"[A-Za-z0-9_]+(?:_[A-Za-z0-9_]+)*", s) and any(c.isalpha() for c in s):
            langs.append(s)
    return langs


def _run_langs(exe: str, settings: Settings) -> tuple[list[str], str]:
    """Returns (languages, error). Only a zero exit code with a parseable stdout list counts."""
    try:
        proc = subprocess.run([exe, "--list-langs"], capture_output=True, text=True, timeout=30,
                              env=_env(settings), errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:  # pragma: no cover - depends on environment
        return [], "tesseract --list-langs failed: %s" % exc
    if proc.returncode != 0:
        detail = _first_line(proc.stderr) or _first_line(proc.stdout)
        return [], "tesseract --list-langs exited with code %d%s" % (proc.returncode, (": " + detail) if detail else "")
    langs = _parse_langs(proc.stdout or "")
    if not langs:
        return [], "tesseract --list-langs printed no language list"
    return langs, ""


def check(settings: Settings) -> OCRStatus:
    exe = find_tesseract(settings)
    if not exe:
        return OCRStatus(False, None, "", [], settings.tessdata_dir, "tesseract executable not found", "not-found")
    try:
        proc = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30, errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        return OCRStatus(False, exe, "", [], settings.tessdata_dir, "tesseract --version failed: %s" % exc, "exec-error")
    if proc.returncode != 0:
        detail = _first_line(proc.stderr) or _first_line(proc.stdout)
        return OCRStatus(False, exe, "", [], settings.tessdata_dir,
                         "tesseract --version exited with code %d%s" % (proc.returncode, (": " + detail) if detail else ""),
                         "exec-error")
    ver = (proc.stdout or "").strip().splitlines()
    version = ver[0] if ver else ""
    langs, err = _run_langs(exe, settings)
    if err or not langs:
        return OCRStatus(False, exe, version, [], settings.tessdata_dir, err or "no language models found", "langs-unknown")
    wanted = [s.strip() for s in settings.ocr_languages.split("+") if s.strip()]
    missing = [w for w in wanted if w not in langs]
    if missing:
        return OCRStatus(False, exe, version, langs, settings.tessdata_dir,
                         "language model(s) not found: %s (run `tesseract --list-langs`)" % ", ".join(missing),
                         "missing-langs")
    return OCRStatus(True, exe, version, langs, settings.tessdata_dir, "", "")


class OCR:
    """Thin Tesseract client with call accounting."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.calls = 0
        self.errors: list[str] = []
        self.timeout = 600.0
        self._status: OCRStatus | None = None
        self._lang_cache: dict[str, tuple[bool, str]] = {}
        self._work_dirs: list[str] = []

    def cleanup(self) -> None:
        """Remove temporary output folders of earlier recognise() calls (also after a failure).
        Called by the converters in a finally block; safe to call repeatedly."""
        while self._work_dirs:
            shutil.rmtree(self._work_dirs.pop(), ignore_errors=True)

    @property
    def status(self) -> OCRStatus:
        if self._status is None:
            self._status = check(self.settings)
        return self._status

    @property
    def available(self) -> bool:
        return self.status.available

    def language_available(self, lang: str | None = None) -> tuple[bool, str]:
        """Pure check against the once-per-run language list: does not start Tesseract again."""
        st = self.status
        languages = self.settings.ocr_languages if lang is None else lang
        if languages in self._lang_cache:
            return self._lang_cache[languages]
        if not st.available:
            result = (False, st.error)
        else:
            missing = [w.strip() for w in languages.split("+") if w.strip() and w.strip() not in st.languages]
            result = (False, "language model(s) not installed: %s" % ", ".join(missing)) if missing else (True, "")
        self._lang_cache[languages] = result
        return result

    def recognize(self, image_path: str | Path, lang: str | None = None, psm: int = 3) -> str:
        """Run Tesseract on an image file and return text.

        Raises OCRUnavailable when Tesseract is missing, a language model is not installed, the
        process fails, times out or produces no output file. An empty string means Tesseract
        succeeded and found no text. The output base path is unique per call and is removed
        afterwards in every case, including errors and timeouts.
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
        ok, why = self.language_available(languages)
        if not ok:
            raise OCRUnavailable(why)
        self.calls += 1
        work_dir = tempfile.mkdtemp(prefix="ldm_ocr_")
        self._work_dirs.append(work_dir)
        out_base = os.path.join(work_dir, "out")
        try:
            try:
                proc = subprocess.run(
                    [exe, str(image_path), out_base, "-l", languages, "--oem", "1", "--psm", str(psm)],
                    capture_output=True, text=True, timeout=self.timeout, env=_env(self.settings), errors="replace")
            except subprocess.TimeoutExpired as exc:
                raise OCRUnavailable("tesseract timed out after %.0f s" % self.timeout) from exc
            except OSError as exc:
                raise OCRUnavailable("tesseract could not be started: %s" % exc) from exc
            out_file = out_base + ".txt"
            if proc.returncode != 0:
                detail = _first_line(proc.stderr) or _first_line(proc.stdout)
                raise OCRUnavailable("tesseract exited with code %d%s" % (
                    proc.returncode, (": " + detail) if detail else ""))
            if not os.path.exists(out_file):
                raise OCRUnavailable("tesseract finished without an output file")
            with open(out_file, encoding="utf-8", errors="replace") as fh:
                return fh.read()
        finally:
            self.cleanup()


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
