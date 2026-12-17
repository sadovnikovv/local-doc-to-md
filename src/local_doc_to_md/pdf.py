"""PDF handling.

Strategy per page:
  * take the text layer (PyMuPDF) and, when available, a layout-preserving copy from pdftotext;
  * accept the layer only if it is long enough, mostly letters, and looks like real text;
  * otherwise render the page (grayscale, requested dpi) and run Tesseract;
  * embedded images are OCR-ed separately only on pages whose layer was accepted; on OCR-ed pages
    they are part of the render and are skipped (no duplicate OCR of the same pixels).

Everything is streamed page by page: each page is appended to the Markdown file before the next
one is processed, and only text is kept in memory.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from typing import TextIO

import pymupdf
from PIL import Image

from . import result as R
from .config import Settings
from .ocr import OCR, OCRUnavailable, clean_ocr

PAGE_HEADING = "## Page %d"

# Cyrillic vowels, used to spot text produced by a broken font mapping.
_VOWELS = set("аеёиоуыэюяАЕЁИОУЫЭЮЯ")
_CONS_LONG = re.compile(r"[бвгджзйклмнпрстфхцчшщБВГДЖЗЙКЛМНПРСТФХЦЧШЩ]{5,}")


def find_pdftotext(settings: Settings) -> str | None:
    """pdftotext is optional. "" disables it explicitly, a path overrides the PATH search."""
    if settings.pdftotext_cmd == "":
        return None
    if settings.pdftotext_cmd:
        p = settings.pdftotext_cmd
        return p if os.path.isfile(p) else shutil.which(p)
    return shutil.which("pdftotext")


def _norm_layer_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\f", "")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip("\n")


def _has_layout(text: str) -> bool:
    """pdftotext -layout keeps inner spacing that PyMuPDF's plain text drops (tables, signatures)."""
    return any(re.search(r"\S {2,}\S", line) for line in text.split("\n"))


def _spacing_score(text: str) -> int:
    """How many lines carry inner spacing (runs of 2+ spaces between words)."""
    return sum(1 for line in text.split("\n") if re.search(r"\S {2,}\S", line))


def _ranges(nums: list[int]) -> str:
    out: list[str] = []
    start = prev = None
    for n in nums:
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(str(start) if start == prev else "%d-%d" % (start, prev))
            start = prev = n
    if start is not None:
        out.append(str(start) if start == prev else "%d-%d" % (start, prev))
    return ", ".join(out)


def assess_layer(text: str, settings: Settings) -> tuple[bool, str]:
    """Return (accepted, reason). A layer is rejected when it is too short (and not clearly
    word-like), mostly symbols, or looks like a broken font mapping (Cyrillic that cannot form
    readable words)."""
    if not text.strip():
        return False, "no text layer"
    chars = [ch for ch in text if not ch.isspace()]
    if len(chars) < settings.min_page_chars:
        clear, why = layer_is_short_but_clear(text, settings)
        if clear:
            return True, why
        return False, why
    letters = sum(ch.isalpha() for ch in chars)
    if letters / len(chars) < settings.min_layer_ratio:
        return False, "unreadable text layer (letter ratio %.2f)" % (letters / len(chars))
    words = re.findall(r"[А-Яа-яЁё]{4,}", text)
    if len(words) >= 20:
        plausible = sum(1 for w in words if any(c in _VOWELS for c in w) and not _CONS_LONG.search(w))
        if plausible / len(words) < 0.35:
            return False, "unreadable text layer (implausible words)"
        if len(chars) / len(words) > 40:
            return False, "unreadable text layer (very long tokens)"
    return True, "text layer"


