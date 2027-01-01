#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 LunaByteGirl
#
# Baut YPlayer-x86_64.AppImage aus YPlayer.py (PyInstaller + appimagetool).
#
# Voraussetzungen: Linux x86_64, Python mit dem Modul venv (am besten 3.13 -
# dafür ist die Lock-Datei aufgelöst), curl, sha256sum und Internetzugang
# (PyPI, GitHub). Das AppImage läuft nur auf Systemen mit mindestens der glibc
# des Build-Rechners; die Releases entstehen unter Ubuntu 22.04 (glibc 2.35).
#
# Konfiguration über Umgebungsvariablen (alle optional):
#   PYTHON                    Python-Interpreter für das Build-Venv (Standard: python3)
#   YPLAYER_BUILD_CACHE       Ablage für Build-Venv und Werkzeuge
#                             (Standard: ${XDG_CACHE_HOME:-~/.cache}/yplayer-build)
#   YPLAYER_BUILD_VENV        Pfad des Build-Venvs (Standard: $YPLAYER_BUILD_CACHE/venv)
#   YPLAYER_VERSION           nur Gegenprobe: weicht der Wert von __version__ in
#                             YPlayer.py ab, bricht der Build ab. In das AppImage
#                             geschrieben wird immer __version__ (per `--version`).
#   APPIMAGETOOL_URL/_SHA256  appimagetool-Download und erwartete SHA256-Prüfsumme
#   APPIMAGE_RUNTIME_URL/_SHA256  AppImage-Runtime und erwartete SHA256-Prüfsumme
#
# Das Build-Venv ist bewusst NICHT das Laufzeit-Venv der App
# (~/.local/share/yplayer/venv), damit ein Build die installierte App nicht
# verändert und umgekehrt. Es wird bei jedem Lauf neu angelegt und ausschließlich
# aus der Lock-Datei requirements/build-linux-x86_64.txt befüllt (exakte Versionen
# mit SHA256-Prüfsummen) - gleiche Eingaben ergeben damit gleiche Pakete.
# Lock-Dateien aktualisieren: requirements/compile.sh --upgrade
set -euo pipefail

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$DIR"

PYTHON="${PYTHON:-python3}"
BUILD_CACHE="${YPLAYER_BUILD_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/yplayer-build}"
VENV_DIR="${YPLAYER_BUILD_VENV:-$BUILD_CACHE/venv}"
OUTPUT="YPlayer-x86_64.AppImage"
LOCK_FILE="requirements/build-linux-x86_64.txt"
# Python-Version, für die die Lock-Datei aufgelöst wurde (requirements/compile.sh).
LOCK_PYTHON_VERSION="3.13"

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
[ -f "$LOCK_FILE" ] || die "Lock-Datei fehlt: $LOCK_FILE"

