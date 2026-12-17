"""Digital PDF, short layer, empty page, DOCX table, HTML, TXT."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from local_doc_to_md import Settings, convert_file, render_markdown
from local_doc_to_md import result as R

from conftest import digital_pdf


def test_digital_pdf_uses_text_layer_without_ocr(sample_dir: Path):
    doc = convert_file(sample_dir / "digital.pdf")
    assert doc.status == R.OK
    assert doc.pages_ocr == []
    assert doc.stats.ocr_calls == 0
    assert doc.rows[0].kind == R.LAYER
    assert "Revenue grew in every region" in doc.body
    md = render_markdown(doc)
    assert md.startswith("# digital.pdf")
    assert "- **method:** text layer: 1 page" in md
    assert "## Page 1" in md


def test_page_numbers_preserved(tmp_path: Path):
    p = digital_pdf(tmp_path / "three.pdf", ["First page text here.", "Second page text here.", "Third page text here."])
    doc = convert_file(p)
    assert [r.number for r in doc.rows] == [1, 2, 3]
    md = render_markdown(doc)
    assert md.index("## Page 1") < md.index("## Page 2") < md.index("## Page 3")
    assert "Second page text here." in md.split("## Page 2")[1]


def test_short_readable_layer_is_text_not_scan(tmp_path: Path):
    p = digital_pdf(tmp_path / "short.pdf", ["Page 1"])
    doc = convert_file(p)
    assert doc.rows[0].kind == R.LAYER
    assert doc.rows[0].chars == 6
    assert doc.stats.ocr_calls == 0
    assert "short layer accepted as text" in doc.rows[0].detail
    assert doc.status == R.OK


def test_short_layer_below_readable_threshold(tmp_path: Path):
    import pymupdf

    p = tmp_path / "tiny.pdf"
    d = pymupdf.open()
    pg = d.new_page()
    pg.insert_text((72, 72), "7", fontsize=11)  # one character: not "text", not a scan
    d.save(str(p))
    d.close()
    doc = convert_file(p, Settings(try_rotations=False))
    if doc.stats.ocr_calls:  # OCR was available and ran
        assert doc.rows[0].kind in (R.EMPTY_PAGE, R.OCR_SHORT, R.REVIEW, R.UNREADABLE)
    else:  # no OCR: flagged
        assert doc.rows[0].kind == R.SKIPPED


def test_empty_page_is_distinct_from_error(sample_dir: Path):
    doc = convert_file(sample_dir / "empty.pdf")
    assert doc.rows[0].kind == R.EMPTY_PAGE
    assert doc.status == R.REVIEW
    assert doc.error == ""
    assert 1 in doc.pages_review
    assert "[Page 1: empty page" in doc.body


def test_docx_table_to_markdown(tmp_path: Path):
    import docx

    d = docx.Document()
    d.add_heading("Sample document", 0)
    d.add_paragraph("Intro paragraph.")
    t = d.add_table(rows=3, cols=3)
    for i, row in enumerate([["Item", "Qty", "Price"], ["Widget", "2", "10.00"], ["A | B", "1", "5.50"]]):
        for j, v in enumerate(row):
            t.cell(i, j).text = v
    p = tmp_path / "table.docx"
    d.save(str(p))
    doc = convert_file(p)
    assert doc.status == R.OK
    assert "1 table(s)" in doc.method
    md = render_markdown(doc)
    assert "| Item | Qty | Price |" in md
    assert "| --- | --- | --- |" in md
    assert "| Widget | 2 | 10.00 |" in md
    assert "A \\| B" in md
    assert "Intro paragraph." in md and "Sample document" in md


def test_html_ignores_scripts_and_extracts_text(tmp_path: Path):
    p = tmp_path / "page.html"
    p.write_text("<html><head><title>T</title><style>p{color:red}</style><script>alert(1)</script></head>"
                 "<body><h1>Heading</h1><p>Hello &amp; welcome</p><ul><li>one</li><li>two</li></ul></body></html>",
                 encoding="utf-8")
    doc = convert_file(p)
    assert doc.status == R.OK
    assert doc.title == "T"
    md = render_markdown(doc)
    assert "# Heading" in md and "Hello & welcome" in md and "- one" in md
    assert "alert" not in md and "color:red" not in md


def test_txt_utf8_and_cp1251(tmp_path: Path):
    a = tmp_path / "a.txt"
    a.write_text("Plain text line.\nSecond.\n", encoding="utf-8")
    assert "Plain text line." in render_markdown(convert_file(a))
    b = tmp_path / "b.txt"
    b.write_bytes("Текст в кодировке windows-1251".encode("cp1251"))
    doc = convert_file(b)
    assert "windows-1251" in doc.method
    assert "Текст в кодировке windows-1251" in doc.body


def test_pdf_text_layer_has_layout_when_pdftotext_available(tmp_path: Path):
    from local_doc_to_md.pdf import find_pdftotext

    if not find_pdftotext(Settings()):
        import pytest

        pytest.skip("pdftotext not installed")
    p = tmp_path / "cols.pdf"
    d = pymupdf.open()
    pg = d.new_page()
    pg.insert_text((72, 72), "Item", fontsize=11)
    pg.insert_text((300, 72), "Amount", fontsize=11)
    pg.insert_text((72, 90), "Widget one", fontsize=11)
    pg.insert_text((300, 90), "1250.00", fontsize=11)
    d.save(str(p))
    d.close()
    doc = convert_file(p)
    assert "Item" in doc.body and "1250.00" in doc.body
    assert "Amount" in doc.body
    # pdftotext -layout keeps both columns; PyMuPDF alone may merge or drop short pieces
    if "pdftotext" in doc.rows[0].source:
        assert any("Item" in line and "Amount" in line for line in doc.body.splitlines())


def test_html_table_becomes_markdown_table(tmp_path: Path):
    p = tmp_path / "t.html"
    p.write_text("<html><body><table><tr><th>Name</th><th>Value</th></tr>"
                 "<tr><td>a</td><td>b|c</td></tr></table></body></html>", encoding="utf-8")
    md = convert_file(p).body
    assert "| Name | Value |" in md
    assert "| --- | --- |" in md
    assert "| a | b\\|c |" in md
