"""--resume behaviour, atomic output, input immutability, CLI."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from local_doc_to_md import Settings, convert_path
from local_doc_to_md.cli import main as cli_main

from conftest import digital_pdf, requires_tesseract


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _run(src: Path, out: Path, **kw):
    return convert_path(src, out, settings=kw.pop("settings", Settings(try_rotations=False)), **kw)


def test_folder_run_writes_markdown_reports_and_clean_temp_files(sample_dir: Path, tmp_path: Path):
    out = tmp_path / "out"
    (sample_dir / "notes.txt").write_text("Plain text.\n", encoding="utf-8")
    before = {p.name: (_sha(p), p.stat().st_mtime_ns) for p in sample_dir.iterdir()}
    summary = _run(sample_dir, out)
    assert summary.ok
    assert (out / "00_report.txt").exists() and (out / "00_report.json").exists()
    names = sorted(p.name for p in out.iterdir())
    assert "digital.pdf.md" in names and "notes.txt.md" in names
    assert not any(n.startswith(".tmp") for n in names)      # no temp leftovers
    # input files untouched
    after = {p.name: (_sha(p), p.stat().st_mtime_ns) for p in sample_dir.iterdir()}
    assert before == after
    rep = json.loads((out / "00_report.json").read_text(encoding="utf-8"))
    assert rep["totals"]["files"] == 5  # digital, empty, scan.pdf, scan.png, notes.txt


def test_resume_skips_unchanged(sample_dir: Path, tmp_path: Path):
    out = tmp_path / "out"
    _run(sample_dir, out)
    summary = _run(sample_dir, out, resume=True)
    assert summary.totals["converted"] == 0 and summary.totals["up_to_date"] == summary.totals["files"]
    assert all(o.kind == "up-to-date" for o in summary.outcomes)


def test_resume_detects_changed_source_same_name_same_page_count(sample_dir: Path, tmp_path: Path):
    out = tmp_path / "out"
    src = tmp_path / "docs"
    src.mkdir()
    p = digital_pdf(src / "doc.pdf", ["Original text content number one. Second line here."])
    _run(src, out)
    md1 = (out / "doc.pdf.md").read_text(encoding="utf-8")
    assert "Original text content" in md1

    # same file name, same 1 page, same length ("Original" -> "Revised!"): size stays similar
    time.sleep(0.01)
    new_text = "Revised! text content number one. Second line here."
    doc_p = digital_pdf(p, [new_text])
    size_changed = doc_p.stat().st_size != p.stat().st_size
    del size_changed
    summary = _run(src, out, resume=True)
    assert summary.totals["converted"] == 1
    md2 = (out / "doc.pdf.md").read_text(encoding="utf-8")
    assert "Revised!" in md2


def test_resume_detects_changed_source_even_when_size_and_mtime_restored(tmp_path: Path):
    """Same size, same page count, even the old mtime: the content hash still notices."""
    out = tmp_path / "out"
    src = tmp_path / "docs"
    src.mkdir()
    p = digital_pdf(src / "doc.pdf", ["AAAA text content here for the test."])
    st = p.stat()
    _run(src, out)
    digital_pdf(p, ["BBBB text content here for the test."])
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    summary = _run(src, out, resume=True)
    assert summary.totals["converted"] == 1
    assert "BBBB" in (out / "doc.pdf.md").read_text(encoding="utf-8")


def test_resume_detects_changed_settings(tmp_path: Path):
    out = tmp_path / "out"
    src = tmp_path / "docs"
    src.mkdir()
    digital_pdf(src / "doc.pdf", ["Some text content for settings test."])
    s1 = Settings(try_rotations=False)
    _run(src, out, settings=s1)
    assert _run(src, out, settings=s1, resume=True).totals["up_to_date"] == 1
    other = Settings(try_rotations=False, dpi=200)
    summary = _run(src, out, settings=other, resume=True)
    assert summary.totals["converted"] == 1 and summary.totals["up_to_date"] == 0


def test_resume_quick_hash(tmp_path: Path):
    out = tmp_path / "out"
    src = tmp_path / "docs"
    src.mkdir()
    p = digital_pdf(src / "doc.pdf", ["Quick hash test text content."])
    _run(src, out, full_hash=False)
    assert _run(src, out, resume=True, full_hash=False).totals["up_to_date"] == 1
    # A file converted with the full hash is NOT considered up to date under quick-hash mode.
    assert _run(src, out, resume=True, full_hash=True).totals["converted"] == 1


def test_output_folder_inside_source_is_rejected(sample_dir: Path):
    with pytest.raises(ValueError):
        convert_path(sample_dir, sample_dir / "out")
    with pytest.raises(ValueError):
        convert_path(sample_dir, sample_dir)


def test_unsupported_files_are_ignored_in_folders(sample_dir: Path, tmp_path: Path):
    (sample_dir / "binary.bin").write_bytes(b"\x00\x01\x02")
    (sample_dir / "old.doc").write_bytes(b"not a docx")
    summary = _run(sample_dir, tmp_path / "out")
    assert all(not o.source.endswith(".bin") for o in summary.outcomes)
    docs = [o for o in summary.outcomes if o.source.endswith("old.doc")]
    assert len(docs) == 1 and docs[0].report["status"] == "error"
    assert ".docx" in docs[0].report["error"]
    assert summary.totals.get("unsupported", 0) == 1
    assert summary.ok is False


def test_corrupt_pdf_is_reported_not_raised(tmp_path: Path):
    p = tmp_path / "broken.pdf"
    p.write_bytes(b"%PDF-1.4 broken content")
    from local_doc_to_md import convert_file, result as R

    doc = convert_file(p)
    assert doc.status == R.ERROR
    assert doc.error


def test_cli_convert_and_doctor(sample_dir: Path, tmp_path: Path, capsys):
    out = tmp_path / "cli_out"
    rc = cli_main(["convert", str(sample_dir / "digital.pdf"), "-o", str(out)])
    assert rc == 0
    assert (out / "digital.pdf.md").exists()
    rc = cli_main(["convert", str(sample_dir), "-o", str(out), "--resume", "--no-rotations", "-q"])
    assert rc in (0, 1)
    capsys.readouterr()
    rc = cli_main(["doctor", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert "ocr" in data and "pdftotext" in data and "settings" in data
    rc = cli_main(["settings", "--json"])
    assert json.loads(capsys.readouterr().out)["ocr_languages"] == "eng"


def test_cli_console_script_in_subprocess(sample_dir: Path, tmp_path: Path):
    """The installed entry point works as a subprocess (skipped if the package is not installed)."""
    code = "import local_doc_to_md, sys; sys.stdout.write(local_doc_to_md.__version__)"
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    if r.returncode != 0:
        pytest.skip("package not installed in this interpreter")
    out = tmp_path / "sub_out"
    r = subprocess.run([sys.executable, "-m", "local_doc_to_md", "convert", str(sample_dir / "digital.pdf"),
                        "-o", str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (out / "digital.pdf.md").exists()
