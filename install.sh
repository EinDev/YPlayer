#!/usr/bin/env bash
# YPlayer fuer den aktuellen Benutzer einrichten (Linux, ohne Root-Rechte).
#
#   ./install.sh               Venv + Abhaengigkeiten, Starter, Menueeintrag, Icon
#   ./install.sh --no-venv     nur Starter, Menueeintrag und Icon
#   ./install.sh --uninstall   Starter, Menueeintrag, Icon und Venv wieder entfernen
#
# Das Skript kann beliebig oft ausgefuehrt werden (z. B. nach einem Update oder
# nachdem das Repository verschoben wurde). Das Repository selbst wird nicht
# kopiert: der Menueeintrag zeigt auf run_yplayer.sh in diesem Ordner.
set -euo pipefail

usage() {
    sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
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

script_dir="$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
case "$script_dir" in
    *$'\n'*) die "Der Pfad des Repositorys enthält einen Zeilenumbruch." ;;
esac

data_home="${XDG_DATA_HOME:-$HOME/.local/share}"
# YPlayer.py sucht sein Venv fest unter ~/.local/share/yplayer/venv.
venv_dir="${YPLAYER_VENV:-$HOME/.local/share/yplayer/venv}"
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

uninstall() {
    rm -f -- "$desktop_file" "$icon_png" "$icon_svg"
    if link_is_ours; then
        rm -f -- "$bin_link"
    elif [ -e "$bin_link" ] || [ -L "$bin_link" ]; then
        printf 'Hinweis: %s gehört nicht zu dieser Installation und bleibt erhalten.\n' "$bin_link"
    fi
    # Nur ein echtes Venv loeschen (erkennbar an pyvenv.cfg), nie einen beliebigen Ordner.
    if [ -f "$venv_dir/pyvenv.cfg" ]; then
        rm -rf -- "$venv_dir"
    fi
    refresh_caches
    printf 'YPlayer wurde entfernt (Menüeintrag, Icon, Starter, Venv).\n'
    printf 'Persönliche Daten bleiben erhalten. Zum vollständigen Löschen:\n'
    printf '  rm -rf "%s" "%s"\n' "$HOME/.local/share/yplayer" "$HOME/.cache/yplayer"
}

install_venv() {
    local base_python
    base_python="$(command -v python3)" || die "python3 wurde nicht gefunden. Bitte Python 3.10 oder neuer installieren."
    "$base_python" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' \
        || die "Python 3.10 oder neuer wird benötigt (gefunden: $("$base_python" --version 2>&1))."

    # Fehlendes oder defektes Venv (neu) anlegen.
    if ! "$venv_dir/bin/python3" -c 'import pip' >/dev/null 2>&1; then
        printf '== Erstelle virtuelle Umgebung: %s\n' "$venv_dir"
        mkdir -p -- "$(dirname -- "$venv_dir")"
        "$base_python" -m venv --clear "$venv_dir" \
            || die "Das Venv konnte nicht erstellt werden. Unter Debian/Ubuntu fehlt evtl. das Paket python3-venv."
    fi

    printf '== Installiere Abhängigkeiten\n'
    "$venv_dir/bin/python3" -m pip install --upgrade pip >/dev/null 2>&1 \
        || printf 'Hinweis: pip konnte nicht aktualisiert werden - es geht mit der vorhandenen Version weiter.\n'
    "$venv_dir/bin/python3" -m pip install --upgrade -r "$script_dir/requirements.txt" \
        || die "Die Abhängigkeiten konnten nicht installiert werden (Internetverbindung prüfen)."
    "$venv_dir/bin/python3" -c 'import PyQt6.QtWidgets, PyQt6.QtSvg, PyQt6.QtMultimedia, yt_dlp, ytmusicapi' \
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
                Exec=*) printf 'Exec=%s %%U\n' "$(desktop_exec_quote "$launcher")" ;;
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
