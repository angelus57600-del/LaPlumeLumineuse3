"""Design system — the single source of truth for colours, type and spacing.

Design tokens come from assets/themes/*.json; this module turns them into a
Qt style sheet, registers the bundled fonts and recolours the Lucide icons.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from PySide6.QtCore import QByteArray, QObject, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from laplume.storage import paths

log = logging.getLogger(__name__)

# ── Type & spacing scale ─────────────────────────────────────────────────────
UI_FONT = "Inter"
BOOK_FONT = "Source Serif 4"
DYSLEXIA_FONT = "OpenDyslexic"
UI_SIZE = 13
PANEL_TITLE_SIZE = 15
BOOK_SIZE = 18
LINE_HEIGHT = 1.6
SPACE = {"xs": 4, "s": 8, "m": 12, "l": 16, "xl": 24, "xxl": 32}
RADIUS = 8
CARD_RADIUS = 12
BUTTON_HEIGHT = 36
PLAY_SIZE = 48
ANIMATION_MS = 150
READING_COLUMN_CHARS = 70

TOKEN_NAMES = ("bg", "surface", "surface_alt", "border", "text", "text_muted", "accent",
               "accent_text", "highlight", "success", "warning", "error")
FALLBACK = {"bg": "#14171C", "surface": "#1B1F26", "surface_alt": "#232832", "border": "#2E3440",
            "text": "#E6E9EF", "text_muted": "#A3ABB9", "accent": "#7AA2F7", "accent_text": "#0E1116",
            "highlight": "#2C3B57", "success": "#6CC08B", "warning": "#E5B567", "error": "#F28B82"}
CUSTOM_THEME = "Personnalisé"
CUSTOMIZABLE = {"bg": "Fond", "accent": "Accent", "text": "Texte"}


@dataclass
class Theme:
    """Named set of tokens."""

    name: str
    tokens: dict[str, str]
    dark: bool = True

    def __getitem__(self, key: str) -> str:
        return self.tokens.get(key, FALLBACK[key])


def load_themes() -> dict[str, Theme]:
    """Read every theme JSON file (fallback to the built-in night theme)."""
    themes: dict[str, Theme] = {}
    for file in sorted(paths.THEMES_DIR.glob("*.json")):
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
            themes[data["name"]] = Theme(data["name"], {**FALLBACK, **data["tokens"]}, data.get("dark", True))
        except (OSError, ValueError, KeyError) as exc:
            log.warning("Thème illisible %s : %s", file.name, exc)
    return themes or {"Nuit": Theme("Nuit", dict(FALLBACK))}


def register_fonts() -> None:
    """Load Inter, Source Serif 4 and OpenDyslexic from assets/fonts."""
    for file in list(paths.FONTS_DIR.glob("*.ttf")) + list(paths.FONTS_DIR.glob("*.otf")):
        if QFontDatabase.addApplicationFont(str(file)) < 0:
            log.warning("Police non chargée : %s", file.name)


def ui_font(size: int = UI_SIZE, bold: bool = False) -> QFont:
    """Interface font."""
    font = QFont(UI_FONT)
    font.setPixelSize(size)
    font.setWeight(QFont.DemiBold if bold else QFont.Normal)
    return font


def book_font(size: int = BOOK_SIZE, dyslexia: bool = False) -> QFont:
    """Font of the book text (OpenDyslexic in dyslexia mode, never below 17 px)."""
    font = QFont(DYSLEXIA_FONT if dyslexia else BOOK_FONT)
    font.setPixelSize(max(size, 17) if dyslexia else size)
    return font


def with_alpha(color: str, alpha: float) -> str:
    """'rgba(...)' string for a hex colour."""
    c = QColor(color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {alpha:.2f})"


def logo_pixmap(size: int) -> QPixmap:
    """Crisp HiDPI pixmap of the application logo, or empty pixmap when missing."""
    if not paths.LOGO_FILE.exists():
        return QPixmap()
    source = QPixmap(str(paths.LOGO_FILE))
    if source.isNull():
        return QPixmap()
    scaled = source.scaled(size * 2, size * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    scaled.setDevicePixelRatio(2)
    return scaled


def swatch_icon(bg: str, accent: str | None = None, size: int = 16) -> QIcon:
    """Crisp HiDPI rounded colour swatch (two-tone when *accent* is provided)."""
    icon = QIcon()
    for scale in (1, 2):
        px = size * scale
        pixmap = QPixmap(QSize(px, px))
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        margin = max(1, scale)
        rect = pixmap.rect().adjusted(margin, margin, -margin, -margin)
        if accent:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(rect, 4 * scale, 4 * scale)
            half = rect.adjusted(rect.width() // 2, 0, 0, 0)
            painter.setBrush(QColor(accent))
            painter.drawRoundedRect(half, 3 * scale, 3 * scale)
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(bg))
            painter.drawRoundedRect(rect, 4 * scale, 4 * scale)
        border = QColor("#FFFFFF") if QColor(bg).lightness() < 128 else QColor("#000000")
        border.setAlpha(70)
        painter.setPen(border)
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, 4 * scale, 4 * scale)
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        icon.addPixmap(pixmap)
    return icon


class ThemeManager(QObject):
    """Holds the current theme and notifies widgets when it changes."""

    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.themes = load_themes()
        self.current = self.themes.get("Améthyste") or next(iter(self.themes.values()))
        self._icon_cache: dict[tuple, QIcon] = {}
        self._svg_cache: dict[str, str] = {}

    @property
    def names(self) -> list[str]:
        """Theme names for the menu (custom colours last)."""
        order = ["Améthyste", "Clair", "Nuit", "Parchemin", "Fantasy", "Bleu moderne",
                 "Émeraude", "Rubis", "Soleil"]
        known = [n for n in order if n in self.themes]
        extras = [n for n in sorted(self.themes) if n not in order]
        return known + extras + [CUSTOM_THEME]

    def theme_colors(self, name: str, custom_colors: dict | None = None) -> tuple[str, str]:
        """Return ``(bg, accent)`` hex colours for a theme name."""
        if name == CUSTOM_THEME:
            base = self.themes.get("Nuit") or next(iter(self.themes.values()))
            merged = {**base.tokens, **(custom_colors or {})}
            return merged["bg"], merged["accent"]
        t = self.themes.get(name) or self.current
        return t["bg"], t["accent"]

    def apply(self, name: str, custom_colors: dict | None = None) -> None:
        """Switch theme; « Personnalisé » starts from Nuit and overrides colours."""
        if name == CUSTOM_THEME:
            base = self.themes.get("Nuit") or next(iter(self.themes.values()))
            tokens = {**base.tokens, **{k: v for k, v in (custom_colors or {}).items() if k in TOKEN_NAMES}}
            self.current = Theme(CUSTOM_THEME, tokens, QColor(tokens["bg"]).lightness() < 128)
        else:
            self.current = self.themes.get(name) or self.themes.get("Nuit") or next(iter(self.themes.values()))
        self._icon_cache.clear()
        self.changed.emit()

    def token(self, key: str) -> str:
        """Colour of a token in the current theme."""
        return self.current[key]

    # ── Icons ────────────────────────────────────────────────────────────────
    def icon(self, name: str, color_token: str = "text", size: int = 20) -> QIcon:
        """Lucide icon recoloured with a theme token (cached per theme)."""
        color = self.token(color_token) if color_token in TOKEN_NAMES else color_token
        key = (name, color, size)
        if key not in self._icon_cache:
            self._icon_cache[key] = self._render_icon(name, color, size)
        return self._icon_cache[key]

    def _render_icon(self, name: str, color: str, size: int) -> QIcon:
        if name not in self._svg_cache:
            try:
                self._svg_cache[name] = (paths.ICONS_DIR / f"{name}.svg").read_text(encoding="utf-8")
            except OSError:
                log.warning("Icône manquante : %s", name)
                return QIcon()
        svg = self._svg_cache[name].replace("currentColor", color)
        renderer = QSvgRenderer(QByteArray(svg.encode("utf-8")))
        icon = QIcon()
        for scale in (1, 2):
            pixmap = QPixmap(QSize(size * scale, size * scale))
            pixmap.fill(Qt.transparent)
            painter = QPainter(pixmap)
            renderer.render(painter)
            painter.end()
            pixmap.setDevicePixelRatio(scale)
            icon.addPixmap(pixmap)
        return icon

    def icon_file(self, name: str, color_token: str) -> str:
        """Recoloured SVG written to the user cache (QSS needs a file path)."""
        color = self.token(color_token)
        cache = paths.USER_DIR / "cache"
        cache.mkdir(parents=True, exist_ok=True)
        target = cache / f"{name}_{color.lstrip('#')}.svg"
        if not target.exists():
            try:
                svg = (paths.ICONS_DIR / f"{name}.svg").read_text(encoding="utf-8")
                target.write_text(svg.replace("currentColor", color), encoding="utf-8")
            except OSError:
                return ""
        return target.as_posix()

    # ── Style sheet ──────────────────────────────────────────────────────────
    def stylesheet(self) -> str:
        """Complete QSS generated from the tokens."""
        t = self.current
        chevron = self.icon_file("chevron-down", "text_muted")
        hover = with_alpha(t["accent"], 0.12)
        pressed = with_alpha(t["accent"], 0.22)
        accent_light = QColor(t["accent"]).lighter(115).name()
        accent_dark = QColor(t["accent"]).darker(112).name()
        return f"""
