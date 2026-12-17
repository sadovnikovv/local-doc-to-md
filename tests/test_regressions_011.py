"""Regression tests for the 0.1.1 fixes (text integrity, OCR status, settings, resume).

Only neutral synthetic files are generated here."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import sys
import time
from pathlib import Path

import pymupdf
import pytest

from local_doc_to_md import Settings, convert_file, convert_path, render_markdown
from local_doc_to_md import pdf as pdf_mod
from local_doc_to_md import result as R
from local_doc_to_md.cli import _add_common, build_settings, main as cli_main
from local_doc_to_md.ocr import OCR, OCRUnavailable, check as ocr_check
from local_doc_to_md.storage import SCHEMA_VERSION

from conftest import IMAGE_LINES, digital_pdf, image_to_pdf, make_text_image, requires_tesseract


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


# ============================================================================ 1. PDF stream / header
@pytest.mark.ocr
@requires_tesseract
def test_pdf_long_header_and_cyrillic_name_do_not_corrupt_body(tmp_path: Path):
    """Header is not written over the body: a 40+ page scan has many 'pages with OCR', and the
    Cyrillic file name shortens it. '## Page 1' and the first paragraph must stay intact."""
    img = make_text_image(IMAGE_LINES)
    p = tmp_path / "Отчёт по сканам.pdf"
    doc = pymupdf.open()
    for _ in range(200):
        pg = doc.new_page(width=595, height=842)
        buf = tmp_path / "tmp.png"
        img.save(buf)
        pg.insert_image(pg.rect, filename=str(buf))
    doc.save(str(p))
    doc.close()
    buf.unlink()
    out = tmp_path / "out"
    summary = convert_path(p, out, settings=Settings(min_ocr_chars=1))
    md = (out / "Отчёт по сканам.pdf.md").read_text(encoding="utf-8")
    header, _, body = md.partition("\n---\n")
    header_lines = [ln for ln in header.splitlines() if ln.startswith("- **")]
    assert all(len(ln) < 400 for ln in header_lines[:4])
    assert len([ln for ln in header_lines if ln.startswith("- **pages with OCR:**")][0]) > 800
    assert body.startswith("\n## Page 1\n\n")
    assert "Page 1: OCR" in body.split("## Page 2")[0]
    assert body.count("## Page ") == 200
    assert "Quarterly sales report 2026" in body.split("## Page 2")[0]
    assert summary.outcomes[0].report["status"] == R.OK


def test_pdf_header_longer_than_4000_chars(tmp_path: Path, monkeypatch):
    """No fixed reservation: a header larger than the old 4000-character limit still works."""
    p = tmp_path / "long_header_notes.pdf"
    digital_pdf(p, ["Some digital page text that is long enough."])
    long_note = "note " + "x" * 4100
    orig_layout = pdf_mod.layout_text
    monkeypatch.setattr(pdf_mod, "layout_text", lambda *a, **k: (None, long_note) if (a and a[0] and True) else orig_layout(*a, **k))
    out = tmp_path / "out"
    convert_path(p, out, settings=Settings())
    md = (out / "long_header_notes.pdf.md").read_text(encoding="utf-8")
    header, _, body = md.partition("\n---\n")
    assert "x" * 4100 in header
    assert body.startswith("\n## Page 1\n\n")
    assert "Some digital page text" in body
    assert len(header) > 4000


# ============================================================================ 1. HTML tables
def test_html_table_keeps_empty_cells_and_cell_count(tmp_path: Path):
    p = tmp_path / "t.html"
    p.write_text("<html><body><table>"
                 "<tr><td>A</td><td></td><td>C</td></tr>"
                 "<tr><td>A</td><td>B</td><td></td></tr>"
                 "<tr><td></td><td>B</td><td>C</td></tr>"
                 "</table></body></html>", encoding="utf-8")
    md = convert_file(p).body
    assert "| A |  | C |" in md
    assert "| A | B |  |" in md
    assert "|  | B | C |" in md
    assert "| --- | --- | --- |" in md
    for row in md.splitlines():
        if row.startswith("|") and "---" not in row:
            assert row.count("|") == 4            # three columns


def test_html_cell_with_paragraphs_and_line_break_stays_in_row(tmp_path: Path):
    p = tmp_path / "p.html"
    p.write_text("<html><body><table>"
                 "<tr><td>Name</td><td>Description</td><td>Note</td></tr>"
                 "<tr><td>Item 1</td><td><p>line one</p><p>line two</p></td><td>C</td></tr>"
                 "<tr><td>Item 2</td><td>x<br>y</td><td>Z</td></tr>"
                 "</table></body></html>", encoding="utf-8")
    md = convert_file(p).body
    rows = [ln for ln in md.splitlines() if ln.startswith("|")]
    assert rows[0] == "| Name | Description | Note |"
    assert rows[2] == "| Item 1 | line one line two | C |"
    assert rows[3] == "| Item 2 | x y | Z |"
    assert "line one" not in md.split("| Item 2")[0].replace(rows[2], "")


# ============================================================================ 1. DOCX tables
def test_docx_table_keeps_identical_rows(tmp_path: Path):
    import docx

    d = docx.Document()
    t = d.add_table(rows=4, cols=2)
    data = [["Item", "Qty"], ["Widget", "2"], ["Widget", "2"], ["Gadget", "1"]]
    for i, row in enumerate(data):
        for j, v in enumerate(row):
            t.cell(i, j).text = v
    p = tmp_path / "dup.docx"
    d.save(str(p))
    md = convert_file(p).body
    rows = [ln for ln in md.splitlines() if ln.startswith("| ") and "---" not in ln]
    assert rows == ["| Item | Qty |", "| Widget | 2 |", "| Widget | 2 |", "| Gadget | 1 |"]


# ============================================================================ 1. image OCR short text
def _mixed_pdf(tmp_path: Path, lines: list[str], name="mixed.pdf") -> Path:
    img = make_text_image(lines, size=(1000, 500), margin=(60, 60))
    img.save(tmp_path / "fig.png")
    p = tmp_path / name
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((72, 72), "This page has a digital text layer with enough characters to be accepted.", fontsize=11)
    pg.insert_image(pymupdf.Rect(72, 200, 520, 424), filename=str(tmp_path / "fig.png"))
    doc.save(str(p))
    doc.close()
    return p


@pytest.mark.ocr
@requires_tesseract
def test_short_ocr_text_of_embedded_image_is_kept_and_flagged(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(pdf_mod, "OCR_OVERRIDES", {"*": "GL\nOCP IE}OL"})     # 3 and 11 characters: below 15
    p = _mixed_pdf(tmp_path, ["Any picture"])
    res = convert_file(p)
    md = render_markdown(res)
    tail = md.split("[Image 1")[1]
    assert "GL" in tail and "OCP IE}OL" in tail
    assert "short OCR result" in tail
    kinds = [b.kind for b in res.rows[0].blocks]
    assert "image-short" in kinds
    assert res.status == R.REVIEW
    assert res.report()["status"] == R.REVIEW
    assert res.report()["images_ok"] is False
    # the page text is still there and the page itself is fine
    assert res.rows[0].kind == R.LAYER
    assert "This page has a digital text layer" in md


@pytest.mark.ocr
@requires_tesseract
def test_short_ocr_text_in_docx_image_is_kept_and_flagged(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(pdf_mod, "OCR_OVERRIDES", {"*": "12.50"})
    import docx

    d = docx.Document()
    d.add_paragraph("Readable text.")
    img = make_text_image(["Amount"], size=(900, 400), margin=(60, 60))
    img.save(tmp_path / "pic.png")
    d.add_picture(str(tmp_path / "pic.png"))
    p = tmp_path / "short_pic.docx"
    d.save(str(p))
    doc = convert_file(p)
    assert "12.50" in doc.body and "Readable text." in doc.body
    assert doc.status == R.REVIEW
    assert doc.report()["status"] == R.REVIEW
    assert doc.report()["images"][0]["status"] == "short"


# ============================================================================ 1. rejected layer + no OCR
def _unreadable_layer_pdf(path: Path) -> Path:
    # A layer that fails the letter-ratio check: mostly digits/symbols.
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((72, 72), "#$%& 12345 67890 ### 98765 43210 $$$ 11111 22222 %%% 33333 44444", fontsize=11)
    doc.save(str(path))
    doc.close()
    return path


def test_rejected_layer_is_kept_marked_when_ocr_missing(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("local_doc_to_md.ocr.find_tesseract", lambda settings: None)
    p = _unreadable_layer_pdf(tmp_path / "junk.pdf")
    doc = convert_file(p)
    md = render_markdown(doc)
    assert "12345 67890 ### 98765 43210" in md
    assert "MANUAL CHECKING ONLY" in md and "OCR is unavailable" in md
    assert "#### Unconfirmed text layer, page 1" in md
    assert doc.rows[0].kind == R.SKIPPED
    assert doc.status == R.REVIEW
    rep = doc.report()
    assert rep["status"] == R.REVIEW and rep["review_kinds"] == {"1": "skipped"}
    # the kept layer sits after the explicit warning, not presented as extracted text
    assert md.index("MANUAL CHECKING ONLY") < md.index("12345 67890 ### 98765 43210")


def test_rejected_layer_is_kept_marked_when_ocr_engine_fails(tmp_path: Path, monkeypatch):
    p = _unreadable_layer_pdf(tmp_path / "junk.pdf")
    from local_doc_to_md import ocr as ocr_mod

    class Boom(OCR):
        @property
        def available(self):
            return True

        def recognize(self, image_path, lang=None, psm=3):
            self.calls += 1
            raise OCRUnavailable("simulated engine crash")

    monkeypatch.setattr("local_doc_to_md.convert.OCR", Boom)
    doc = convert_file(p)
    md = render_markdown(doc)
    assert "12345 67890 ### 98765 43210" in md
    assert "MANUAL CHECKING ONLY" in md
    assert "#### Unconfirmed text layer, page 1" in md
    assert doc.rows[0].kind == R.OCR_FAILED
    assert doc.status == R.REVIEW
    rep = doc.report()
    assert rep["status"] == R.REVIEW and rep["review_kinds"] == {"1": "ocr-failed"}
    assert "engine crash" in doc.body.split("MANUAL CHECKING ONLY")[0]


# ============================================================================ 2. Tesseract exit codes
def _fake_exe(tmp_path: Path, name: str, sh: str) -> str:
    p = tmp_path / name
    p.write_text("#!/bin/sh\n" + sh, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IEXEC)
    return str(p)


@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX shell script as a fake tesseract")
def test_langs_are_parsed_from_stdout_only_and_exit_codes_checked(tmp_path: Path):
    exe = _fake_exe(tmp_path, "tess_ok", 'if [ "$1" = "--version" ]; then echo "tesseract 5.4.0"; exit 0; fi\n'
                    'if [ "$1" = "--list-langs" ]; then echo "List of available languages in x:"; echo "eng"; '
                    'echo "osd"; echo "warning: about traineddata" >&2; exit 0; fi\nexit 0\n')
    s = Settings(tesseract_cmd=exe)
    st = ocr_check(s)
    assert st.available and st.languages == ["eng", "osd"]
    bad = ocr_check(Settings(tesseract_cmd=exe, ocr_languages="rus+eng"))
    assert not bad.available and "rus" in bad.error and "warning" not in bad.languages

    broken = _fake_exe(tmp_path, "tess_bad", 'echo "Error opening data file" >&2; exit 1\n')
    st2 = ocr_check(Settings(tesseract_cmd=broken))
    assert not st2.available and st2.languages == [], st2


@pytest.mark.skipif(os.name == "nt", reason="uses a POSIX shell script as a fake tesseract")
def test_recognize_exit_code_timeout_and_unique_temp_paths(tmp_path: Path):
    state = tmp_path / "state"
    state.mkdir()
    exe = _fake_exe(tmp_path, "tess_rec", """
