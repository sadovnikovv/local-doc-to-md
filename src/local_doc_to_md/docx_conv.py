"""DOCX: paragraphs, headings, lists, tables (python-docx) and OCR of embedded media images."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import zipfile
from typing import TextIO

from . import result as R
from .config import Settings
from .ocr import OCR, OCRUnavailable, clean_ocr

OCR_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif")


def _escape_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def _table_md(table) -> str:
    rows: list[list[str]] = []
    for row in table.rows:
        cells = []
        for cell in row.cells:
            cells.append(" ".join(x.strip() for x in cell.text.splitlines() if x.strip()))
        rows.append(cells)
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    # Drop duplicate leading rows (merged cells repeat their text).
    if len(rows) > 1 and rows[0] == rows[1]:
        rows.pop(0)
    lines = ["| " + " | ".join(_escape_cell(c) for c in rows[0]) + " |",
             "|" + "|".join([" --- "] * width) + "|"]
    for r in rows[1:]:
        lines.append("| " + " | ".join(_escape_cell(c) for c in r) + " |")
    return "\n".join(lines)


class DocxConverter:
    """Streams DOCX content to Markdown. Collects the document object for the caller."""

    def __init__(self, path: str, settings: Settings, ocr: OCR, out: TextIO):
        self.path = path
        self.settings = settings
        self.ocr = ocr
        self.out = out
        self.result = R.ConvertedDocument()
        self.tmp_dir = tempfile.mkdtemp(prefix="ldm_")
        self.notes: list[str] = []
        self.table_count = 0
        self.image_count = 0

    def close(self) -> None:
        if not self.settings.keep_working_files:
            shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def run(self) -> R.ConvertedDocument:
        import docx
        from docx.oxml.ns import qn
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        d = docx.Document(self.path)
        body = d.element.body
        draw_tag = qn("w:drawing")
        pict_tag = qn("w:pict")
        for child in body.iterchildren():
            tag = child.tag.split("}")[-1]
            if tag == "p":
                p = Paragraph(child, d)
                text = p.text.strip()
                style = (p.style.name if p.style is not None else "") or ""
                has_img = bool(child.findall(".//" + draw_tag)) or bool(child.findall(".//" + pict_tag))
                if text:
                    if style.startswith("Heading") or style.startswith("Заголовок"):
                        m = re.search(r"(\d+)", style)
                        level = min(6, int(m.group(1)) if m else 2)
                        # Inside the Markdown page, headings start below the document title (##).
                        self.out.write("\n" + "#" * min(6, level + 1) + " " + text + "\n")
                    elif style.startswith("List"):
                        self.out.write("- " + text + "\n")
                    else:
                        self.out.write(text + "\n\n")
                if has_img:
                    self.out.write("_[Embedded image - see the OCR section at the end]_\n\n")
            elif tag == "tbl":
                t = Table(child, d)
                md = _table_md(t)
                if md:
                    self.table_count += 1
                    self.out.write("\n" + md + "\n\n")
        self._media()
        return self.result

    def _media(self) -> None:
        try:
            with zipfile.ZipFile(self.path) as z:
                media = sorted(n for n in z.namelist() if n.startswith("word/media/"))
                for i, name in enumerate(media, 1):
                    ext = os.path.splitext(name)[1].lower()
                    if ext not in OCR_IMAGE_EXT:
                        self.notes.append("embedded %s file %s is not an image format Tesseract reads" % (ext or "?", os.path.basename(name)))
                        continue
                    self.image_count += 1
                    if not self.ocr.available:
                        self.out.write("\n_[Embedded image %d (%s): OCR is unavailable]_\n" % (i, os.path.basename(name)))
                        continue
                    img_path = os.path.join(self.tmp_dir, "media_%02d%s" % (i, ext))
                    with open(img_path, "wb") as fh:
                        fh.write(z.read(name))
                    try:
                        text = clean_ocr(self.ocr.recognize(img_path), self.settings.keep_page_numbers).strip()
                    except (OCRUnavailable, OSError) as exc:
                        self.notes.append("image %s: %s" % (os.path.basename(name), exc))
                        continue
                    if not text:
                        self.out.write("\n_[Embedded image %d (%s): no text recognised]_\n" % (i, os.path.basename(name)))
                        continue
                    self.out.write("\n_[Embedded image %d (%s) - OCR, dpi %d. Verify against the original.]_\n\n%s\n"
                                   % (i, os.path.basename(name), self.settings.dpi, text))
        except zipfile.BadZipFile as exc:
            self.notes.append("embedded images could not be listed: %s" % exc)
