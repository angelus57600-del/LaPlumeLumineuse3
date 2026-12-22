"""Help window: tutorials from assets/help/guide.md, and the character rule from regle_personnages.md."""
from __future__ import annotations

import unicodedata

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (QApplication, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPlainTextEdit, QPushButton, QStackedWidget,
                               QTextBrowser, QVBoxLayout, QWidget)

from laplume import APP_VERSION
from laplume.storage import paths

from .base import Dialog

HELP_HTML = """
<style>
  h3 { margin-top: 10px; margin-bottom: 4px; }
  p, li { line-height: 1.45; }
  code { font-family: Consolas, monospace; padding: 1px 4px; }
</style>
<h3>Les deux modes de détection</h3>
<ul>
  <li><b>Mode balisé :</b> si votre fichier contient <code>#personnages</code> ou des balises <code>[Nom]</code>,
      le logiciel lit exactement les personnages déclarés. Les balises ne sont jamais affichées ni lues à voix haute,
      et les incises en dehors des guillemets sont lues par le narrateur.</li>
  <li><b>Mode automatique (sans balises) :</b> le logiciel attribue chaque réplique dans cet ordre :
    <ol>
      <li><b>a.</b> <code>Personnage A : réplique</code> en début de ligne → <b>Personnage A</b>.</li>
      <li><b>b.</b> Réplique avec incise contenant un verbe de parole et un nom propre (<i>dit Personnage A</i>) → ce nom.</li>
      <li><b>c.</b> Incise avec pronom (<i>dit-il</i> / <i>dit-elle</i>) → le dernier personnage de ce genre dans les 3 paragraphes précédents.</li>
      <li><b>d.</b> Échange à deux sans incise → alternance entre les deux derniers personnages qui ont parlé.</li>
      <li><b>e.</b> Sinon → <b>Inconnu</b>, lu avec la voix par défaut.</li>
    </ol>
  </li>
</ul>
<h3>Exemple d'affichage</h3>
<p><code>[Personnage A|joie] « Bonjour ! » dit-il en souriant.</code><br>
→ <i>« Bonjour ! »</i> est lu par la voix de <b>Personnage A</b> ; <i>dit-il en souriant.</i> est lu par le <b>Narrateur</b>.</p>
<p><b>Conseil :</b> Si un personnage est mal détecté, utilisez <b>Fusionner</b> ou <b>Ignorer</b> dans la Fiche personnages,
ou faites baliser le livre par une IA avec la règle ci-dessous.</p>
"""


RULE_TOPIC = "regle"


def load_guide() -> list[tuple[str, str, str]]:
    """Pages of assets/help/guide.md as (id, title, markdown); each starts with « # id | Titre »."""
    try:
        text = paths.HELP_GUIDE_FILE.read_text(encoding="utf-8")
    except OSError:
        return [("demarrer", "Premiers pas", "Fichier d'aide introuvable : assets/help/guide.md")]
    pages = []
    for block in f"\n{text}".split("\n# ")[1:]:
        header, _, body = block.partition("\n")
        topic, _, title = header.partition(" | ")
        pages.append((topic.strip(), title.strip(), body.strip()))
    return pages


def _plain(text: str) -> str:
    """Lower case without accents, for the search."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if not unicodedata.combining(c))


def _space_out(page: QTextBrowser) -> None:
    """Qt shows Markdown without any space between paragraphs."""
    block = page.document().begin()
    while block.isValid():
        fmt = block.blockFormat()
        fmt.setTopMargin(14 if fmt.headingLevel() > 1 else 4)
        fmt.setBottomMargin(6)
        QTextCursor(block).setBlockFormat(fmt)
        block = block.next()


def load_character_rule() -> str:
    """Single source of truth: assets/help/regle_personnages.md."""
    try:
        return paths.CHARACTER_RULE_FILE.read_text(encoding="utf-8")
    except OSError:
        return "Fichier d'aide introuvable : assets/help/regle_personnages.md"


class HelpDialog(Dialog):
    """Topics on the left, tutorial on the right, search above."""

    def __init__(self, parent: QWidget | None = None, topic: str = "", on_tour=None) -> None:
        super().__init__(parent, f"Aide et tutoriels (v{APP_VERSION})", width=820)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Chercher dans l'aide (ex. volume, enregistrer, stop)…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.body.addWidget(self.search)

        self.topics = QListWidget()
        self.topics.setObjectName("HelpTopics")
        self.topics.setFixedWidth(280)
        self.topics.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.pages = QStackedWidget()
        self._texts: list[str] = []
        for key, title, markdown in load_guide():
            page = QTextBrowser()
            page.setOpenLinks(False)
            page.setMarkdown(f"# {title}\n\n{markdown}")
            _space_out(page)
            self._add_page(key, title, page, f"{title} {markdown}")
        self._add_page(RULE_TOPIC, "Détection et balises (pour une IA)", self._rule_page(),
                       f"détection balises règle personnages IA {HELP_HTML}")
        self.topics.currentRowChanged.connect(self.pages.setCurrentIndex)
        row = QHBoxLayout()
        row.addWidget(self.topics)
        row.addWidget(self.pages, 1)
        self.body.addLayout(row, 1)
        self.empty = QLabel("Aucune page ne contient ces mots.")
        self.empty.setObjectName("Muted")
        self.empty.hide()
        self.body.addWidget(self.empty)

        box = self.add_buttons(QDialogButtonBox.Close)
        if on_tour:
            tour = box.addButton("Visite guidée", QDialogButtonBox.ActionRole)
            tour.setObjectName("Primary")
            tour.clicked.connect(lambda: (self.accept(), on_tour()))
        self.show_topic(topic)
        self.resize(900, 640)

    def _add_page(self, key: str, title: str, page: QWidget, text: str) -> None:
        item = QListWidgetItem(title)
        item.setData(Qt.UserRole, key)
        self.topics.addItem(item)
        self.pages.addWidget(page)
        self._texts.append(_plain(text))

    def show_topic(self, key: str) -> None:
        """Open one page (the first one when unknown)."""
        rows = [i for i in range(self.topics.count()) if self.topics.item(i).data(Qt.UserRole) == key]
        self.topics.setCurrentRow(rows[0] if rows else 0)

    def _filter(self, query: str) -> None:
        words = _plain(query).split()
        shown = [all(w in text for w in words) for text in self._texts]
        for i, visible in enumerate(shown):
            self.topics.item(i).setHidden(not visible)
        if any(shown) and not shown[max(0, self.topics.currentRow())]:
            self.topics.setCurrentRow(shown.index(True))
        self.empty.setVisible(not any(shown))

    def _rule_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        guide = QTextBrowser()
        guide.setHtml(HELP_HTML)
        layout.addWidget(guide, 3)
        rule_title = QLabel("RÈGLE DE FORMATAGE À DONNER À UNE IA :")
        rule_title.setObjectName("SectionLabel")
        layout.addWidget(rule_title)
        self.prompt_box = QPlainTextEdit(load_character_rule())
        self.prompt_box.setReadOnly(True)
        layout.addWidget(self.prompt_box, 2)
        self.btn_copy = QPushButton("Copier la règle pour une IA")
        self.btn_copy.setObjectName("Primary")
        self.btn_copy.clicked.connect(self._copy_rule)
        layout.addWidget(self.btn_copy)
        return page

    def _copy_rule(self) -> None:
        QApplication.clipboard().setText(self.prompt_box.toPlainText())
        self.btn_copy.setText("Règle copiée dans le presse-papiers !")
        QTimer.singleShot(2500, self, lambda: self.btn_copy.setText("Copier la règle pour une IA"))