def layout_text(pdf_path: str, n_pages: int, settings: Settings, tmp_dir: str) -> tuple[list[str] | None, str]:
    """Whole-file `pdftotext -layout` run. Returns (pages, error). Pages is None whenever the tool
    failed, is missing, or its page count / page contents disagree with the PDF - the caller then
    relies on PyMuPDF alone, and the reason is reported."""
    exe = find_pdftotext(settings)
    if not exe:
        if settings.pdftotext_cmd == "":
            return None, ""
        return None, "pdftotext is not installed (optional; layout of digital PDFs may be coarser)"
    outp = os.path.join(tmp_dir, "pdftotext_all.txt")
    try:
        proc = subprocess.run([exe, "-enc", "UTF-8", "-layout", pdf_path, outp],
                              capture_output=True, timeout=600)
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "pdftotext failed: %s" % exc
    err_lines = (proc.stderr or b"").decode("utf-8", "replace").strip().splitlines()
    if err_lines:
        # poppler prints harmless warnings on some valid PDFs; always surface them
        return None, "pdftotext reported a problem (exit code %d): %s" % (proc.returncode, err_lines[0][:200])
    if proc.returncode != 0:
        return None, "pdftotext exit code %d" % proc.returncode
    if not os.path.exists(outp):
        return None, "pdftotext wrote no output"
    with open(outp, encoding="utf-8", errors="replace") as fh:
        raw = fh.read()
    parts = _split_pages(raw)
    if len(parts) != n_pages:
        return None, "pdftotext returned %d page(s) for a %d-page file" % (len(parts), n_pages)
    pages = [_norm_layer_text(p) for p in parts]
    # A scanned page legitimately has no layer, so empty pdftotext pages are only a problem when
    # PyMuPDF does see text on the same page - checked later per page in PdfConverter._pick_layer.
    return pages, ""


def _split_pages(raw: str) -> list[str]:
    """Split pdftotext output on form feeds. pdftotext ends EVERY page with a form feed, so a
    2-page file 'A\\fB\\f' is ['A', 'B'] and the single trailing empty piece is dropped. Form
    feeds that belong to pages INSIDE the file ('A\\f\\fC\\f': page 2 is blank) are kept."""
    if not raw:
        return []
    parts = raw.split("\f")
    if raw.endswith("\f"):
        parts.pop()            # the delimiter of the last page, not an extra page
    elif parts and not parts[-1].strip():
        parts[-1] = ""         # page separator without the final delimiter from the last page
    return parts


def _sample(text: str, limit: int = 4000) -> str:
    return text[:limit]


def upside_down_share(text: str) -> float:
    """Share of digit/letter junctions that sit inside a letter with descenders. In upright text a
    junction falls between characters; when a line is turned 180 degrees, shapes like b<->q,
    d<->p flip and the junction lands inside the glyph. Measured on the first few lines only."""
    under = set("gjpqy")
    total = inside = 0
    lines = [ln for ln in text.splitlines() if len(ln.strip()) >= 8][:5]
    for w in re.findall(r"[A-Za-z0-9]{3,}", "\n".join(lines)):
        for a, b in zip(w, w[1:]):
            if a.isalpha() != b.isalpha():
                total += 1
            if (a.isdigit() and b in under) or (a in under and b.isdigit()):
                inside += 1
    return inside / total if total else 0.0


def _fmt(x: float) -> str:
    return ("%.3f" % x).rstrip("0").rstrip(".")


def text_boxes(pg: "Page") -> list:
    boxes = []
    for w in pg.get_text("words"):
        try:
            boxes.append((float(w[0]), float(w[1]), float(w[2]), float(w[3])))
        except (TypeError, ValueError, IndexError):
            continue
    return boxes


_WORD_RE = re.compile(r"[^\W\d_]+")
# Vowel-less consonant clusters that are rare in real words (Latin and Cyrillic).
_BAD_CLUSTER = re.compile(r"(?i)([bcdfghjklmnpqrstvwxz]{5,}|[бвгджзйклмнпрстфхцчшщ]{5,})")
_LATIN_WORD = re.compile(r"[A-Za-z]{2,}")
_CYR_WORD = re.compile(r"[А-Яа-яЁё]{2,}")
_RU_VOWELS = set("аеёиоуыэюя")
_EN_VOWELS = set("aeiouy")


