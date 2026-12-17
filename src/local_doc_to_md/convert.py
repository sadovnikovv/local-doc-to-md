"""High-level conversion: single file (in memory) and folder tree (streamed to disk)."""

from __future__ import annotations

import os
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from . import result as R
from .config import SUPPORTED_EXTENSIONS, Settings
from .docx_conv import DocxConverter
from .html_conv import html_to_markdown
from .ocr import OCR, OCRUnavailable, clean_ocr
from .pdf import PdfConverter, _recognize_with_rotation, find_pdftotext
from .storage import (SCHEMA_VERSION, Existing, Fingerprint, atomic_write_json, atomic_write_text,
                      check_existing, fingerprint, settings_key)
from PIL import Image

IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp")
# Files picked up from folders: convertible formats plus a few common ones that get a report row.
FOLDER_EXTENSIONS = SUPPORTED_EXTENSIONS + (".doc", ".rtf", ".xlsx", ".xls", ".odt", ".eml")


@dataclass
class Outcome:
    kind: str                 # converted | up-to-date | error
    source: str
    output: str | None = None
    report: dict[str, Any] = field(default_factory=dict)
    reason: str = ""
    seconds: float = 0.0


class Collector:
    """File-like sink that also keeps the text."""

    def __init__(self) -> None:
        self.parts: list[str] = []

    def write(self, s: str) -> int:
        self.parts.append(s)
        return len(s)

    def flush(self) -> None:
        pass

    def getvalue(self) -> str:
        return "".join(self.parts)


# ---------------------------------------------------------------------------- helpers
def _nums(it: Iterable[int]) -> str:
    return ", ".join(str(n) for n in it)


def _method_summary(doc: R.ConvertedDocument) -> str:
    pages = [r for r in doc.rows if r.number > 0]
    if not pages:
        return doc.method or "none"
    parts = []
    n_layer = sum(1 for r in pages if r.kind == R.LAYER)
    n_ocr = sum(1 for r in pages if r.kind in (R.OCR, R.OCR_SHORT, R.UNREADABLE))
    other = len(pages) - n_layer - n_ocr
    if n_layer:
        parts.append("text layer: %d page%s" % (n_layer, "" if n_layer == 1 else "s"))
    if n_ocr:
        parts.append("OCR: %d page%s" % (n_ocr, "" if n_ocr == 1 else "s"))
    if other:
        parts.append("not extracted: %d page%s" % (other, "" if other == 1 else "s"))
    img = sum(1 for r in pages for b in r.blocks if b.kind == "image-text")
    if img:
        parts.append("OCR of %d embedded image%s" % (img, "" if img == 1 else "s"))
    return "; ".join(parts)


def _finalize(doc: R.ConvertedDocument, ext: str) -> R.ConvertedDocument:
    if doc.status == R.ERROR:
        return doc
    if ext == ".pdf":
        doc.method = _method_summary(doc)
        bad = [r.kind for r in doc.rows if r.number > 0 and r.kind not in (R.LAYER, R.OCR, R.EMPTY_LAYER)]
        if bad or not doc.images_ok or doc.status == R.REVIEW:
            doc.status = R.REVIEW
        else:
            doc.status = R.OK
    elif doc.status == R.OK and not doc.images_ok:
        # DOCX with an embedded image that OCR could not handle (unless embedded OCR is switched off)
        doc.status = R.REVIEW
    if doc.notes:
        doc.note = "; ".join(doc.notes)
    return doc


def _body_text(doc: R.ConvertedDocument) -> str:
    out = []
    for row in doc.rows:
        for b in row.blocks:
            if b.text:
                out.append(b.text)
    return "\n\n".join(out)


