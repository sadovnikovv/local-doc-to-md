"""Command line interface: convert, doctor, settings."""

from __future__ import annotations

import argparse
import importlib
import platform
import sys

from . import __version__
from .config import Settings
from .convert import convert_path
from .ocr import check as ocr_check
from .pdf import find_pdftotext




class _BoolFlagAction(argparse.Action):
    def __init__(self, option_strings, dest, value, nargs=0, **kw):
        super().__init__(option_strings=option_strings, dest=dest, nargs=0, default=None, **kw)
        self.value = value

    def __call__(self, parser, namespace, values, option_string=None):  # noqa: ANN001
        setattr(namespace, self.dest, self.value)


def _flag(p: argparse.ArgumentParser, option_strings, dest: str, value: bool, help: str) -> None:
    p.add_argument(*option_strings, dest=dest, action=_BoolFlagAction, value=value, help=help)


def _store(p: argparse.ArgumentParser, name: str, flag: str | None = None, **kw) -> None:
    """Option that is None when not given on the command line (so env and defaults apply)."""
    p.add_argument("--" + (flag or name.replace("_", "-")), dest=name, default=argparse.SUPPRESS, **kw)


def _add_common(p: argparse.ArgumentParser) -> None:
    _store(p, "ocr_languages", help="Tesseract language(s), e.g. eng or rus+eng (env LOCAL_DOC_TO_MD_OCR_LANGUAGES)")
    p.add_argument("--lang", "--ocr-lang", dest="ocr_languages", default=argparse.SUPPRESS,
                   help="alias of --ocr-languages")
    _store(p, "dpi", type=int, help="render dpi for OCR (default 300; env LOCAL_DOC_TO_MD_DPI)")
    _store(p, "tesseract_cmd", "tesseract", help="path to the tesseract executable (env LOCAL_DOC_TO_MD_TESSERACT_CMD)")
    _store(p, "tessdata_dir", "tessdata", help="folder with *.traineddata (env LOCAL_DOC_TO_MD_TESSDATA_DIR)")
    _store(p, "pdftotext_cmd", "pdftotext", help='path to pdftotext, or "" to disable it (env LOCAL_DOC_TO_MD_PDFTOTEXT_CMD)')
    _store(p, "min_page_chars", type=int, help="layers shorter than this are sent to OCR (default 40)")
    _store(p, "min_image_px", type=int, help="ignore embedded images smaller than this (default 150)")
    _flag(p, ["--embedded-images"], "ocr_embedded_images", True,
          "OCR embedded images on text-layer pages (default: on)")
    _flag(p, ["--no-embedded-images"], "ocr_embedded_images", False,
          "do not OCR embedded images on text-layer pages (env LOCAL_DOC_TO_MD_OCR_EMBEDDED_IMAGES=false)")
    _flag(p, ["--rotations"], "try_rotations", True, "try rotated OCR when the upright result is unusable (default: on)")
    _flag(p, ["--no-rotations"], "try_rotations", False,
          "never try rotated OCR (env LOCAL_DOC_TO_MD_TRY_ROTATIONS=false)")
    _flag(p, ["--keep-page-numbers"], "keep_page_numbers", True, "keep standalone page numbers in OCR text (default: on)")
    _flag(p, ["--drop-page-numbers"], "keep_page_numbers", False,
          "drop standalone page numbers from OCR text (env LOCAL_DOC_TO_MD_KEEP_PAGE_NUMBERS=false)")
    _flag(p, ["--resume"], "resume", True,
          "skip files whose source fingerprint, settings and converter version are unchanged")
    _flag(p, ["--quick-hash"], "quick_hash", True,
          "with --resume: fingerprint by size + first 4 MiB only (faster, less strict)")
    _flag(p, ["--recursive"], "recursive", True, "convert sub-folders too (default: on)")
    _flag(p, ["--no-recursive"], "recursive", False, "convert only the files directly inside the folder")
    _flag(p, ["--json"], "json", True, "print the machine-readable report")
    _flag(p, ["-q", "--quiet"], "quiet", True, "no per-file progress output")


