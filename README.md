<p align="center">
  <img src="assets/logo.png" alt="La Plume Lumineuse" width="140" />
</p>

<h1 align="center">La Plume Lumineuse — Plume 3.2</h1>

<p align="center">
  Liseuse audio intelligente (PySide6) : lire, écouter avec des voix 100 % gratuites et naturelles, et exporter en livre audio.
</p>

<p align="center">
  <a href="https://github.com/angelus57600-del/LaPlumeLumineuse3/releases/latest">
    <strong>Télécharger Plume 3.2 — Installateur Windows (.exe)</strong>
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

## Nouveautés de Plume 3.2

- **Détection automatique & mode balisé des personnages** (`laplume/core/characters.py`) :
  - Détecte automatiquement qui parle dans un roman (même quand la réplique suit la narration dans un même paragraphe), déduit le genre (`homme` / `femme`), fusionne les variantes (`le capitaine Personnage A` → `Personnage A`), et gère l'alternance à deux.
  - Supporte aussi le format balisé `#personnages … #fin` et `[Nom|émotion]` pour une attribution à 100 % exacte (les balises ne sont jamais affichées ni lues).
- **Fiche personnages complète** :
  - Choix de la voix du **Narrateur / Narratrice** et de chaque personnage (ou mode **Automatique** selon le genre).
  - Ajout manuel de personnages, bouton **Tester**, **Fusionner…** et **Ignorer**.
- **Page d'Aide « Personnages et voix »** (`F1` ou bouton **Aide**) :
  - Explique les deux modes avec un bouton **« Copier la règle pour une IA »** (`assets/help/regle_personnages.md`).
- **Voix 100 % gratuites & lecture hors connexion prête à l'emploi** :
  - **Piper (local, hors connexion — inclus d'origine)** : 3 voix françaises embarquées dans `voices/piper_models/` (**Siwis**, **Tom**, **Sophie**) fonctionnent immédiatement sans Internet.
  - **Pocket TTS** (6 voix locales CPU), **Kyutai TTS** (2 voix locales GPU NVIDIA).
  - *(Les voix en ligne Microsoft Edge ont été retirées : toutes les voix sont désormais locales.)*
- **Barre d'en-tête enrichie (haut à droite)** :
  - **Rafraîchir** (`F5`) : réinitialise la lecture, recharge les voix, le thème et le livre ouvert en cas de blocage.
  - **Mise à jour** : vérification manuelle des nouvelles versions sur GitHub Releases (aucune requête automatique au démarrage).
  - **Thème** : 9 thèmes dont **Émeraude**, **Rubis** et **Soleil**, avec pastilles de couleur et personnalisation directe (Fond, Accent, Texte).

---

## Voix intégrées et fonctionnement hors connexion

| Moteur | Voix françaises incluses | Connexion Internet | Remarques |
|---|---|---|---|
| **Piper (local)** | **Siwis** (féminine, par défaut), **Tom** (masculin), **Sophie** (`upmc`) | **Aucune** | Modèles `.onnx` embarqués dans `voices/piper_models/`, prêts dès l'installation. |
| **Pocket TTS** | Estelle, Cosette, Fantine, Marius, Jean, Paul | Pour l'installation initiale | Moteur neuronal local sur processeur (installable à la demande). |
| **Kyutai TTS** | Fabien, Claire | Pour l'installation initiale | Moteur neuronal local sur carte graphique NVIDIA (installable à la demande). |

---

## Téléchargement & Installation (Windows, Linux, macOS)

- **Windows (Plume 3.2)** : [Télécharger `LaPlumeLumineuse3_Installateur.exe`](https://github.com/angelus57600-del/LaPlumeLumineuse3/releases/latest)
  - L'installateur remplace proprement toute ancienne version tout en conservant votre bibliothèque et vos réglages (`%APPDATA%\LaPlumeLumineuse`).
- **Linux (x64)** : `LaPlumeLumineuse3-Linux-x86_64.tar.gz`. Extraire puis lancer `./LaPlumeLumineuse3/LaPlumeLumineuse3`. Sous Debian/Ubuntu, installer d'abord : `sudo apt install libportaudio2 libxcb-cursor0`.
- **macOS** : `LaPlumeLumineuse3-macOS-AppleSilicon.zip` (puces M1 et suivantes) ou `LaPlumeLumineuse3-macOS-Intel.zip`. Extraire puis ouvrir l'application. Elle n'est pas signée par Apple : au premier lancement, autorisez-la dans *Réglages Système > Confidentialité et sécurité*.
- L'enregistrement direct du son de l'ordinateur n'existe que sous Windows.

## Lancer depuis les sources

### Windows
```bat
pip install -r requirements.txt
python main.py   # ou double-clic sur LANCER.bat
```

### Linux & macOS
```bash
chmod +x lancer.sh
./lancer.sh
```
*(Sur Linux, installez si besoin `libportaudio2` et `libsndfile1` via votre gestionnaire de paquets.)*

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
