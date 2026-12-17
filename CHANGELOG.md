# Changelog

## 0.1.1

Fixes for text integrity, OCR status reporting, settings and `--resume`. No new formats, no new
dependencies; `pytesseract` was removed from the dependencies (Tesseract is called directly).

### Text integrity
- PDF: the Markdown header no longer overwrites body text. The body is streamed to a temp file;
  the header is written to a second temp file, the body is copied there in chunks, and that file
  atomically replaces the final Markdown. Headers of any length are supported (the fixed 4000
  character reservation is gone).
- HTML: table cells are parsed structurally. Empty cells stay in place, a cell with paragraphs or
  `<br>` stays on its row (line breaks become spaces), nested tables are flattened into the cell.
- DOCX: identical table rows are kept (the duplicate first-row removal is gone).
- PDF: a short non-empty OCR result of an embedded image is kept and flagged `image-short`
  instead of being dropped below 15 characters. Same rule for DOCX embedded images.
- PDF: when the text layer is rejected and OCR is unavailable, fails or returns nothing, the raw
  layer is kept inside a clearly marked "Unconfirmed text layer ... manual check required" block.

### OCR, doctor, statuses
- Tesseract exit codes are checked for `--version`, `--list-langs` and recognition. The language
  list is parsed from stdout only; stderr is never treated as languages. `doctor` reports
  `OCR: NOT ready` when the executable fails, the language list is unknown, or a requested model is
  missing. Text formats keep working without OCR.
- Every OCR call uses its own temporary folder, removed in a `finally` block (errors and timeouts
  included). A failed engine, a timeout and a successful run that found no text are different
  outcomes.
- A PDF page is `empty` only when it has no text layer, no images, no vector drawings and OCR
  found nothing. A page with vector drawings and no OCR text is `review`.
- An embedded image that needs OCR but was not recognised (OCR unavailable, engine failure,
  unreadable, empty result) keeps the rest of the document and puts it in status `review`.
  The JSON report has `images`, `images_ok: false`, `images_note` and `note`. `--no-embedded-images`
  still means "leave images alone" and does not cause `review`.

### Settings and `--resume`
- CLI flags that exist only in negative form (`--no-...`) no longer reset environment variables.
  Priority: explicit CLI flag, then environment, then default. Positive flags added
  (`--embedded-images`, `--rotations`, `--keep-page-numbers`, `--recursive`).
- `keep_page_numbers` is part of the settings key. Resume metadata (schema 2) also stores
  `environment`: whether the requested OCR languages are installed and whether `pdftotext` is
  available. Tesseract is probed once per run.
- `--quick-hash` reads only the first 4 MiB (size is compared separately). The source is hashed
  once per file and the same result is used for conversion.
- A missing or damaged Markdown, report or metadata file is treated as an interrupted write and
  the file is converted again.

### Other
- `pdftotext` output splitting keeps blank pages inside the file; the trailing form feed belongs
  to the last page.
- When both engines return the same words, the variant with the more useful spacing is chosen.
- `--tesseract`, `--tessdata`, `--pdftotext` are accepted by `convert` as well (documented names).
