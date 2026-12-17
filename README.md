# local-doc-to-md

Convert PDF, DOCX, HTML, TXT and image files to Markdown **locally**. Text is taken straight
from PDF layers and office formats; **Tesseract OCR runs only where it is needed** - scanned
pages, unreadable text layers and large embedded images. Every output states where the text came
from, and every page that deserves a human look is listed separately.

No LLM, no cloud API, no network requests: documents never leave the machine.

> License: **AGPL-3.0-or-later** (see [LICENSE](LICENSE) and the [License](#license) section).

## What it does

| Input | Default path | OCR used when |
|---|---|---|
| PDF | text layer via PyMuPDF; `pdftotext -layout` when available and better for layout | the page layer is shorter than `--min-page-chars` (40) or fails the letter/plausibility checks; large images on text-layer pages are OCR-ed separately |
| DOCX | python-docx (paragraphs, headings, lists, tables -> Markdown tables) | images stored in the file |
| HTML | Python standard-library parser; scripts/head ignored | never |
| TXT | read as UTF-8 (with BOM), UTF-8, or CP1251 | never |
| PNG/JPG/TIFF/BMP/WEBP | OCR | always |

Embedded images on a page that was OCR-ed as a whole are **not** OCR-ed a second time: the
rendered page already contains them. Rotated recognition (180 degrees, then quarter turns) is
attempted only when the upright OCR result is unusable - empty, too short or word-shape gibberish -
and only if rotations are enabled.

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
| Python package `PyMuPDF` (`pymupdf`) | yes, for PDF | page tree, text layer, rendering, image extraction | **AGPL-3.0** or Artifex commercial licence (metadata of the installed 2.2: "Dual Licensed - GNU AFFERO GPL 3.0 or Artifex Commercial License") |
| Python package `Pillow` | yes (used for images and OCR rotations) | opening, rotating rendered pages/images; reads image files | MIT-CMU |
| Python package `python-docx` (pulls `lxml`, `typing_extensions`) | for DOCX | paragraphs, headings, tables | MIT (`lxml`: BSD-3-Clause) |
| Python package `pytesseract` | installed with the package, **not imported** | declared because the reference environment had it; the CLI runs the `tesseract` binary itself | Apache-2.0 |
| `tesseract` binary (5.x) and language data (`eng`, optionally `rus`, ...) | for OCR only | OCR engine | Apache-2.0 |
| `pdftotext` (poppler) | optional | better layout of digital PDFs | GPL-2.0+ (poppler); called as a separate program, not linked |
| Legacy `.doc` | - | unsupported; save as `.docx` | |

Python standard library modules (`html.parser`, `zipfile`, `subprocess`, `hashlib`, `json`, `argparse`, ...)
cover HTML, the resume metadata and the rest - no extra packages.

Without the `tesseract` binary everything else still works: pages that need OCR are marked as
skipped and listed under "pages to review".

**Planned simplification:** `pytesseract` is not imported anywhere. It is kept in `dependencies`
only so the published package matches the environment the tests were run in; it can be dropped
from `pyproject.toml` before the first release (no code change needed).

## Configuration

All settings can be given as CLI flags or environment variables (`LOCAL_DOC_TO_MD_<NAME>`):

| Setting | Env | Default | Meaning |
|---|---|---|---|
| `--lang` / `--ocr-lang` | `LOCAL_DOC_TO_MD_OCR_LANGUAGES` | `eng` | Tesseract language string, e.g. `rus+eng` for Russian + English |
| `--tessdata` | `LOCAL_DOC_TO_MD_TESSDATA_DIR` | Tesseract default | folder with `*.traineddata` |
| `--tesseract` | `LOCAL_DOC_TO_MD_TESSERACT_CMD` | search PATH, usual install paths | Tesseract executable |
| `--pdftotext` | `LOCAL_DOC_TO_MD_PDFTOTEXT_CMD` | search PATH | `pdftotext` path; `""` disables it |
| `--dpi` | `LOCAL_DOC_TO_MD_DPI` | `300` | render resolution for OCR |
| `--min-page-chars` | `LOCAL_DOC_TO_MD_MIN_PAGE_CHARS` | `40` | shorter text layers go to OCR, unless clearly readable (see `min_readable_chars`, default 3 characters: "Page 1" stays text) |
| `--min-image-px` | `LOCAL_DOC_TO_MD_MIN_IMAGE_PX` | `150` | embedded images smaller than this are ignored |
| `--no-embedded-images` | `LOCAL_DOC_TO_MD_OCR_EMBEDDED_IMAGES=false` | on | do not OCR images on text-layer pages |
| `--no-rotations` | `LOCAL_DOC_TO_MD_TRY_ROTATIONS=false` | on | never retry rotated |
| `--drop-page-numbers` | `LOCAL_DOC_TO_MD_KEEP_PAGE_NUMBERS=false` | keep | drop standalone page-number lines from OCR text |
| `--resume` / `--quick-hash` | - | off | reuse unchanged results (see below) |

Language names are never hard-coded: the default is `eng`, Russian is `--lang rus+eng`.

## doctor

```bash
local-doc-to-md doctor
local-doc-to-md doctor --lang rus+eng --tessdata /path/to/tessdata
local-doc-to-md doctor --json
```

Example (machine with PyMuPDF and Tesseract, English data only):

```
local-doc-to-md 0.1.0 | doctor
Python: 3.12.4 (Windows-11-10.0.26100-SP0)
  pymupdf  2.2
  PIL      12.3.0
  docx     1.2.0
Tesseract: C:\Program Files\Tesseract-OCR\tesseract.exe
  version: tesseract v5.4.0.20240606
  languages installed: eng, osd
  languages requested: rus+eng
  tessdata: C:/.../tessdata
pdftotext: C:\Program Files\Git\mingw64\bin\pdftotext.EXE
Default OCR language: rus+eng | dpi: 300 | min page chars: 40
OCR: ready
Text documents (PDF with a text layer, DOCX, HTML, TXT): ready
Images / scans: ready
```

Exit code 0 means text documents can be converted and OCR is usable; 1 points at the problem.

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
├─ report.pdf.report.json per-file report (method, pages, review list, OCR call count)
└─ report.pdf.meta.json   resume metadata: source fingerprint, settings, converter version
```

Sub-folders are mirrored. All three files are written atomically (temp file + rename), so an
interrupted run never leaves a half-written Markdown file.

### `--resume`

A file is skipped only when **all** of these match the stored `.meta.json`:

- source fingerprint: bytes changed => size or SHA-256 changes (SHA-256 of the whole file by
  default; `--quick-hash` compares size + first 4 MiB only);
- settings fingerprint: language, dpi, thresholds, rotation/embedded-image switches, etc.;
- converter version;
- the Markdown file still exists and the previous run did not end with `status: error`.

So an edited file with the same name and the same page count is converted again, and a run with
different `--lang` or `--dpi` redoes affected files. Unchanged files cost one hash + one small
meta read and zero OCR calls.

## Python API

```python
from local_doc_to_md import Settings, convert_file, convert_path, render_markdown

# one file, in memory
doc = convert_file("scan.pdf")                      # Settings.from_env() by default
print(doc.status)                                   # ok | review | error
print(doc.pages_ocr, doc.pages_review)
print(doc.report())                                 # dict: method, pages, stats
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

Special markers: `_[Page N: empty page ...]_`, `_[Page N: OCR returned no text. The rejected text
layer is kept below ...]_`, `_[Page N: OCR is unavailable ...]_`, `_[Page N: OCR failed ...]_`,
`_[Page N: the page could not be processed ...]_`, `_[Image K on page N ... - OCR ...]_`.

Page kinds in the report: `layer` (text layer), `ocr` (OCR text accepted), `ocr-short` (OCR text
shorter than `min_ocr_chars` - kept, flagged), `unreadable` (OCR text not plausible), `review`
(rejected layer kept for manual check because OCR returned nothing), `empty` (nothing readable),
`empty-layer`, `ocr-failed`, `failed`, `skipped`.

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

`status` is `ok`, `review` (at least one page/part needs checking) or `error`.

## Local guarantee

The package contains no LLM calls, no HTTP client and no telemetry. The only external programs it
starts are `tesseract` and (optionally) `pdftotext`, both local binaries. HTML is parsed with the
standard-library parser without fetching anything, including external styles, images or scripts.
Files are opened read-only; the JSON/Markdown outputs are written under the chosen `-o` folder only.

## Tested environment and test suite

Measured on Windows 11, Python 3.12.4, PyMuPDF 2.2, Pillow 12.3.0, python-docx 1.2.0,
Tesseract 5.4.0 (English model), pdftotext 4.00:

```bash
pip install -e .[dev]
pytest            # 42 passed
```

| Test group | What is verified |
|---|---|
| `tests/test_formats.py` | digital PDF stays on the text layer with 0 OCR calls; page numbers preserved; short readable layer is text, not a scan; empty page is `empty`/`review`, not `error`; DOCX table -> Markdown table (with escaped `|`); HTML ignores scripts/styles and converts `<table>` rows to a Markdown table; TXT UTF-8 and CP1251; `pdftotext -layout` columns |
| `tests/test_ocr_pdf.py` | scan page = exactly 1 Tesseract call (the full-page image is not OCR-ed again); rotations (90, -90, 180 degrees); rotated PDF scan; mixed page = text layer + OCR of the embedded image only; embedded images can be switched off; DOCX embedded image OCR; missing Tesseract does not block text files; missing language model is reported, not crashed |
| `tests/test_no_ocr.py` | text pages never call OCR; scan pages without Tesseract are flagged `skipped`; short OCR results are kept and flagged; rotations are not tried for good upright text; rotations are tried for gibberish; `pdftotext` failure and page-count mismatch are reported and PyMuPDF is used |
| `tests/test_resume_cli.py` | `--resume` skips unchanged files; detects a changed file with the same name and page count (even with restored mtime); detects changed settings; `--quick-hash`; output folder inside the source is rejected; `.bin` ignored, `.doc` reported; corrupt PDF and encrypt-password-free broken file -> `error`; CLI `convert`/`doctor`/`settings` |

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
  gibberish happens to look like words. Then it is visible in the Markdown (`esn ajdwexe ...`) and
  re-run with `--no-rotations` off or inspected manually.
- `--quick-hash` only hashes the first 4 MiB (plus size), so a change deep inside a big file can be missed.
- Output names: `<name>.md`, `<name>.report.json`, `<name>.meta.json`. Two sources with the same stem
  in one folder (e.g. `a.pdf` and `a.docx`) get `a.pdf.md` / `a.docx.md`; the report sidecars use the
  same stem.
- Tested only on Windows 11 with the versions above. Other operating systems were not run.
- No GitHub Actions workflow is included; the README shows the commands.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `OCR: NOT available - tesseract executable not found` | Tesseract is not on PATH | install Tesseract, or pass `--tesseract C:\...\tesseract.exe` / `--tessdata <folder>` |
| scan pages become `skipped` | OCR unavailable or language model missing (`doctor` shows it) | install the model (`rus.traineddata` for `--lang rus+eng`) |
| `pdftotext is not installed` note in the report | poppler is missing; text layer taken from PyMuPDF | install poppler or ignore the note |
| A page is marked `ocr-short` / `unreadable` | OCR gave little or implausible text | open the page image, re-run with another `--dpi` or `--lang` |
| A scan stays sideways after OCR | upright OCR text looked like plain words | rotations are on by default - inspect the page image or rotate the PDF first and re-run |
| `error: output folder must not overlap the source folder` | `-o` points inside the input folder | choose another `-o` |
| `--resume` redoes everything | settings or converter version changed, or the Markdown/meta was deleted | expected; nothing to fix |
| PowerShell/cmd shows garbled Cyrillic | console code page | `chcp 65001` or set `PYTHONUTF8=1` |

## License

**AGPL-3.0-or-later** - see [LICENSE](LICENSE). The licence is compatible with PyMuPDF's AGPL terms:
whoever distributes or runs a modified version as a network service must publish the source. Artifex
also sells a commercial PyMuPDF licence if AGPL is not acceptable for a particular use.

Dependencies keep their own licences (table above): `pymupdf` AGPL-3.0 / commercial, `Pillow` MIT-CMU,
`python-docx` MIT, `lxml` BSD-3-Clause, `pytesseract` Apache-2.0 (declared, not imported), Tesseract
Apache-2.0, poppler `pdftotext` GPL (separate program, called via a process, not linked).
Enabling `--pdftotext` on a machine distributes nothing; if you redistribute a bundled binary, check
poppler's GPL obligations separately.

The code was written for this repository; no third-party source files were copied. Tesseract language
models are installed by the user and are not part of the repository.
