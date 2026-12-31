#!/usr/bin/env bash
#
# Baut YPlayer-x86_64.AppImage aus YPlayer.py (PyInstaller + appimagetool).
#
# Konfiguration über Umgebungsvariablen (alle optional):
#   PYTHON                    Python-Interpreter für das Build-Venv (Standard: python3)
#   YPLAYER_BUILD_CACHE       Ablage für Build-Venv und Werkzeuge
#                             (Standard: ${XDG_CACHE_HOME:-~/.cache}/yplayer-build)
#   YPLAYER_BUILD_VENV        Pfad des Build-Venvs (Standard: $YPLAYER_BUILD_CACHE/venv)
#   YPLAYER_VERSION           Version, die in das AppImage geschrieben wird (z. B. 1.2.3)
#   APPIMAGETOOL_URL/_SHA256  appimagetool-Download und erwartete SHA256-Prüfsumme
#   APPIMAGE_RUNTIME_URL/_SHA256  AppImage-Runtime und erwartete SHA256-Prüfsumme
#
# Das Build-Venv ist bewusst NICHT das Laufzeit-Venv der App
# (~/.local/share/yplayer/venv), damit ein Build die installierte App nicht
# verändert und umgekehrt.
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

PYTHON="${PYTHON:-python3}"
BUILD_CACHE="${YPLAYER_BUILD_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/yplayer-build}"
VENV_DIR="${YPLAYER_BUILD_VENV:-$BUILD_CACHE/venv}"
OUTPUT="YPlayer-x86_64.AppImage"

# Fest gepinnte Werkzeuge. Die Prüfsummen stammen von den jeweiligen
# GitHub-Releases; wer die Version anhebt, muss URL *und* SHA256 anpassen.
APPIMAGETOOL_VERSION="1.9.1"
APPIMAGETOOL_URL="${APPIMAGETOOL_URL:-https://github.com/AppImage/appimagetool/releases/download/${APPIMAGETOOL_VERSION}/appimagetool-x86_64.AppImage}"
APPIMAGETOOL_SHA256="${APPIMAGETOOL_SHA256:-ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0}"

# Ohne --runtime-file lädt appimagetool die Runtime bei jedem Lauf ungeprüft aus
# dem veränderlichen "continuous"-Release nach - deshalb ebenfalls gepinnt.
APPIMAGE_RUNTIME_VERSION="20251108"
APPIMAGE_RUNTIME_URL="${APPIMAGE_RUNTIME_URL:-https://github.com/AppImage/type2-runtime/releases/download/${APPIMAGE_RUNTIME_VERSION}/runtime-x86_64}"
APPIMAGE_RUNTIME_SHA256="${APPIMAGE_RUNTIME_SHA256:-2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d}"

die() {
    echo "FEHLER: $*" >&2
    exit 1
}

# fetch_verified URL SHA256 ZIEL
# Lädt URL nach ZIEL und bricht ab, wenn die SHA256-Prüfsumme nicht stimmt.
# Eine bereits vorhandene Datei wird nur wiederverwendet, wenn ihre Prüfsumme passt.
fetch_verified() {
    local url="$1" sha256="$2" dest="$3" tmp
    if [ -f "$dest" ] && echo "${sha256}  ${dest}" | sha256sum --check --status -; then
        return 0
    fi
    echo "Lade $(basename "$dest") herunter..."
    mkdir -p "$(dirname "$dest")"
    tmp="$(mktemp "${dest}.XXXXXX")"
    if ! curl -fsSL --proto '=https' --tlsv1.2 --retry 3 -o "$tmp" "$url"; then
        rm -f "$tmp"
        die "Download fehlgeschlagen: $url"
    fi
    if ! echo "${sha256}  ${tmp}" | sha256sum --check --status -; then
        rm -f "$tmp"
        die "SHA256-Prüfsumme stimmt nicht für $url"
    fi
    mv -f "$tmp" "$dest"
}

[ "$(uname -m)" = "x86_64" ] || die "Dieses Skript baut nur x86_64-AppImages (gefunden: $(uname -m))."
for tool in "$PYTHON" curl sha256sum; do
    command -v "$tool" >/dev/null 2>&1 || die "Benötigtes Programm nicht gefunden: $tool"
done

RUNTIME_VENV="${HOME}/.local/share/yplayer/venv"
if [ "$(realpath -m "$VENV_DIR")" = "$(realpath -m "$RUNTIME_VENV")" ]; then
    die "YPLAYER_BUILD_VENV darf nicht das Laufzeit-Venv der App sein ($RUNTIME_VENV)."
fi

echo "=== [1/4] Vorbereitung & Werkzeuge ==="
if [ ! -x "$VENV_DIR/bin/python" ]; then
    echo "Erstelle Build-Venv in $VENV_DIR ..."
    "$PYTHON" -m venv "$VENV_DIR"
fi
# Immer ausführen (nicht nur beim Anlegen), damit ein vorhandenes Venv keine
# veralteten Abhängigkeiten - insbesondere kein altes yt-dlp - in den Build trägt.
"$VENV_DIR/bin/python" -m pip install --upgrade pip
"$VENV_DIR/bin/python" -m pip install --upgrade -r requirements.txt pyinstaller

