<p align="center">
  <img src="assets/logo.png" alt="La Plume Lumineuse" width="140" />
</p>

<h1 align="center">La Plume Lumineuse — Plume 3.10</h1>

<p align="center">
  Liseuse audio intelligente (PySide6) : lire, écouter avec des voix 100 % gratuites et naturelles, et exporter en livre audio.
</p>

<p align="center">
  <a href="https://github.com/angelus57600-del/LaPlumeLumineuse3/releases/latest">
    <strong>Télécharger Plume 3.10 — Installateur Windows (.exe)</strong>
  </a>
</p>

---

## Aperçu du logiciel

| Accueil & Bibliothèque | Lecture & Surlignage en direct |
|---|---|
| ![Accueil](assets/screenshots/accueil.png) | ![Lecture](assets/screenshots/lecture.png) |

| Fiche personnages (voix par personnage) | Page d'Aide & Règle IA |
|---|---|
| ![Fiche personnages](assets/screenshots/personnages.png) | ![Aide](assets/screenshots/aide.png) |

---

## Nouveautés de Plume 3.10

- **Détection automatique & mode balisé des personnages** (`laplume/core/characters.py`) :
  - Détecte automatiquement qui parle dans un roman (même quand la réplique suit la narration dans un même paragraphe), déduit le genre (`homme` / `femme`), fusionne les variantes (`le capitaine Personnage A` → `Personnage A`), et gère l'alternance à deux.
  - Supporte aussi le format balisé `#personnages … #fin` et `[Nom|émotion]` pour une attribution à 100 % exacte (les balises ne sont jamais affichées ni lues).
- **Fiche personnages complète** :
  - Choix de la voix du **Narrateur / Narratrice** et de chaque personnage (ou mode **Automatique** selon le genre).
  - Ajout manuel de personnages, bouton **Tester**, **Fusionner…** et **Ignorer**.
- **Page d'Aide « Personnages et voix »** (`F1` ou bouton **Aide**) :
  - Explique les deux modes avec un bouton **« Copier la règle pour une IA »** (`assets/help/regle_personnages.md`).
- **Voix 100 % gratuites & lecture fluide** :
  - **Microsoft Edge Neural** (10 voix FR naturelles, préchargement parallèle), **Pocket TTS** (6 voix locales CPU), **Kyutai TTS** (2 voix locales GPU NVIDIA), **Piper** (hors connexion).
- **Mises à jour automatiques intégrées** :
  - Détection automatique des nouvelles versions sur GitHub Releases au démarrage ou via **Réglages → Vérifier les mises à jour…**.

---

## Téléchargement & Installation (Windows)

- **Plume 3.10 (Installateur Windows)** : [Télécharger `LaPlumeLumineuse3_Installateur.exe`](https://github.com/angelus57600-del/LaPlumeLumineuse3/releases/tag/v3.1.0)
- L'installateur remplace proprement toute ancienne version tout en conservant votre bibliothèque et vos réglages (`%APPDATA%\LaPlumeLumineuse`).

## Lancer depuis les sources

```bash
pip install -r requirements.txt
python main.py   # ou double-clic sur LANCER.bat
```

## Tests

```bash
python -m pytest tests
```

## Construire l'installateur

```bat
build\compile.bat
```

## Organisation

| Dossier | Rôle |
|---|---|
| `laplume/core` | extraction, nettoyage, découpage, personnages, analyse |
| `laplume/tts` | moteurs de voix gratuits, cache audio, lecteur continu, lecture vivante |
| `laplume/export` | export WAV / MP3 / SRT |
| `laplume/storage` | chemins, réglages, bibliothèque, mises à jour GitHub |
| `laplume/ui` | thème, fenêtre, widgets, boîtes de dialogue, aide |