# ---------------------------------------------------------------------------- one file in memory
def _run_memory(p: Path, settings: Settings, ocr: OCR, sink: "Collector") -> R.ConvertedDocument:
    """Convert a non-PDF file into `sink` and return the result object (no file output)."""
    doc = R.ConvertedDocument(source_name=p.name, source_ext=p.suffix.lower())
    ext = doc.source_ext
    try:
        doc.size_bytes = p.stat().st_size
        if ext == ".docx":
            conv = DocxConverter(str(p), settings, ocr, sink)
            try:
                inner = conv.run()
            finally:
                conv.close()
            doc.rows, doc.notes = inner.rows, conv.notes
            doc.blocks = inner.blocks          # per-image OCR status (recognised / short / failed / ...)
            bits = ["python-docx (paragraphs, tables)"]
            if conv.table_count:
                bits.append("%d table(s)" % conv.table_count)
            if conv.image_count:
                bits.append("OCR of %d embedded image(s)" % conv.image_count)
            doc.method = "; ".join(bits)
        elif ext in (".html", ".htm"):
            text, title, note = html_to_markdown(p.read_bytes())
            doc.title, doc.method, doc.note = title, "HTML parser (stdlib)", note
            sink.write(text)
            if not text.strip():
                doc.status = R.REVIEW
        elif ext == ".txt":
            doc.method, text = _read_text_file(p)
            sink.write(text)
        elif ext in IMAGE_EXTENSIONS:
            doc.method = "OCR of an image file (Tesseract)"
            if not ocr.available:
                doc.status, doc.error = R.ERROR, "image file needs OCR: " + ocr.status.error
            else:
                try:
                    with tempfile.TemporaryDirectory(prefix="ldm_img_") as td:
                        img_path = os.path.join(td, "image.png")
                        with Image.open(p) as im:
                            im.convert("RGB").save(img_path)
                        text = _recognize_with_rotation(img_path, ocr, settings, td, "img")
                except OCRUnavailable as exc:
                    doc.status, doc.error = R.ERROR, "OCR failed: %s" % exc
                else:
                    sink.write(text)
                    if not text.strip():
                        doc.status, doc.note = R.REVIEW, "no text recognised in the image"
                    elif len(text.strip()) < settings.min_ocr_chars:
                        doc.status, doc.note = R.REVIEW, "short OCR result"
                    else:
                        doc.status = R.OK
                        doc.note = "OCR of an image file - verify against the original"
        elif ext == ".doc":
            doc.method = "unsupported"
            doc.error = "legacy .doc is not supported - save it as .docx first"
            doc.status = R.ERROR
        else:
            doc.method = "unsupported"
            doc.error = "unsupported file type: %s" % (ext or "(no extension)")
            doc.status = R.ERROR
    except Exception as exc:  # noqa: BLE001 - a broken file must not stop a folder run
        doc.error = "%s: %s" % (type(exc).__name__, exc)
        doc.status = R.ERROR
    return _finish(doc, ocr, ext)


def convert_file(path: str | os.PathLike[str], settings: Settings | None = None) -> R.ConvertedDocument:
    """Convert one file and return the result (`.body` holds the Markdown body, `.report()` the
    summary). Ordinary problems are reported via `.status`/`.error` instead of exceptions."""
    settings = settings or Settings.from_env()
    p = Path(path)
    sink = Collector()
    ocr = OCR(settings)
    ext = p.suffix.lower()
    if ext != ".pdf":
        doc = _run_memory(p, settings, ocr, sink)
        doc.body = sink.getvalue()
        return doc
    doc = R.ConvertedDocument(source_name=p.name, source_ext=ext)
    try:
        doc.size_bytes = p.stat().st_size
        pdf = PdfConverter(str(p), settings, ocr, sink)
        try:
            if pdf.n_pages == 0:
                raise ValueError("PDF has no readable pages")
            pdf.run()
        finally:
            pdf.close()
        doc = pdf.result
        doc.source_name, doc.source_ext = p.name, ext
        doc.notes = pdf.notes
        doc.body = sink.getvalue()
    except Exception as exc:  # noqa: BLE001 - broken or encrypted PDF
        doc.error = "PDF could not be opened: %s: %s" % (type(exc).__name__, exc)
        doc.status = R.ERROR
        if doc.rows:
            doc.status = R.REVIEW
    return _finish(doc, ocr, ext)


def _finish(doc: R.ConvertedDocument, ocr: OCR, ext: str) -> R.ConvertedDocument:
    doc.stats.ocr_calls = ocr.calls
    doc.stats.pages = len([r for r in doc.rows if r.number > 0])
    doc.stats.layer_pages = len([r for r in doc.rows if r.number > 0 and r.kind == R.LAYER])
    doc.stats.ocr_pages = len([r for r in doc.rows if r.number > 0 and r.kind in (R.OCR, R.OCR_SHORT, R.UNREADABLE)])
    doc.notes.extend(ocr.errors)
    if doc.status == R.ERROR and not doc.method:
        doc.method = "error"
    return _finalize(doc, ext)