APPIMAGETOOL="$BUILD_CACHE/tools/appimagetool-${APPIMAGETOOL_VERSION}-x86_64.AppImage"
APPIMAGE_RUNTIME="$BUILD_CACHE/tools/runtime-${APPIMAGE_RUNTIME_VERSION}-x86_64"
fetch_verified "$APPIMAGETOOL_URL" "$APPIMAGETOOL_SHA256" "$APPIMAGETOOL"
fetch_verified "$APPIMAGE_RUNTIME_URL" "$APPIMAGE_RUNTIME_SHA256" "$APPIMAGE_RUNTIME"
chmod +x "$APPIMAGETOOL"

echo "=== [2/4] PyInstaller Build ==="
rm -rf build/ dist/
# Hinweis: gebaut wird aus YPlayer.py - die Datei "YPlayer" ohne Endung ist nur
# ein dünner Starter. Die Icons werden neben das Programm gelegt, weil main()
# sie im Verzeichnis des Skripts (bei PyInstaller: _internal/) sucht.
# --icon wirkt nur unter Windows/macOS und wird unter Linux ignoriert.
"$VENV_DIR/bin/python" -m PyInstaller \
  --noconfirm \
  --clean \
  --onedir \
  --windowed \
  --name YPlayer \
  --icon yplayer.png \
  --add-data "yplayer.png:." \
  --add-data "yplayer.ico:." \
  --collect-all yt_dlp \
  --collect-all ytmusicapi \
  --collect-all certifi \
  YPlayer.py

[ -x dist/YPlayer/YPlayer ] || die "PyInstaller hat dist/YPlayer/YPlayer nicht erzeugt."

# Exakte Versionen dieses Builds festhalten (Nachvollziehbarkeit der Releases).
"$VENV_DIR/bin/python" -m pip freeze > build/pip-freeze-linux.txt

echo "=== [3/4] AppDir erstellen ==="
APPDIR="build/AppDir"
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/bin"
mkdir -p "$APPDIR/usr/share/applications"
mkdir -p "$APPDIR/usr/share/icons/hicolor/256x256/apps"
mkdir -p "$APPDIR/usr/share/icons/hicolor/scalable/apps"

cp -a dist/YPlayer/. "$APPDIR/usr/bin/"
cp yplayer.png "$APPDIR/yplayer.png"
ln -s yplayer.png "$APPDIR/.DirIcon"
cp yplayer.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/yplayer.png"
cp yplayer.svg "$APPDIR/yplayer.svg"
cp yplayer.svg "$APPDIR/usr/share/icons/hicolor/scalable/apps/yplayer.svg"

cat << 'EOF' > "$APPDIR/YPlayer.desktop"
[Desktop Entry]
Type=Application
Name=YPlayer
GenericName=YouTube Music Player
Comment=Minimalistischer nativer YouTube Music Player
Exec=YPlayer %U
Icon=yplayer
Categories=AudioVideo;Audio;Player;Qt;
Terminal=false
StartupWMClass=YPlayer
StartupNotify=true
EOF

cp "$APPDIR/YPlayer.desktop" "$APPDIR/usr/share/applications/YPlayer.desktop"

# Wichtig: Variablen nie mit leerem Listenelement zusammensetzen. Ein leerer
# Eintrag in LD_LIBRARY_PATH bedeutet "aktuelles Verzeichnis" - damit könnten
# Bibliotheken aus dem Arbeitsverzeichnis des Nutzers geladen werden.
cat << 'EOF' > "$APPDIR/AppRun"
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export PATH="${HERE}/usr/bin${PATH:+:${PATH}}"
export LD_LIBRARY_PATH="${HERE}/usr/bin/_internal${LD_LIBRARY_PATH:+:${LD_LIBRARY_PATH}}"
export XDG_DATA_DIRS="${HERE}/usr/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
exec "${HERE}/usr/bin/YPlayer" "$@"
EOF

chmod +x "$APPDIR/AppRun"

echo "=== [4/4] AppImage generieren ==="
export ARCH=x86_64
if [ -n "${YPLAYER_VERSION:-}" ]; then
    export VERSION="$YPLAYER_VERSION"
fi
# appimagetool ist selbst ein AppImage. Ohne FUSE (CI, Container) kann es nicht
# gemountet werden - mit APPIMAGE_EXTRACT_AND_RUN entpackt es sich stattdessen.
export APPIMAGE_EXTRACT_AND_RUN="${APPIMAGE_EXTRACT_AND_RUN:-1}"
rm -f "$OUTPUT"
"$APPIMAGETOOL" --runtime-file "$APPIMAGE_RUNTIME" "$APPDIR" "$OUTPUT"

[ -s "$OUTPUT" ] || die "$OUTPUT wurde nicht erzeugt."
chmod +x "$OUTPUT"

echo "=== Fertig: $OUTPUT erfolgreich erstellt! ==="
