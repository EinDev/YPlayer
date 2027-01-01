#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 LunaByteGirl
# YPlayer aus dem Quellcode starten - unabhaengig davon, wo das Repository liegt.
#
# Interpreter-Suche (der erste Treffer gewinnt):
#   1. ${YPLAYER_VENV:-$HOME/.local/share/yplayer/venv}/bin/python3
#   2. ./venv/bin/python3 oder ./.venv/bin/python3 neben diesem Skript
#   3. python3 aus dem PATH
#
# Hinweis: YPlayer.py wechselt beim Start selbst in ~/.local/share/yplayer/venv,
# sobald dieses Venv existiert. YPLAYER_VENV wirkt daher nur, solange es das
# Standard-Venv nicht gibt.
set -euo pipefail

# Eigenes Verzeichnis ermitteln und dabei Symlinks aufloesen
# (z. B. ~/.local/bin/yplayer -> <Repo>/run_yplayer.sh).
source_path="${BASH_SOURCE[0]}"
while [ -L "$source_path" ]; do
    link_dir="$(CDPATH='' cd -P -- "$(dirname -- "$source_path")" && pwd)"
    source_path="$(readlink -- "$source_path")"
    case "$source_path" in
        /*) ;;
        *) source_path="$link_dir/$source_path" ;;
    esac
done
script_dir="$(CDPATH='' cd -P -- "$(dirname -- "$source_path")" && pwd)"
app="$script_dir/YPlayer.py"

if [ ! -f "$app" ]; then
    printf 'Fehler: %s wurde nicht gefunden.\n' "$app" >&2
    exit 1
fi

python=""
for candidate in \
    "${YPLAYER_VENV:-$HOME/.local/share/yplayer/venv}/bin/python3" \
    "$script_dir/venv/bin/python3" \
    "$script_dir/.venv/bin/python3"
do
    if [ -x "$candidate" ]; then
        python="$candidate"
        break
    fi
done

if [ -z "$python" ]; then
    if ! python="$(command -v python3)"; then
        printf 'Fehler: Python 3 wurde nicht gefunden. Bitte Python 3.11 oder neuer installieren.\n' >&2
        exit 1
    fi
fi

# Fehlende Abhaengigkeiten frueh und verstaendlich melden, statt mit einem
# Python-Traceback abzubrechen (der beim Start ueber das Menue unsichtbar bliebe).
if ! "$python" - <<'PY'
import sys

# "python -" setzt das aktuelle Verzeichnis an den Anfang von sys.path. Dort
# abgelegte Dateien (z. B. importlib.py) duerfen nicht geladen werden - und
# YPlayer.py selbst sieht das aktuelle Verzeichnis spaeter auch nicht.
sys.path[:] = [p for p in sys.path if p not in ("", ".")]
import importlib.util


if sys.version_info < (3, 11):
    sys.exit(f"Python {sys.version_info.major}.{sys.version_info.minor} ist zu alt (benötigt: 3.11+).")
missing = [m for m in ("PyQt6", "yt_dlp", "ytmusicapi") if importlib.util.find_spec(m) is None]
if missing:
    sys.exit("Fehlende Python-Pakete: " + ", ".join(missing))
PY
then
    {
        printf '\nFehler: YPlayer kann mit %s nicht gestartet werden.\n' "$python"
        printf 'Abhängigkeiten einrichten:\n'
        printf '  "%s/install.sh"\n' "$script_dir"
        printf 'oder von Hand:\n'
        printf '  python3 -m venv "%s/venv"\n' "$script_dir"
        printf '  "%s/venv/bin/python3" -m pip install -r "%s/requirements.txt"\n' "$script_dir" "$script_dir"
    } >&2
    exit 1
fi

exec "$python" "$app" "$@"
