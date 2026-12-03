"""Help dialog « Personnages et voix » reading the rule from assets/help/regle_personnages.md."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QApplication, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton,
                               QScrollArea, QWidget)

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


def load_character_rule() -> str:
    """Single source of truth: assets/help/regle_personnages.md."""
    try:
        return paths.CHARACTER_RULE_FILE.read_text(encoding="utf-8")
    except OSError:
        return "Fichier d'aide introuvable : assets/help/regle_personnages.md"


class HelpDialog(Dialog):
    """Help page « Personnages et voix » styled with the active theme."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            f"Aide — Personnages et voix (v{APP_VERSION})",
            "Attribuez une voix au narrateur et à chaque personnage de vos livres.",
            width=760,
        )
        guide = QLabel(HELP_HTML)
        guide.setWordWrap(True)
        guide.setTextFormat(guide.textFormat().RichText)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(guide)
        scroll.setMinimumHeight(250)
        self.body.addWidget(scroll)

        rule_title = QLabel("RÈGLE DE FORMATAGE (assets/help/regle_personnages.md) :")
        rule_title.setObjectName("SectionLabel")
        self.body.addWidget(rule_title)

        self.prompt_box = QPlainTextEdit(load_character_rule())
        self.prompt_box.setReadOnly(True)
        self.prompt_box.setMinimumHeight(180)
        self.body.addWidget(self.prompt_box)

        self.btn_copy = QPushButton("Copier la règle pour une IA")
        self.btn_copy.setObjectName("Primary")
        self.btn_copy.clicked.connect(self._copy_rule)
        self.body.addWidget(self.btn_copy)

        self.add_buttons(QDialogButtonBox.Close)

    def _copy_rule(self) -> None:
        QApplication.clipboard().setText(self.prompt_box.toPlainText())
        self.btn_copy.setText("Règle copiée dans le presse-papiers !")
        QTimer.singleShot(2500, lambda: self.btn_copy.setText("Copier la règle pour une IA"))
