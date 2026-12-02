# La Plume Lumineuse 3

Liseuse qui lit les livres à voix haute (PySide6).

## Lancer depuis les sources

    pip install -r requirements.txt
    python main.py            (ou double-clic sur LANCER.bat)

Les données utilisateur (réglages, bibliothèque, journaux, voix enregistrées) sont dans
`%APPDATA%\LaPlumeLumineuse`. Le logiciel démarre à neuf : les données de La Plume
Lumineuse 2 ne sont plus importées (import manuel possible : `python -m laplume.storage.migration`).

## Tests

    python -m pytest tests

## Construire l'installateur

    build\compile.bat

Résultat : `installer\Output\LaPlumeLumineuse3_Installateur.exe` (Python intégré, voix Piper,
polices, icônes). La voix clonée (Chatterbox, ~3 Go) s'installe à la demande depuis
« Gérer les voix… ».

## Organisation

| Dossier | Rôle |
|---|---|
| `laplume/core` | extraction, nettoyage, découpage, analyse |
| `laplume/tts` | moteurs de voix (interface commune), préparation à l'avance, lecteur, lecture vivante |
| `laplume/export` | export WAV / MP3 / SRT |
| `laplume/storage` | chemins, réglages, bibliothèque, migration |
| `laplume/ui` | thème, fenêtre, widgets, boîtes de dialogue |
