"""Get the text out of an uploaded resume (PDF).

The file is read in memory, used once and forgotten. It is never written to
disk and never logged.
"""

from __future__ import annotations

import io

from pypdf import PdfReader
from pypdf.errors import PyPdfError

MAX_RESUME_BYTES = 3 * 1024 * 1024
TOO_LARGE = "Please use a PDF smaller than 3 MB."
MAX_PAGES = 6                      # nobody reads further, and it limits the work


class ResumeError(Exception):
    """The file could not be read. The message is shown to the visitor."""


def text_from_pdf(data: bytes) -> str:
    """All text of a PDF.

    Raises:
        ResumeError: not a PDF, damaged, locked, or only pictures of text.
    """
    if b"%PDF-" not in data[:1024]:
        raise ResumeError("That file is not a PDF. Save your resume as PDF, or paste its text.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ResumeError("This PDF is locked with a password. Paste its text instead.")
        text = "\n".join(page.extract_text() or "" for page in reader.pages[:MAX_PAGES])
    except ResumeError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
        # Damaged files fail in many ways inside a PDF library.
        raise ResumeError("This PDF could not be read. Paste its text instead.") from None
    if len(text.strip()) < 40:
        raise ResumeError("This PDF holds a picture of your resume, not text. Paste the text instead.")
    return text