def _read_text_file(p: Path) -> tuple[str, str]:
    raw = p.read_bytes()
    for enc in ("utf-8-sig", "windows-1251"):
        try:
            text = raw.decode(enc)
            return "plain text (%s)" % enc, text.replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeDecodeError:
            continue
    return "plain text (utf-8 with replacement characters)", raw.decode("utf-8", "replace")


# ---------------------------------------------------------------------------- Markdown and report
def markdown_header(doc: R.ConvertedDocument) -> str:
    lines = [
        "# %s" % doc.source_name,
        "",
        "- **source:** `%s`" % doc.source_name,
        "- **type:** %s, %d bytes" % (doc.source_ext.lstrip(".").upper(), doc.size_bytes),
    ]
    if doc.source_ext.lower() == ".pdf":
        lines.append("- **pages:** %d" % len([r for r in doc.rows if r.number > 0]))
    lines.append("- **method:** %s" % (doc.method or "none"))
    if doc.notes:
        lines.append("- **notes:** %s" % "; ".join(doc.notes))
    if doc.source_ext.lower() == ".pdf":
        ocr = [r.number for r in doc.rows if r.number > 0 and r.kind in (R.OCR, R.OCR_SHORT, R.UNREADABLE)]
        lines.append("- **pages to review:** %s" % (_nums(doc.pages_review) or "none"))
        lines.append("- **pages with OCR:** %s" % (_nums(ocr) or "none"))
    lines += [
        "",
        "> Extracted offline. Text-layer parts are reproduced as extracted; parts marked OCR must be checked against the original.",
        "",
        "---",
        "",
    ]
    return "\n".join(lines)


def render_markdown(doc: R.ConvertedDocument) -> str:
    """Full Markdown text for a document returned by convert_file()."""
    body = doc.body if doc.body else _body_text(doc)
    return markdown_header(doc) + body


def report_text(reports: list[dict[str, Any]], totals: dict[str, Any] | None = None, header: str = "") -> str:
    """Human-readable per-document report (also stored as 00_report.txt)."""
    out = [header.rstrip(), ""] if header.strip() else []
    if totals:
        out.append("TOTAL: files=%d converted=%d up-to-date=%d errors=%d | OCR calls=%d | %.2f s" % (
            totals.get("files", 0), totals.get("converted", 0), totals.get("up_to_date", 0),
            totals.get("errors", 0), totals.get("ocr_calls", 0), totals.get("seconds", 0.0)))
        out.append("")
    for rep in reports:
        out.append("%s | %s | %s | %s" % (rep.get("status", "?"), rep.get("source", ""), rep.get("method", ""),
                                         rep.get("output", "")))
        if rep.get("note"):
            out.append("    note: %s" % rep["note"])
        if rep.get("error"):
            out.append("    error: %s" % rep["error"])
        if "pages" in rep:
            out.append("    pages with OCR: %s" % (_nums(rep["pages_ocr"]) or "none"))
            out.append("    pages to review: %s%s" % (
                _nums(rep["pages_review"]) or "none",
                (" (" + ", ".join("%s=%s" % (k, v) for k, v in rep.get("review_kinds", {}).items()) + ")")
                if rep.get("pages_review") else ""))
    return "\n".join(out) + ("\n" if out else "")


# ---------------------------------------------------------------------------- folder tree
@dataclass
class RunSummary:
    out_dir: Path
    ok: bool
    outcomes: list[Outcome]
    totals: dict[str, Any]
    report_path: str


def _is_inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def _picked(p: Path) -> bool:
    """Files a folder run looks at: convertible formats plus common office ones that get a
    report row saying "unsupported". Binaries, caches and hidden files are simply not listed."""
    return p.suffix.lower() in FOLDER_EXTENSIONS and p.is_file()