* {{ color: {t['text']}; }}
QMainWindow, QDialog, QWidget#Root {{ background: {t['bg']}; }}
QWidget#LibraryPanel, QWidget#ReaderCard, QFrame#Card {{ background: {t['surface']};
    border: 1px solid {t['border']}; border-radius: {CARD_RADIUS + 2}px; }}
QWidget#SettingsPanel {{ background: transparent; }}
QWidget#Header {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t['surface']}, stop:1 {t['bg']});
    border-bottom: 1px solid {with_alpha(t['border'], 0.65)}; }}
QWidget#ReaderToolbar {{ background: {with_alpha(t['surface_alt'], 0.45)};
    border-bottom: 1px solid {with_alpha(t['border'], 0.70)};
    border-top-left-radius: {CARD_RADIUS + 1}px; border-top-right-radius: {CARD_RADIUS + 1}px; }}
QWidget#TransportBar {{ background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t['surface']}, stop:1 {t['bg']});
    border-top: 1px solid {t['border']}; }}
QLabel#AppTitle {{ font-family: "{BOOK_FONT}"; font-size: 21px; font-weight: 600;
    letter-spacing: 0.3px; color: {t['text']}; }}
QLabel#AppSubtitle {{ color: {t['text_muted']}; font-size: 12px; letter-spacing: 0.6px; }}
QLabel#WelcomeTitle {{ font-family: "{BOOK_FONT}"; font-size: 28px; font-weight: 600; color: {t['text']}; }}
QLabel#WelcomeSubtitle {{ color: {t['accent']}; font-size: 13px; font-weight: 600; letter-spacing: 1.2px; }}
QLabel#WelcomeHint {{ color: {t['text_muted']}; font-size: 14px; }}
QLabel#BookTitle {{ font-family: "{BOOK_FONT}"; font-size: 30px; font-weight: 600; color: {t['text']}; }}
QLabel#CardTitle {{ font-size: {PANEL_TITLE_SIZE}px; font-weight: 600; }}
QLabel#GroupLabel {{ color: {t['text_muted']}; font-weight: 600; }}
QLabel#FormatBadge {{ background: {with_alpha(t['accent'], 0.14)}; color: {t['accent']};
    border-radius: 4px; padding: 1px 5px; font-size: 10px; font-weight: 600; }}
