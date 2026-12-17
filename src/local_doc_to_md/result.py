"""Result objects shared by all converters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

OK = "ok"
REVIEW = "review"          # output exists but needs a human look (empty page, short OCR, failed layer)
ERROR = "error"            # the file could not be processed at all
STATUSES = (OK, REVIEW, ERROR)

# Per-page kinds
LAYER = "layer"                # text taken from the PDF text layer
OCR = "ocr"                    # page rendered and recognised
OCR_SHORT = "ocr-short"        # OCR text found but too short to trust
REVIEW = "review"              # rejected layer kept for manual checking
EMPTY_LAYER = "empty-layer"    # accepted layer containing only whitespace
EMPTY_PAGE = "empty"           # no text layer and OCR returned nothing
UNREADABLE = "unreadable"      # OCR text found but not plausible
OCR_FAILED = "ocr-failed"
FAILED = "failed"              # page crashed inside the converter
SKIPPED = "skipped"            # page needs OCR but OCR is not available
NOTE = "note"                  # not a page (DOCX/HTML/TXT/IMAGE): single status row

# Section titles inside an OCR-ed page
UNCONFIRMED_TITLE = "Unconfirmed text layer, page %d - manual check required"
LAYER_NOT_EXTRACTED_TITLE = "Text layer not extracted for page %d"

# Block kinds (parts of a page or of a DOCX)
IMAGE_TEXT = "image-text"              # OCR text of an embedded image, usable
IMAGE_SHORT = "image-short"            # OCR text of an embedded image, too short to trust - kept, flagged
IMAGE_EMPTY = "image-empty"            # OCR ran, no text (or nothing usable)
IMAGE_FAILED = "image-failed"          # OCR of the image failed or the image could not be read
IMAGE_NO_OCR = "skipped-no-ocr"        # OCR is not available on this machine
IMAGE_COVERED = "image-covered"        # hidden behind/covered by accepted text layer: nothing to OCR


IMAGE_STATUS = {
    IMAGE_TEXT: "recognised",
    IMAGE_SHORT: "short",
    IMAGE_EMPTY: "no-text",
    IMAGE_FAILED: "failed",
    IMAGE_NO_OCR: "ocr-unavailable",
    IMAGE_COVERED: "covered",
}
# Block kinds that make the document status "review" when OCR of embedded images is enabled
IMAGE_PROBLEM = (IMAGE_SHORT, IMAGE_EMPTY, IMAGE_FAILED, IMAGE_NO_OCR)


@dataclass
class Block:
    kind: str
    title: str
    page: int | None = None
    text: str = ""
    detail: str = ""


@dataclass
class PageRow:
    number: int
    kind: str
    chars: int = 0
    source: str = ""
    _detail: str = ""
    blocks: list[Block] = field(default_factory=list)

    @property
    def detail(self) -> str:
        return self._detail

    @detail.setter
    def detail(self, value: str) -> None:
        self._detail = value

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"page": self.number, "kind": self.kind, "chars": self.chars, "source": self.source}
        if self._detail:
            d["detail"] = self._detail
        return d


@dataclass
class Stats:
    ocr_calls: int = 0
    ocr_pages: int = 0
    layer_pages: int = 0
    pages: int = 0
    skipped_for_resume: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {"pages": self.pages, "text_layer_pages": self.layer_pages, "ocr_calls": self.ocr_calls,
                "pages_with_ocr": self.ocr_pages}


@dataclass
class ConvertedDocument:
    source_name: str = ""
    source_ext: str = ""
    size_bytes: int = 0
    method: str = ""
    status: str = OK
    note: str = ""
    title: str = ""
    error: str = ""
    rows: list[PageRow] = field(default_factory=list)
    stats: Stats = field(default_factory=Stats)
    notes: list[str] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)   # media status for non-paginated formats (DOCX)

    def _nums(self, kinds: tuple[str, ...]) -> list[int]:
        return [r.number for r in self.rows if r.kind in kinds and r.number > 0]

    @property
    def pages_ocr(self) -> list[int]:
        return self._nums((OCR, OCR_SHORT, UNREADABLE))

    @property
    def pages_review(self) -> list[int]:
        return self._nums((OCR_SHORT, EMPTY_PAGE, UNREADABLE, REVIEW, OCR_FAILED, FAILED, SKIPPED))

    def report(self) -> dict[str, Any]:
        if self.status == ERROR:
            whole = self.error or self.note or self.method
        else:
            parts = []
            if self.source_ext.lower() == ".pdf" and any(b.kind in IMAGE_PROBLEM for r in self.rows for b in r.blocks):
                parts.append("%d embedded image(s) need OCR but were not recognised (OCR unavailable, engine failure, "
                             "unreadable image or empty result)" % sum(1 for r in self.rows for b in r.blocks if b.kind in IMAGE_PROBLEM))
            if self.blocks and any(b.kind in IMAGE_PROBLEM for b in self.blocks):
                parts.append("%d embedded image(s) need OCR but were not recognised (OCR unavailable, engine failure, "
                             "unreadable image or empty result)" % sum(1 for b in self.blocks if b.kind in IMAGE_PROBLEM))
            whole = "; ".join(parts)
        if whole:
            self.note = whole
        rep: dict[str, Any] = {
            "source": self.source_name,
            "type": self.source_ext.lstrip(".").lower(),
            "size_bytes": self.size_bytes,
            "method": self.method,
            "status": self.status,
        }
        if self.notes:
            rep["notes"] = self.notes
        if self.note:
            rep["note"] = self.note                 # summary: error, or embedded images that failed
        if self.source_ext.lower() == ".pdf":
            rep["pages"] = len([r for r in self.rows if r.number > 0])
            rep["pages_ocr"] = self.pages_ocr
            rep["pages_review"] = self.pages_review
        if self.error:
            rep["error"] = self.error
        if self.source_ext.lower() == ".pdf":
            kinds = {}
            for r in self.rows:
                if r.number > 0 and r.kind not in (LAYER, OCR):
                    kinds[str(r.number)] = r.kind
            if kinds:
                rep["review_kinds"] = kinds
        images = self.image_blocks()
        if images:
            rep["images"] = images
            problems = [i for i in images if i["kind"] in IMAGE_PROBLEM]   # kind, not status: status is a label
            if problems:
                rep["images_ok"] = False
                rep["images_note"] = ("%d embedded image(s) need OCR but were not recognised (OCR unavailable, "
                                      "engine failure, unreadable image or empty result)" % len(problems))
        if self.stats.ocr_calls or self.stats.pages or self.stats.layer_pages or self.stats.skipped_for_resume:
            rep["stats"] = self.stats.to_dict()
        return rep

    def image_blocks(self) -> list[dict[str, Any]]:
        out = []
        blocks = [b for r in self.rows for b in r.blocks] + list(self.blocks)
        for b in blocks:
            if b.kind in IMAGE_STATUS:
                out.append({"page": b.page, "title": b.title, "kind": b.kind, "status": IMAGE_STATUS[b.kind],
                            "chars": len(b.text.strip()), "detail": b.detail})
        return out

    @property
    def images_ok(self) -> bool:
        return not any(b.kind in IMAGE_PROBLEM for b in [x for r in self.rows for x in r.blocks] + list(self.blocks))