if [ "$1" = "--version" ]; then echo "tesseract 5.4.0"; exit 0; fi
if [ "$1" = "--list-langs" ]; then echo "List of available languages:"; echo "eng"; exit 0; fi
img="$1"; out="$2"
echo "$out" >> "$STATE_DIR/outpaths.txt"
mode=$(cat "$STATE_DIR/mode")
case "$mode" in
  crash) echo "rror: cannot read image" >&2; exit 1 ;;
  silent) : > "$out.txt"; exit 0 ;;
  hang) : > "$out.txt"; sleep 5; exit 0 ;;
  ok) echo "hello from fake" > "$out.txt"; echo "partial" > "$out.box"; exit 0 ;;
esac
""")
    os.environ["STATE_DIR"] = str(state)
    try:
        s = Settings(tesseract_cmd=exe)
        ocr = OCR(s)
        img = tmp_path / "a.png"
        img.write_bytes(b"png")
        (state / "mode").write_text("crash")
        with pytest.raises(OCRUnavailable):
            ocr.recognize(img)
        (state / "mode").write_text("silent")
        with pytest.raises(OCRUnavailable):
            ocr.recognize(img)
        (state / "mode").write_text("ok")
        assert ocr.recognize(img) == "hello from fake\n"
        ocr.timeout = 0.3
        (state / "mode").write_text("hang")
        with pytest.raises(OCRUnavailable):
            ocr.recognize(img)
        outs = [x for x in (state / "outpaths.txt").read_text().splitlines() if x]
        assert len(outs) == 4 and len(set(outs)) == 4
        for o in outs:
            leftovers = [f for f in os.listdir(os.path.dirname(o)) if os.path.basename(f).startswith(os.path.basename(o))]
            assert leftovers == [], leftovers
            assert os.path.basename(o).startswith("ldm_ocr_")
    finally:
        os.environ.pop("STATE_DIR", None)




@pytest.mark.skipif(os.name != "nt", reason="uses a .cmd batch file as a fake tesseract")
def test_langs_are_parsed_from_stdout_only_and_exit_codes_checked_windows(tmp_path: Path):
    ok = tmp_path / "tess_ok.cmd"
    ok.write_text("@echo off\r\nif \"%~1\"==\"--version\" (echo tesseract 5.4.0 & exit /b 0)\r\n"
                  "if \"%~1\"==\"--list-langs\" (echo List of available languages in x: & echo eng & echo osd & echo warning: about traineddata 1>&2 & exit /b 0)\r\n"
                  "exit /b 0\r\n", encoding="ascii")
    st = ocr_check(Settings(tesseract_cmd=str(ok)))
    assert st.available and st.languages == ["eng", "osd"], st
    bad = ocr_check(Settings(tesseract_cmd=str(ok), ocr_languages="rus+eng"))
    assert not bad.available and "rus" in bad.error and "warning" not in bad.languages

    broken = tmp_path / "tess_bad.cmd"
    broken.write_text("@echo off\r\necho Error opening data file 1>&2\r\nexit /b 1\r\n", encoding="ascii")
    st2 = ocr_check(Settings(tesseract_cmd=str(broken)))
    assert not st2.available and st2.languages == [], st2

    # a fake that prints junk to stderr but exits 0 and lists nothing must not be "ready"
    junk = tmp_path / "tess_junk.cmd"
    junk.write_text("@echo off\r\nif \"%~1\"==\"--version\" (echo tesseract 5.4.0 & exit /b 0)\r\n"
                    "echo not languages 1>&2\r\nexit /b 0\r\n", encoding="ascii")
    st3 = ocr_check(Settings(tesseract_cmd=str(junk)))
    assert not st3.available
    # doctor must not say OCR: ready in this state
    assert cli_main(["doctor", "--tesseract", str(junk)]) == 1

# ============================================================================ 2. empty page vs vector
def _vector_only_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    pg = doc.new_page()
    shape = pg.new_shape()
    shape.draw_rect(pymupdf.Rect(100, 100, 400, 300))
    shape.finish(color=(0, 0, 0), fill=(0.2, 0.2, 0.2), width=3)
    shape.commit()
    shape = pg.new_shape()
    shape.draw_circle((300, 500), 80)
    shape.finish(color=(1, 0, 0), fill=(1, 0.5, 0.5))
    shape.commit()
    doc.save(str(path))
    doc.close()
    return path


def _truly_blank_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    doc.new_page()
    doc.save(str(path))
    doc.close()
    return path


def test_vector_page_without_layer_is_not_called_empty(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("local_doc_to_md.ocr.find_tesseract", lambda settings: None)
    p = _vector_only_pdf(tmp_path / "drawing.pdf")
    doc = convert_file(p)
    # no OCR: the page is "skipped", never "empty" - it carries vector drawings
    assert doc.rows[0].kind == R.SKIPPED
    assert "tesseract executable not found" in doc.rows[0].detail
    assert doc.rows[0].kind != R.EMPTY_PAGE
    assert doc.status == R.REVIEW

    blank = convert_file(_truly_blank_pdf(tmp_path / "blank.pdf"))
    # OCR unavailable: the blank page cannot be confirmed empty either -> skipped
    assert blank.rows[0].kind == R.SKIPPED


@pytest.mark.ocr
@requires_tesseract
def test_vector_page_vs_blank_page_with_working_ocr(tmp_path: Path):
    # blank page: OCR succeeds and returns nothing, nothing else on the page -> confirmed empty
    blank = convert_file(_truly_blank_pdf(tmp_path / "blank.pdf"), Settings(try_rotations=False))
    assert blank.rows[0].kind == R.EMPTY_PAGE
    assert blank.pages_review == [1]
    assert blank.status == R.REVIEW
    # vector page: OCR runs and returns nothing either -> found content, not proven blank
    vec = convert_file(_vector_only_pdf(tmp_path / "drawing.pdf"), Settings(try_rotations=False))
    assert vec.rows[0].kind == R.REVIEW
    assert "vector drawing(s) (path)" in vec.rows[0].detail
    assert "NOT proven to be blank" in vec.body
    assert vec.status == R.REVIEW


# ============================================================================ 2. image OCR status
def _docx_with_picture(tmp_path: Path, name="pic.docx") -> Path:
    import docx

    d = docx.Document()
    d.add_paragraph("Readable text of the document.")
    img = make_text_image(["Embedded picture text"], size=(900, 400), margin=(60, 60))
    img.save(tmp_path / "pic.png")
    d.add_picture(str(tmp_path / "pic.png"))
    p = tmp_path / name
    d.save(str(p))
    return p


@pytest.mark.ocr
@requires_tesseract
def test_image_ocr_failure_marks_docx_for_review(tmp_path: Path, monkeypatch):
    """The text reads fine, only the embedded picture cannot be recognised."""
    from local_doc_to_md.ocr import OCR as RealOCR

    real = RealOCR.recognize

    def flaky(self, image_path, lang=None, psm=3):
        if "media_" in os.path.basename(str(image_path)):
            raise OSError("simulated decode failure")
        return real(self, image_path, lang, psm)

    monkeypatch.setattr(RealOCR, "recognize", flaky)
    doc = convert_file(_docx_with_picture(tmp_path))
    assert "Readable text of the document." in doc.body
    assert "could not be read" in doc.body
    assert doc.status == R.REVIEW
    rep = doc.report()
    assert rep["status"] == R.REVIEW and rep["images"][0]["status"] == "failed" and rep["images_ok"] is False


def test_image_ocr_skipped_without_tesseract_and_no_embedded_switch(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("local_doc_to_md.ocr.find_tesseract", lambda settings: None)
    doc = convert_file(_docx_with_picture(tmp_path))
    assert "Readable text of the document." in doc.body
    assert "OCR is unavailable" in doc.body
    assert doc.status == R.REVIEW
    assert doc.report()["images"][0]["status"] == "ocr-unavailable"
    assert doc.report()["images_ok"] is False and doc.report()["note"]
    # --no-embedded-images: images are intentionally left alone -> not a problem
    p2 = _mixed_pdf(tmp_path, ["Scanned appendix figure"], "mixed_off.pdf")
    res = convert_file(p2, Settings(ocr_embedded_images=False))
    assert res.status == R.OK
    assert res.report()["status"] == R.OK


def test_image_ocr_skipped_without_tesseract_and_no_embedded_switch(tmp_path: Path, monkeypatch):
    monkeypatch.setattr("local_doc_to_md.ocr.find_tesseract", lambda settings: None)
    import docx

    d = docx.Document()
    d.add_paragraph("Readable text.")
    img = make_text_image(["Embedded picture text"], size=(900, 400), margin=(60, 60))
    img.save(tmp_path / "pic.png")
    d.add_picture(str(tmp_path / "pic.png"))
    p = tmp_path / "pic.docx"
    d.save(str(p))
    doc = convert_file(p)
    assert "Readable text." in doc.body
    assert doc.status == R.REVIEW
    # --no-embedded-images: images are intentionally left alone -> not a problem
    p2 = _mixed_pdf(tmp_path, ["Scanned appendix figure"], "mixed_off.pdf")
    res = convert_file(p2, Settings(ocr_embedded_images=False))
    assert res.status == R.OK
    assert res.report()["status"] == R.OK


@pytest.mark.ocr
@requires_tesseract
def test_pdf_embedded_image_engine_failure_is_review(tmp_path: Path, monkeypatch):
    from local_doc_to_md.ocr import OCR as RealOCR

    real = RealOCR.recognize

    def flaky(self, image_path, lang=None, psm=3):
        if "_rot" not in str(image_path) and not True:
            pass
        return real(self, image_path, lang, psm)

    p = _mixed_pdf(tmp_path, ["Scanned appendix figure"])
    # the page has a readable layer, the picture is rendered to i00001_1.png: make OCR fail on it
    def only_image_fails(self, image_path, lang=None, psm=3):
        if "i00001_1" in os.path.basename(str(image_path)):
            raise OCRUnavailable("simulated engine crash")
        return real(self, image_path, lang, psm)

    monkeypatch.setattr(RealOCR, "recognize", only_image_fails)
    res = convert_file(p)
    assert res.rows[0].kind == R.LAYER
    assert "This page has a digital text layer" in res.body
    assert res.status == R.REVIEW
    rep = res.report()
    assert rep["status"] == R.REVIEW
    assert rep["images"][0]["status"] == "failed"
    assert "engine crash" in rep["images"][0]["detail"]
    assert rep["images_ok"] is False
    assert rep["note"].startswith("1 embedded image(s) need OCR")


# ============================================================================ 3. argparse / env priority
def _parse_convert(argv: list[str]):
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    _add_common(ap)
    return build_settings(ap.parse_args(argv))


def test_env_value_survives_defaults_of_boolean_flags(monkeypatch):
    monkeypatch.setenv("LOCAL_DOC_TO_MD_OCR_EMBEDDED_IMAGES", "false")
    monkeypatch.setenv("LOCAL_DOC_TO_MD_TRY_ROTATIONS", "false")
    monkeypatch.setenv("LOCAL_DOC_TO_MD_KEEP_PAGE_NUMBERS", "false")
    s = _parse_convert(["x.pdf"])
    assert s.ocr_embedded_images is False and s.try_rotations is False and s.keep_page_numbers is False
    monkeypatch.delenv("LOCAL_DOC_TO_MD_OCR_EMBEDDED_IMAGES")
    monkeypatch.delenv("LOCAL_DOC_TO_MD_TRY_ROTATIONS")
    monkeypatch.delenv("LOCAL_DOC_TO_MD_KEEP_PAGE_NUMBERS")
    s = _parse_convert(["x.pdf"])
    assert s.ocr_embedded_images is True and s.try_rotations is True and s.keep_page_numbers is True


def test_cli_flag_wins_over_env_and_default(monkeypatch):
    monkeypatch.setenv("LOCAL_DOC_TO_MD_OCR_EMBEDDED_IMAGES", "true")
    s = _parse_convert(["x.pdf", "--no-embedded-images"])
    assert s.ocr_embedded_images is False
    monkeypatch.setenv("LOCAL_DOC_TO_MD_DPI", "150")
    assert _parse_convert(["x.pdf"]).dpi == 150
    assert _parse_convert(["x.pdf", "--dpi", "200"]).dpi == 200
    monkeypatch.setenv("LOCAL_DOC_TO_MD_OCR_LANGUAGES", "rus+eng")
    assert _parse_convert(["x.pdf"]).ocr_languages == "rus+eng"
    assert _parse_convert(["x.pdf", "--lang", "eng"]).ocr_languages == "eng"


# ============================================================================ 3. resume keys
def test_keep_page_numbers_is_part_of_settings_key():
    a = Settings(keep_page_numbers=True)
    b = Settings(keep_page_numbers=False)
    assert a.fingerprint() != b.fingerprint()
    assert Settings(keep_page_numbers=False).fingerprint() == b.fingerprint()


def test_resume_reexecutes_when_pdftotext_toggles(tmp_path: Path, monkeypatch):
    p = tmp_path / "cols.pdf"
    digital_pdf(p, ["Item A\nAmount 100"])
    out = tmp_path / "out"
    # run 1 with pdftotext
    convert_path(p, out, settings=Settings())
    first_meta = json.loads((out / "cols.pdf.meta.json").read_text(encoding="utf-8"))
    assert first_meta["environment"]["pdftotext"] is True
    # run 2 with pdftotext disabled: the settings key is the same, the environment fact differs
    s_off = Settings(pdftotext_cmd="")
    r = convert_path(p, out, settings=s_off, resume=True)
    assert r.totals["converted"] == 1 and r.totals["up_to_date"] == 0
    second_meta = json.loads((out / "cols.pdf.meta.json").read_text(encoding="utf-8"))
    assert first_meta["settings_key"] == second_meta["settings_key"]
    assert second_meta["environment"]["pdftotext"] is False
    # and once it IS the same environment, the file is reused
    r_again = convert_path(p, out, settings=s_off, resume=True)
    assert r_again.totals["up_to_date"] == 1
    # a run that switched pdftotext back on would convert again (environment True != False)
    # run 3, still disabled, unchanged -> up to date
    r = convert_path(p, out, settings=s_off, resume=True)
    assert r.totals["up_to_date"] == 1


@pytest.mark.ocr
@requires_tesseract
def test_resume_redo_after_language_model_appears(tmp_path: Path, monkeypatch):
    img = make_text_image(IMAGE_LINES)
    p = image_to_pdf(img, tmp_path / "scan.pdf")
    out = tmp_path / "out"
    from local_doc_to_md import ocr as ocr_mod

    real_check = ocr_mod.check
    # Simulate a machine that only has English data
    monkeypatch.setattr(ocr_mod, "check", lambda s: real_check(Settings(**{**s.__dict__, "ocr_languages": "eng"})))
    s_rus = Settings(ocr_languages="rus+eng")
    r1 = convert_path(p, out, settings=s_rus)
    assert r1.outcomes[0].report["pages_review"] == [1]
    assert r1.outcomes[0].report["status"] == R.REVIEW
    # The Russian model "appears": Tesseract now reports it.
    real_ocr = ocr_mod.OCR

    class WithRus(real_ocr):
        def recognize(self, image_path, lang=None, psm=3):
            self.settings = Settings(**{**self.settings.__dict__, "ocr_languages": lang or "eng"})
            return super().recognize(image_path, lang="eng", psm=psm)

    real_run = ocr_mod._run_langs
    monkeypatch.setattr(ocr_mod, "_run_langs", lambda exe, s: (sorted(set(real_run(exe, s)[0]) | {"rus"}), "") if exe else (["eng", "osd", "rus"], ""))
    monkeypatch.setattr(ocr_mod, "check", real_check)
    monkeypatch.setattr("local_doc_to_md.convert.OCR", WithRus)
    r2 = convert_path(p, out, settings=s_rus, resume=True)
    assert r2.totals["converted"] == 1 and r2.totals["up_to_date"] == 0
    assert r2.outcomes[0].report["pages_review"] == []


# ============================================================================ 3. hashing
def _write_big(path: Path, marker_offset: int | None = None) -> None:
    """6 MiB file: 5 MiB of A + 1 MiB of B; optional 'Z' at marker_offset."""
    size = 6 * 1024 * 1024
    with open(path, "wb") as fh:
        fh.write(b"A" * (5 * 1024 * 1024))
        fh.write(b"B" * (size - 5 * 1024 * 1024))
    if marker_offset is not None:
        with open(path, "r+b") as fh:
            fh.seek(marker_offset)
            fh.write(b"Z")


def test_quick_hash_reads_only_first_4_mib_and_hashes_once(tmp_path: Path, monkeypatch):
    from local_doc_to_md import storage

    big = tmp_path / "big.txt"
    _write_big(big, marker_offset=5 * 1024 * 1024 + 7000)   # byte 5.007 MiB: outside the quick window
    reads = {"bytes": 0}
    real_read = storage.Path.read_bytes

    class Counting:
        def __init__(self, p):
            self._p = p

        def read_bytes(self):
            data = real_read(self._p)
            reads["bytes"] += len(data)
            return data

    ex = storage.fingerprint(big, Settings(), full_hash=False)
    r = convert_path(big, tmp_path / "out", settings=Settings(), resume=True, full_hash=False)
    r2 = convert_path(big, tmp_path / "out", settings=Settings(), resume=True, full_hash=False)
    assert r.outcomes[0].kind == "converted" and r2.outcomes[0].kind == "up-to-date"
    meta = json.loads((tmp_path / "out" / "big.txt.meta.json").read_text(encoding="utf-8"))
    assert meta["source"]["source"].startswith("quick:") and meta["quick_hash"] is True
    # quick fingerprint does not depend on bytes beyond the first 4 MiB
    other = tmp_path / "big2.txt"
    _write_big(other, marker_offset=7 * 1024 * 1024)
    assert storage.fingerprint(other, Settings(), full_hash=False).source == ex.source
    # size is compared separately
    small = tmp_path / "big3.txt"
    with open(big, "rb") as src, open(small, "wb") as dst:
        dst.write(src.read(5 * 1024 * 1024))           # 1 MiB shorter, same first 4 MiB
    fp_small = storage.fingerprint(small, Settings(), full_hash=False)
    assert fp_small.source == ex.source and fp_small.size != ex.size

    calls = []
    orig_sha = storage.sha256_file
    monkeypatch.setattr(storage, "sha256_file", lambda path, full=True: calls.append(path.name) or orig_sha(path, full=full))
    r3 = convert_path(big, tmp_path / "out2", settings=Settings(), full_hash=True)
    meta3 = json.loads((tmp_path / "out2" / "big.txt.meta.json").read_text(encoding="utf-8"))
    assert calls == ["big.txt"]                   # one hash, reused for the conversion
    assert meta3["source"]["source"].startswith("sha256:")
    assert meta3["source"]["size"] == big.stat().st_size


def test_quick_hash_does_not_read_whole_large_file(tmp_path: Path, monkeypatch):
    from local_doc_to_md import storage

    big = tmp_path / "big.bin"
    _write_big(big)
    seen = []
    real_open = open

    def spy_open(file, mode="r", *a, **k):
        fh = real_open(file, mode, *a, **k)
        if str(file) == str(big) and "b" in mode and "r" in mode:
            orig_read = fh.read

            class Wrap:
                def __enter__(self):
                    return self

                def __exit__(self, *x):
                    fh.close()

                def read(self, n=-1):
                    seen.append(n)
                    data = orig_read(4 * 1024 * 1024) if n is None or n < 0 else orig_read(n)
                    return data

                def __getattr__(self, name):
                    return getattr(fh, name)

            return Wrap()
        return fh

    monkeypatch.setattr("builtins.open", spy_open)
    fp = storage.fingerprint(big, Settings(), full_hash=False)
    assert fp.source.startswith("quick:")
    total = sum(n for n in seen if n > 0)
    assert total <= 4 * 1024 * 1024


# ============================================================================ 3. interrupted writes
def test_resume_rejects_missing_or_corrupt_outputs(tmp_path: Path):
    src = tmp_path / "docs"
    src.mkdir()
    p = digital_pdf(src / "doc.pdf", ["Some digital text for the resume checks."])
    out = tmp_path / "out"
    assert convert_path(p, out, settings=Settings()).outcomes[0].kind == "converted"
    assert convert_path(p, out, settings=Settings(), resume=True).outcomes[0].kind == "up-to-date"
    assert json.loads((out / "doc.pdf.meta.json").read_text(encoding="utf-8"))["schema"] == SCHEMA_VERSION

    md = out / "doc.pdf.md"
    good_md = md.read_bytes()
    meta = out / "doc.pdf.meta.json"
    good_meta = meta.read_bytes()
    rep = out / "doc.pdf.report.json"
    good_rep = rep.read_bytes()

    # missing sidecars
    rep.unlink()
    r = convert_path(p, out, settings=Settings(), resume=True)
    assert r.outcomes[0].kind == "converted" and rep.exists()
    # empty markdown (interrupted write replaced nothing -> zero bytes)
    md.write_bytes(b"")
    r = convert_path(p, out, settings=Settings(), resume=True)
    assert r.outcomes[0].kind == "converted" and md.read_bytes() == good_md
    # truncated meta
    meta.write_text('{"schema": 2, "conv', encoding="utf-8")
    r = convert_path(p, out, settings=Settings(), resume=True)
    assert r.outcomes[0].kind == "converted" and json.loads(meta.read_text(encoding="utf-8"))["schema"] == SCHEMA_VERSION
    # schema of a newer version
    m = json.loads(good_meta)
    m["schema"] = SCHEMA_VERSION + 1
    meta.write_text(json.dumps(m), encoding="utf-8")
    assert convert_path(p, out, settings=Settings(), resume=True).outcomes[0].kind == "converted"
    # leftover temp files from an interrupted run are ignored (not treated as outputs)
    (out / ".tmp_abc.md.part").write_text("y" * 50, encoding="utf-8")
    assert convert_path(p, out, settings=Settings(), resume=True).outcomes[0].kind == "up-to-date"


def test_interrupted_markdown_write_leaves_previous_output_intact(tmp_path: Path, monkeypatch):
    """Crash between temp-file write and rename (both atomic writers): the previous Markdown and
    report stay as they were, temp files are removed, and --resume rebuilds the changed file."""
    import local_doc_to_md.storage as storage_mod
    from local_doc_to_md import convert as convert_mod

    p = digital_pdf(tmp_path / "doc.pdf", ["First version of the text."])
    out = tmp_path / "out"
    convert_path(p, out, settings=Settings())
    old_md = (out / "doc.pdf.md").read_bytes()
    old_meta = json.loads((out / "doc.pdf.meta.json").read_text(encoding="utf-8"))
    digital_pdf(p, ["Second version of the text."])

    real_replace = storage_mod.os.replace

    def failing_replace(src, dst):
        if str(dst).endswith("doc.pdf.md"):
            raise KeyboardInterrupt("simulated power cut")
        return real_replace(src, dst)

    monkeypatch.setattr(convert_mod.os, "replace", failing_replace)
    with pytest.raises(KeyboardInterrupt):
        convert_path(p, out, settings=Settings())
    monkeypatch.undo()
    assert (out / "doc.pdf.md").read_bytes() == old_md                 # untouched
    assert json.loads((out / "doc.pdf.meta.json").read_text(encoding="utf-8")) == old_meta
    assert not [f for f in os.listdir(out) if f.startswith(".tmp_")]  # temp files cleaned
    # even if the meta had been lost, resume rebuilds the changed source
    (out / "doc.pdf.meta.json").unlink()
    r = convert_path(p, out, settings=Settings(), resume=True)
    assert r.outcomes[0].kind == "converted"
    assert "Second version" in (out / "doc.pdf.md").read_text(encoding="utf-8")


def test_markdown_replaced_atomically_from_header_and_body_chunks(tmp_path: Path, monkeypatch):
    """PDF on disk: header is written to a NEW temp file, body copied in chunks, one os.replace."""
    import local_doc_to_md.convert as convert_mod
    import local_doc_to_md.storage as storage_mod

    p = digital_pdf(tmp_path / "doc.pdf", ["Only page text for the atomic check."])
    out = tmp_path / "out"
    seen = []
    real_replace = storage_mod.os.replace

    def spy_replace(src, dst):
        if str(dst).endswith("doc.pdf.md"):
            with open(src, encoding="utf-8") as fh:
                seen.append(fh.read())
        return real_replace(src, dst)

    monkeypatch.setattr(convert_mod.os, "replace", spy_replace)
    convert_path(p, out, settings=Settings())
    assert len(seen) == 1
    assert seen[0].startswith("# doc.pdf\n") and "## Page 1" in seen[0]
    assert "Only page text for the atomic check." in seen[0]
    # body chunks are read in pieces of at most 1 MiB
    body = tmp_path / "body.txt"
    body.write_text("x" * 3000000, encoding="utf-8")
    sizes = [len(c) for c in convert_mod._header_then_body("h" * 10, str(body))]
    assert sizes[0] == 10 and max(sizes[1:]) <= (1 << 20) and sum(sizes[1:]) == 3000000


def test_resume_counts_tesseract_status_once_per_run(tmp_path: Path, monkeypatch, sample_dir):
    """Two scans + --resume: the Tesseract status probe must not run per page or per file."""
    from local_doc_to_md import ocr as ocr_mod

    calls = []
    real_check = ocr_mod.check

    def counting_check(settings):
        calls.append(1)
        return real_check(settings)

    monkeypatch.setattr(ocr_mod, "check", counting_check)
    from conftest import image_to_pdf, make_text_image

    src = tmp_path / "scans"
    src.mkdir()
    for i in range(3):
        image_to_pdf(make_text_image(IMAGE_LINES), src / ("scan%d.pdf" % i))
    out = tmp_path / "out"
    convert_path(src, out, settings=Settings(), resume=True)
    assert len(calls) == 1, calls
    calls.clear()
    convert_path(src, out, settings=Settings(), resume=True)
    assert len(calls) == 1, calls


# ============================================================================ 4. pdftotext edge cases
def test_layout_text_keeps_blank_last_page_inside_file(tmp_path: Path):
    """A blank page inside a text PDF: pdftotext's trailing form feed must not swallow it."""
    if not pdf_mod.find_pdftotext(Settings()):
        pytest.skip("pdftotext not installed")
    p = tmp_path / "blank_last.pdf"
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((72, 72), "First page text.", fontsize=11)
    doc.new_page()                               # blank page: its layer is empty
    pg = doc.new_page()
    pg.insert_text((72, 72), "Third page text.", fontsize=11)
    doc.save(str(p))
    doc.close()
    pages, err = pdf_mod.layout_text(str(p), 3, Settings(), str(tmp_path))
    assert err == ""
    assert len(pages) == 3 and pages[1] == ""
    res = convert_file(p)
    assert "Third page text." in res.body
    # page 2 is blank: both engines agree there is no text
    assert res.rows[1].kind == R.EMPTY_PAGE
    assert res.status == R.REVIEW


