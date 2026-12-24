"""Get the text and links out of an uploaded resume (PDF).

The file is read in memory, used once and forgotten. It is never written to
disk and never logged.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

from pypdf import PageObject, PdfReader
from pypdf.errors import PyPdfError

MAX_RESUME_BYTES = 3 * 1024 * 1024
TOO_LARGE = "Please use a PDF smaller than 3 MB."
MAX_PAGES = 6                      # nobody reads further, and it limits the work
MAX_LINKS = 60
RESUME_SECONDS = 8                 # give up on a PDF that takes longer


class ResumeError(Exception):
    """The file could not be read. The message is shown to the visitor."""


@dataclass(frozen=True)
class Resume:
    text: str
    links: tuple[str, ...]         # behind words like "GitHub", so not in the text


# Damaged files fail in many ways inside a PDF library.
_BROKEN = (PyPdfError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError)


def _clean(text: str) -> str:
    """Without half characters and zeros: some PDFs have them, and they cannot be stored."""
    return text.encode("utf-8", "ignore").decode("utf-8").replace("\0", "")


def _links(page: PageObject) -> list[str]:
    try:
        notes = [note.get_object() for note in page.get("/Annots") or []]
        actions = [note.get("/A") for note in notes]
        found = [action.get_object().get("/URI") for action in actions if action]
        return [str(link) for link in found if link]
    except _BROKEN:
        return []                  # the text matters more


def read_pdf(data: bytes) -> Resume:
    """All text and links of a PDF.

    Raises:
        ResumeError: not a PDF, damaged, locked, or only pictures of text.
    """
    if b"%PDF-" not in data[:1024]:
        raise ResumeError("That file is not a PDF. Save your resume as PDF, or paste its text.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise ResumeError("This PDF is locked with a password. Paste its text instead.")
        pages = reader.pages[:MAX_PAGES]
        text = "\n".join(page.extract_text() or "" for page in pages)
        links = [link for page in pages for link in _links(page)]
    except ResumeError:
        raise
    except _BROKEN:
        raise ResumeError("This PDF could not be read. Paste its text instead.") from None
    if len(text.strip()) < 40:
        raise ResumeError("This PDF holds a picture of your resume, not text. Paste the text instead.")
    return Resume(_clean(text), tuple(dict.fromkeys(map(_clean, links)))[:MAX_LINKS])


def text_from_pdf(data: bytes) -> str:
    return read_pdf(data).text
