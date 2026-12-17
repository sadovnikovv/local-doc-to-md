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

    def _nums(self, kinds: tuple[str, ...]) -> list[int]:
        return [r.number for r in self.rows if r.kind in kinds and r.number > 0]

    @property
    def pages_ocr(self) -> list[int]:
        return self._nums((OCR, OCR_SHORT, UNREADABLE))

    @property
    def pages_review(self) -> list[int]:
        return self._nums((OCR_SHORT, EMPTY_PAGE, UNREADABLE, REVIEW, OCR_FAILED, FAILED, SKIPPED))

    def report(self) -> dict[str, Any]:
        rep: dict[str, Any] = {
            "source": self.source_name,
            "type": self.source_ext.lstrip(".").lower(),
            "size_bytes": self.size_bytes,
            "method": self.method,
            "status": self.status,
        }
        if self.notes:
            rep["notes"] = self.notes
        elif self.note:
            rep["note"] = self.note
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
        if self.stats.ocr_calls or self.stats.pages or self.stats.layer_pages or self.stats.skipped_for_resume:
            rep["stats"] = self.stats.to_dict()
        return rep
