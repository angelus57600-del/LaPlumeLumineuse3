# Crédits des moteurs et des voix

Chaque moteur est téléchargé à la demande, au premier usage. Seules des voix sous licence
**CC0** ou **CC BY** sont proposées. Les voix non commerciales (dossiers `expresso/` et `ears/`
de kyutai/tts-voices, licence CC BY-NC 4.0) ne sont **jamais** utilisées.

## Qwen3-TTS — Qwen (Alibaba Cloud)

- Modèles : `Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice`, `-1.7B-VoiceDesign`, `-1.7B-Base`
- Licence : Apache License 2.0 — https://github.com/QwenLM/Qwen3-TTS
- Attribution : « Qwen3-TTS, développé par l'équipe Qwen d'Alibaba Cloud ».
- Voix prêtes à l'emploi utilisées : **Vivian** (féminine) et **Eric** (masculin), voix
  prédéfinies du modèle CustomVoice.
- Voix décrites (Fiche personnages) : créées localement par le modèle VoiceDesign à partir de la
  description saisie par l'utilisateur, puis reproduites par le modèle Base.

## Pocket TTS — Kyutai

- Code : licence MIT — https://github.com/kyutai-labs/pocket-tts
- Poids du modèle (dont le modèle français) : CC BY 4.0 — https://huggingface.co/kyutai/pocket-tts
- Attribution : « Pocket TTS par Kyutai, sous licence CC BY 4.0 ».
- Voix utilisée : **Estelle** (voix française prédéfinie de Pocket TTS) — enregistrement de
  Kyutai, dossier `unmute-prod-website`, CC0.

## Kyutai TTS 1.6B (anglais / français) — Kyutai

- Modèle : `kyutai/tts-1.6b-en_fr`, poids sous licence CC BY 4.0 —
  https://huggingface.co/kyutai/tts-1.6b-en_fr
- Code : bibliothèque `moshi`, licence MIT — https://github.com/kyutai-labs/moshi
- Attribution : « Kyutai TTS par Kyutai, sous licence CC BY 4.0 ».
- Voix utilisées (dépôt https://huggingface.co/kyutai/tts-voices) :
  - **Fabien** — `unmute-prod-website/fabieng-enhanced-v2.wav`, CC0.
  - **Claire** — `unmute-prod-website/developpeuse-3.wav`, CC0.

## Chatterbox — Resemble AI

- Paquet `chatterbox-tts`, licence MIT — https://github.com/resemble-ai/chatterbox
- Sert uniquement à la voix clonée de l'utilisateur (son propre enregistrement).

## Microsoft Edge (en ligne)

- Voix neuronales Microsoft via la bibliothèque `edge-tts` (LGPL v3). Service en ligne de
  Microsoft, soumis à ses conditions d'utilisation.
- Voix utilisées : Vivienne (`fr-FR-VivienneMultilingualNeural`), Rémy (`fr-FR-RemyMultilingualNeural`).

## Piper (secours hors connexion)

- Moteur `piper-tts` (GPL v3) — https://github.com/rhasspy/piper
- Voix `fr_FR-upmc-medium` (projet rhasspy/piper-voices) ; licence du jeu de données d'origine
  indiquée dans `voices/piper_models/fr_FR-upmc-medium.onnx.json`.

## Rappel sur la licence CC BY 4.0

Toute diffusion du logiciel doit conserver ces mentions d'attribution, indiquer la licence
(https://creativecommons.org/licenses/by/4.0/) et signaler si des modifications ont été faites.
