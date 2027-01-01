#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 LunaByteGirl
# YPlayer fuer den aktuellen Benutzer einrichten (Linux, ohne Root-Rechte).
#
#   ./install.sh               virtuelle Umgebung (Venv) mit den Abhaengigkeiten,
#                              Starter "yplayer", Menueeintrag, Icon
#   ./install.sh --no-venv     nur Starter, Menueeintrag und Icon
#   ./install.sh --uninstall   Starter, Menueeintrag, Icon und Venv wieder entfernen
#   ./install.sh --help        diese Hilfe
#
# Das Skript kann beliebig oft ausgefuehrt werden (z. B. nach einem Update oder
# nachdem das Repository verschoben wurde). Das Repository selbst wird nicht
# kopiert: der Menueeintrag zeigt auf run_yplayer.sh in diesem Ordner.
#
# Das Venv liegt in ~/.local/share/yplayer/venv (anderer Ort: YPLAYER_VENV).
# --uninstall entfernt Starter, Menueeintrag und Icon nur, wenn sie auf diesen
# Ordner zeigen, und das Venv nur mit der Markierung .yplayer-venv. Persoenliche
# Daten (~/.local/share/yplayer, ~/.cache/yplayer) bleiben immer erhalten.
#
# Sicherheitsregeln (bitte beim Aendern beibehalten):
#   - Ein Venv wird nur geleert oder geloescht, wenn es die Markierungsdatei
#     .yplayer-venv enthaelt, die dieses Skript beim Anlegen schreibt. Ein
#     fremder Ordner in YPLAYER_VENV wird nie ueberschrieben.
#   - Aeltere Installationen ohne Markierung: nur am Standardpfad
#     ~/.local/share/yplayer/venv wird ein vorhandenes Venv bei der naechsten
#     Installation uebernommen (Markierung ergaenzt, Reparatur ohne Loeschen).
#     --uninstall loescht ein Venv ohne Markierung nie.
#   - Menueeintrag und Icons werden bei --uninstall nur entfernt, wenn der
#     Menueeintrag auf dieses Repository zeigt.
#   - Python laeuft immer mit -I (isolierter Modus), damit weder das aktuelle
#     Verzeichnis noch PYTHONPATH Code einschleusen koennen.
set -euo pipefail

usage() {
    sed -n '2,17p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

die() {
    printf 'Fehler: %s\n' "$*" >&2
    exit 1
}

mode="install"
with_venv=1
for arg in "$@"; do
    case "$arg" in
        --uninstall) mode="uninstall" ;;
        --no-venv) with_venv=0 ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; die "Unbekannte Option: $arg" ;;
    esac
done

if [ "$(id -u)" -eq 0 ]; then
    die "Bitte ohne sudo/root ausführen - installiert wird nur ins eigene Home-Verzeichnis."
