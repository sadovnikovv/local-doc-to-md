"""Conversion settings. Everything that can change the output is part of the settings
fingerprint, which `--resume` compares against the stored conversion."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, fields
from typing import Any, Mapping

SUPPORTED_EXTENSIONS = (".pdf", ".docx", ".html", ".htm", ".txt", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")

# Settings that may also come from environment variables (CLI flags win over env).
ENV_PREFIX = "LOCAL_DOC_TO_MD_"


@dataclass(frozen=True)
class Settings:
    """All knobs of the converter.

    ocr_languages   Tesseract language string, e.g. "eng" or "rus+eng" (never hard-coded; override with
                    --lang / --ocr-lang or LOCAL_DOC_TO_MD_OCR_LANG).
    tesseract_cmd   path to the Tesseract executable; None = search PATH and usual install dirs.
    tessdata_dir    directory with *.traineddata; None = let Tesseract use its default location.
                    Tesseract is called directly as a process; no Python OCR package is required.
    pdftotext_cmd   path to poppler's pdftotext; None = search PATH, "" = never use pdftotext.
    dpi             render resolution for OCR.
    min_page_chars  a page layer shorter than this is treated as unreadable (scan) and goes to OCR.
    min_layer_ratio share of letters among non-space characters required to trust a layer.
    min_image_px    embedded images smaller than this in both dimensions are ignored.
    ocr_embedded_images
                    also OCR large embedded images on pages whose layer was accepted. Images on pages that
                    were OCR-ed as a whole are skipped by default (they are part of that render).
    try_rotations   try rotated OCR (180, +-90) when the upright result is empty, too short or gibberish;
                    a readable upright result is never re-OCR-ed.
    max_rotation_attempts
                    how many rotations are tried at most.
    min_ocr_chars   page OCR results shorter than this are flagged (ocr-short); embedded-image results
                    with fewer letters are kept and flagged too (image-short).
    keep_page_numbers
                    keep standalone page-number lines in OCR text.
    """

    ocr_languages: str = "eng"
    tesseract_cmd: str | None = None
    tessdata_dir: str | None = None
    pdftotext_cmd: str | None = None
    dpi: int = 300
    min_page_chars: int = 40
    # A shorter layer with at least this many characters that is clearly word-like ("Page 1", a title)
    # is accepted as text instead of being sent to OCR.
    min_readable_chars: int = 3
    min_layer_ratio: float = 0.35
    min_image_px: int = 150
    ocr_embedded_images: bool = True
    try_rotations: bool = True
    max_rotation_attempts: int = 3
    min_ocr_chars: int = 20
    keep_page_numbers: bool = True
    keep_working_files: bool = False

    def fingerprint(self) -> dict[str, Any]:
        """Settings that influence the produced Markdown (paths to binaries do not; keep_page_numbers does)."""
        d = asdict(self)
        for key in ("tesseract_cmd", "tessdata_dir", "pdftotext_cmd", "keep_working_files"):
            d.pop(key, None)
        return d

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        env = os.environ if env is None else env
        values: dict[str, Any] = {}
        defaults = cls()
        for f in fields(cls):
            key = ENV_PREFIX + f.name.upper()
            if key not in env:
                continue
            raw = env[key]
            default = defaults.__dict__[f.name]
            if isinstance(default, bool):
                values[f.name] = raw.strip().lower() in ("1", "true", "yes", "on")
            elif isinstance(default, int):
                values[f.name] = int(raw)
            elif isinstance(default, float):
                values[f.name] = float(raw)
            else:
                values[f.name] = raw
        return cls(**values)

    def merge(self, **overrides: Any) -> "Settings":
        data = asdict(self)
        data.update({k: v for k, v in overrides.items() if v is not None})
        return Settings(**data)
