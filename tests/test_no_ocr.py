"""Behaviour of the pipeline without Tesseract: text layer is used, scan pages are flagged.

Uses the OCR override hook so the suite can run on machines without Tesseract."""

from __future__ import annotations

from pathlib import Path

import pytest

from local_doc_to_md import Settings, convert_file, render_markdown
from local_doc_to_md import pdf as pdf_mod
from local_doc_to_md import result as R


@pytest.fixture
def no_ocr(monkeypatch):
    monkeypatch.setattr(pdf_mod, "OCR_OVERRIDES", {})
    monkeypatch.setattr("local_doc_to_md.ocr.find_tesseract", lambda settings: None)
    yield


@pytest.fixture
def fake_ocr(monkeypatch):
    monkeypatch.setattr(pdf_mod, "OCR_OVERRIDES", {"*": "Quarterly sales report 2026\nTotal amount 12500 EUR\nPrepared for example use"})
    yield


def test_text_layer_pages_never_call_ocr(sample_dir: Path, no_ocr):
    doc = convert_file(sample_dir / "digital.pdf")
    assert doc.status == R.OK and doc.stats.ocr_calls == 0
    assert "Revenue grew" in doc.body


def test_scan_pages_without_tesseract_are_flagged_not_failed(sample_dir: Path, no_ocr):
    doc = convert_file(sample_dir / "scan.pdf")
    assert doc.rows[0].kind == R.SKIPPED
    assert doc.status == R.REVIEW
    assert "OCR is unavailable" in doc.body
    assert doc.stats.ocr_calls == 0


def test_ocr_override_gives_ocr_kind(sample_dir: Path, fake_ocr):
    doc = convert_file(sample_dir / "scan.pdf")
    assert doc.rows[0].kind == R.OCR
    assert doc.stats.ocr_calls == 1
    assert "Quarterly sales report 2026" in doc.body


def test_ocr_non_ascii_only_is_not_empty(sample_dir: Path, monkeypatch):
    monkeypatch.setattr(pdf_mod, "OCR_OVERRIDES", {"*": "ъ"})
    doc = convert_file(sample_dir / "scan.pdf")
    assert doc.rows[0].kind in (R.UNREADABLE, R.OCR_SHORT)
    assert doc.status == R.REVIEW
    assert "ъ" in doc.body


def test_short_ocr_result_is_kept_and_flagged(tmp_path: Path, monkeypatch):
    from conftest import image_to_pdf, make_text_image

    monkeypatch.setattr(pdf_mod, "OCR_OVERRIDES", {"*": "Page 7"})
    img = make_text_image(["Page 7"])
    p = image_to_pdf(img, tmp_path / "p7.pdf")
    doc = convert_file(p)
    assert doc.rows[0].kind == R.OCR_SHORT
    assert "Page 7" in doc.body
    assert doc.status == R.REVIEW and 1 in doc.pages_review


def test_rotations_not_tried_for_good_upright_text(tmp_path: Path, fake_ocr, monkeypatch):
    from conftest import image_to_pdf, make_text_image

    img = make_text_image(["Quarterly sales report 2026"])
    p = image_to_pdf(img, tmp_path / "ok.pdf")
    doc = convert_file(p)
    assert doc.stats.ocr_calls == 1
    assert doc.rows[0].kind == R.OCR


def test_rotation_happens_for_gibberish(tmp_path: Path, monkeypatch):
    """Fake recogniser: upright result is upside-down gibberish, only rotated result is readable.
    Clockwise and counter-clockwise turns must both be tried (180 is not enough for a 90° sheet)."""
    from conftest import image_to_pdf, make_text_image
    from local_doc_to_md.ocr import OCR as RealOCR

    img = make_text_image(["Quarterly sales report 2026"])
    p = image_to_pdf(img, tmp_path / "rot.pdf")
    good = "Quarterly sales report 2026\nTotal amount 12500 EUR\nPrepared for example use"
    seen = []

    def fake_recognize(self, image_path, lang=None, psm=3):
        self.calls += 1
        name = str(image_path)
        seen.append(name)
        if "rot" in name:
            return good
        return "esn ajdwexe Jo} peiedaig\nYNA OOSZ) juNowe je}o]"

    from local_doc_to_md import ocr as ocr_mod

    import shutil as _sh

    monkeypatch.setattr(RealOCR, "recognize", fake_recognize)
    monkeypatch.setattr(pdf_mod, "OCR_OVERRIDES", {})
    # an existing executable + language list is all that `available` needs when recognise is faked
    monkeypatch.setattr(ocr_mod, "find_tesseract", lambda settings: _sh.which("python") or "python")
    monkeypatch.setattr(ocr_mod, "_run_langs", lambda exe, settings: (settings.ocr_languages.split("+"), ""))
    doc = convert_file(p)
    assert doc.rows[0].kind == R.OCR
    assert "Quarterly sales report 2026" in doc.body
    assert doc.stats.ocr_calls >= 2
    assert any("_rot" in n for n in seen)


def test_pdftotext_failure_is_reported_and_pymupdf_used(tmp_path: Path, monkeypatch, no_ocr):
    import os
    p = tmp_path / "doc.pdf"
    from conftest import digital_pdf

    digital_pdf(p, ["Enough text to be accepted without OCR at all."])
    breaks = tmp_path / "fake_pdftotext.cmd"
    breaks.write_text("@exit /b 3\n", encoding="ascii")
    import os

    if os.name == "nt":
        monkeypatch.setattr("local_doc_to_md.pdf.find_pdftotext", lambda settings: str(breaks))
    else:
        breaks = tmp_path / "fake_pdftotext"
        breaks.write_text("#!/bin/sh\nexit 3\n")
        breaks.chmod(0o755)
        monkeypatch.setattr("local_doc_to_md.pdf.find_pdftotext", lambda settings: str(breaks))
    doc = convert_file(p)
    assert doc.status == R.OK
    assert any("pdftotext" in n and "3" in n for n in doc.notes), doc.notes
    assert "Enough text to be accepted" in doc.body


def test_pdftotext_page_count_mismatch_falls_back_to_pymupdf(tmp_path: Path, monkeypatch, no_ocr, capsys):
    import os
    import subprocess as sp

    from conftest import digital_pdf

    p = tmp_path / "two.pdf"
    digital_pdf(p, ["First page has enough text for the layer.", "Second page has enough text too."])
    real_run = sp.run

    def fake_run(cmd, *a, **kw):
        # emulate pdftotext that writes only one page for a two-page file
        if cmd and os.path.basename(str(cmd[0])).lower().startswith("fake_pdftotext"):
            outp = cmd[-1]
            with open(outp, "w", encoding="utf-8") as fh:
                fh.write("First page has enough text for the layer.\n\f")
            return sp.CompletedProcess(cmd, 0, b"", b"")
        return real_run(cmd, *a, **kw)

    monkeypatch.setattr("local_doc_to_md.pdf.find_pdftotext", lambda settings: "fake_pdftotext")
    monkeypatch.setattr("local_doc_to_md.pdf.subprocess.run", fake_run)
    doc = convert_file(p)
    assert doc.status == R.OK
    assert "pdftotext returned 1 page(s) for a 2-page file" in " ".join(doc.notes)
    assert "Second page has enough text too." in render_markdown(doc)
