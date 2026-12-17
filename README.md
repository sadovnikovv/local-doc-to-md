# local-doc-to-md

Convert PDF, DOCX, HTML, TXT and image files to Markdown **locally**. Text is taken straight
from PDF layers and office formats; **Tesseract OCR runs only where it is needed** - scanned
pages, unreadable text layers and large embedded images. Every output states where the text came
from, and every page that deserves a human look is listed separately.

No LLM, no cloud API, no network requests: documents never leave the machine.

> Version 0.1.1. License: **AGPL-3.0-or-later** (see [LICENSE](LICENSE)). Changes are listed in
> [CHANGELOG.md](CHANGELOG.md) and [ROADMAP.md](ROADMAP.md).

## What it does

| Input | Default path | OCR used when |
|---|---|---|
| PDF | text layer via PyMuPDF; `pdftotext -layout` when available and it keeps better layout | the page layer is missing, unreadable, or shorter than `--min-page-chars` (40) and not clearly readable text; large images on accepted text pages are OCR-ed separately |
| DOCX | python-docx (paragraphs, headings, lists, tables -> Markdown tables) | images stored in the file |
| HTML | Python standard-library parser; scripts/head ignored; `<table>` becomes a Markdown table | never |
| TXT | read as UTF-8 (with BOM) or CP1251 | never |
| PNG/JPG/TIFF/BMP/WEBP | OCR | always |

Rules that matter for text integrity:

- Embedded images on a page that was OCR-ed as a whole are **not** OCR-ed a second time (the
  rendered page already contains them). When they are listed as separate pictures, they are part
  of the OCR-ed page.
- Rotations (180 degrees, then a quarter turn either way) are tried only when the upright OCR
  result is unusable - empty, too short or word-shape gibberish - and only if rotations are on.
- A short OCR result is never thrown away. Page results shorter than `min_ocr_chars` are flagged
  `ocr-short`; embedded-image results with fewer than 15 characters or fewer letters than
  `min_ocr_chars` are kept and flagged `image-short` (a stamp amount or a code is content).
- A text layer that was **rejected** (too short or unreadable) is still kept in the Markdown when
  OCR is unavailable, fails, or returns nothing: it is placed after an explicit warning and the
  heading "Unconfirmed text layer, page N - manual check required" in a fenced block. It is never
  presented as reliably extracted text.
- Tables are never edited: identical DOCX rows stay, empty HTML cells stay in place, a cell with
  paragraphs or `<br>` stays on its own row (line breaks become spaces).
- A PDF page is called **empty** (`empty`, status `review`) only when it has no text layer, no
  images, no vector drawings and OCR found nothing. A page with vector drawings and no OCR text is
  `review`, not `empty`. OCR failure (`ocr-failed`/`failed`) and "no text found" are different
  results.

## Installing

Python 3.10+ (tested with 3.12 on Windows 11; other platforms were not tested).

```bash
pip install "git+https://github.com/sadovnikovv/local-doc-to-md.git"
# with the test dependencies:
pip install "local-doc-to-md[dev] @ git+https://github.com/sadovnikovv/local-doc-to-md.git"
```

(`pip install "git+URL[dev]"` does not work: pip passes `[dev]` to git; use the PEP 508 form above.)

For development from a clone:

```bash
git clone https://github.com/sadovnikovv/local-doc-to-md.git
cd local-doc-to-md
pip install -e .[dev]
pytest
```

### External dependencies

| Dependency | Required | Purpose | License |
|---|---|---|---|
| Python package `PyMuPDF` (`pymupdf`) | yes, for PDF | page tree, text layer, rendering, image extraction | **AGPL-3.0** or Artifex commercial licence |
| Python package `Pillow` | yes | opening/rotating rendered images; image files | MIT-CMU |
| Python package `python-docx` (pulls `lxml`, `typing_extensions`) | for DOCX | paragraphs, headings, tables | MIT (`lxml`: BSD-3-Clause) |
| `tesseract` binary (5.x) and language data (`eng`, optionally `rus`, ...) | for OCR only | OCR engine, called directly as a process | Apache-2.0 |
| `pdftotext` (poppler) | optional | layout of digital PDFs | GPL-2.0+ (poppler); separate program, not linked |
| Legacy `.doc` | - | unsupported; save as `.docx` | |

There is no Python OCR wrapper package: Tesseract is run directly. Python standard library modules
(`html.parser`, `zipfile`, `subprocess`, `hashlib`, `json`, `argparse`, ...) cover HTML, resume
metadata and the rest. `pytesseract` was removed from the dependencies in 0.1.1.

