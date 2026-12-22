"""Choice of the engine that will read with a recorded or AI-made voice."""
from __future__ import annotations

from PySide6.QtWidgets import QComboBox, QInputDialog, QWidget

from laplume.tts.natural import clone_engines, preferred_clone_index


class CloneEngineCombo(QComboBox):
    """Engines able to clone; those that cannot work on this computer are greyed out, with the reason."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)     # long reasons must not widen it
        self.setMinimumContentsLength(18)
        for index, (name, label, problem) in enumerate(clone_engines()):
            self.addItem(f"{label} — {problem}" if problem else label, name)
            self.model().item(index).setEnabled(not problem)
        self.setCurrentIndex(preferred_clone_index())
        self.setToolTip("Moteur qui lira vos livres avec cette voix. Il peut être changé plus tard dans "
                        "« Modifier / Cloner une voix ».")


def ask_clone_engine(parent: QWidget) -> str:
    """Ask which engine will read with an imported clip; "" when cancelled."""
    engines = clone_engines()
    usable = [(name, label) for name, label, problem in engines if not problem] or [e[:2] for e in engines]
    preferred = engines[preferred_clone_index()][0]
    current = next((i for i, (name, _label) in enumerate(usable) if name == preferred), 0)
    label, ok = QInputDialog.getItem(parent, "Moteur de lecture", "Moteur qui lira avec cette voix :",
                                     [label for _name, label in usable], current, False)
    return next(name for name, text in usable if text == label) if ok else ""