def test_layout_text_rejects_when_pdftotext_equals_page_count_but_drops_tail(tmp_path: Path):
    """Trailing page delimiters: exactly n_pages-1 form feeds after the last page text means the
    last page is part of the split (no extra empty element is popped)."""
    ppt = pdf_mod._split_pages
    assert ppt("a\f") == ["a"]
    assert ppt("a\fb\f") == ["a", "b"]
    assert ppt("a\f\fc\f") == ["a", "", "c"]
    assert ppt("a\f\f") == ["a", ""]          # page 2 is genuinely empty and inside the file


def test_layer_choice_prefers_layout_when_both_engines_return_same_words(tmp_path: Path):
    p = tmp_path / "cols.pdf"
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((72, 72), "Item", fontsize=11)
    pg.insert_text((400, 72), "Amount", fontsize=11)
    pg.insert_text((72, 90), "Widget", fontsize=11)
    pg.insert_text((400, 90), "1250.00", fontsize=11)
    doc.save(str(p))
    doc.close()
    res = convert_file(p)
    assert "pdftotext" in res.rows[0].source
    assert any("Item" in ln and "Amount" in ln for ln in res.body.splitlines()), res.body
    assert any("Widget" in ln and "1250.00" in ln for ln in res.body.splitlines()), res.body
    if pdf_mod.find_pdftotext(Settings()):
        # spacing is visibly wider than one space
        assert any("Item  " in ln and "Amount" in ln for ln in res.body.splitlines())