# Einzige Quelle der Version ist __version__ in YPlayer.py. `--version` antwortet
# vor allen Drittanbieter-Importen, funktioniert also mit dem nackten Interpreter.
APP_VERSION="$("$PYTHON" YPlayer.py --version)" || die "YPlayer.py --version ist fehlgeschlagen."
APP_VERSION="${APP_VERSION#YPlayer }"
[[ "$APP_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z]+)*$ ]] \
    || die "Unerwartete Ausgabe von YPlayer.py --version: $APP_VERSION"
if [ -n "${YPLAYER_VERSION:-}" ] && [ "$YPLAYER_VERSION" != "$APP_VERSION" ]; then
    die "YPLAYER_VERSION ($YPLAYER_VERSION) passt nicht zu __version__ in YPlayer.py ($APP_VERSION)."
fi

RUNTIME_VENV="${HOME}/.local/share/yplayer/venv"
if [ "$(realpath -m "$VENV_DIR")" = "$(realpath -m "$RUNTIME_VENV")" ]; then
    die "YPLAYER_BUILD_VENV darf nicht das Laufzeit-Venv der App sein ($RUNTIME_VENV)."
fi

echo "=== [1/4] Vorbereitung & Werkzeuge ==="
python_version="$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
if [ "$python_version" != "$LOCK_PYTHON_VERSION" ]; then
    echo "Hinweis: Die Lock-Datei wurde für Python $LOCK_PYTHON_VERSION aufgelöst, der Build läuft mit" \
         "Python $python_version. Fehlt dadurch ein Paket in der Lock-Datei, bricht pip ab." >&2
fi
# Das Build-Venv immer neu anlegen: In einem wiederverwendeten Venv blieben
# Pakete liegen, die nicht (mehr) in der Lock-Datei stehen. --clear leert das
# Verzeichnis - deshalb nur, wenn dort wirklich ein Venv (oder nichts) liegt.
if [ -e "$VENV_DIR" ] && [ ! -f "$VENV_DIR/pyvenv.cfg" ]; then
    if [ ! -d "$VENV_DIR" ] || [ -n "$(ls -A "$VENV_DIR")" ]; then
        die "$VENV_DIR existiert, ist aber kein Venv - wird nicht überschrieben."
    fi
fi
echo "Erstelle Build-Venv in $VENV_DIR ..."
"$PYTHON" -m venv --clear "$VENV_DIR"
# --require-hashes: pip installiert nur, was mit Version und Prüfsumme in der
# Lock-Datei steht, und bricht bei jeder Abweichung ab; --only-binary lässt nur
# Wheels zu (kein Build-Code fremder Pakete). pip selbst wird nicht
# aktualisiert (das wäre ein ungepinnter Download); es installiert nur.
"$VENV_DIR/bin/python" -m pip install --disable-pip-version-check --require-hashes --only-binary=:all: -r "$LOCK_FILE"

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
# --exclude-module: "--collect-all yt_dlp" zieht über den PyInstaller-Hook, den
# yt-dlp mitbringt, sonst PyInstaller selbst samt setuptools in das Programm
# (über 200 Module reines Build-Werkzeug, die zur Laufzeit niemand importiert).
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
  --exclude-module PyInstaller \
  --exclude-module altgraph \
  --exclude-module setuptools \
  --exclude-module _distutils_hack \
  --exclude-module pkg_resources \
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

# Lizenzen: YPlayers eigene (GPL), die Übersicht der gebündelten Fremdkomponenten
# und die Lizenzdateien genau der Paketversionen aus dem Build-Venv. Fehlt eine
# Lizenzdatei, bricht das Skript ab - kein AppImage ohne die nötigen Hinweise.
LICENSE_DIR="$APPDIR/usr/share/licenses/yplayer"
mkdir -p "$LICENSE_DIR"
cp LICENSE THIRD_PARTY_LICENSES.md "$LICENSE_DIR/"
"$VENV_DIR/bin/python" tools/third_party_notices.py --lock "$LOCK_FILE" --collect "$LICENSE_DIR/third-party"

cat << 'EOF' > "$APPDIR/YPlayer.desktop"
[Desktop Entry]
Type=Application
Name=YPlayer
GenericName=YouTube Music Player
Comment=Minimalistischer nativer YouTube Music Player
Exec=YPlayer
Icon=yplayer
Categories=AudioVideo;Audio;Player;Qt;
Terminal=false
StartupWMClass=YPlayer
StartupNotify=true
EOF

cp "$APPDIR/YPlayer.desktop" "$APPDIR/usr/share/applications/YPlayer.desktop"

# Wichtig: Listen-Variablen nie mit leerem Element zusammensetzen - ein leerer
# Eintrag in PATH bedeutet "aktuelles Verzeichnis".
# LD_LIBRARY_PATH wird hier bewusst NICHT gesetzt: Der PyInstaller-Bootloader
# stellt _internal selbst voran (und merkt sich den ursprünglichen Wert für
# Kindprozesse). Ein zusätzlicher Eintrag von hier würde an jedes von YPlayer
# gestartete Programm weitervererbt.
cat << 'EOF' > "$APPDIR/AppRun"
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
export PATH="${HERE}/usr/bin${PATH:+:${PATH}}"
export XDG_DATA_DIRS="${HERE}/usr/share:${XDG_DATA_DIRS:-/usr/local/share:/usr/share}"
exec "${HERE}/usr/bin/YPlayer" "$@"
EOF

chmod +x "$APPDIR/AppRun"

echo "=== [4/4] AppImage generieren ==="
export ARCH=x86_64
# appimagetool schreibt VERSION als X-AppImage-Version in die .desktop-Datei.
export VERSION="$APP_VERSION"
# appimagetool ist selbst ein AppImage. Ohne FUSE (CI, Container) kann es nicht
# gemountet werden - mit APPIMAGE_EXTRACT_AND_RUN entpackt es sich stattdessen.
export APPIMAGE_EXTRACT_AND_RUN="${APPIMAGE_EXTRACT_AND_RUN:-1}"
rm -f "$OUTPUT"
"$APPIMAGETOOL" --runtime-file "$APPIMAGE_RUNTIME" "$APPDIR" "$OUTPUT"

[ -s "$OUTPUT" ] || die "$OUTPUT wurde nicht erzeugt."
chmod +x "$OUTPUT"

echo "=== Fertig: $OUTPUT erfolgreich erstellt! ==="
