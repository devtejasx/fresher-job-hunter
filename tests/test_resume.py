"""Reading an uploaded resume."""

import io

import pytest
from pypdf import PageObject, PdfReader, PdfWriter
from pypdf.annotations import Link

from web.resume import ResumeError, read_pdf, text_from_pdf

RESUME = ("Asha Example", "B.Tech Computer Science, Example University, 2023 - 2027", "CGPA: 8.1",
          "Skills: Python, Java, SQL, React")


def pdf(*lines: str) -> bytes:
    """The smallest PDF that holds some lines of text."""
    text = "BT /F1 12 Tf 14 TL 40 800 Td " + " ".join(f"({line}) '" for line in lines) + " ET"
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        "/Resources << /Font << /F1 5 0 R >> >> >>",
        f"<< /Length {len(text)} >>\nstream\n{text}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    file, places = "%PDF-1.4\n", []
    for number, content in enumerate(objects, 1):
        places.append(len(file))
        file += f"{number} 0 obj\n{content}\nendobj\n"
    table = "".join(f"{place:010d} 00000 n \n" for place in places)
    return (f"{file}xref\n0 6\n0000000000 65535 f \n{table}"
            f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{len(file)}\n%%EOF").encode("latin-1")


def locked(data: bytes, password: str) -> bytes:
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    writer.encrypt(password, "owner", algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def test_the_text_comes_out():
    text = text_from_pdf(pdf(*RESUME))
    assert all(line in text for line in RESUME)


def test_half_characters_are_dropped(monkeypatch):
    monkeypatch.setattr(PageObject, "extract_text", lambda self: "Asha\ud800 Rao\0, Python, SQL and many other skills for work")
    assert read_pdf(pdf(*RESUME)).text.startswith("Asha Rao, Python")


def test_links_behind_words_are_found_and_strange_ones_do_no_harm():
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf(*RESUME))))
    writer.add_annotation(0, Link(rect=(0, 0, 9, 9), url="https://github.com/asha-codes"))
    writer.add_annotation(0, Link(rect=(0, 0, 9, 9), target_page_index=0))
    out = io.BytesIO()
    writer.write(out)
    assert read_pdf(out.getvalue()).links == ("https://github.com/asha-codes",)


def test_only_opening_without_a_password_is_possible():
    assert "Python" in text_from_pdf(locked(pdf(*RESUME), ""))     # "no printing" and the like
    with pytest.raises(ResumeError, match="locked"):
        text_from_pdf(locked(pdf(*RESUME), "secret"))


@pytest.mark.parametrize("data, reason", [
    (b"", "not a PDF"),
    (b"PK\x03\x04 a Word file", "not a PDF"),
    (b"%PDF-1.7 and then nothing useful", "could not be read"),
    (pdf(*RESUME)[:300], "could not be read|picture"),              # cut off half way
    (pdf(" "), "picture"),
])
def test_files_that_do_not_work_are_explained(data, reason):
    with pytest.raises(ResumeError, match=reason):
        text_from_pdf(data)
