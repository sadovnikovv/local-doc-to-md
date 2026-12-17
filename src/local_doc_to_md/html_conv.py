"""HTML: text extraction with the standard-library parser, no network access, no scripts."""

from __future__ import annotations

import html.parser
import re

_HEADINGS = {"h1": "#", "h2": "##", "h3": "###", "h4": "####", "h5": "#####", "h6": "######"}


class _TextParser(html.parser.HTMLParser):
    SKIP = {"script", "style", "noscript", "head", "svg", "template"}
    BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article",
             "header", "footer", "br", "option", "table", "ul", "ol", "dl", "dt", "dd", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.skip = 0
        self.out: list[str] = []
        self.title = ""
        self._in_title = False

    def handle_starttag(self, tag, attrs):  # noqa: ANN001
        if tag == "title":
            self._in_title = True
        if tag in self.SKIP:
            self.skip += 1
            return
        if self.skip:
            return
        if tag == "tr":
            self.out.append("\n|||ROW|||")
        elif tag in self.BLOCK:
            self.out.append("\n")
        if tag in _HEADINGS:
            self.out.append(_HEADINGS[tag] + " ")
        elif tag == "li":
            self.out.append("- ")
        elif tag in ("td", "th"):
            self.out.append("\u241f")  # cell separator (visible symbol: internal only)

    def handle_endtag(self, tag):  # noqa: ANN001
        if tag == "tr" and not self.skip:
            self.out.append("\n")        # row break marker: _fix_html_tables() turns rows into a table
        if tag == "title":
            self._in_title = False
        if tag in self.SKIP:
            if self.skip:
                self.skip -= 1
            return
        if not self.skip and tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):  # noqa: ANN001
        if self._in_title:
            self.title += data
            return
        if not self.skip:
            self.out.append(data)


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


def _fix_html_tables(lines: list[str]) -> list[str]:
    """Convert rows marked with |ROW| into Markdown table rows and insert the separator line."""
    out: list[str] = []
    table: list[str] = []

    def flush() -> None:
        if not table:
            return
        width = max(len(r) for r in table)
        rows = [r + [""] * (width - len(r)) for r in table]
        out.append("| " + " | ".join(rows[0]) + " |")
        out.append("|" + "|".join([" --- "] * width) + "|")
        for r in rows[1:]:
            out.append("| " + " | ".join(r) + " |")
        table.clear()

    for ln in lines:
        if ln.startswith("|||ROW|||"):
            table.append([c.strip().replace("|", "\\|") for c in ln[len("|||ROW|||"):].split("\u241f") if c.strip()])
        else:
            flush()
            out.append(ln)
    flush()
    return out


def html_to_markdown(raw: bytes) -> tuple[str, str, str]:
    """Return (markdown_text, title, method_note)."""
    parser = _TextParser()
    parser.feed(_decode(raw))
    parser.close()
    text = "".join(parser.out).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if ln]
    lines = _fix_html_tables(lines)
    text = "\n".join(lines)
    note = "local html.parser; external resources and scripts are ignored"
    if not text.strip():
        return "", parser.title.strip(), note + "; no text found"
    return text + "\n", parser.title.strip(), note
