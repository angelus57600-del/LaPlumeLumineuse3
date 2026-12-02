# Licences des composants tiers

La Plume Lumineuse 3 est un logiciel propriétaire d'Angelus Lu (voir `installer/LICENCE.txt`).
Il embarque ou utilise les composants suivants, chacun sous sa propre licence.

## Polices — `assets/fonts/`

| Police | Auteur | Licence | Fichier de licence |
|---|---|---|---|
| Inter | The Inter Project Authors | SIL Open Font License 1.1 | `assets/fonts/OFL-Inter.txt` |
| Source Serif 4 | Adobe | SIL Open Font License 1.1 | `assets/fonts/OFL-SourceSerif4.txt` |
| OpenDyslexic | Abbie Gonzalez | SIL Open Font License 1.1 | `assets/fonts/OFL-OpenDyslexic.txt` |

Les trois textes sont aussi regroupés dans `assets/fonts/OFL.txt`.

## Icônes — `assets/icons/`

Icônes [Lucide](https://lucide.dev) v0.460.0, licence ISC (portions issues de Feather, licence MIT).
Texte complet : `assets/icons/LICENSE`. Les fichiers SVG sont utilisés tels quels ; seule leur
couleur est changée à l'affichage selon le thème.

## Voix — `voices/piper_models/`

Modèle Piper (projet rhasspy/piper-voices) : `fr_FR-upmc-medium`. Il conserve la licence de son jeu de données d'origine
(indiquée dans le fichier `.onnx.json` correspondant et sur
https://huggingface.co/rhasspy/piper-voices).

## Moteurs de voix naturels (téléchargés à la demande)

Qwen3-TTS (Apache 2.0), Pocket TTS et Kyutai TTS 1.6B (poids CC BY 4.0) : attributions, licences et
liste des voix utilisées dans `voices/CREDITS.md`.

## Bibliothèques Python

| Bibliothèque | Licence |
|---|---|
| PySide6 (Qt for Python) | LGPL v3 |
| numpy | BSD |
| piper-tts | GPL v3 |
| onnxruntime | MIT |
| sounddevice, soundfile | MIT, BSD |
| edge-tts | LGPL v3 |
| PyMuPDF | AGPL v3 (ou licence commerciale Artifex) |
| python-docx | MIT |
| EbookLib | AGPL v3 |
| beautifulsoup4 | MIT |
| odfpy | Apache 2.0 / GPL / LGPL |
| pydub | MIT |
| chatterbox-tts (facultatif, installé à la demande) | MIT |
| elevenlabs (facultatif) | MIT |

Point d'attention : piper-tts (GPL v3), PyMuPDF et EbookLib (AGPL v3) imposent des obligations
si le logiciel est distribué. À vérifier avant toute diffusion commerciale.
