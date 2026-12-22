"""Text extraction from book files (TXT, MD, PDF, DOCX, EPUB, ODT, HTML…).

Heavy libraries are imported only when a matching file is opened, with a
clear French message telling how to install what is missing.
"""
from __future__ import annotations

import importlib
import re
from pathlib import Path
from typing import Any, Callable

SUPPORTED_EXTENSIONS = (
    ".txt", ".md", ".markdown", ".pdf", ".docx", ".epub", ".odt",
    ".html", ".htm", ".rtf", ".csv",
)
FILE_DIALOG_FILTER = (
    "Livres (*.txt *.md *.markdown *.pdf *.docx *.epub *.odt *.html *.htm *.rtf *.csv);;"
    "Tous les fichiers (*)"
)


class MissingDependency(RuntimeError):
    """Raised when an optional library needed for a format is not installed."""


def require(module: str, pip_name: str, feature: str) -> Any:
    """Import *module* or raise a readable error naming the pip package."""
    try:
        return importlib.import_module(module)
    except Exception as exc:  # ImportError, or broken native DLLs
        raise MissingDependency(
            f"{feature} n'est pas disponible.\nInstallez-le avec :\n\n    pip install {pip_name}\n"
        ) from exc


# ── Readers ──────────────────────────────────────────────────────────────────
def read_txt(path: str) -> str:
    """Plain text with a forgiving encoding fallback."""
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return Path(path).read_text(encoding=encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return Path(path).read_text(encoding="utf-8", errors="replace")


_PDF_TITLE_LINE = re.compile(
    r"""^(?:
        (?:Prologue|Épilogue|Epilogue|Préface|Preface|Avant[\s\-]propos|Introduction
          |Conclusion|Appendice|Annexe|Sommaire|Remerciements|Chapitre\s+\d+|Chapter\s+\d+)\b.*
      | [IVX]+\.\s+\S
      | —\s*.+\s*—\s*$
    )""",
    re.IGNORECASE | re.VERBOSE,
)


def postprocess_pdf_text(raw: str) -> str:
    """Surround PDF title lines with blank lines so they become paragraphs."""
    out: list[str] = []
    for line in raw.split("\n"):
        if line.strip() and _PDF_TITLE_LINE.match(line.strip()):
            if out and out[-1] != "":
                out.append("")
            out.extend([line, ""])
        else:
            out.append(line)
    return "\n".join(out)


def read_pdf(path: str) -> str:
    """PDF through PyMuPDF."""
    fitz = require("fitz", "pymupdf", "Le support PDF")
    with fitz.open(path) as doc:
        raw = "\n".join(page.get_text("text") for page in doc)
    return postprocess_pdf_text(raw)


def read_docx(path: str) -> str:
    """Word document through python-docx."""
    docx = require("docx", "python-docx", "Le support DOCX")
    return "\n\n".join(p.text for p in docx.Document(path).paragraphs if p.text.strip())


def read_epub(path: str) -> str:
    """EPUB through EbookLib + BeautifulSoup."""
    ebooklib = require("ebooklib", "EbookLib beautifulsoup4", "Le support EPUB")
    epub = require("ebooklib.epub", "EbookLib", "Le support EPUB")
    bs4 = require("bs4", "beautifulsoup4", "Le support EPUB")
    book = epub.read_epub(path)
    parts = []
    for item_id, linear in book.spine:
        item = book.get_item_with_id(item_id)
        if linear == "no" or item is None or item.get_type() != ebooklib.ITEM_DOCUMENT:
            continue
        soup = bs4.BeautifulSoup(item.get_content(), "html.parser")
        body = soup.body or soup
        for tag in body.find_all(["br", "p", "div", "li", "h1", "h2", "h3"]):
            tag.insert_after("\n")
        parts.append(body.get_text())
    return "\n\n".join(parts)


def read_odt(path: str) -> str:
    """OpenDocument text through odfpy, preserving paragraph and heading breaks."""
    teletype = require("odf.teletype", "odfpy", "Le support ODT")
    opendocument = require("odf.opendocument", "odfpy", "Le support ODT")
    doc = opendocument.load(path)
    blocks: list[str] = []

    def walk(node) -> None:
        qname = getattr(node, "qname", None)
        tag = qname[1] if isinstance(qname, tuple) and len(qname) > 1 else None
        if tag in ("p", "h"):
            content = teletype.extractText(node).strip()
            if content:
                blocks.append(content)
            return
        for child in getattr(node, "childNodes", ()):
            walk(child)

    walk(doc.text)
    return "\n\n".join(blocks)


def read_html(path: str) -> str:
    """HTML page through BeautifulSoup."""
    bs4 = require("bs4", "beautifulsoup4", "Le support HTML")
    content = Path(path).read_text(encoding="utf-8", errors="ignore")
    return bs4.BeautifulSoup(content, "html.parser").get_text("\n")


_MD_RULES: list[tuple[str, str]] = [
    (r"^\s*>{1,}\s*", ""),            # quotes
    (r"^\s*[-*+]\s+", ""),            # bullets
    (r"^\s*\d+\.\s+", ""),            # numbered lists
    (r"!\[.*?\]\(.*?\)", ""),         # images
    (r"\[(.*?)\]\(.*?\)", r"\1"),     # links
    (r"\[(.*?)\]\[.*?\]", r"\1"),     # reference links
    (r"`([^`]*)`", r"\1"),            # inline code
    (r"\*{3}(.+?)\*{3}", r"\1"), (r"_{3}(.+?)_{3}", r"\1"),
    (r"\*{2}(.+?)\*{2}", r"\1"), (r"_{2}(.+?)_{2}", r"\1"),
    (r"\*(.+?)\*", r"\1"), (r"(?<!\w)_(.+?)_(?!\w)", r"\1"),
    (r"(?<!\w)[*_]+(?!\w)", ""),      # orphan markers
]


def read_md(path: str) -> str:
    """Markdown with every formatting symbol removed before reading aloud."""
    lines = read_txt(path).replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    in_code = False
    for line in lines:
        if line.strip().startswith(("```", "~~~")):
            in_code = not in_code
            continue
        if in_code or re.match(r"^\s*[-*_]{3,}\s*$", line):
            continue
        if re.match(r"^\s*\|", line):
            if re.match(r"^\s*\|[\s\-:|]+\|\s*$", line):
                continue
            cells = [c.strip() for c in line.split("|") if c.strip()]
            if cells:
                out.append(", ".join(cells))
            continue
        heading = re.match(r"^#{1,6}\s+(.*)", line)
        if heading:
            line = heading.group(1)
        for pattern, repl in _MD_RULES:
            line = re.sub(pattern, repl, line)
        for entity, char in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&nbsp;", " "), ("&quot;", '"')):
            line = line.replace(entity, char)
        out.append(re.sub(r" {2,}", " ", line).strip())
    return "\n".join(out)


READERS: dict[str, Callable[[str], str]] = {
    ".pdf": read_pdf, ".docx": read_docx, ".epub": read_epub, ".odt": read_odt,
    ".html": read_html, ".htm": read_html, ".md": read_md, ".markdown": read_md,
}


def read_file(path: str) -> str:
    """Return the raw text of a book. RTF, CSV and unknown types are read as text.

    Raises MissingDependency or OSError so the caller can show the reason.
    """
    reader = READERS.get(Path(path).suffix.lower(), read_txt)
    return reader(path)