fi
[ -n "${HOME:-}" ] || die "HOME ist nicht gesetzt."
case "$HOME" in
    /*) ;;
    *) die "HOME muss ein absoluter Pfad sein." ;;
esac

# CDPATH leeren: sonst koennte "cd" in ein gleichnamiges Verzeichnis aus CDPATH wechseln.
script_dir="$(CDPATH='' cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
case "$script_dir" in
    *$'\n'*) die "Der Pfad des Repositorys enthält einen Zeilenumbruch." ;;
esac

# XDG Base Directory Specification: relative Pfade sind ungueltig und werden ignoriert.
case "${XDG_DATA_HOME:-}" in
    /*) data_home="$XDG_DATA_HOME" ;;
    *) data_home="$HOME/.local/share" ;;
esac
# YPlayer.py sucht sein Venv fest unter ~/.local/share/yplayer/venv.
default_venv_dir="$HOME/.local/share/yplayer/venv"
venv_dir="${YPLAYER_VENV:-$default_venv_dir}"
case "$venv_dir" in
    /*) ;;
    *) die "YPLAYER_VENV muss ein absoluter Pfad sein: $venv_dir" ;;
esac
# Markierung: Dieses Venv wurde von install.sh angelegt und darf von ihm
# geleert bzw. geloescht werden.
venv_marker="$venv_dir/.yplayer-venv"
bin_dir="$HOME/.local/bin"
launcher="$script_dir/run_yplayer.sh"
bin_link="$bin_dir/yplayer"
desktop_file="$data_home/applications/YPlayer.desktop"
icon_png="$data_home/icons/hicolor/256x256/apps/yplayer.png"
icon_svg="$data_home/icons/hicolor/scalable/apps/yplayer.svg"

# Ein Argument fuer den Exec=-Schluessel einer .desktop-Datei quoten
# (Desktop Entry Specification: erst Exec-Quoting, dann String-Escaping).
desktop_exec_quote() {
    local s="$1"
    s="${s//\\/\\\\}"
    s="${s//\"/\\\"}"
    s="${s//\`/\\\`}"
    s="${s//\$/\\\$}"
    s="${s//%/%%}"
    s="${s//\\/\\\\}"
    printf '"%s"' "$s"
}

# Wert fuer einen String-Schluessel (z. B. Icon=) escapen.
desktop_string_escape() {
    local s="$1"
    s="${s//\\/\\\\}"
    printf '%s' "$s"
}

refresh_caches() {
    if command -v update-desktop-database >/dev/null 2>&1; then
        update-desktop-database "$data_home/applications" >/dev/null 2>&1 || true
    fi
    if command -v gtk-update-icon-cache >/dev/null 2>&1; then
        gtk-update-icon-cache -q -t "$data_home/icons/hicolor" >/dev/null 2>&1 || true
    fi
}

link_is_ours() {
    [ -L "$bin_link" ] && [ "$(readlink -- "$bin_link")" = "$launcher" ]
}

# Die Exec=-Zeile, die diese Installation in den Menueeintrag schreibt.
# Ohne Feldcode (%U): YPlayer nimmt keine Dateien oder URLs entgegen. Mit %U
# boten Dateimanager und Browser YPlayer als Ziel an und reichten fremde
# Zeichenketten als Argumente durch.
desktop_exec_line() {
    printf 'Exec=%s' "$(desktop_exec_quote "$launcher")"
}

# Aeltere Versionen schrieben die Zeile mit " %U"; auch solche Eintraege
# gehoeren zu dieser Installation (und werden beim Installieren ersetzt).
desktop_file_is_ours() {
    [ -f "$desktop_file" ] || return 1
    grep -Fxq -- "$(desktop_exec_line)" "$desktop_file" \
        || grep -Fxq -- "$(desktop_exec_line) %U" "$desktop_file"
}

venv_has_marker() {
    [ -f "$venv_marker" ] && [ ! -L "$venv_marker" ]
}

venv_dir_missing_or_empty() {
    if [ -L "$venv_dir" ]; then
        return 1
    fi
    if [ ! -e "$venv_dir" ]; then
        return 0
    fi
    [ -d "$venv_dir" ] && [ -z "$(ls -A -- "$venv_dir" 2>/dev/null)" ]
}

write_venv_marker() {
    printf 'Dieses Venv wurde von YPlayer (install.sh) angelegt und darf von install.sh entfernt werden.\n' \
        > "$venv_marker" || die "Die Markierung $venv_marker konnte nicht geschrieben werden."
}

venv_has_pip() {
    "$venv_dir/bin/python3" -I -c 'import pip' >/dev/null 2>&1
}

uninstall() {
    local removed="Starter"
    # Menueeintrag und Icons nur entfernen, wenn der Eintrag auf dieses Repository
    # zeigt - sonst gehoeren sie zu einer anderen Installation (z. B. einer
    # zweiten Kopie oder einem Paket).
    if desktop_file_is_ours; then
        rm -f -- "$desktop_file" "$icon_png" "$icon_svg"
        removed="Menüeintrag, Icon, Starter"
    elif [ -e "$desktop_file" ] || [ -L "$desktop_file" ]; then
        printf 'Hinweis: %s gehört nicht zu dieser Installation; Menüeintrag und Icons bleiben erhalten.\n' "$desktop_file"
    fi
    if link_is_ours; then
        rm -f -- "$bin_link"
    elif [ -e "$bin_link" ] || [ -L "$bin_link" ]; then
        printf 'Hinweis: %s gehört nicht zu dieser Installation und bleibt erhalten.\n' "$bin_link"
    fi
    # Nur ein Venv loeschen, das dieses Skript selbst angelegt hat (Markierung),
    # nie einen beliebigen Ordner oder ein mit anderen Projekten geteiltes Venv.
    if venv_has_marker && [ -f "$venv_dir/pyvenv.cfg" ]; then
        rm -rf -- "$venv_dir"
        removed="$removed, Venv"
    elif [ -e "$venv_dir" ]; then
        printf 'Hinweis: %s wurde nicht von install.sh angelegt (Markierung .yplayer-venv fehlt) und bleibt erhalten.\n' "$venv_dir"
    fi
    refresh_caches
    printf 'YPlayer wurde entfernt (%s).\n' "$removed"
    printf 'Persönliche Daten bleiben erhalten. Zum vollständigen Löschen:\n'
    printf '  rm -rf "%s" "%s"\n' "$HOME/.local/share/yplayer" "$HOME/.cache/yplayer"
}

install_venv() {
    local base_python
    base_python="$(command -v python3)" || die "python3 wurde nicht gefunden. Bitte Python 3.11 oder neuer installieren."
    "$base_python" -I -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
        || die "Python 3.11 oder neuer wird benötigt (gefunden: $("$base_python" --version 2>&1))."

    local venv_error="Das Venv konnte nicht erstellt werden. Unter Debian/Ubuntu fehlt evtl. das Paket python3-venv."
    if venv_dir_missing_or_empty; then
        printf '== Erstelle virtuelle Umgebung: %s\n' "$venv_dir"
        mkdir -p -- "$venv_dir"
        # Markierung zuerst: der Ordner ist neu bzw. leer und gehoert damit zu
        # YPlayer - auch wenn das Anlegen unten fehlschlaegt und wiederholt wird.
        write_venv_marker
        "$base_python" -I -m venv "$venv_dir" || die "$venv_error"
    elif venv_has_marker; then
        # Eigenes Venv: ein defektes darf geleert und neu aufgebaut werden.
        if ! venv_has_pip; then
            printf '== Erstelle virtuelle Umgebung neu: %s\n' "$venv_dir"
            # --clear entfernt auch die Markierung; sie wird in jedem Fall neu
            # geschrieben, damit ein fehlgeschlagener Versuch wiederholbar bleibt.
            if "$base_python" -I -m venv --clear "$venv_dir"; then
                write_venv_marker
            else
                [ ! -d "$venv_dir" ] || write_venv_marker
                die "$venv_error"
            fi
        fi
    elif [ "$venv_dir" = "$default_venv_dir" ] && [ -f "$venv_dir/pyvenv.cfg" ] && [ ! -L "$venv_dir" ]; then
        # Installation aus der Zeit vor der Markierung: uebernehmen. Repariert
        # wird ohne --clear, es wird also nichts geloescht.
        if ! venv_has_pip; then
            printf '== Repariere virtuelle Umgebung: %s\n' "$venv_dir"
            "$base_python" -I -m venv "$venv_dir" || die "$venv_error"
            venv_has_pip || die "Das vorhandene Venv $venv_dir ließ sich nicht reparieren. Bitte den Ordner von Hand entfernen und install.sh erneut starten."
        fi
        printf 'Hinweis: Das vorhandene Venv %s wird ab jetzt von install.sh verwaltet.\n' "$venv_dir"
        write_venv_marker
    elif ! venv_has_pip; then
        die "$venv_dir ist kein von install.sh angelegtes Venv (Markierung .yplayer-venv fehlt) und wird nicht überschrieben. Bitte ein leeres oder neues Verzeichnis wählen, den Ordner von Hand entfernen oder --no-venv verwenden."
    fi
    # Sonst: fremdes, funktionierendes Venv (YPLAYER_VENV) - wird benutzt, aber
    # nicht markiert und daher von --uninstall nie geloescht.

    printf '== Installiere Abhängigkeiten\n'
    "$venv_dir/bin/python3" -I -m pip install --upgrade pip >/dev/null 2>&1 \
        || printf 'Hinweis: pip konnte nicht aktualisiert werden - es geht mit der vorhandenen Version weiter.\n'
    "$venv_dir/bin/python3" -I -m pip install --upgrade -r "$script_dir/requirements.txt" \
        || die "Die Abhängigkeiten konnten nicht installiert werden (Internetverbindung prüfen)."
    "$venv_dir/bin/python3" -I -c 'import PyQt6.QtWidgets, PyQt6.QtSvg, PyQt6.QtMultimedia, yt_dlp, ytmusicapi' \
        || die "Die Abhängigkeiten sind installiert, lassen sich aber nicht laden (siehe Meldung oben und README, Abschnitt Fehlerbehebung)."
}

install_launcher() {
    chmod +x -- "$launcher" 2>/dev/null || true
    mkdir -p -- "$bin_dir"
    if [ -L "$bin_link" ]; then
        # Eigener Link oder Link einer frueheren Installation (Repository verschoben).
        if link_is_ours || [ "$(basename -- "$(readlink -- "$bin_link")")" = "run_yplayer.sh" ]; then
            ln -sfn -- "$launcher" "$bin_link"
            return
        fi
    elif [ ! -e "$bin_link" ]; then
        ln -s -- "$launcher" "$bin_link"
        return
    fi
    printf 'Hinweis: %s existiert bereits und wird nicht überschrieben.\n' "$bin_link"
}

install_desktop_entry() {
    local tmp_dir tmp
    mkdir -p -- "$(dirname -- "$desktop_file")" "$(dirname -- "$icon_png")" "$(dirname -- "$icon_svg")"
    install -m 0644 -- "$script_dir/yplayer.png" "$icon_png"
    install -m 0644 -- "$script_dir/yplayer.svg" "$icon_svg"

    # desktop-file-validate verlangt die Endung .desktop, daher ein temporaerer Ordner.
    tmp_dir="$(mktemp -d)"
    tmp="$tmp_dir/YPlayer.desktop"
    # Vorlage ist die mitgelieferte YPlayer.desktop; nur Exec= und Icon= werden
    # durch absolute Pfade ersetzt, damit der Eintrag ohne PATH/Icon-Cache funktioniert.
    {
        while IFS= read -r line || [ -n "$line" ]; do
            case "$line" in
                Exec=*) printf '%s\n' "$(desktop_exec_line)" ;;
                Icon=*) printf 'Icon=%s\n' "$(desktop_string_escape "$icon_png")" ;;
                *) printf '%s\n' "$line" ;;
            esac
        done < "$script_dir/YPlayer.desktop"
    } > "$tmp"

    if command -v desktop-file-validate >/dev/null 2>&1; then
        if ! desktop-file-validate "$tmp"; then
            rm -rf -- "$tmp_dir"
            die "Die erzeugte .desktop-Datei ist ungültig."
        fi
    fi
    install -m 0644 -- "$tmp" "$desktop_file"
    rm -rf -- "$tmp_dir"
}

if [ "$mode" = "uninstall" ]; then
    uninstall
    exit 0
fi

# GLib (und damit GNOME, "gio launch" usw.) startet keinen Eintrag, dessen
# Programmpfad ein Prozentzeichen enthaelt - auch nicht korrekt als %% maskiert.
case "$script_dir" in
    *%*) die "Der Pfad des Repositorys enthält ein Prozentzeichen (%): $script_dir - damit lässt sich kein Menüeintrag anlegen. Bitte das Repository in einen Ordner ohne % verschieben." ;;
esac

for required in YPlayer.py run_yplayer.sh requirements.txt YPlayer.desktop yplayer.png yplayer.svg; do
    [ -f "$script_dir/$required" ] || die "$script_dir/$required fehlt - bitte aus dem vollständigen Repository starten."
done

if [ "$with_venv" -eq 1 ]; then
    install_venv
fi
install_launcher
install_desktop_entry
refresh_caches

printf '\nYPlayer ist eingerichtet.\n'
printf '  Menüeintrag: %s\n' "$desktop_file"
printf '  Starter:     %s\n' "$bin_link"
case ":${PATH:-}:" in
    *":$bin_dir:"*) ;;
    *) printf 'Hinweis: %s liegt nicht im PATH - der Befehl "yplayer" funktioniert erst danach; der Menüeintrag funktioniert sofort.\n' "$bin_dir" ;;
esac