QLabel {{ background: transparent; }}
QLabel#PanelTitle {{ font-size: {PANEL_TITLE_SIZE}px; font-weight: 600; }}
QLabel#Muted, QLabel#BookMeta, QLabel#ChapterLabel {{ color: {t['text_muted']}; }}
QLabel#SectionLabel {{ color: {t['text_muted']}; font-size: 11px; font-weight: 600;
    letter-spacing: 1px; padding-top: {SPACE['s']}px; }}
QLabel#Status {{ color: {t['text_muted']}; }}
QLabel#ErrorText {{ color: {t['error']}; }}
QPushButton, QToolButton {{ background: {t['surface_alt']}; border: 1px solid {t['border']};
    border-radius: {RADIUS}px; padding: 0 {SPACE['l']}px; min-height: {BUTTON_HEIGHT}px; }}
QToolButton {{ padding: 0; min-width: {BUTTON_HEIGHT}px; }}
QPushButton:hover, QToolButton:hover {{ background: {hover}; border-color: {t['accent']}; }}
QPushButton:pressed, QToolButton:pressed, QToolButton:checked {{ background: {pressed}; border-color: {t['accent']}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {t['text_muted']}; background: {t['surface']};
    border-color: {t['border']}; }}
QPushButton:focus, QToolButton:focus, QLineEdit:focus, QComboBox:focus, QSlider:focus,
QCheckBox:focus, QListWidget:focus, QTabBar::tab:focus {{ border: 2px solid {t['accent']}; }}
QPushButton#Primary {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {t['accent']}, stop:1 {accent_dark});
    color: {t['accent_text']}; border: none; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {accent_light}; }}
