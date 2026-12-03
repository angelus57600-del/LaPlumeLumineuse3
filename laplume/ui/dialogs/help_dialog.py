"""Help dialog explaining automatic character detection + copyable AI prompt."""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QApplication, QDialogButtonBox, QLabel, QPlainTextEdit, QPushButton,
                               QScrollArea, QWidget)

from laplume import APP_VERSION

from .base import Dialog

AI_REFORMAT_PROMPT = """Réécris ou restructure le texte ci-dessous pour qu'il soit parfaitement détecté par La Plume Lumineuse (Lecture vivante IA), sans changer l'histoire :

Règles strictes à respecter :
1. Mets une ligne vide entre chaque paragraphe et entre chaque réplique.
2. Pour chaque dialogue, utilise le format :
   Prénom : Texte de la réplique.
   (Exemple : Aldric : Nous partirons à l'aube.)
3. Utilise toujours exactement le même Prénom avec une majuscule (1 ou 2 mots max, pas de nom commun utilisé en minuscule ailleurs).
4. Ne mets pas de tirets ni de guillemets si tu utilises « Prénom : ... ».
5. Garde les paragraphes de narration séparés (ils seront lus par la voix du Narrateur).

Voici le texte à structurer :
[COLLER TON TEXTE ICI]"""

HELP_HTML = """
<style>
  h3 { margin-top: 12px; margin-bottom: 4px; }
  p, li { line-height: 1.45; }
  code { font-family: Consolas, monospace; padding: 1px 4px; }
</style>
<h3>1. Choisir la voix du Narrateur et des Personnages</h3>
<ul>
  <li><b>Narrateur / Narratrice :</b> c'est la <b>Voix principale</b> choisie dans le bouton <i>Voix</i> en haut (ou dans les réglages).</li>
  <li><b>Voix par personnage :</b> clique sur l'icône <b>Fiche personnages</b> (les 2 silhouettes en haut), choisis une voix pour chaque personnage, puis active <b>Lecture vivante</b> (icône étincelles).</li>
  <li><b>Mode Automatique :</b> si un personnage reste sur « Automatique », le logiciel utilise la voix Homme ou Femme définie dans <i>Réglages → Voix</i> quand il repère <i>dit-il</i> / <i>dit-elle</i>.</li>
</ul>

<h3>2. Comment les personnages sont détectés automatiquement</h3>
<p>Le logiciel analyse chaque paragraphe (séparé par une <b>ligne vide</b>) selon deux formats :</p>
<ul>
  <li><b>Format recommandé (le plus fiable) :</b> <code>Prénom : Réplique</code><br>
      <i>Exemple :</i> <code>Melphina : Je suis prête.</code></li>
  <li><b>Format roman classique :</b> ligne commençant par <code>—</code>, <code>–</code>, <code>«</code> ou <code>"</code> avec un verbe de parole suivi d'un Prénom avec majuscule (<i>dit Aldric</i>, <i>murmura Elena</i>, <i>répondit Marcus</i>…).</li>
</ul>

<h3>3. Règles pour qu'un personnage ne soit pas ignoré</h3>
<ul>
  <li>Le nom doit commencer par une <b>majuscule</b> (1 ou 2 mots max).</li>
  <li>Il doit apparaître au moins <b>2 fois</b> comme interlocuteur dans le livre.</li>
  <li>Évite les prénoms qui sont aussi des noms communs écrits en minuscule ailleurs dans le texte (ex. <i>Soleil</i>, <i>Nature</i>), sinon ils sont filtrés automatiquement.</li>
</ul>
"""


class HelpDialog(Dialog):
    """Guide for live AI reading & automatic character detection."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(
            parent,
            f"Aide — Personnages & Lecture vivante (v{APP_VERSION})",
            "Comment structurer vos histoires pour attribuer une voix à chaque personnage et au narrateur.",
            width=740,
        )
        guide = QLabel(HELP_HTML)
        guide.setWordWrap(True)
        guide.setTextFormat(guide.textFormat().RichText)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(guide)
        scroll.setMinimumHeight(290)
        self.body.addWidget(scroll)

        prompt_title = QLabel("Prompt prêt à copier pour ton IA (ChatGPT, Claude, Gemini…) :")
        prompt_title.setObjectName("SectionLabel")
        self.body.addWidget(prompt_title)

        self.prompt_box = QPlainTextEdit(AI_REFORMAT_PROMPT)
        self.prompt_box.setReadOnly(True)
        self.prompt_box.setMinimumHeight(145)
        self.body.addWidget(self.prompt_box)

        self.btn_copy = QPushButton("Copier le prompt pour mon IA")
        self.btn_copy.setObjectName("Primary")
        self.btn_copy.clicked.connect(self._copy_prompt)
        self.body.addWidget(self.btn_copy)

        self.add_buttons(QDialogButtonBox.Close)

    def _copy_prompt(self) -> None:
        QApplication.clipboard().setText(self.prompt_box.toPlainText())
        self.btn_copy.setText("Prompt copié dans le presse-papiers !")
        QTimer.singleShot(2500, lambda: self.btn_copy.setText("Copier le prompt pour mon IA"))
