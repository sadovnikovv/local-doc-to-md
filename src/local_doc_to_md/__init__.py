"""local-doc-to-md: local document-to-Markdown converter with optional Tesseract OCR."""

__version__ = "0.1.0"

from .config import Settings  # noqa: E402
from .convert import convert_file, convert_path, render_markdown  # noqa: E402
from .result import ConvertedDocument, PageRow  # noqa: E402

__all__ = ["__version__", "Settings", "convert_file", "convert_path", "render_markdown",
           "ConvertedDocument", "PageRow"]
