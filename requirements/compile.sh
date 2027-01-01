#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 LunaByteGirl
#
# Erzeugt die Lock-Dateien der Release-Builds aus build.in (und damit aus
# ../requirements.txt): exakte Versionen plus SHA256-Prüfsummen, getrennt für
#   build-linux-x86_64.txt   AppImage          (release.yml, build_appimage.sh)
#   build-windows-x64.txt    Installer und ZIP (release.yml)
# sowie aus audit.in
#   audit.txt                pip-audit, das Prüfwerkzeug von audit.yml
#
# Aufruf:
#   requirements/compile.sh             Locks an geänderte Eingaben anpassen;
#                                       bereits gepinnte Versionen bleiben stehen
#   requirements/compile.sh --upgrade   alle Pakete auf den neuesten Stand heben
#                                       (yt-dlp!); weitere Argumente gehen an uv
#
# Benötigt uv (https://docs.astral.sh/uv/). Die Auflösung läuft plattform-
# unabhängig: alle Dateien lassen sich auf jedem System erzeugen.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

# Muss zu BUILD_PYTHON_VERSION in .github/workflows/release.yml passen.
PYTHON_VERSION="3.13"

# Karenzzeit: Es werden nur Dateien berücksichtigt, die mindestens so lange auf
# PyPI liegen. Eine gekaperte oder zurückgezogene Veröffentlichung fällt meist
# binnen Tagen auf - so landet sie nicht sofort mit Prüfsumme in den Locks
# (auch nicht yt-dlp: bewusst keine Ausnahme). Nur für einen eiligen, von Hand
# geprüften Sprung verkürzen:
#   YPLAYER_LOCK_COOLDOWN="0 days" requirements/compile.sh --upgrade-package yt-dlp
LOCK_COOLDOWN="${YPLAYER_LOCK_COOLDOWN:-7 days}"

command -v uv >/dev/null 2>&1 || {
    echo "FEHLER: uv wurde nicht gefunden (Installation: https://docs.astral.sh/uv/)." >&2
    exit 1
}

compile() {
    local input="$1" platform="$2" output="$3"
    shift 3
    # --no-build: nur Wheels. Beim Auflösen wird so kein fremder Build-Code
    # ausgeführt, und ein Paket ohne Wheel fällt hier auf statt erst im Release.
    # --custom-compile-command: der Kopf der Lock-Datei nennt dieses Skript und
    # hängt nicht von den hier übergebenen Argumenten ab (stabile Diffs).
    uv pip compile "$input" \
        --quiet \
        --generate-hashes \
        --no-build \
        --python-version "$PYTHON_VERSION" \
        --python-platform "$platform" \
        --exclude-newer "$LOCK_COOLDOWN" \
        --custom-compile-command "requirements/compile.sh" \
        --output-file "$output" \
        "$@"
    echo "Aktualisiert: requirements/$output"
}

# manylinux_2_35 = glibc des Linux-Build-Runners (ubuntu-22.04 in release.yml).
# Das allgemeine "x86_64-unknown-linux-gnu" nimmt eine ältere glibc an und würde
# PyQt6 auf einer alten Version festhalten (neuere Qt-Wheels sind manylinux_2_34).
compile build.in x86_64-manylinux_2_35 build-linux-x86_64.txt "$@"
compile build.in x86_64-pc-windows-msvc build-windows-x64.txt "$@"
# pip-audit für .github/workflows/audit.yml (läuft dort auf ubuntu-latest).
compile audit.in x86_64-manylinux_2_35 audit.txt "$@"