Without the `tesseract` binary everything else still works: text documents convert, pages that
need OCR are marked `skipped` and listed under "pages to review".

## Configuration

Priority: **explicit CLI flag -> environment variable -> built-in default**. Flags that exist
only in the negative form (`--no-...`) do not reset values coming from the environment; there are
also explicit positive flags (`--embedded-images`, `--rotations`, `--keep-page-numbers`,
`--recursive`) to override an environment value on the command line.

| Setting | CLI | Env | Default | Meaning |
|---|---|---|---|---|
| OCR languages | `--lang` / `--ocr-lang` / `--ocr-languages` | `LOCAL_DOC_TO_MD_OCR_LANGUAGES` | `eng` | Tesseract language string, e.g. `rus+eng` |
| tessdata folder | `--tessdata` | `LOCAL_DOC_TO_MD_TESSDATA_DIR` | Tesseract default | folder with `*.traineddata` |
| Tesseract path | `--tesseract` | `LOCAL_DOC_TO_MD_TESSERACT_CMD` | PATH, usual install dirs | executable |
| pdftotext path | `--pdftotext` | `LOCAL_DOC_TO_MD_PDFTOTEXT_CMD` | PATH | path, or `""` to disable |
| render dpi | `--dpi` | `LOCAL_DOC_TO_MD_DPI` | `300` | resolution for OCR |
| short layer limit | `--min-page-chars` | `LOCAL_DOC_TO_MD_MIN_PAGE_CHARS` | `40` | shorter layers go to OCR unless clearly readable (`min_readable_chars`, 3 chars: "Page 1" stays text) |
| image size limit | `--min-image-px` | `LOCAL_DOC_TO_MD_MIN_IMAGE_PX` | `150` | smaller embedded images are ignored |
| embedded images | `--no-embedded-images` / `--embedded-images` | `LOCAL_DOC_TO_MD_OCR_EMBEDDED_IMAGES=false` | on | OCR images on text-layer pages |
| rotations | `--no-rotations` / `--rotations` | `LOCAL_DOC_TO_MD_TRY_ROTATIONS=false` | on | retry rotated when upright OCR is unusable |
| page numbers | `--drop-page-numbers` / `--keep-page-numbers` | `LOCAL_DOC_TO_MD_KEEP_PAGE_NUMBERS=false` | keep | drop standalone page-number lines from OCR text |
| recursion | `--no-recursive` / `--recursive` | - | on | folder runs include sub-folders |
| resume | `--resume`, `--quick-hash` | - | off | reuse unchanged results (see below) |

Language names are never hard-coded: the default is `eng`, Russian is `--lang rus+eng`.
`local-doc-to-md settings` prints the resolved values.

## doctor

```bash
local-doc-to-md doctor
local-doc-to-md doctor --lang rus+eng --tessdata /path/to/tessdata
local-doc-to-md doctor --json
```

Real output on the test machine (Tesseract 5.4.0 with English data only):

```
local-doc-to-md 0.1.1 | doctor
Python: 3.12.4 (Windows-11-10.0.26100-SP0)
  pymupdf  2.2
  PIL      12.3.0
  docx     1.2.0
Tesseract: C:\Program Files\Tesseract-OCR\tesseract.exe
  version: tesseract v5.4.0.20240606
  languages installed: eng, osd
  languages requested: eng
  tessdata: (Tesseract default)
pdftotext: C:\Program Files\Git\mingw64\bin\pdftotext.EXE
Default OCR language: eng | dpi: 300 | min page chars: 40
OCR: ready
Text documents (PDF with a text layer, DOCX, HTML, TXT): ready
Images / scans: ready
```

When the requested model is missing (`doctor --lang rus+eng` on that machine):

```
  languages installed: eng, osd
  languages requested: rus+eng
...
OCR: NOT ready - language model(s) not found: rus (run `tesseract --list-langs`)
Text documents (PDF with a text layer, DOCX, HTML, TXT): ready
Images / scans: will be skipped or reported as needing OCR
```

Exit code 0 means text documents can be converted and OCR is ready; 1 points at the problem. A
non-zero exit code from `tesseract --version`, `--list-langs` or recognition is treated as a
failure; stderr is never parsed as a language list. In `--json` the `ocr` object has `available`,
`reason` (`not-found` | `exec-error` | `langs-unknown` | `missing-langs`), `languages_known`,
`languages_installed`, `requested_languages`, `error`.

## CLI