def _walk(root: Path, out_dir: Path, recursive: bool) -> list[Path]:
    """Candidate files under root; hidden entries and the output folder are skipped."""
    files: list[Path] = []

    def excluded(d: Path) -> bool:
        return d.name.startswith(".") or _is_inside(d, out_dir)

    if recursive:
        for base, dirs, names in os.walk(root):
            bp = Path(base)
            dirs[:] = sorted(d for d in dirs if not excluded(bp / d))
            for n in sorted(names):
                p = bp / n
                if not n.startswith(".") and _picked(p):
                    files.append(p)
    else:
        for n in sorted(os.listdir(root)):
            p = root / n
            if not n.startswith(".") and _picked(p):
                files.append(p)
    return files


def _final_stats(doc: R.ConvertedDocument, ocr: OCR) -> None:
    doc.stats.ocr_calls = ocr.calls
    doc.stats.pages = len([r for r in doc.rows if r.number > 0])
    doc.stats.layer_pages = len([r for r in doc.rows if r.number > 0 and r.kind == R.LAYER])
    doc.stats.ocr_pages = len([r for r in doc.rows if r.number > 0 and r.kind in (R.OCR, R.OCR_SHORT, R.UNREADABLE)])
    doc.notes.extend(n for n in ocr.errors if n not in doc.notes)


def _convert_to_disk(src: Path, md_path: Path, report_path: Path, settings: Settings,
                     fp: Fingerprint, facts: dict[str, Any], status: Any = None) -> dict[str, Any]:
    """Build the Markdown in temporary files inside the output folder, then publish Markdown,
    report and resume metadata one by one with atomic renames.

    PDF: the body is streamed page by page into a temp file; the header (which is only known
    after all pages) is then written into a SECOND temp file, the body is copied into it in
    chunks, and that file replaces the final Markdown. Nothing is loaded into memory as a whole
    and the header can never overwrite body text. Any failure removes the temp files and leaves
    previously published outputs untouched.
    """
    md_path.parent.mkdir(parents=True, exist_ok=True)
    ocr = OCR(settings)
    if status is not None:
        ocr._status = status          # the run-wide Tesseract probe; not repeated per file or page
    ext = src.suffix.lower()
    fd, body_tmp = tempfile.mkstemp(prefix=".tmp_", suffix=".body.part", dir=str(md_path.parent))
    os.close(fd)
    try:
        with open(body_tmp, "w", encoding="utf-8", newline="\n") as fh:
            if ext == ".pdf":
                conv = None
                try:
                    conv = PdfConverter(str(src), settings, ocr, fh)
                    if conv.n_pages == 0:
                        raise ValueError("PDF has no readable pages")
                    conv.run()
                    doc = conv.result
                    doc.notes = list(conv.notes)
                    doc.source_name, doc.source_ext, doc.size_bytes = src.name, ext, fp.size
                    _final_stats(doc, ocr)
                    _finalize(doc, ext)
                except Exception as exc:  # noqa: BLE001 - broken or encrypted PDF: report, do not raise
                    doc = R.ConvertedDocument(source_name=src.name, source_ext=ext, size_bytes=fp.size,
                                              method="error", status=R.ERROR,
                                              error="PDF could not be opened: %s: %s" % (type(exc).__name__, exc))
                    fh.seek(0)
                    fh.truncate()
                    fh.write("\n_[Not converted: %s]_\n" % doc.error)
                    _final_stats(doc, ocr)
                finally:
                    if conv is not None:
                        conv.close()
            elif ext == ".docx":
                sink = Collector()
                conv = DocxConverter(str(src), settings, ocr, sink)
                try:
                    doc = conv.run()
                finally:
                    conv.close()
                doc.source_name, doc.source_ext, doc.size_bytes = src.name, ext, fp.size
                doc.notes = conv.notes
                doc.blocks = inner_blocks = doc.blocks
                bits = ["python-docx (paragraphs, tables)"]
                if conv.table_count:
                    bits.append("%d table(s)" % conv.table_count)
                if conv.image_count:
                    bits.append("OCR of %d embedded image(s)" % conv.image_count)
                doc.method = "; ".join(bits)
                _final_stats(doc, ocr)
                _finalize(doc, ext)
                fh.write(sink.getvalue())
            else:
                sink = Collector()
                doc = _run_memory(src, settings, ocr, sink)
                doc.source_name, doc.source_ext, doc.size_bytes = src.name, ext, fp.size
                _final_stats(doc, ocr)
                _finalize(doc, ext)
                body = sink.getvalue()
                if doc.status == R.ERROR and not body.strip():
                    fh.write("\n_[Not converted: %s]_\n" % (doc.error or doc.method))
                else:
                    fh.write(body)
            fh.flush()
            os.fsync(fh.fileno())
        # Header + body into a new temp file, then one atomic replace of the final Markdown.
        atomic_write_text(md_path, chunks=_header_then_body(markdown_header(doc) + "\n", body_tmp))
    finally:
        try:
            os.remove(body_tmp)
        except OSError:
            pass
    rep = doc.report()
    rep["output"] = md_path.name
    rep["fingerprint"] = fp.source
    rep.pop("environment", None)
    atomic_write_json(report_path, rep)
    meta = {
        "schema": SCHEMA_VERSION,
        "converter": {"name": "local-doc-to-md", "version": __version__},
        "source": {"name": src.name, "path": str(src), **fp.to_dict()},
        "output": md_path.name,
        "settings_key": settings_key(settings),
        "settings": settings.fingerprint(),
        "environment": facts,
        "hash": fp.source.split(":", 1)[0],
        "quick_hash": fp.source.startswith("quick:"),
        "report": rep,
    }
    atomic_write_json(md_path.with_suffix(".meta.json"), meta)
    return rep