def _word_ok(w: str) -> bool:
    """A word is plausible if it has a vowel and no long consonant run."""
    if _BAD_CLUSTER.search(w):
        return False
    low = w.lower()
    if _LATIN_WORD.fullmatch(w):
        return any(c in _EN_VOWELS for c in low)
    if _CYR_WORD.fullmatch(w):
        return any(c in _RU_VOWELS for c in low)
    return any(c in _EN_VOWELS or c in _RU_VOWELS for c in low)


def text_likeness(text: str) -> float:
    """Text-likeness score, independent of length (short correct results are not penalised).
    Works for any Latin/Cyrillic language. 0 for empty text; about 0.9-1.0 for ordinary text;
    upside-down or sideways OCR gibberish lands near 0.8 because its "words" still look like
    words - which is why the rotation retry uses `usable()` with a threshold of 0.9.

    Signals: share of letters/digits, share of plausible words, and word shape (a word that
    starts with a capital continues in lower case: "Hoda", "AUeyenD").
    """
    stripped = text.strip()
    if len(stripped) < 3:
        return 0.0
    chars = [c for c in text if not c.isspace()]
    good = sum(1 for c in chars if c.isalnum())
    words = _WORD_RE.findall(text)
    ok_words = sum(1 for w in words if _word_ok(w))
    word_share = ok_words / len(words) if words else 0.0
    shape = 1.0
    long_words = [w for w in words if len(w) >= 4]
    if len(long_words) >= 3:
        bad = sum(1 for w in long_words if not (w.islower() or w.isupper() or w.istitle()))
        shape = 1.0 - min(1.0, bad / len(long_words) / 0.35)
    score = 0.2 * good / len(chars) + 0.6 * word_share + 0.2 * shape
    return score * (1.0 - min(0.4, upside_down_share(text)))


def rank_ocr(text: str) -> float:
    """Plausibility, with length only as a mild tie-breaker."""
    score = text_likeness(text)
    if score == 0.0:
        return 0.0
    return score * (0.6 + 0.4 * min(1.0, len(text.strip()) / 120.0))


def usable(text: str, min_chars: int) -> bool:
    """Text is accepted as is: enough letters and a plausible score."""
    letters = sum(c.isalpha() for c in text if not c.isspace())
    return letters >= min_chars and text_likeness(text) >= 0.9


def remove_file(path: str) -> None:
    try:
        os.remove(path)
    except (OSError, TypeError, ValueError):
        pass


def layer_is_short_but_clear(text: str, settings: Settings) -> tuple[bool, str]:
    """A layer shorter than min_page_chars may still be perfectly readable text (a title page,
    "Page 1", a signature block). Accept it when it is a few clear words rather than OCR noise."""
    stripped = text.strip()
    chars = [c for c in stripped if not c.isspace()]
    if not chars:
        return False, "no text layer"
    if len(chars) >= settings.min_page_chars:
        return False, "not short"
    if len(stripped) < settings.min_readable_chars:
        return False, "short text layer (%d chars)" % len(chars)
    if text_likeness(stripped) < 0.6:
        return False, "short text layer (%d chars), not word-like" % len(chars)
    return True, "short readable layer"


def _rotated(src_png: str, angle: int, dst_png: str) -> None:
    # PIL rotates counter-clockwise for positive angles: +90 = quarter turn right, -90 = left.
    with Image.open(src_png) as im:
        im.rotate(angle, expand=True).save(dst_png)


def _ocr_call(png: str, ocr: OCR, settings: Settings) -> str:
    """One Tesseract call on `png`; the temporary output folder is always removed."""
    try:
        raw = ocr.recognize(png)
    finally:
        ocr.cleanup()
    return clean_ocr(raw, settings.keep_page_numbers)