```bash
# one file
local-doc-to-md convert report.pdf
local-doc-to-md convert report.pdf -o out

# a folder (recursive by default), Russian OCR
local-doc-to-md convert ./documents -o ./markdown --lang rus+eng

# only the top folder
local-doc-to-md convert ./documents -o ./markdown --no-recursive

# reuse unchanged results after adding new files
local-doc-to-md convert ./documents -o ./markdown --resume
local-doc-to-md convert ./documents -o ./markdown --resume --quick-hash

# settings and diagnostics
local-doc-to-md settings
local-doc-to-md doctor --json
```

If `-o` is omitted the output goes to a sibling folder: `report_md/` for `report.pdf`, or
`documents_md/` for the folder `documents`. The output folder may not be the source folder or lie
inside it. Source files are opened read-only and never modified.

### Output layout

```
markdown/
├─ 00_report.txt          readable summary (one block per file)
├─ 00_report.json         the same as structured data + totals
├─ report.pdf.md          Markdown for documents/report.pdf
├─ report.pdf.report.json per-file report (method, pages, review list, images, OCR call count)
└─ report.pdf.meta.json   resume metadata: schema 2, source fingerprint, settings, environment, version
```

Sub-folders are mirrored. Every file is written to a temp file in the output folder and moved into
place with one atomic rename. For PDF the body is streamed page by page into a temp file; the
header is then written into a second temp file, the body is copied there in chunks, and that file
replaces the final Markdown - there is no reserved header area and no size limit for the header.
An interrupted run leaves no half-written Markdown and no `.tmp_*` files; the previous outputs stay.

### `--resume`

A file is skipped only when **all** of these match the stored `.meta.json`:

- schema version (2), converter version;
- source fingerprint: SHA-256 of the whole file and its size (computed once per file and reused
  for the conversion). `--quick-hash` hashes the first 4 MiB only; size is compared separately;
- settings fingerprint, now including `keep_page_numbers`; it does not include binary paths;
- environment facts recorded at conversion time (`environment`): whether the requested OCR language
  models are installed (`ocr_available`, `ocr_languages`) and whether `pdftotext` is available
  (`pdftotext`). The Tesseract status is probed once per run, not per page;
- Markdown, `.report.json` and `.meta.json` all exist, are readable and not empty, and the report
  inside the metadata equals the report file.

So an edited file with the same name and page count is converted again; changing `--lang`,
`--dpi`, `--drop-page-numbers` or the pdftotext availability redoes the affected files. Example:
a scan converted with `--lang rus+eng` on a machine without the Russian model is `review`
(`skipped`); after installing `rus.traineddata`, `--resume` converts it again. A missing or damaged
report/metadata counts as an interrupted write and the file is converted again.

## Python API

```python
from local_doc_to_md import Settings, convert_file, convert_path, render_markdown

# one file, in memory
doc = convert_file("scan.pdf")                      # Settings.from_env() by default
print(doc.status)                                   # ok | review | error
print(doc.pages_ocr, doc.pages_review)
print(doc.report())                                 # dict: method, pages, review kinds, images, stats
print(render_markdown(doc)[:500])                   # header + body

# with explicit settings
s = Settings(ocr_languages="rus+eng", dpi=300, min_page_chars=40)
doc = convert_file("scan.pdf", s)

# folder -> disk
summary = convert_path("documents", "markdown", settings=s, resume=True)
print(summary.ok, summary.totals)                   # totals: files, converted, up_to_date, errors, ocr_calls, seconds
for o in summary.outcomes:
    print(o.kind, o.source, o.report.get("status"), o.report.get("pages_review"))
```

`convert_path(..., resume=False, full_hash=True, recursive=True, on_result=callback)` accepts an
optional progress callback.

## Markdown format and report

Digital page and scanned page in one file:

```markdown
# scan.pdf

- **source:** `scan.pdf`
- **type:** PDF, 6528463 bytes
- **pages:** 2
- **method:** text layer: 1 page; OCR: 1 page
- **pages to review:** none
- **pages with OCR:** 2

> Extracted offline. Text-layer parts are reproduced as extracted; parts marked OCR must be checked against the original.

---

## Page 1

Quarterly report 2026
Revenue grew in every region.

## Page 2

_[Page 2: OCR (Tesseract eng, dpi 300) - no text layer. Verify against the original.]_

Quarterly sales report 2026
Total amount 12500 EUR
Prepared for example use
```

Markers in the Markdown:

- `_[Page N: OCR (Tesseract ..., dpi ...) - <reason>. Verify against the original.]_` - page OCR
- `_[Image K on page N (...) - OCR of the visible part of the page, dpi 300. ...]_` - image OCR
- `_[Page N: empty page - no text layer, no images, no vector drawings; OCR found no text]_`
- `_[Page N: OCR returned no text, but the page contains vector drawing(s) (path) - it is NOT proven to be blank. ...]_`
- `_[... The rejected text layer is shown below for MANUAL CHECKING ONLY ...]_` followed by
  `#### Unconfirmed text layer, page N - manual check required` and a fenced block
- `_[Page N: OCR is unavailable (...)]_`, `_[Page N: OCR failed (...)]_`, `_[Page N: the page could not be processed (...)]_`
- `_[Image K on page N: could not be read (...)]_`, `... OCR returned no text ...`

Page kinds in the report: `layer` (text layer), `ocr` (OCR text accepted), `ocr-short` (shorter
than `min_ocr_chars`, kept), `unreadable` (OCR text not plausible), `review` (OCR text but
pictures/vector drawings present), `empty`, `empty-layer`, `ocr-failed` (engine failure),
`failed`, `skipped` (OCR unavailable; the rejected layer is kept for manual checking if any).

Document status: `ok`, `review`, `error`. `review` means: a page needs a look (any page kind other
than `layer`, `ocr`, `empty-layer`, or an `ocr-short` page), or an embedded image needs OCR but was
not recognised (`image-short`, `image-empty`, `image-failed`, `skipped-no-ocr`). With
`--no-embedded-images` images are deliberately not OCR-ed and do not cause `review`.
The per-file JSON report then contains `"images_ok": false`, `"images_note"`, the `images` list
(`status`: `recognised` | `short` | `no-text` | `failed` | `ocr-unavailable` | `covered`) and a
top-level `note`.

`00_report.txt` example (real run on the synthetic suite):

```
local-doc-to-md 0.1.0 | ocr_languages=eng dpi=300 min_page_chars=40 try_rotations=True ocr_embedded_images=True

TOTAL: files=10 converted=10 up-to-date=0 errors=0 | OCR calls=7 | 2.50 s

ok | digital_multi.pdf | text layer: 3 pages | digital_multi.pdf.md
    pages with OCR: none
    pages to review: none
review | empty.pdf | not extracted: 1 page | empty.pdf.md
    pages with OCR: none
    pages to review: 1 (1=empty)
ok | mixed.pdf | text layer: 1 page; OCR of 1 embedded image | mixed.pdf.md
    pages with OCR: none
    pages to review: none
ok | scan_1page.pdf | OCR: 1 page | scan_1page.pdf.md
    pages with OCR: 1
    pages to review: none
```

## Local guarantee

The package contains no LLM calls, no HTTP client and no telemetry. The only external programs it
starts are `tesseract` and (optionally) `pdftotext`, both local binaries. HTML is parsed with the
standard-library parser without fetching anything, including external styles, images or scripts.
Files are opened read-only; outputs are written under the chosen `-o` folder only.

## Tested environment and test suite

Measured on Windows 11, Python 3.12.4, PyMuPDF 2.2, Pillow 12.3.0, python-docx 1.2.0,
Tesseract 5.4.0 (English model), pdftotext 4.00:

```bash
pip install -e .[dev]
pytest            # 74 passed, 2 skipped (POSIX-only fake-tesseract script tests)
```

| Test group | What is verified |
|---|---|
| `tests/test_formats.py` | digital PDF stays on the text layer with 0 OCR calls; page numbers preserved; short readable layer is text, not a scan; empty page; DOCX table -> Markdown table; HTML ignores scripts/styles and converts tables; TXT UTF-8 and CP1251; `pdftotext -layout` columns |
| `tests/test_ocr_pdf.py` | scan page = exactly 1 Tesseract call (the full-page image is not OCR-ed again); rotations; rotated PDF scan; mixed page = text layer + OCR of the embedded image only; embedded images can be switched off; DOCX embedded image OCR; missing Tesseract does not block text files |
| `tests/test_no_ocr.py` | text pages never call OCR; scan pages without Tesseract are `skipped`; rotations not tried for good upright text, tried for gibberish; `pdftotext` failure and page-count mismatch are reported and PyMuPDF is used |
| `tests/test_resume_cli.py` | `--resume` skips unchanged files; detects a changed source (same name, same page count, restored mtime); settings changes; `--quick-hash`; output overlap rejected; corrupt PDF -> `error`; CLI `convert`/`doctor`/`settings` |
| `tests/test_regressions_011.py` | 0.1.1 fixes: Cyrillic file name and a 200-page scan (header > 800 chars) keep `## Page 1`; header > 4000 chars; atomic publish from header + chunked body; HTML empty cells, cell with paragraphs/`<br>`, nested table; DOCX identical rows kept; short image OCR kept and flagged (PDF and DOCX); rejected layer kept and marked when OCR is missing or fails; Tesseract exit codes and stderr not parsed as languages; unique temp folders and cleanup after error/timeout; vector page vs blank page; image OCR failure / unavailable -> `review` + JSON; CLI flags vs environment; `keep_page_numbers` in the key; resume after a language model appears; resume when pdftotext is toggled; Tesseract probe once per run; quick hash reads 4 MiB only and the file is hashed once; missing/corrupt outputs and interrupted writes; blank page inside `pdftotext` output; layout preferred when words are equal; no temp folder left when a PDF cannot be opened |

