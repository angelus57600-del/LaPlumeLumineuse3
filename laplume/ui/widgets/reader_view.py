"""Centre: the book text in a centred reading column (≤ 70 characters wide),
with a soft highlight on the segment being read and smooth scrolling."""
from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QPoint, QPointF, QPropertyAnimation, Qt, Signal
from PySide6.QtGui import (QColor, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen,
                           QTextBlockFormat, QTextCharFormat, QTextCursor)
from PySide6.QtWidgets import QLabel, QStackedWidget, QTextEdit, QVBoxLayout, QWidget

from laplume import APP_NAME
from laplume.ui import theme

PARAGRAPH_GAP = 14
INITIAL_SCALE = 1.9


class Ornament(QWidget):
    """Thin line fading at both ends with a small diamond in the middle."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(18)
        self.setFixedWidth(360)
        theme.manager().changed.connect(self.update)

    def paintEvent(self, _event) -> None:  # noqa: N802 (Qt API)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        accent = QColor(theme.manager().token("accent"))
        mid_x, mid_y, size = self.width() / 2, self.height() / 2, 5.0
        gradient = QLinearGradient(0, 0, self.width(), 0)
        faded = QColor(accent)
        faded.setAlpha(0)
        gradient.setColorAt(0.0, faded)
        gradient.setColorAt(0.5, accent)
        gradient.setColorAt(1.0, faded)
        painter.setPen(QPen(gradient, 1))
        painter.drawLine(QPointF(0, mid_y), QPointF(mid_x - size * 2.2, mid_y))
        painter.drawLine(QPointF(mid_x + size * 2.2, mid_y), QPointF(self.width(), mid_y))
        diamond = QPainterPath()
        diamond.moveTo(mid_x, mid_y - size)
        diamond.lineTo(mid_x + size, mid_y)
        diamond.lineTo(mid_x, mid_y + size)
        diamond.lineTo(mid_x - size, mid_y)
        diamond.closeSubpath()
        painter.setPen(QPen(accent, 1.4))
        painter.drawPath(diamond)
        painter.end()


class ReaderText(QTextEdit):
    """Read-only text that reports clicks as character positions."""

    position_clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("Reader")
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setFrameShape(QTextEdit.NoFrame)
        self.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        self.viewport().setCursor(Qt.IBeamCursor)
        self._press = QPoint()
        self._scroll_anim = QPropertyAnimation(self.verticalScrollBar(), b"value", self)
        self._scroll_anim.setDuration(260)
        self._scroll_anim.setEasingCurve(QEasingCurve.OutCubic)

    def mousePressEvent(self, event) -> None:  # noqa: N802 (Qt API)
        self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        super().mouseReleaseEvent(event)
        moved = (event.position().toPoint() - self._press).manhattanLength()
        if event.button() == Qt.LeftButton and moved < 6 and not self.textCursor().hasSelection():
            self.position_clicked.emit(self.cursorForPosition(event.position().toPoint()).position())

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.update_column()

    def update_column(self) -> None:
        """Keep a centred column of at most 70 average characters."""
        metrics = QFontMetricsF(self.font())
        column = metrics.averageCharWidth() * theme.READING_COLUMN_CHARS
        margin = max(theme.SPACE["xl"], (self.viewport().width() - column) / 2)
        root = self.document().rootFrame()
        fmt = root.frameFormat()
        fmt.setLeftMargin(margin)
        fmt.setRightMargin(margin)
        fmt.setTopMargin(theme.SPACE["xl"])
        fmt.setBottomMargin(self.viewport().height() / 2)
        root.setFrameFormat(fmt)

    def scroll_to_position(self, position: int) -> None:
        """Smoothly bring *position* to the upper third when it leaves the comfort zone."""
        cursor = QTextCursor(self.document())
        cursor.setPosition(min(position, max(0, self.document().characterCount() - 1)))
        rect = self.cursorRect(cursor)
        height = self.viewport().height()
        if height * 0.2 <= rect.top() <= height * 0.7:
            return
        bar = self.verticalScrollBar()
        target = max(bar.minimum(), min(bar.maximum(), bar.value() + rect.top() - int(height * 0.3)))
        self._scroll_anim.stop()
        self._scroll_anim.setStartValue(bar.value())
        self._scroll_anim.setEndValue(target)
        self._scroll_anim.start()


class ReaderView(QWidget):
    """Header (title + chapter) and the reading text, with a luminous welcome screen."""

    position_clicked = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._font_size, self._dyslexia = theme.BOOK_SIZE, False
        s = theme.SPACE
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self._stack = QStackedWidget()
        outer.addWidget(self._stack, 1)

        # Page 0: Welcome / empty state
        welcome = QWidget()
        welcome.setObjectName("WelcomeBox")
        wlay = QVBoxLayout(welcome)
        wlay.setContentsMargins(s["xxl"], s["xxl"], s["xxl"], s["xxl"])
        wlay.setSpacing(s["m"])
        wlay.addStretch(2)
        self._welcome_logo = QLabel()
        self._welcome_logo.setAlignment(Qt.AlignCenter)
        logo = theme.logo_pixmap(104)
        if not logo.isNull():
            self._welcome_logo.setPixmap(logo)
        wlay.addWidget(self._welcome_logo, 0, Qt.AlignHCenter)
        w_title = QLabel(APP_NAME)
        w_title.setObjectName("WelcomeTitle")
        w_title.setAlignment(Qt.AlignCenter)
        wlay.addWidget(w_title)
        w_sub = QLabel("LIRE  ·  ÉCOUTER  ·  EXPORTER")
        w_sub.setObjectName("WelcomeSubtitle")
        w_sub.setAlignment(Qt.AlignCenter)
        wlay.addWidget(w_sub)
        wlay.addWidget(Ornament(), 0, Qt.AlignHCenter)
        self._welcome_hint = QLabel("")
        self._welcome_hint.setObjectName("WelcomeHint")
        self._welcome_hint.setAlignment(Qt.AlignCenter)
        self._welcome_hint.setWordWrap(True)
        wlay.addWidget(self._welcome_hint)
        wlay.addStretch(3)
        self._stack.addWidget(welcome)

        # Page 1: Active book reader
        book_page = QWidget()
        layout = QVBoxLayout(book_page)
        layout.setContentsMargins(0, s["xl"], 0, 0)
        layout.setSpacing(s["s"])
        self.title = QLabel("")
        self.title.setObjectName("BookTitle")
        self.title.setAlignment(Qt.AlignCenter)
        self.title.setWordWrap(True)
        self.ornament = Ornament()
        self.chapter = QLabel("")
        self.chapter.setObjectName("ChapterLabel")
        self.chapter.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.title)
        layout.addWidget(self.ornament, 0, Qt.AlignHCenter)
        layout.addWidget(self.chapter)
        self.text = ReaderText()
        self.text.position_clicked.connect(self.position_clicked)
        layout.addWidget(self.text, 1)
        self._stack.addWidget(book_page)

        self._highlight: tuple[int, int] | None = None
        self._initial_at = -1
        theme.manager().changed.connect(self._reapply_highlight)
        theme.manager().changed.connect(self._apply_initial)
        self.set_font(self._font_size, False)
        self.show_message("Ouvrez un livre depuis la bibliothèque,\nou glissez un fichier (EPUB, PDF, DOCX, TXT) dans la fenêtre.")

    # ── Content ──────────────────────────────────────────────────────────────
    def set_book(self, text: str, title: str, first_text_at: int = -1) -> None:
        """Display a book; *first_text_at* is where the first read paragraph starts
        (its first letter becomes a coloured initial)."""
        self._highlight = None
        self._initial_at = first_text_at
        self.title.setText(title)
        self.ornament.show()
        self.chapter.setText("")
        self.text.setExtraSelections([])
        self.text.setPlainText(text)
        self._apply_paragraph_format()
        self._apply_initial()
        self.text.update_column()
        self.text.verticalScrollBar().setValue(0)
        self._stack.setCurrentIndex(1)

    def show_message(self, message: str) -> None:
        """Placeholder text (loading, errors, empty state)."""
        self._highlight = None
        self._initial_at = -1
        self.title.setText("")
        self.ornament.hide()
        self.text.setExtraSelections([])
        self._welcome_hint.setText(message)
        self._stack.setCurrentIndex(0)

    def set_chapter(self, chapter: str) -> None:
        """Discreet current-chapter label (hidden when it repeats the title)."""
        self.chapter.setText("" if chapter.strip() == self.title.text().strip() else chapter)

    def set_font(self, size: int, dyslexia: bool) -> None:
        """Book font size and dyslexia mode."""
        self._font_size, self._dyslexia = size, dyslexia
        self.text.setFont(theme.book_font(size, dyslexia))
        self.text.document().setDefaultFont(theme.book_font(size, dyslexia))
        self._apply_paragraph_format()
        self._apply_initial()
        self.text.update_column()

    def _apply_initial(self) -> None:
        """Coloured, larger first letter (« lettrine » kept in the text flow)."""
        if self._initial_at < 0 or self._initial_at >= self.text.document().characterCount() - 1:
            return
        cursor = QTextCursor(self.text.document())
        cursor.setPosition(self._initial_at)
        cursor.movePosition(QTextCursor.NextCharacter, QTextCursor.KeepAnchor)
        if not cursor.selectedText().isalpha():     # dialogue dash, quote… : no initial
            return
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(theme.manager().token("accent")))
        font = theme.book_font(self._font_size, self._dyslexia)
        font.setPixelSize(int(font.pixelSize() * INITIAL_SCALE))
        fmt.setFont(font)
        cursor.setCharFormat(fmt)

    def _apply_paragraph_format(self) -> None:
        """Line height 1.6 on text; the blank line between paragraphs becomes a small gap.

        The blank lines are kept in the document so character offsets stay
        identical to the segment offsets (highlight and click-to-read).
        """
        document = self.text.document()
        cursor = QTextCursor(document)
        cursor.beginEditBlock()
        text_fmt = QTextBlockFormat()
        size = self.text.font().pixelSize() if self.text.font().pixelSize() > 0 else theme.BOOK_SIZE
        text_fmt.setLineHeight(size * theme.LINE_HEIGHT, QTextBlockFormat.LineHeightTypes.MinimumHeight.value)
        text_fmt.setBottomMargin(0)
        gap_fmt = QTextBlockFormat()
        gap_fmt.setLineHeight(PARAGRAPH_GAP, QTextBlockFormat.LineHeightTypes.FixedHeight.value)
        block = document.begin()
        while block.isValid():
            cursor.setPosition(block.position())
            cursor.setBlockFormat(gap_fmt if not block.text().strip() else text_fmt)
            block = block.next()
        cursor.endEditBlock()

    # ── Highlight ────────────────────────────────────────────────────────────
    def highlight(self, start: int, end: int, scroll: bool = True) -> None:
        """Soft tinted background on the segment being read."""
        self._highlight = (start, end)
        self._reapply_highlight()
        if scroll:
            self.text.scroll_to_position(start)

    def clear_highlight(self) -> None:
        """Remove the reading highlight."""
        self._highlight = None
        self.text.setExtraSelections([])

    def _reapply_highlight(self) -> None:
        if not self._highlight:
            return
        start, end = self._highlight
        selection = QTextEdit.ExtraSelection()
        cursor = QTextCursor(self.text.document())
        last = max(0, self.text.document().characterCount() - 1)
        cursor.setPosition(min(start, last))
        cursor.setPosition(min(end, last), QTextCursor.KeepAnchor)
        selection.cursor = cursor
        selection.format.setBackground(QColor(theme.manager().token("highlight")))
        self.text.setExtraSelections([selection])