def build_settings(args: argparse.Namespace) -> Settings:
    """Priority: explicit CLI flag -> environment variable -> built-in default."""
    base = Settings.from_env()
    overrides = {}
    for name in ("ocr_languages", "dpi", "tesseract_cmd", "tessdata_dir", "pdftotext_cmd",
                 "min_page_chars", "min_image_px", "ocr_embedded_images", "try_rotations",
                 "keep_page_numbers"):
        val = getattr(args, name, None)
        if val is not None and val is not argparse.SUPPRESS:
            overrides[name] = val
    return base.merge(**overrides)


def _doctor(settings: Settings, as_json: bool) -> int:
    report: dict = {"local-doc-to-md": __version__}
    blockers: list[str] = []      # cannot convert text documents at all
    warnings: list[str] = []      # OCR-related
    report["python"] = "%s (%s)" % (platform.python_version(), platform.platform())
    if sys.version_info < (3, 10):
        blockers.append("Python 3.10 or newer is required")
    packages = {"pymupdf": ("required for PDF", True), "PIL": ("required for OCR (Pillow)", False),
                "docx": ("required for DOCX (python-docx)", True)}
    pkgs = {}
    for mod, (why, blocking) in packages.items():
        try:
            m = importlib.import_module(mod)
            ver = getattr(m, "__version__", None) or getattr(m, "VersionBind", None) or "installed"
            pkgs[mod] = "%s" % ver
        except Exception as exc:  # noqa: BLE001
            pkgs[mod] = "MISSING (%s) - %s" % (type(exc).__name__, why)
            (blockers if blocking else warnings).append("%s: %s" % (mod, why))
    report["python_packages"] = pkgs
    st = ocr_check(settings)
    report["ocr"] = {
        "tesseract": st.executable or "not found",
        "version": st.version,
        "available": st.available,
        "languages_installed": st.languages,
        "languages_known": bool(st.languages),
        "requested_languages": settings.ocr_languages,
        "tessdata_dir": st.tessdata_dir or "(Tesseract default)",
        "error": st.error,
        "reason": st.reason,
    }
    if not st.available:
        warnings.append("OCR unavailable: %s - scanned pages and images cannot be converted" % st.error)
    pdft = find_pdftotext(settings)
    report["pdftotext"] = {"executable": pdft or "not found (optional)",
                           "available": bool(pdft), "disabled": settings.pdftotext_cmd == ""}
    report["settings"] = settings.fingerprint()
    report["ok_for_text_documents"] = not blockers
    report["ok_for_ocr"] = st.available and not any("PIL" in w for w in warnings)
    report["problems"] = blockers + warnings
    if as_json:
        import json

        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print("local-doc-to-md %s | doctor" % __version__)
        print("Python: %s" % report["python"])
        for k, v in pkgs.items():
            print("  %-8s %s" % (k, v))
        print("Tesseract: %s" % (st.executable or "not found"))
        if st.executable:
            print("  version: %s" % (st.version or "unknown"))
            if st.languages:
                print("  languages installed: %s" % ", ".join(st.languages))
            else:
                print("  languages installed: unknown (%s)" % (st.error or "not determined"))
            print("  languages requested: %s" % settings.ocr_languages)
            print("  tessdata: %s" % (st.tessdata_dir or "(Tesseract default)"))
        print("pdftotext: %s" % (pdft or "not found (optional - PyMuPDF text layer is used)"))
        print("Default OCR language: %s | dpi: %d | min page chars: %d" % (
            settings.ocr_languages, settings.dpi, settings.min_page_chars))
        print("OCR: %s" % ("ready" if st.available else "NOT ready - " + (st.error or "unknown problem")))
        print("Text documents (PDF with a text layer, DOCX, HTML, TXT): %s" % ("ready" if report["ok_for_text_documents"] else "missing requirements"))
        print("Images / scans: %s" % ("ready" if st.available else "will be skipped or reported as needing OCR"))
    return 0 if not blockers and not warnings else 1