def _header_then_body(header: str, body_path: str, chunk_size: int = 1 << 20) -> Iterable[str]:
    """Header first, then the body file in chunks; the body file is read, never fully loaded."""
    yield header
    with open(body_path, encoding="utf-8") as fh:
        while True:
            part = fh.read(chunk_size)
            if not part:
                break
            yield part


def _ocr_check(settings: Settings) -> Any:
    from .ocr import check
    return check(settings)


def facts_from_status(status: Any, settings: Settings) -> dict[str, Any]:
    """Facts outside the settings that decide what a result means: whether the requested OCR
    language models are installed and whether pdftotext is used. A pure function of one probe."""
    ok = False
    if status is not None and status.available:
        missing = [w.strip() for w in settings.ocr_languages.split("+") if w.strip() and w.strip() not in status.languages]
        ok = not missing
    return {
        "ocr_available": ok,
        "ocr_languages": settings.ocr_languages if ok else None,
        "pdftotext": bool(find_pdftotext(settings)),
    }


def _has_body_text(doc: R.ConvertedDocument) -> bool:
    return bool(doc.body and doc.body.strip()) or any(b.text for r in doc.rows for b in r.blocks)


def _rel_target(out_dir: Path, rel_dir: Path, rel_name: str, used: set[str]) -> tuple[Path, Path, Path]:
    """Return (md, report, meta). If another source in the same folder produced the same Markdown
    name (same name with a different extension), a suffix keeps both files."""
    key = str(rel_dir / rel_name).casefold()
    stem_name = rel_name
    n = 1
    while key in used and n < 100:
        n += 1
        stem_name = "%s__%d" % (rel_name, n)
        key = str(rel_dir / stem_name).casefold()
    used.add(key)
    base_dir = out_dir / rel_dir
    return base_dir / (stem_name + ".md"), base_dir / (stem_name + ".report.json"), base_dir / (stem_name + ".meta.json")