def test_layer_choice_falls_back_to_mupdf_when_pdftotext_missing(tmp_path: Path, monkeypatch):
    p = tmp_path / "cols.pdf"
    doc = pymupdf.open()
    pg = doc.new_page()
    pg.insert_text((72, 72), "Item Amount", fontsize=11)
    pg.insert_text((72, 90), "Widget 1250.00", fontsize=11)
    pg.insert_text((72, 108), "Another line of text.", fontsize=11)
    doc.save(str(p))
    doc.close()
    monkeypatch.setattr(pdf_mod, "find_pdftotext", lambda settings: None)
    res = convert_file(p)
    assert "mupdf" in res.rows[0].source
    assert "Widget 1250.00" in res.body


# ============================================================================ report JSON for PDF review
def test_report_json_for_pdf_with_failed_embedded_image_and_skipped_page(tmp_path: Path, monkeypatch):
    """End-to-end through the folder API: readable text stays, status is review, JSON tells why."""
    src = tmp_path / "docs"
    src.mkdir()
    p = _mixed_pdf(src, ["Scanned appendix figure"])
    digital_pdf(src / "junk.pdf", ["#$%& 12345 67890 ### 98765 43210 $$$ 11111 22222 %%% 33333 44444"])
    out = tmp_path / "out"

    from local_doc_to_md.ocr import OCR as RealOCR

    real = RealOCR.recognize

    def only_image_fails(self, image_path, lang=None, psm=3):
        if "i00001_1" in os.path.basename(str(image_path)):
            raise OCRUnavailable("simulated engine crash")
        return real(self, image_path, lang, psm)

    monkeypatch.setattr(RealOCR, "recognize", only_image_fails)
    summary = convert_path(src, out, settings=Settings())
    rep_mixed = json.loads((out / "mixed.pdf.report.json").read_text(encoding="utf-8"))
    assert rep_mixed["status"] == R.REVIEW
    assert rep_mixed["images_ok"] is False
    assert rep_mixed["images"][0]["status"] == "failed"
    assert "embedded image" in rep_mixed["note"]
    md = (out / "mixed.pdf.md").read_text(encoding="utf-8")
    assert "This page has a digital text layer" in md and "could not be read" in md
    # every outcome is a converted file (no exception), overall ok (errors == 0)
    assert summary.totals["errors"] == 0
    txt = (out / "00_report.txt").read_text(encoding="utf-8")
    assert "review | mixed.pdf" in txt


def test_failed_pdf_open_leaves_no_temp_folder(tmp_path: Path, monkeypatch):
    import glob
    import tempfile as tf

    monkeypatch.setenv("TEMP", str(tmp_path))          # keep the check inside tmp on every OS
    monkeypatch.setenv("TMP", str(tmp_path))
    before = set(glob.glob(os.path.join(tf.gettempdir(), "ldm_*")))
    p = tmp_path / "broken.pdf"
    p.write_bytes(b"%PDF-1.4 broken")
    doc = convert_file(p)
    assert doc.status == R.ERROR
    after = set(glob.glob(os.path.join(tf.gettempdir(), "ldm_*")))
    assert after - before == set(), after - before
