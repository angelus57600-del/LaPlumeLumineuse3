#!/usr/bin/env bash
# Fabrique une version autonome pour Linux ou macOS : un vrai Python est embarqué,
# car le logiciel relance « python -m ... » pour ses moteurs audio et IA.
# Usage : packaging/package_unix.sh   (résultat dans dist/)
set -euo pipefail
cd "$(dirname "$0")/.."

NAME="La Plume Lumineuse"          # nom affiché
SLUG="LaPlumeLumineuse3"          # nom de dossier et d'archive
MAIN="main.py"
VERSION="3.4.2"
PY_RELEASE="20261215"
PY_VERSION="3.12.16"

case "$(uname -s)-$(uname -m)" in
  Linux-x86_64)  TRIPLE="x86_64-unknown-linux-gnu"; SHA="482ab7e324d42b0701f9ae88a8a86e9591b84a9a89d69e91d760796474609aad"; LABEL="Linux-x86_64" ;;
  Darwin-arm64)  TRIPLE="aarch64-apple-darwin"; SHA="608715a9847420a9928bdf8d2fb8138b85fdd688880a5f957c25513160597255"; LABEL="macOS-AppleSilicon" ;;
  Darwin-x86_64) TRIPLE="x86_64-apple-darwin"; SHA="c6383b7e07bfda82bde259e716b1a66b57e794601bc883c4a60a14d5685fa995"; LABEL="macOS-Intel" ;;
  *) echo "Système non pris en charge : $(uname -s) $(uname -m)"; exit 1 ;;
esac

rm -rf _work dist
mkdir -p _work dist
curl -fsSL --retry 3 -o _work/python.tar.gz \
  "https://github.com/astral-sh/python-build-standalone/releases/download/$PY_RELEASE/cpython-$PY_VERSION%2B$PY_RELEASE-$TRIPLE-install_only_stripped.tar.gz"
python3 - "$SHA" <<'EOF'
import hashlib, sys
found = hashlib.sha256(open("_work/python.tar.gz", "rb").read()).hexdigest()
sys.exit(0 if found == sys.argv[1] else "Empreinte de Python incorrecte : " + found)
EOF

if [ "$(uname -s)" = "Darwin" ]; then
  APP="_work/$NAME.app/Contents"
  ROOT="$APP/Resources"
  mkdir -p "$APP/MacOS"
else
  ROOT="_work/$SLUG"
fi
mkdir -p "$ROOT/app"
tar -xzf _work/python.tar.gz -C "$ROOT"
PY="$PWD/$ROOT/python/bin/python3"
"$PY" -m pip install --quiet --upgrade pip
"$PY" -m pip install --quiet --no-cache-dir -r requirements.txt
cp -R main.py laplume assets voices requirements.txt README.md LICENSES.md "$ROOT/app/"
"$PY" -m compileall -q "$ROOT/app" || true

if [ "$(uname -s)" = "Linux" ]; then
  cat > "$ROOT/$SLUG" <<'EOF'
#!/usr/bin/env bash
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
export LAPLUME_PACKAGED=1 PYTHONNOUSERSITE=1 PYTHONDONTWRITEBYTECODE=1
exec "$HERE/python/bin/python3" "$HERE/app/main.py" "$@"
EOF
  chmod +x "$ROOT/$SLUG"
  tar -czf "dist/$SLUG-$LABEL.tar.gz" -C _work "$SLUG"
else
  cat > _work/launcher.c <<'EOF'
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
int main(int argc, char **argv) {
    char raw[PATH_MAX], exe[PATH_MAX], py[PATH_MAX * 2], script[PATH_MAX * 2];
    uint32_t size = sizeof raw;
    if (_NSGetExecutablePath(raw, &size) || !realpath(raw, exe)) return 1;
    *strrchr(exe, '/') = 0;
    snprintf(py, sizeof py, "%s/../Resources/python/bin/python3", exe);
    snprintf(script, sizeof script, "%s/../Resources/app/main.py", exe);
    setenv("LAPLUME_PACKAGED", "1", 1);
    setenv("PYTHONNOUSERSITE", "1", 1);
    setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    char *args[] = {py, script, NULL};
    execv(py, args);
    perror("execv");
    return 1;
}
EOF
  clang -O2 -o "$APP/MacOS/$SLUG" _work/launcher.c
  mkdir -p _work/icon.iconset
  for s in 16 32 128 256; do
    sips -s format png -z $s $s "assets/logo.png" --out "_work/icon.iconset/icon_${s}x${s}.png" >/dev/null
    sips -s format png -z $((s*2)) $((s*2)) "assets/logo.png" --out "_work/icon.iconset/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns _work/icon.iconset -o "$ROOT/icon.icns"
  cat > "$APP/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>$NAME</string>
  <key>CFBundleExecutable</key><string>$SLUG</string>
  <key>CFBundleIdentifier</key><string>com.angelus.laplumelumineuse</string>
  <key>CFBundleIconFile</key><string>icon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSMicrophoneUsageDescription</key><string>Pour enregistrer votre voix.</string>
</dict>
</plist>
EOF
  plutil -lint "$APP/Info.plist"
  # Signature locale (ad hoc) : pas de compte Apple, donc pas de notarisation.
  codesign --force --sign - "_work/$NAME.app"
  codesign --verify --strict "_work/$NAME.app"
  ditto -c -k --keepParent "_work/$NAME.app" "dist/$SLUG-$LABEL.zip"
fi
ls -lh dist