def convert_path(path: str | os.PathLike[str], out: str | os.PathLike[str] | None = None, *,
                 settings: Settings | None = None, recursive: bool = True, resume: bool = False,
                 full_hash: bool = True, on_result=None) -> RunSummary:
    """Convert a single file or a whole folder tree.

    out       output folder; None -> sibling "<name>_md". Must not be the source folder or inside it.
    resume    reuse earlier outputs whose source fingerprint, settings and converter version match.
    full_hash False -> resume fingerprint uses size + first 4 MiB only (fast, less strict).
    on_result optional callback(Outcome) called after each file.
    """
    settings = settings or Settings.from_env()
    src = Path(path).absolute()
    if not src.exists():
        raise FileNotFoundError("no such file or folder: %s" % path)
    if out is None:
        out = src.parent / (src.name + "_md") if src.is_dir() else src.parent / (src.stem + "_md")
    out_dir = Path(out).absolute()
    is_dir = src.is_dir()
    if is_dir and (_is_inside(out_dir, src) or _is_inside(src, out_dir)):
        raise ValueError("output folder must not overlap the source folder")
    files = _walk(src, out_dir, recursive) if is_dir else [src]
    base = src if is_dir else src.parent
    out_dir.mkdir(parents=True, exist_ok=True)

    outcomes: list[Outcome] = []
    totals = {"files": len(files), "converted": 0, "up_to_date": 0, "errors": 0, "ocr_calls": 0, "seconds": 0.0}
    used: set[str] = set()
    unsupported = [f for f in files if f.suffix.lower() not in SUPPORTED_EXTENSIONS]
    files = [f for f in files if f.suffix.lower() in SUPPORTED_EXTENSIONS]
    totals["files"] = len(files)
    totals["unsupported"] = len(unsupported)
    ocr_status = _ocr_check(settings)          # Tesseract probe: ONE call per run, before the first file
    facts = facts_from_status(ocr_status, settings)
    for f in unsupported:
        rel = f.relative_to(base)
        md_path, _report_path, _meta_path = _rel_target(out_dir, rel.parent, rel.name, used)
        hint = " (.doc: save as .docx first)" if f.suffix.lower() == ".doc" else ""
        rep = {"source": f.name, "type": f.suffix.lstrip(".").lower(), "method": "not processed",
               "status": R.ERROR, "error": "unsupported file type" + hint, "output": md_path.name}
        atomic_write_text(md_path, markdown_header(R.ConvertedDocument(
            source_name=f.name, source_ext=f.suffix.lower(), size_bytes=f.stat().st_size,
            method="not processed")) + "\n_[Not converted: unsupported file type%s]_\n" % hint)
        totals["errors"] += 1
        o = Outcome("converted", str(f), str(md_path), rep, rep["error"])
        outcomes.append(o)
        if on_result:
            on_result(o)
    for f in files:
        rel = f.relative_to(base)
        md_path, report_path, meta_path = _rel_target(out_dir, rel.parent, rel.name, used)
        t0 = time.perf_counter()
        st = f.stat()
        fp = fingerprint(f, settings, full_hash=full_hash, stat_result=st)   # hashed once per file
        if resume:
            try:
                ex = check_existing(meta_path, md_path, fp, settings, full_hash=full_hash, report_path=report_path,
                                    environment=facts)
            except OSError as exc:
                ex = Existing(False, "cannot fingerprint or read previous output: %s" % exc)
            if ex.up_to_date:
                rep = dict(ex.report or {})
                rep["output"] = md_path.name
                o = Outcome("up-to-date", str(f), str(md_path), rep, ex.reason)
                outcomes.append(o)
                totals["up_to_date"] += 1
                if on_result:
                    on_result(o)
                continue
        try:
            rep = _convert_to_disk(f, md_path, report_path, settings, fp, facts, ocr_status)
            kind = "converted"
            totals["converted"] += 1
            if rep.get("status") == R.ERROR:
                totals["errors"] += 1
            reason = rep.get("error", "")
        except Exception as exc:  # noqa: BLE001 - keep going with the rest of the folder
            rep = {"source": f.name, "type": f.suffix.lstrip(".").lower(), "method": "error",
                   "status": R.ERROR, "error": "%s: %s" % (type(exc).__name__, exc), "output": md_path.name}
            kind = "error"
            totals["errors"] += 1
            reason = rep["error"]
        dt = time.perf_counter() - t0
        totals["seconds"] += dt
        totals["ocr_calls"] += int(rep.get("stats", {}).get("ocr_calls", 0))
        o = Outcome(kind, str(f), str(md_path) if md_path.exists() else None, rep, reason, dt)
        outcomes.append(o)
        if on_result:
            on_result(o)

    header = ("local-doc-to-md %s | ocr_languages=%s dpi=%d min_page_chars=%d try_rotations=%s "
              "ocr_embedded_images=%s" % (__version__, settings.ocr_languages, settings.dpi,
                                          settings.min_page_chars, settings.try_rotations,
                                          settings.ocr_embedded_images))
    reports = [o.report for o in outcomes]
    atomic_write_json(out_dir / "00_report.json",
                      {"converter": {"name": "local-doc-to-md", "version": __version__},
                       "totals": totals, "documents": reports})
    atomic_write_text(out_dir / "00_report.txt", report_text(reports, totals, header))
    return RunSummary(out_dir=out_dir, ok=totals["errors"] == 0, outcomes=outcomes, totals=totals,
                      report_path=str(out_dir / "00_report.txt"))
