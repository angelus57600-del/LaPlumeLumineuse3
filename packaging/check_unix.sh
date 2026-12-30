#!/usr/bin/env bash
# Vérifie la version fabriquée par package_unix.sh : fonction principale, puis démarrage.
set -euo pipefail
cd "$(dirname "$0")/.."
export HOME="$PWD/_work/home"
unset XDG_DATA_HOME XDG_CACHE_HOME || true
mkdir -p "$HOME"
if [ "$(uname -s)" = "Darwin" ]; then
  ROOT="$PWD/_work/La Plume Lumineuse.app/Contents/Resources"
  RUN=("$PWD/_work/La Plume Lumineuse.app/Contents/MacOS/LaPlumeLumineuse3")
else
  ROOT="$PWD/_work/LaPlumeLumineuse3"
  RUN=(xvfb-run -a "$ROOT/LaPlumeLumineuse3")
fi
export PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1 LAPLUME_PACKAGED=1

echo "== Fonction principale"
(cd "$ROOT/app" && "$ROOT/python/bin/python3" - <<'EOF'
import os, sys
sys.path.insert(0, os.getcwd())
from laplume.storage import paths
paths.ensure_user_dirs()
assert str(paths.USER_DIR).startswith(os.environ["HOME"]), paths.USER_DIR
from laplume.tts.piper import ENGINE
from laplume.tts.base import SynthRequest
voices = ENGINE.system_voices()
assert voices, "aucune voix Piper"
audio, sr = ENGINE.synthesize(voices[0], SynthRequest("Bonjour, ceci est un essai de lecture."))
print(len(voices), "voix ;", round(len(audio) / sr, 2), "s de son")
assert len(audio) > sr * 0.8
import sounddevice, soundfile, pedalboard, parselmouth, fitz, docx, ebooklib, bs4, odf, pydub, edge_tts
EOF
)

echo "== Démarrage"
"${RUN[@]}" > _work/run.log 2>&1 & pid=$!
sleep 45
alive=0; kill -0 "$pid" 2>/dev/null && alive=1
cat _work/run.log
kill "$pid" 2>/dev/null || true
pkill -f "$ROOT/python/bin/python3" 2>/dev/null || true
test "$alive" -eq 1
if grep -q "Traceback" _work/run.log; then echo "Erreur Python au démarrage"; exit 1; fi
if find "$HOME" -name crash_log.txt | grep -q .; then find "$HOME" -name crash_log.txt -exec cat {} \;; exit 1; fi
if [ "$(uname -s)" = "Darwin" ]; then codesign --verify --strict "_work/La Plume Lumineuse.app"; fi
echo "OK"
