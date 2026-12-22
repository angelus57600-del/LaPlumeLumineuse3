"""Load a book from disk: extraction → cleaning → segments → analysis."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .analysis import BookAnalysis, analyze_book, detect_emotion
from .characters import parse_strict_characters
from .cleaning import prepare_book_text
from .extraction import read_file
from .segmentation import Segment


@dataclass
class LoadedBook:
    """Everything the reader needs about an opened book."""

    path: str
    text: str
    segments: list[Segment]
    analysis: BookAnalysis
    mode: str = "auto"

    @property
    def word_count(self) -> int:
        """Number of words in the cleaned text."""
        return len(self.text.split())

    @property
    def format_label(self) -> str:
        """File format in capitals (PDF, EPUB…)."""
        return Path(self.path).suffix.upper().lstrip(".") or "TXT"


def load_book(path: str) -> LoadedBook:
    """Read and prepare a book. Raises on unreadable files."""
    prepared = prepare_book_text(read_file(path))
    parsed = parse_strict_characters(prepared, detect_emotion)
    analysis = analyze_book(parsed.display_text, characters_override=parsed.characters)
    return LoadedBook(path, parsed.display_text, parsed.segments, analysis, mode=parsed.mode)