QPushButton#Danger {{ color: {t['error']}; }}
QPushButton#Emergency, QToolButton#Emergency {{ background: #C62828; color: #FFFFFF; border: 1px solid #EF5350; font-weight: 700; }}
QPushButton#Emergency:hover, QToolButton#Emergency:hover {{ background: #E53935; }}
QPushButton#Emergency:focus, QToolButton#Emergency:focus {{ border: 2px solid {t['text']}; }}
QToolButton#VoicePill {{ background: {t['surface_alt']}; border: 1px solid {t['border']};
    border-radius: {BUTTON_HEIGHT // 2}px; padding: 0 {SPACE['m']}px; font-weight: 500; }}
QToolButton#VoicePill:hover {{ background: {hover}; border-color: {t['accent']}; }}
QToolButton#VoicePill::menu-indicator {{ image: none; width: 0; }}
QToolButton#LivePill {{ background: transparent; border: 1px solid {t['border']};
    border-radius: {BUTTON_HEIGHT // 2}px; padding: 0 {SPACE['m']}px; }}
QToolButton#LivePill:hover {{ background: {hover}; border-color: {t['accent']}; }}
QToolButton#LivePill:checked {{ background: {with_alpha(t['accent'], 0.22)}; border-color: {t['accent']};
    color: {t['text']}; font-weight: 600; }}
QToolButton#PlayButton {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {accent_light}, stop:1 {t['accent']});
    border: none; border-radius: {PLAY_SIZE // 2}px;
    min-width: {PLAY_SIZE}px; min-height: {PLAY_SIZE}px; max-width: {PLAY_SIZE}px; max-height: {PLAY_SIZE}px; }}
QToolButton#PlayButton:hover {{ background: {accent_light}; }}
QToolButton#PlayButton:focus {{ border: 2px solid {t['text']}; }}
QToolButton#Flat {{ background: transparent; border: 1px solid transparent; }}
QToolButton#Flat:hover {{ background: {hover}; border-color: {with_alpha(t['accent'], 0.35)}; }}
QToolButton#Flat::menu-indicator {{ image: none; width: 0; }}
QLineEdit, QComboBox, QPlainTextEdit, QSpinBox {{ background: {t['bg']}; border: 1px solid {t['border']};
    border-radius: {RADIUS}px; padding: 0 {SPACE['s']}px; min-height: {BUTTON_HEIGHT - 2}px;
    selection-background-color: {t['accent']}; selection-color: {t['accent_text']}; }}
QPlainTextEdit {{ padding: {SPACE['s']}px; }}
QComboBox::drop-down {{ border: none; width: 28px; background: transparent; }}
QComboBox::down-arrow {{ image: url("{chevron}"); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: {t['surface']}; border: 1px solid {t['border']};
    selection-background-color: {pressed}; selection-color: {t['text']}; outline: none; }}
QListWidget {{ background: transparent; border: none; outline: none; }}
QListWidget::item {{ border: none; padding: 0; margin: 0 0 3px 0; }}
QListWidget::item:selected {{ background: transparent; }}
QListWidget#HelpTopics::item {{ padding: 5px {SPACE['m']}px; border-radius: 6px; color: {t['text']}; }}
QListWidget#HelpTopics::item:hover {{ background: {hover}; }}
QListWidget#HelpTopics::item:selected {{ background: {pressed}; }}
QTextBrowser {{ background: {t['bg']}; color: {t['text']}; border: 1px solid {t['border']}; border-radius: {RADIUS}px;
    padding: {SPACE['m']}px; }}