### Benchmark on the synthetic suite

Ten generated files (3-page digital PDF, 3-page scan with one upside-down page, 1-page scan,
1-page scan as PNG, mixed page, short-layer page, empty page, DOCX with a table, HTML, TXT):

| Run | Files | Converted | OCR calls | Time |
|---|---|---|---|---|
| cold | 10 | 10 | 7 | 2.5 s |
| `--resume`, nothing changed | 10 | 0 | 0 | 0.00 s |

The empty page finished with status `review` (no text layer, no images, nothing to OCR). These numbers
are only for this machine and these synthetic files; they are not a promise about real scans.

## Limitations

- Legacy `.doc`, `.rtf`, `.xlsx`, `.odt`, `.eml` are listed in the report as unsupported (save as `.docx`).
- Scanned tables are returned as plain OCR text; structure is not reconstructed.
- Mixed-language pages rely on Tesseract's language string (`rus+eng` etc.); only installed models are used.
- Encrypted PDFs that need a password and damaged PDFs are reported as `error`.
- The rotation retry uses word-shape heuristics; a page can still come out rotated if the upright
  gibberish happens to look like words. Inspect the page image or rotate the PDF first.
- `--quick-hash` only hashes the first 4 MiB (plus size), so a change deep inside a big file can be missed.
- An embedded image that is fully hidden behind accepted text-layer text is `covered` and not OCR-ed.
- A page inside the file that is blank is `empty`; `pdftotext` output is split so its trailing form
  feed belongs to the last page, not to an extra page.
- Output names: `<name>.md`, `<name>.report.json`, `<name>.meta.json`. Two sources with the same stem
  in one folder (e.g. `a.pdf` and `a.docx`) get `a.pdf.md` / `a.docx.md`.
- Tested only on Windows 11 with the versions above. Linux and macOS were not run.
- No GitHub Actions workflow is included; see [ROADMAP.md](ROADMAP.md).

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `OCR: NOT ready - tesseract executable not found` | Tesseract is not on PATH | install Tesseract, or pass `--tesseract C:\...\tesseract.exe` / `--tessdata <folder>` |
| `OCR: NOT ready - language model(s) not found: rus` | the model is not installed | install `rus.traineddata` (e.g. `tesseract-ocr-rus`), point `--tessdata` to its folder |
| scan pages become `skipped` | OCR unavailable or language model missing (`doctor` shows it) | see above |
| pages with a rejected text layer show "MANUAL CHECKING ONLY" | the layer was unreadable and OCR found nothing | look at the page image; the kept layer is not reliable text |
| a picture is listed as `image-short` | OCR of the picture gave only a few characters | kept on purpose; compare with the original |
| `pdftotext is not installed` note in the report | poppler is missing; text layer taken from PyMuPDF | install poppler or ignore the note |
| `error: output folder must not overlap the source folder` | `-o` points inside the input folder | choose another `-o` |
| `--resume` redoes files | source, settings, environment, version or schema changed; or an output file is missing/damaged | expected; nothing to fix |
| PowerShell/cmd shows garbled Cyrillic | console code page | `chcp 65001` or set `PYTHONUTF8=1` |

## License

**AGPL-3.0-or-later** - see [LICENSE](LICENSE). The licence is compatible with PyMuPDF's AGPL terms:
whoever distributes or runs a modified version as a network service must publish the source. Artifex
also sells a commercial PyMuPDF licence if AGPL is not acceptable for a particular use.

Dependencies keep their own licences (table above): `pymupdf` AGPL-3.0 / commercial, `Pillow` MIT-CMU,
`python-docx` MIT, `lxml` BSD-3-Clause, Tesseract Apache-2.0, poppler `pdftotext` GPL (separate
program, called via a process, not linked). `pytesseract` is no longer a dependency.
The code was written for this repository; no third-party source files were copied. Tesseract language
models are installed by the user and are not part of the repository.
