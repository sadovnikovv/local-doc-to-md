# Roadmap

Not part of the 0.1.1 fix release. No new formats, heavy models, cloud APIs or telemetry are
planned here.

- **OCR cache for identical pictures.** The same stamp or header image appearing on many pages is
  OCR-ed once per occurrence. A content-addressed cache (hash of the rendered region) would save
  Tesseract calls on long documents.
- **Faster soft-mask detection in PDF.** `PdfConverter._is_soft_mask` scans all xrefs for every
  candidate image. Build the set of mask xrefs once per document instead of looping per image.
- **Selective re-run of `review` documents.** `--resume` re-runs a file whose environment facts
  changed (for example after a language model is installed) and files whose source, settings or
  version changed. A flag such as `--redo-review` could re-run only files that ended in `review`,
  for example after installing a better model or improving OCR heuristics.
- **CI.** A GitHub Actions workflow: run `pytest` on Windows, with Tesseract installed, and on
  Linux. Linux and macOS have not been tested yet.