def _print_outcome(o, quiet) -> None:
    """quiet=True: nothing; quiet="stderr": progress to stderr (so --json output stays clean)."""
    if quiet is True:
        return
    rep = o.report or {}
    tag = {"converted": "OK", "up-to-date": "SKIP", "error": "ERR"}.get(o.kind, o.kind)
    status = rep.get("status", "")
    if tag == "OK":
        tag = {"ok": "OK", "review": "REVIEW", "error": "ERROR"}.get(status, status.upper())
    extra = ""
    if rep.get("pages") is not None:
        extra = " | pages=%d ocr=%s review=%s" % (rep.get("pages", 0), rep.get("pages_ocr") or "-",
                                                  rep.get("pages_review") or "-")
    st = rep.get("stats", {})
    stream = sys.stderr if quiet == "stderr" else sys.stdout
    print("[%s] %s%s | ocr_calls=%s | %.1fs%s" % (tag, rep.get("source", o.source), extra,
                                                 st.get("ocr_calls", 0), o.seconds,
                                                 (" | " + o.reason) if o.reason else ""), file=stream)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="local-doc-to-md",
                                 description="Convert PDF, DOCX, HTML, TXT and images to Markdown locally. "
                                             "OCR (Tesseract) only for scans, unreadable layers and embedded images.")
    ap.add_argument("--version", action="version", version="local-doc-to-md " + __version__)
    sub = ap.add_subparsers(dest="command")

    c = sub.add_parser("convert", help="convert one file or a folder")
    c.add_argument("path", help="input file or folder")
    c.add_argument("-o", "--out", help="output folder (default: sibling folder <name>_md)")
    _add_common(c)

    d = sub.add_parser("doctor", help="check Python packages, Tesseract, languages and pdftotext")
    d.add_argument("--json", action="store_true", help="machine-readable output")
    d.add_argument("--lang", "--ocr-lang", dest="ocr_languages", default=argparse.SUPPRESS,
                   help="language(s) to check, e.g. rus+eng")
    d.add_argument("--tesseract", dest="tesseract_cmd", default=argparse.SUPPRESS,
                   help="path to the tesseract executable")
    d.add_argument("--tessdata", dest="tessdata_dir", default=argparse.SUPPRESS,
                   help="folder with *.traineddata")

    s = sub.add_parser("settings", help="show resolved settings (defaults + environment)")
    s.add_argument("--json", action="store_true")

    args = ap.parse_args(argv)
    if not args.command:
        ap.print_help()
        return 2
    settings = build_settings(args)
    if args.command == "doctor":
        return _doctor(settings, bool(args.json))
    if args.command == "settings":
        data = settings.fingerprint()
        if args.json:
            import json

            print(json.dumps(data, ensure_ascii=False, indent=2))
        else:
            for k, v in data.items():
                print("%-24s %s" % (k, v))
        return 0
    if args.command == "convert":
        # `convert` accepts a file or a folder; a plain `local-doc-to-md <path>` is not supported -
        # keep the subcommand explicit to avoid surprises.
        quiet = bool(getattr(args, "quiet", None))
        as_json = bool(getattr(args, "json", None))
        recursive = getattr(args, "recursive", None)
        recursive = True if recursive is None else recursive
        progress_mode = True if quiet else ("stderr" if as_json else False)

        def progress(o) -> None:
            _print_outcome(o, progress_mode)

        try:
            summary = convert_path(args.path, args.out, settings=settings, recursive=recursive,
                                   resume=bool(getattr(args, "resume", None)),
                                   full_hash=not bool(getattr(args, "quick_hash", None)), on_result=progress)
        except FileNotFoundError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
        except ValueError as exc:
            print("error: %s" % exc, file=sys.stderr)
            return 2
        t = summary.totals
        if not quiet and not as_json:
            print("\nfiles=%d converted=%d up-to-date=%d errors=%d unsupported=%d | OCR calls=%d | %.2f s" % (
                t["files"], t.get("converted", 0), t.get("up_to_date", 0), t.get("errors", 0),
                t.get("unsupported", 0), t.get("ocr_calls", 0), t.get("seconds", 0.0)))
            print("report: %s" % summary.report_path)
        if as_json:
            import json

            print(json.dumps({"totals": t, "documents": [o.report for o in summary.outcomes]}, ensure_ascii=False, indent=2))
        return 0 if summary.ok else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