def _recognize_with_rotation(png: str, ocr: OCR, settings: Settings, tmp_dir: str, tag: str) -> str:
    """OCR one rendered image. The upright result is always tried first. Rotations (180 first, then
    quarter turns) are tried ONLY when the upright result is unusable (too short, implausible or
    upside down) and rotations are enabled - a good upright result costs exactly one call."""
    text = _ocr_call(png, ocr, settings)
    upright = best = text
    if not settings.try_rotations or usable(best, settings.min_ocr_chars):
        return best
    upright_rank = best_score = rank_ocr(best)
    for angle in (180, 90, -90)[: max(0, settings.max_rotation_attempts)]:
        rot_png = os.path.join(tmp_dir, "%s_rot%+d.png" % (tag, angle))
        try:
            _rotated(png, angle, rot_png)
            text = _ocr_call(rot_png, ocr, settings)
        finally:
            remove_file(rot_png)
        score = rank_ocr(text)
        if score > best_score * 1.15:
            best, best_score = text, score
        # Stop at the first rotation that is clearly better than the upright reading.
        if best is not upright and rank_ocr(best) > upright_rank * 1.15:
            break
    return best


class PdfConverter:
    """Converts one PDF into an open Markdown text stream."""

    def __init__(self, pdf_path: str, settings: Settings, ocr: OCR, out: TextIO):
        self.pdf_path = pdf_path
        self.settings = settings
        self.ocr = ocr
        self.out = out
        self.tmp_dir = tempfile.mkdtemp(prefix="ldm_")
        try:
            self.doc = pymupdf.open(pdf_path)
            self.n_pages = len(self.doc)
            self.layout, self.layout_error = layout_text(pdf_path, self.n_pages, settings, self.tmp_dir)
        except BaseException:
            # failed to open (broken/encrypted PDF): do not leave the temp folder behind
            if not settings.keep_working_files:
                shutil.rmtree(self.tmp_dir, ignore_errors=True)
            raise
        self.notes: list[str] = [self.layout_error] if self.layout_error else []
        self.result = R.ConvertedDocument()

    def close(self) -> None:
        try:
            if getattr(self, "doc", None) is not None:
                self.doc.close()
        finally:
            if not self.settings.keep_working_files:
                shutil.rmtree(self.tmp_dir, ignore_errors=True)

    # ------------------------------------------------------------------ layer choice
    def _pick_layer(self, pg: "pymupdf.Page", n: int) -> tuple[str, str]:
        """Return (text, source); source is 'mupdf', 'pdftotext', '...-short' or a rejection reason."""
        mu = _norm_layer_text(pg.get_text("text"))
        mu_ok, mu_reason = assess_layer(mu, self.settings)
        if self.layout is None:
            # No pdftotext (or it failed): only PyMuPDF text is available.
            if mu_ok:
                return mu, ("mupdf-short" if "short" in mu_reason else "mupdf")
            return mu, mu_reason
        lay = self.layout[n - 1]
        if not lay.strip():
            if mu_ok:
                self.notes.append("pdftotext did not extract the text layer of page %d; PyMuPDF text used" % n)
                return mu, ("mupdf-short" if "short" in mu_reason else "mupdf")
            return mu, (mu_reason if mu.strip() else "no text layer")
        lay_ok, lay_reason = assess_layer(lay, self.settings)
        same_words = re.sub(r"\s+", "", lay) == re.sub(r"\s+", "", mu)
        if lay_ok and not same_words:
            # Different words: pdftotext kept columns/tables apart -> use its layout.
            return lay, ("pdftotext-short" if "short" in lay_reason else "pdftotext")
        if lay_ok and same_words and _spacing_score(lay) > _spacing_score(mu):
            # Same words, different whitespace: keep the layout variant when it has more useful spacing.
            return lay, ("pdftotext-short" if "short" in lay_reason else "pdftotext")
        if mu_ok:
            return mu, ("mupdf-short" if "short" in mu_reason else "mupdf")
        if lay_ok:
            return lay, ("pdftotext-short" if "short" in lay_reason else "pdftotext")
        return mu, (lay_reason if same_words else mu_reason)

    # ------------------------------------------------------------------ pages
    def _images(self, pg: "pymupdf.Page") -> list[tuple[int, int, int, list["pymupdf.Rect"]]]:
        found = []
        try:
            infos = pg.get_images(full=True)
        except Exception:  # pragma: no cover
            return found
        seen = set()
        for im in infos:
            xref, w, h = im[0], im[2], im[3]
            if w < self.settings.min_image_px and h < self.settings.min_image_px:
                continue
            if self._is_soft_mask(xref) or self._is_stencil(xref):
                continue          # mask / shape information, not a picture
            try:
                rects = list(pg.get_image_rects(xref, transform=True))
            except Exception:  # pragma: no cover
                rects = []
            if rects:
                for r, tf in rects:
                    # get_image_rects(transform=True) returns (page-space rect, unit-square matrix):
                    # the rect is already where the image is drawn on the page.
                    rr = r
                    if rr.is_empty:
                        continue
                    key = (xref, round(rr.x0), round(rr.y0), round(rr.x1), round(rr.y1))
                    if key in seen:
                        continue
                    seen.add(key)
                    found.append((xref, w, h, [(rr, tf)]))
            elif xref not in seen:
                seen.add(xref)
                found.append((xref, w, h, []))
        return found

    def _outside_text_area(self, pg: "pymupdf.Page", rect: "pymupdf.Rect") -> "pymupdf.Rect":
        """Part of `rect` that is not covered by accepted text blocks (with a safety margin):
        detected layer text (stamps, signatures, overlaid notes) stays with the layer."""
        margin = 4.0
        r = pymupdf.Rect(rect)
        boxes = []
        try:
            for b in pg.get_text("blocks"):
                if len(b) >= 7 and b[6] == 0 and (b[4] or "").strip():
                    boxes.append(pymupdf.Rect(b[0], b[1], b[2], b[3]))
        except Exception:  # pragma: no cover
            pass
        for tb in boxes:
            tb = pymupdf.Rect(tb.x0 - margin, tb.y0 - margin, tb.x1 + margin, tb.y1 + margin)
            inter = r & tb
            if inter.is_empty:
                continue
            if inter.get_area() >= 0.8 * r.get_area():
                return pymupdf.Rect()            # almost fully covered by layer text
            if inter.width >= r.width * 0.8:     # a text line across the image
                if inter.y0 - r.y0 >= inter.y1 - r.y1:
                    r.y0 = max(r.y0, inter.y1)   # band at the top
                else:
                    r.y1 = min(r.y1, inter.y0)   # band at the bottom
            elif inter.height >= r.height * 0.8:  # narrow column
                if inter.x0 - r.x0 >= inter.x1 - r.x1:
                    r.x0 = max(r.x0, inter.x1)
                else:
                    r.x1 = min(r.x1, inter.x0)
        return r

    def _is_soft_mask(self, xref: int) -> bool:
        """A reference XObject object is a soft mask if something lists it as one."""
        try:
            for other in range(1, self.doc.xref_length()):
                if self.doc.xref_get_key(other, "SMask")[1] == "%d 0 R" % xref:
                    return True
        except Exception:  # pragma: no cover
            return False
        return False

    def _is_stencil(self, xref: int) -> bool:
        try:
            return self.doc.xref_get_key(xref, "ImageMask")[1] == "true"
        except Exception:  # pragma: no cover
            return False

    def _visual_content(self, pg: "pymupdf.Page") -> str:
        """Describe non-text drawings on the page: vector paths, and annotations other than links.
        A page with drawings is not blank even when it has no text layer."""
        kinds = set()
        try:
            for item in pg.get_drawings():
                r = item.get("rect")
                if r is not None and r.width * r.height >= 1.0:
                    kinds.add("path")
        except Exception:  # pragma: no cover
            drawer = getattr(getattr(self.doc, "drawings", None), "extend", None)
            if drawer is None:
                kinds.add("drawings")
        try:
            for annot in pg.annots() or ():
                if annot.type[0] not in (pymupdf.PDF_ANNOT_LINK, pymupdf.PDF_ANNOT_POPUP):
                    kinds.add("annotation")
        except Exception:  # pragma: no cover
            pass
        return "+".join(sorted(kinds))

    def run(self) -> R.ConvertedDocument:
        for n, pg in enumerate(self.doc, 1):
            if n > 1:
                self.out.write("\n")
            self.out.write((PAGE_HEADING % n) + "\n\n")
            rows_before = len(self.result.rows)
            try:
                self._page(pg, n)
            except Exception as exc:  # noqa: BLE001 - one bad page must not stop the file
                if len(self.result.rows) == rows_before:
                    self.result.rows.append(R.PageRow(n, R.FAILED, 0, "error", "%s: %s" % (type(exc).__name__, exc)))
                else:
                    self.result.rows[-1].kind = R.FAILED
                    self.result.rows[-1].detail = "%s: %s" % (type(exc).__name__, exc)
                self.out.write("_[Page %d: the page could not be processed (%s: %s)]_\n" % (n, type(exc).__name__, exc))
            self.out.flush()
        return self.result

    def _keep_rejected_layer(self, n: int, layer: str, source: str, why: str, kind: str = R.REVIEW) -> bool:
        """The layer was rejected (too short / unreadable) and OCR could not replace it. The raw
        layer is kept anyway, inside a block explicitly marked as unconfirmed. False if empty."""
        text = layer.strip()
        if not text:
            return False
        self.result.rows.append(R.PageRow(n, kind, len(text), source, "rejected text layer kept for manual checking; not OCR"))
        self.out.write("_[Page %d: %s. The rejected text layer is shown below for MANUAL CHECKING ONLY - it was not "
                       "accepted as extracted text (reason: %s).]_\n\n" % (n, why, source))
        self.out.write("#### " + (R.UNCONFIRMED_TITLE % n) + "\n\n")
        self.out.write("```text\n" + text + "\n```\n")
        return True

    def _page(self, pg: "pymupdf.Page", n: int) -> None:
        s = self.settings
        layer, source = self._pick_layer(pg, n)
        images = self._images(pg)
        if source in ("mupdf", "pdftotext", "mupdf-short", "pdftotext-short"):
            short_but_clear = source.endswith("-short")
            source = source[:-6] if short_but_clear else source
            text = layer.strip("\n")
            if not text.strip():
                self.result.rows.append(R.PageRow(n, R.EMPTY_LAYER, 0, "text layer"))
                self.out.write("_[Page %d: the page has an empty text layer and no other content]_\n" % n)
                self._embedded(pg, n, images, already_covered=None, page_text="")
                return
            detail = "short layer accepted as text" if short_but_clear else ""
            self.result.rows.append(R.PageRow(n, R.LAYER, len(text), "text layer (%s)" % source, detail))
            self.out.write(text + "\n")
            if s.ocr_embedded_images:
                self._embedded(pg, n, images, already_covered=pg.rect, page_text=text)
            return

        # ---- the page needs OCR ---------------------------------------------------
        rejected = layer.strip()
        if not self.ocr.available:
            if self._keep_rejected_layer(n, rejected, source, "OCR is unavailable: %s" % self.ocr.status.error, R.SKIPPED):
                return
            self.result.rows.append(R.PageRow(n, R.SKIPPED, 0, "needs OCR", self.ocr.status.error))
            self.out.write("_[Page %d: %s. OCR is unavailable (%s) - run `local-doc-to-md doctor`]_\n"
                           % (n, source, self.ocr.status.error))
            return
        ok_lang, why_lang = self.ocr.language_available()
        if not ok_lang:
            if self._keep_rejected_layer(n, rejected, source, "OCR is unavailable: %s" % why_lang, R.SKIPPED):
                return
            self.result.rows.append(R.PageRow(n, R.SKIPPED, 0, "needs OCR", why_lang))
            self.out.write("_[Page %d: %s. OCR is unavailable (%s)]_\n" % (n, source, why_lang))
            return
        png = os.path.join(self.tmp_dir, "p%05d.png" % n)
        try:
            pix = pg.get_pixmap(dpi=s.dpi, colorspace=pymupdf.csGRAY, alpha=False)
            pix.save(png)
            text = _recognize_with_rotation(png, self.ocr, s, self.tmp_dir, "p%05d" % n)
        except OCRUnavailable as exc:
            if self._keep_rejected_layer(n, rejected, source, "OCR failed: %s" % exc, R.OCR_FAILED):
                return
            self.result.rows.append(R.PageRow(n, R.OCR_FAILED, 0, "OCR", str(exc)))
            self.out.write("_[Page %d: OCR failed (%s)]_\n" % (n, exc))
            return
        except Exception as exc:  # noqa: BLE001 - one bad page must not stop the file
            self.result.rows.append(R.PageRow(n, R.FAILED, 0, "error", "%s: %s" % (type(exc).__name__, exc)))
            self.out.write("_[Page %d: the page could not be processed (%s: %s)]_\n" % (n, type(exc).__name__, exc))
            return
        finally:
            remove_file(png)
        stripped = text.strip()
        # What is on the page besides the (missing) text layer?
        drawings = self._visual_content(pg)
        if not stripped:
            vector = not images and bool(drawings)
            if rejected:
                # The layer was rejected but is not empty: keep it, clearly marked for manual checking.
                self._keep_rejected_layer(n, rejected, source, "OCR returned no text", R.REVIEW)
            elif images or vector:
                # No recognised text, but the page has pictures or vector drawings: not proven blank.
                what = "%d image(s)" % len(images) if images else ""
                if drawings:
                    about = {"path": "path", "annotation": "annotation"}.get(drawings, drawings)
                    what = (what + "; " if what else "") + "vector drawing(s) (%s)" % drawings
                self.result.rows.append(R.PageRow(n, R.REVIEW, 0, "no OCR text", "page has %s but OCR returned no text" % what))
                self.out.write("_[Page %d: OCR returned no text, but the page contains %s - it is NOT proven to be blank. "
                               "Check the original.]_\n" % (n, what))
                if images:
                    self._embedded(pg, n, images, already_covered=None, page_text="")
            else:
                self.result.rows.append(R.PageRow(n, R.EMPTY_PAGE, 0, source, "confirmation: no text layer, no images, no vector drawings, OCR found nothing"))
                self.out.write("_[Page %d: empty page - no text layer, no images, no vector drawings; OCR found no text]_\n" % n)
            return
        if len(stripped) < s.min_ocr_chars:
            kind = R.OCR_SHORT
        elif rank_ocr(stripped) < 0.3:
            kind = R.UNREADABLE
        else:
            kind = R.OCR
        self.result.rows.append(R.PageRow(n, kind, len(stripped), "OCR"))
        self.out.write("_[Page %d: OCR (Tesseract %s, dpi %d) - %s. Verify against the original.]_\n\n"
                       % (n, s.ocr_languages, s.dpi, source))
        self.out.write(stripped + "\n")
        if images:
            # The pixels are already part of the page render; OCR-ing them again would duplicate text.
            self.result.rows[-1].detail += "; %d embedded image(s) covered by the page OCR" % len(images)
            for k, (xref, w, h, placements) in enumerate(images, 1):
                self.result.rows[-1].blocks.append(R.Block(R.IMAGE_COVERED, "Image %d" % k, n,
                                                           detail="%dx%d px - part of the OCR-ed page render" % (w, h)))

    # ------------------------------------------------------------------ embedded images
    def _embedded(self, pg: "pymupdf.Page", n: int, images, already_covered, page_text: str = "") -> None:
        """OCR of separately placed images on a page whose layer was accepted. Each placement
        (rectangle) is rendered from the page, so rotated pages, flips and crops are handled by
        the renderer; areas already covered by accepted layer text are left to the layer.
        Short non-empty results are kept and flagged, empty or failed ones are recorded per image."""
        s = self.settings
        row = self.result.rows[-1]
        for k, (xref, w, h, placements) in enumerate(images, 1):
            title = "Image %d" % k
            if not self.ocr.available:
                row.blocks.append(R.Block(R.IMAGE_NO_OCR, title, n, detail="%dx%d px - OCR is unavailable: %s" % (w, h, self.ocr.status.error)))
                self.out.write("\n_[Image %d on page %d (%dx%d px): OCR is unavailable (%s) - image NOT recognised for manual checking]_\n"
                               % (k, n, w, h, self.ocr.status.error))
                continue
            ok_lang, why_lang = self.ocr.language_available()
            if not ok_lang:
                row.blocks.append(R.Block(R.IMAGE_NO_OCR, title, n, detail="%dx%d px - OCR is unavailable: %s" % (w, h, why_lang)))
                self.out.write("\n_[Image %d on page %d (%dx%d px): OCR is unavailable (%s) - image NOT recognised for manual checking]_\n"
                               % (k, n, w, h, why_lang))
                continue
            text = ""
            where = "embedded image"
            png = None
            try:
                if placements:
                    rect = pymupdf.Rect(placements[0][0])
                    if already_covered is not None:
                        rect = rect & already_covered
                        rect = rect & self._outside_text_area(pg, rect)
                    if rect.is_empty or rect.width * rect.height < 100 or rect.height < 6:
                        row.blocks.append(R.Block(R.IMAGE_COVERED, title, n, detail="%dx%d px - covered by text layer" % (w, h)))
                        continue
                    png = os.path.join(self.tmp_dir, "i%05d_%d.png" % (n, k))
                    pix = pg.get_pixmap(dpi=s.dpi, colorspace=pymupdf.csGRAY, alpha=False, clip=rect)
                    pix.save(png)
                    if placements[0][1].e < 0:
                        _rotated(png, 180, png + ".flip.png")
                        os.replace(png + ".flip.png", png)
                    where = "visible part of the page"
                else:
                    base = self.doc.extract_image(xref)
                    png = os.path.join(self.tmp_dir, "i%05d_%d.%s" % (n, k, base.get("ext", "png") or "png"))
                    with open(png, "wb") as fh:
                        fh.write(base["image"])
                text = _recognize_with_rotation(png, self.ocr, s, self.tmp_dir, "i%05d_%d" % (n, k))
            except OCRUnavailable as exc:
                if str(exc) not in self.notes:
                    self.notes.append(str(exc))
                row.blocks.append(R.Block(R.IMAGE_FAILED, title, n, detail="%dx%d px - OCR failed: %s" % (w, h, exc)))
                self.out.write("\n_[Image %d on page %d (%dx%d px): could not be read (%s) - check the original]_\n" % (k, n, w, h, exc))
                continue
            except Exception as exc:  # noqa: BLE001
                row.blocks.append(R.Block(R.IMAGE_FAILED, title, n, detail="%dx%d px - %s" % (w, h, exc)))
                self.out.write("\n_[Image %d on page %d (%dx%d px): could not be read (%s) - check the original]_\n" % (k, n, w, h, exc))
                continue
            finally:
                if png:
                    remove_file(png)
            stripped = text.strip()
            if not stripped:
                row.blocks.append(R.Block(R.IMAGE_EMPTY, title, n, detail="%dx%d px - OCR returned no text" % (w, h)))
                self.out.write("\n_[Image %d on page %d (%dx%d px): OCR returned no text - if the picture should contain text, check the original]_\n"
                               % (k, n, w, h))
                continue
            letters = sum(c.isalpha() for c in stripped if not c.isspace())
            if len(stripped) < 15 or letters < s.min_ocr_chars:
                # Kept on purpose: a short amount, code or stamp is still content. Flagged for a check.
                row.blocks.append(R.Block(R.IMAGE_SHORT, title, n, text=stripped, detail="%dx%d px - short OCR result" % (w, h)))
                self.out.write("\n_[Image %d on page %d (%dx%d px) - short OCR result of the %s, dpi %d: kept, verify against the original.]_\n\n"
                               % (k, n, w, h, where, s.dpi))
                self.out.write("#### " + (R.UNCONFIRMED_TITLE % n) + "\n\n```text\n" + stripped + "\n```\n")
                continue
            row.blocks.append(R.Block(R.IMAGE_TEXT, title, n, text=stripped, detail="%dx%d px" % (w, h)))
            self.out.write("\n_[Image %d on page %d (%dx%d px) - OCR of the %s, dpi %d. Verify against the original.]_\n\n"
                           % (k, n, w, h, where, s.dpi))
            self.out.write(stripped + "\n")


# Test hook: replace with an empty mapping to run the test-suite without Tesseract.
OCR_OVERRIDES: dict[str, str] = {}
