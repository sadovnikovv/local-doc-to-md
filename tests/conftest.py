"""Shared fixtures: small synthetic PDFs/images/DOCX built on the fly. No real documents."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pymupdf
import pytest

FONT_SIZE = 34
PAGE_W, PAGE_H = 1240, 1754          # pixels of a 150-dpi A4 render


def tesseract_available() -> bool:
    from local_doc_to_md.ocr import check

    return check(__import__("local_doc_to_md.config", fromlist=["Settings"]).Settings()).available


requires_tesseract = pytest.mark.skipif(not tesseract_available(), reason="tesseract binary not installed")


def _font():
    from PIL import ImageFont

    for name in ("arial.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "segoeui.ttf"):
        for folder in (os.path.join(os.environ.get("WINDIR", ""), "Fonts"), "/usr/share/fonts/truetype/dejavu",
                       "/usr/share/fonts/truetype/liberation", "/Library/Fonts"):
            p = os.path.join(folder, name)
            if os.path.isfile(p):
                return ImageFont.truetype(p, FONT_SIZE)
    return ImageFont.load_default()


def make_text_image(lines: list[str], size=(PAGE_W, PAGE_H), angle: int = 0, margin=(100, 100)):
    """White image with black English text; optional counter-clockwise rotation."""
    from PIL import Image, ImageDraw

    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    font = _font()
    for i, line in enumerate(lines):
        d.text((margin[0], margin[1] + i * 70), line, fill="black", font=font)
    if angle:
        im = im.rotate(angle, expand=True, fillcolor="white")
    return im


def image_to_pdf(img, path: Path, page_size=(595, 842)) -> Path:
    import io as _io

    buf = _io.BytesIO()
    img.save(buf, format="PNG")
    doc = pymupdf.open()
    pg = doc.new_page(width=page_size[0], height=page_size[1])
    pg.insert_image(pg.rect, stream=buf.getvalue())
    doc.save(str(path))
    doc.close()
    return path


def digital_pdf(path: Path, pages_text: list[str]) -> Path:
    doc = pymupdf.open()
    for text in pages_text:
        pg = doc.new_page()
        if text:
            pg.insert_text((72, 72), text, fontsize=11)
    doc.save(str(path))
    doc.close()
    return path


IMAGE_LINES = [
    "Quarterly sales report 2026",
    "Total amount 12500 EUR",
    "Prepared for example use",
]
IMAGE_TEXT = ("Quarterly sales report 2026", "Total amount 12500 EUR", "Prepared for example use")


@pytest.fixture
def sample_dir(tmp_path: Path) -> Path:
    d = tmp_path / "samples"
    d.mkdir()
    img = make_text_image(IMAGE_LINES)
    img.save(d / "scan.png")
    image_to_pdf(img, d / "scan.pdf")
    digital_pdf(d / "digital.pdf", ["Quarterly report 2026\nRevenue grew in every region.\nTotal 1250.00 EUR"])
    digital_pdf(d / "empty.pdf", [""])
    return d
