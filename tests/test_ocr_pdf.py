"""Scan, rotation, mixed page, embedded images, OCR accounting. Needs the tesseract binary."""

from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from local_doc_to_md import Settings, convert_file, render_markdown
from local_doc_to_md import result as R

from conftest import IMAGE_LINES, IMAGE_TEXT, image_to_pdf, make_text_image, requires_tesseract


def _norm(s: str) -> str:
    return " ".join(s.split()).lower()


@pytest.mark.ocr
@requires_tesseract
def test_scan_page_ocr_once(sample_dir: Path):
    doc = convert_file(sample_dir / "scan.pdf")
    assert doc.status == R.OK
    assert doc.rows[0].kind == R.OCR
    # One render, one Tesseract call: the embedded full-page image is NOT OCR-ed again.
    assert doc.stats.ocr_calls == 1
    assert "covered by the page OCR" in doc.rows[0].detail
    text = _norm(doc.body)
    assert "quarterly sales report 2026" in text
    assert "total amount 12500 eur" in text
    md = render_markdown(doc)
    assert "OCR (Tesseract" in md and "## Page 1" in md


@pytest.mark.ocr
@requires_tesseract
def test_image_file_ocr(tmp_path: Path):
    make_text_image(IMAGE_LINES).save(tmp_path / "scan.png")
    doc = convert_file(tmp_path / "scan.png")
    assert doc.status == R.OK
    assert doc.stats.ocr_calls == 1
    assert "report 2026" in doc.body.lower()


@pytest.mark.ocr
@requires_tesseract
@pytest.mark.parametrize("angle", [90, -90, 180], ids=["ccw90", "cw90", "upside-down"])
def test_rotated_scan_is_detected(tmp_path: Path, angle: int):
    img = make_text_image(IMAGE_LINES, angle=angle)
    p = tmp_path / f"rot{angle}.png"
    img.save(p)
    doc = convert_file(p)
    assert doc.status == R.OK
    text = _norm(doc.body)
    assert "quarterly sales report 2026" in text, doc.body[:200]
    assert "total amount 12500 eur" in text
    assert doc.stats.ocr_calls >= 1          # one upright attempt; rotations only when it is unusable


@pytest.mark.ocr
@requires_tesseract
def test_rotation_disabled(tmp_path: Path):
    img = make_text_image(IMAGE_LINES, angle=180)
    p = tmp_path / "up.png"
    img.save(p)
    doc = convert_file(p, Settings(try_rotations=False))
    assert doc.stats.ocr_calls == 1
    assert "quarterly sales report 2026" not in _norm(doc.body)


@pytest.mark.ocr
@requires_tesseract
def test_rotated_pdf_scan(tmp_path: Path):
    img = make_text_image(IMAGE_LINES, angle=90)
    p = image_to_pdf(img, tmp_path / "rot.pdf", page_size=(842, 595))
    doc = convert_file(p)
    assert doc.rows[0].kind == R.OCR
    assert "quarterly sales report 2026" in _norm(doc.body)


@pytest.mark.ocr
@requires_tesseract
def test_mixed_page_layer_plus_embedded_image(tmp_path: Path):
    img = make_text_image(["Scanned appendix figure", "Values alpha beta gamma"], size=(1000, 500), margin=(60, 60))
    img.save(tmp_path / "fig.png")
    p = tmp_path / "mixed.pdf"
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((72, 72), "This page has a digital text layer with enough characters to be accepted.", fontsize=11)
    pg.insert_image(pymupdf.Rect(72, 200, 520, 424), filename=str(tmp_path / "fig.png"))
    doc.save(str(p))
    doc.close()
    res = convert_file(p)
    assert res.rows[0].kind == R.LAYER
    assert res.stats.ocr_calls == 1          # only the embedded image, not the whole page
    md = render_markdown(res)
    assert "This page has a digital text layer" in md
    assert "[Image 1 on page 1" in md
    tail = md.split("[Image 1")[1]
    assert "scanned appendix figure" in tail.lower() and "alpha beta gamma" in tail.lower()
    assert res.rows[0].blocks[0].kind == "image-text"


@pytest.mark.ocr
@requires_tesseract
def test_embedded_images_can_be_switched_off(tmp_path: Path):
    img = make_text_image(["Scanned appendix figure", "Values alpha beta gamma"], size=(1000, 500), margin=(60, 60))
    img.save(tmp_path / "fig.png")
    p = tmp_path / "mixed.pdf"
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((72, 72), "This page has a digital text layer with enough characters to be accepted.", fontsize=11)
    pg.insert_image(pymupdf.Rect(72, 200, 520, 424), filename=str(tmp_path / "fig.png"))
    doc.save(str(p))
    doc.close()
    res = convert_file(p, Settings(ocr_embedded_images=False))
    assert res.stats.ocr_calls == 0
    assert "[Image" not in res.body


@pytest.mark.ocr
@requires_tesseract
def test_docx_embedded_image_ocr(tmp_path: Path):
    import docx

    d = docx.Document()
    d.add_paragraph("A paragraph of text.")
    img = make_text_image(["Embedded invoice picture", "Total 99.00 USD"], size=(900, 400), margin=(60, 60))
    img.save(tmp_path / "pic.png")
    d.add_picture(str(tmp_path / "pic.png"))
    p = tmp_path / "pic.docx"
    d.save(str(p))
    res = convert_file(p)
    assert "OCR of 1 embedded image" in res.method
    assert "Embedded image 1" in res.body
    assert "invoice" in res.body.lower()


def test_missing_tesseract_does_not_block_text_documents(sample_dir: Path, monkeypatch):
    """Simulate a machine without Tesseract: text files still convert, scans are flagged."""
    from local_doc_to_md import ocr as ocr_mod

    monkeypatch.setattr(ocr_mod, "find_tesseract", lambda settings: None)
    s = Settings()
    text_doc = convert_file(sample_dir / "digital.pdf", s)
    assert text_doc.status == R.OK
    assert text_doc.stats.ocr_calls == 0

    scan_doc = convert_file(sample_dir / "scan.pdf", s)
    assert scan_doc.rows[0].kind == R.SKIPPED
    assert scan_doc.status == R.REVIEW
    assert "OCR is unavailable" in scan_doc.body
    assert scan_doc.stats.ocr_calls == 0

    img = convert_file(sample_dir / "scan.png", s)
    assert img.status == R.ERROR
    assert "OCR" in img.error


@pytest.mark.ocr
@requires_tesseract
def test_missing_tesseract_language_model_is_a_clean_skip(sample_dir: Path):
    """`rus+eng` requested but only English data installed: page is flagged, not a crash."""
    doc = convert_file(sample_dir / "scan.pdf", Settings(ocr_languages="rus+eng"))
    if "rus" in __import__("local_doc_to_md.ocr", fromlist=["check"]).check(Settings()).languages:
        pytest.skip("Russian language data is installed on this machine")
    assert doc.rows[0].kind == R.SKIPPED
    assert doc.status == R.REVIEW
    assert "language model" in doc.rows[0].detail
