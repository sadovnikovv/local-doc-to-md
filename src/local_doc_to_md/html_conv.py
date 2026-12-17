"""HTML: text extraction with the standard-library parser, no network access, no scripts."""

from __future__ import annotations

import html.parser
import re

_HEADINGS = {"h1": "#", "h2": "##", "h3": "###", "h4": "####", "h5": "#####", "h6": "######"}


class _TextParser(html.parser.HTMLParser):
    SKIP = {"script", "style", "noscript", "head", "svg", "template"}
    BLOCK = {"p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
             "header", "footer", "br", "option", "table", "ul", "ol", "dl", "dt", "dd", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.out: list[str] = []
        self.title = ""
        self._in_title = False
        # Table stack. Each frame: {"rows": [[raw cell text, ...], ...], "row": list|None, "cell": list|None}
        # Text goes to the innermost frame; a finished table is inserted into the parent as one block.
        self._tables: list[dict] = []

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        if tag == "title":
            self._in_title = True
        if tag in self.SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "table":
            self._tables.append({"rows": [], "row": None, "cell": None})
            return
        if self._tables:
            fr = self._tables[-1]
            if tag == "tr":
                if fr["row"] is not None and (fr["cell"] is not None or fr["row"]):
                    self._close_cell(fr)
                    fr["rows"].append(fr["row"])
                fr["row"], fr["cell"] = [], None
            elif tag in ("td", "th"):
                if fr["row"] is None:
                    fr["row"] = []
                self._close_cell(fr)
                fr["cell"] = []
            elif fr["cell"] is not None and tag in ("br", "p", "div", "li", "pre", "blockquote"):
                fr["cell"].append("\n")
            return
        if tag in self.BLOCK:
            self.out.append("\n")
        if tag in _HEADINGS:
            self.out.append(_HEADINGS[tag] + " ")
        elif tag == "li":
            self.out.append("- ")

    @staticmethod
    def _close_cell(fr: dict) -> None:
        if fr["cell"] is not None and fr["row"] is not None:
            fr["row"].append("".join(fr["cell"]))
        fr["cell"] = None

    def _finish_table(self) -> None:
        fr = self._tables.pop()
        self._close_cell(fr)
        if fr["row"] is not None:
            fr["rows"].append(fr["row"])
        md = _table_md(fr["rows"])
        if self._tables:
            parent = self._tables[-1]
            if parent["cell"] is not None:
                # nested table: flatten to plain text; _clean_cell() escapes the pipes later
                parent["cell"].append(" " + md.replace("|", " ").replace("\n", " ") + " ")
            elif md:
                parent.setdefault("loose", []).append(md)
        else:
            self.out.append("\n" + _TABLE_OPEN + md + _TABLE_CLOSE + "\n")

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP:
            if self.skip:
                self.skip -= 1
            return
        if self.skip:
            return
        if self._tables:
            fr = self._tables[-1]
            if tag in ("td", "th"):
                self._close_cell(fr)
            elif tag == "tr":
                self._close_cell(fr)
                if fr["row"] is not None:
                    fr["rows"].append(fr["row"])
                fr["row"] = None
            elif tag == "table":
                self._finish_table()
            elif fr["cell"] is not None and tag in ("p", "div", "li", "pre", "blockquote"):
                fr["cell"].append("\n")
            return
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):  # noqa: ANN001
        if self._in_title:
            self.title += data
            return
        if self.skip:
            return
        if self._tables:
            fr = self._tables[-1]
            if fr["cell"] is not None:
                fr["cell"].append(data)
            elif data.strip():
                fr.setdefault("loose", []).append(data)    # stray text between cells
            return
        self.out.append(data)


_TABLE_OPEN, _TABLE_CLOSE = "\u241e", "\u241d"


def _clean_cell(raw: str) -> str:
    """One cell, any number of lines: kept as ONE line, inner line breaks become spaces.
    Empty cells stay empty (and stay in place)."""
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw.replace("\xa0", " ").splitlines()]
    return " ".join(ln for ln in lines if ln).replace("|", "\\|")


def _table_md(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    rows = [[_clean_cell(c) for c in r] for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "|".join([" --- "] * width) + "|"]
    for r in rows[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def _decode(raw: bytes) -> str:
    m = re.search(rb'charset=["\']?([\w-]+)', raw[:4096], re.I)
    enc = m.group(1).decode("ascii", "ignore") if m else None
    for e in (enc, "utf-8", "cp1251"):
        if not e:
            continue
        try:
            return raw.decode(e)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def html_to_markdown(raw: bytes) -> tuple[str, str, str]:
    """Return (markdown_text, title, method_note)."""
    parser = _TextParser()
    parser.feed(_decode(raw))
    parser.close()
    text = "".join(parser.out).replace("\xa0", " ")
    result: list[str] = []
    chunks = text.split(_TABLE_OPEN)          # chunks[0] = ordinary text, the rest = table + tail
    for idx, chunk in enumerate(chunks):
        if idx == 0:
            ordinary = chunk
        else:
            table, _, ordinary = chunk.partition(_TABLE_CLOSE)
            result.extend(ln for ln in table.split("\n") if ln.strip())   # generated table: as is
        for ln in ordinary.split("\n"):
            ln = re.sub(r"[ \t]+", " ", ln).strip()
            if ln:
                result.append(ln)
    text = "\n".join(result)
    note = "local html.parser; external resources and scripts are ignored"
    if not text.strip():
        return "", parser.title.strip(), note + "; no text found"
    return text + "\n", parser.title.strip(), note