QFrame#BookRow {{ background: transparent; border: none; border-left: 3px solid transparent; border-radius: {RADIUS}px; }}
QFrame#BookRow:hover {{ background: {hover}; }}
QFrame#BookRow[selected="true"] {{ background: {with_alpha(t['accent'], 0.22)}; border-left: 3px solid {t['accent']}; }}
QFrame#BookRow[selected="true"] QLabel {{ color: {t['text']}; }}
QTextEdit#Reader {{ background: {t['surface']}; border: none; color: {t['text']};
    selection-background-color: {t['highlight']}; selection-color: {t['text']}; }}
QProgressBar {{ background: {t['surface_alt']}; border: none; border-radius: 3px; max-height: 5px; }}
QProgressBar::chunk {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {t['accent']}, stop:1 {accent_light});
    border-radius: 3px; }}
QProgressBar#Loading {{ min-height: 24px; max-height: 24px; border: 1px solid {t['border']}; border-radius: 8px;
    text-align: center; color: {t['text']}; font-weight: 600; }}
QProgressBar#Loading::chunk {{ background: #80{t['accent'].lstrip('#')}; border-radius: 7px; }}
QProgressBar#Big {{ max-height: 10px; border-radius: 5px; }}
QSlider::groove:horizontal {{ height: 6px; background: {t['surface_alt']}; border-radius: 3px; }}
QSlider::sub-page:horizontal {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {accent_dark}, stop:1 {t['accent']});
    border-radius: 3px; }}
QSlider::handle:horizontal {{ background: {t['accent']}; border: 2px solid {t['surface']};
    width: 14px; height: 14px; margin: -6px 0; border-radius: 9px; }}
QSlider::handle:horizontal:hover {{ background: {accent_light}; }}
QCheckBox {{ spacing: {SPACE['s']}px; min-height: {BUTTON_HEIGHT - 8}px; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 4px; border: 1px solid {t['border']}; background: {t['bg']}; }}
QCheckBox::indicator:checked {{ background: {t['accent']}; border-color: {t['accent']}; }}
QTabWidget::pane {{ border: none; }}
QTabBar::tab {{ background: transparent; color: {t['text_muted']}; padding: {SPACE['s']}px {SPACE['m']}px;
    border: none; border-bottom: 2px solid transparent; min-height: 24px; }}
QTabBar::tab:selected {{ color: {t['text']}; border-bottom: 2px solid {t['accent']}; }}
QTabBar::tab:hover {{ color: {t['text']}; }}
QScrollArea {{ background: transparent; border: none; }}
QWidget#qt_scrollarea_viewport, QWidget#TabInner {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t['border']}; border-radius: 4px; min-height: 32px; }}
QScrollBar::handle:vertical:hover {{ background: {t['text_muted']}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QMenu {{ background: {t['surface']}; border: 1px solid {t['border']}; border-radius: {RADIUS}px; padding: {SPACE['xs']}px; }}
QMenu::item {{ padding: {SPACE['s']}px {SPACE['l']}px; border-radius: 6px; }}
QMenu::item:selected {{ background: {pressed}; }}
QMenu::item:disabled {{ color: {t['text_muted']}; }}
QToolTip {{ background: {t['surface']}; color: {t['text']}; border: 1px solid {t['border']}; padding: {SPACE['xs']}px {SPACE['s']}px; }}
QTableWidget {{ background: {t['bg']}; border: 1px solid {t['border']}; border-radius: {RADIUS}px; gridline-color: {t['border']}; }}
QHeaderView::section {{ background: {t['surface']}; color: {t['text_muted']}; border: none; padding: {SPACE['s']}px; }}
"""


_MANAGER: ThemeManager | None = None


def manager() -> ThemeManager:
    """Shared theme manager (created after QApplication)."""
    global _MANAGER
    if _MANAGER is None:
        _MANAGER = ThemeManager()
    return _MANAGER
