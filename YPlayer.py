#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 LunaByteGirl
"""
=============================================================================
 YPlayer - Minimalistischer Nativer YouTube & YouTube Music Player
=============================================================================
Features:
  - Neuer Home-Bildschirm als Standard-Startseite
  - Keine automatische Charts-Suche beim Start
  - Stabiles lokales Audio-Caching (keine Verbindungsabbrüche mehr)
  - Nahtlose Hintergrund-Pufferung des nächsten Titels
  - Google-Konto-Integration (Playlists, Alben, Lieblingslieder)
  - Ästhetisches, dunkles Studio-Design (Obsidian/Graphit & Cyan-Akzente)
  - Vektor-Schaltflächen (QtSvg) - keine Emojis
"""

import sys
import os

# Einzige Quelle der Versionsnummer: Release-Workflow, Installer und AppImage lesen
# sie über `YPlayer.py --version`. Vor einem Release hier anheben, dann `vX.Y.Z` taggen.
__version__ = "1.0.0"

# Zu alte Interpreter früh und verständlich abweisen - vor dem Venv-Wechsel und vor
# allen Drittanbieter-Importen. Bewusst ohne f-String: die Zeile muss auch auf sehr
# alten Python-Versionen noch laufen.
if sys.version_info < (3, 11):
    sys.exit("YPlayer benötigt Python 3.11 oder neuer (gefunden: Python %d.%d). "
             "Bitte Python aktualisieren: https://www.python.org/downloads/" % sys.version_info[:2])

import logging

# Diagnoseprotokoll: Alle Meldungen laufen über diesen Logger. Die Datei (yplayer.log)
# wird erst in main() eingerichtet (setup_logging); bis dahin sammelt ein kleiner
# Zwischenspeicher die frühen Meldungen (Venv-Wechsel, Verzeichnisse), damit sie
# später in der Datei landen. Beim bloßen Import (Tests) wird nichts geschrieben.
log = logging.getLogger("yplayer")
log.setLevel(logging.DEBUG)
log.propagate = False       # nie an fremde Root-Handler weiterreichen (ungeschwärzt)


class _EarlyLogBuffer(logging.Handler):
    """Hält die ersten Meldungen im Speicher, bis setup_logging() sie übernimmt."""

    CAPACITY = 200

    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        if len(self.records) < self.CAPACITY:
            self.records.append(record)


_EARLY_LOG = _EarlyLogBuffer()
log.addHandler(_EARLY_LOG)

# -----------------------------------------------------------------------------
# Automatisch in das YPlayer-Venv wechseln (nur wenn nicht als AppImage/Frozen gebaut)
# -----------------------------------------------------------------------------
VENV_DIR = os.path.expanduser("~/.local/share/yplayer/venv")
# Markiert einen bereits erfolgten Neustart, damit niemals eine Exec-Schleife entsteht.
_VENV_REEXEC_GUARD = "YPLAYER_VENV_REEXEC"
_ENTRY_POINT_NAMES = ("YPlayer", "YPlayer.py", "YPlayer.pyw")


def _is_app_entry_point():
    """True, wenn YPlayer.py selbst oder einer der Starter das Hauptskript ist.

    Wird YPlayer nur importiert (z.B. von pytest oder `python -c`), darf der
    fremde Prozess nicht durch einen Neustart im Venv ersetzt werden.
    """
    if __name__ == "__main__":
        return True
    main_file = getattr(sys.modules.get("__main__"), "__file__", None)
    if not main_file:
        return False
    try:
        main_file = os.path.realpath(main_file)
        here = os.path.dirname(os.path.realpath(__file__))
    except (OSError, ValueError):
        return False
    return os.path.dirname(main_file) == here and os.path.basename(main_file) in _ENTRY_POINT_NAMES


def _venv_python_for_reexec(venv_dir=None, prefix=None, environ=None, entry_point=None):
    """Liefert den Venv-Interpreter, in den gewechselt werden soll, sonst None."""
    venv_dir = VENV_DIR if venv_dir is None else venv_dir
    prefix = sys.prefix if prefix is None else prefix
    environ = os.environ if environ is None else environ
    if getattr(sys, "frozen", False) or os.name != "posix":
        return None
    # Wurde bereits neu gestartet, niemals erneut wechseln (verhindert Endlosschleifen,
    # falls sys.prefix und VENV_DIR z.B. wegen Symlinks nie übereinstimmen).
    if environ.pop(_VENV_REEXEC_GUARD, None):
        return None
    if not (_is_app_entry_point() if entry_point is None else entry_point):
        return None
    venv_python = os.path.join(venv_dir, "bin", "python3")
    try:
        if os.path.realpath(prefix) == os.path.realpath(venv_dir):
            return None
    except (OSError, ValueError):
        return None
    if not (os.path.isfile(venv_python) and os.access(venv_python, os.X_OK)):
        return None
    return venv_python


def _interpreter_flags(flags=None):
    """Schalter des laufenden Interpreters, die beim Neustart im Venv erhalten bleiben.

    Ohne sie verlöre `python3 -I YPlayer.py` beim Wechsel stillschweigend seine
    Abschottung (PYTHON*-Variablen, Benutzer-site-packages, Skriptordner im Suchpfad).
    Weitergereicht werden nur Schalter, die einschränken oder nichts am Verhalten der
    App ändern: -I, -E, -s, -P, -B, -O. Alles andere (-X, -W, -u, -v …) entfällt.
    """
    flags = sys.flags if flags is None else flags
    result = []
    if getattr(flags, "isolated", 0):
        result.append("-I")
    else:
        if getattr(flags, "ignore_environment", 0):
            result.append("-E")
        if getattr(flags, "no_user_site", 0):
            result.append("-s")
        if getattr(flags, "safe_path", False):
            result.append("-P")
    if getattr(flags, "dont_write_bytecode", 0):
        result.append("-B")
    optimize = getattr(flags, "optimize", 0)
    if isinstance(optimize, int) and optimize > 0:
        result.append("-" + "O" * min(optimize, 2))
    return result


# Markierung, die install.sh in ein von ihm angelegtes Venv schreibt
_VENV_MARKER_NAME = ".yplayer-venv"
# False: Venvs aus der Zeit vor der Markierung (install.sh seither nicht erneut gelaufen)
# werden weiter benutzt. Ist die Markierung vorhanden, muss sie in jedem Fall stimmen.
_VENV_REQUIRE_MARKER = False


def _venv_trust_problem(venv_python, require_marker=None):
    """Grund (deutsch), warum das Venv von `venv_python` nicht gestartet wird; None, wenn nichts dagegen spricht.

    Das Venv liegt im Datenverzeichnis und wird bei jedem Start aus dem Quellcode
    ausgeführt - sein Inhalt ist also Code. Geprüft wird billig (ein paar stat-Aufrufe),
    was sich prüfen lässt: Der Ordner, der ihn enthaltende Ordner, bin/, der Interpreter,
    pyvenv.cfg und die site-packages-Ordner gehören dem eigenen Benutzer (oder root) und
    sind für andere nicht beschreibbar (für die Gruppe nur, wenn es die eigene
    Hauptgruppe ist - Systeme mit umask 002 und privater Benutzergruppe). Die Markierung
    von install.sh muss, wenn vorhanden, eine eigene reguläre Datei sein.

    Das schützt vor anderen Benutzern und vor einem Ordner, der mit fremden Rechten
    zurückgespielt wurde - nicht vor Programmen, die unter dem eigenen Konto laufen:
    die können das Venv (und YPlayer.py selbst) ohnehin ändern.
    """
    import stat as st_mode

    if sys.platform == "win32" or not hasattr(os, "getuid"):
        return None     # nur POSIX; unter Windows gibt es den Venv-Wechsel nicht
    if require_marker is None:
        require_marker = _VENV_REQUIRE_MARKER
    uid, gid = os.getuid(), os.getgid()
    venv_dir = os.path.dirname(os.path.dirname(os.path.abspath(venv_python)))

    def check(path, follow=True, kind=None):
        try:
            st = os.stat(path) if follow else os.lstat(path)
        except (OSError, ValueError) as e:          # ValueError: NUL im Pfad
            return f"{path} ist nicht lesbar ({type(e).__name__})"
        if kind == "dir" and not st_mode.S_ISDIR(st.st_mode):
            return f"{path} ist kein Ordner"
        if kind == "file" and not st_mode.S_ISREG(st.st_mode):
            return f"{path} ist keine reguläre Datei"
        if st.st_uid not in (uid, 0):
            return f"{path} gehört einem anderen Benutzer"
        if st_mode.S_ISLNK(st.st_mode):
            return None     # Rechte eines Symlinks sind bedeutungslos; sein Besitzer ist geprüft
        if st.st_mode & 0o002:
            return f"{path} ist für alle Benutzer beschreibbar"
        if st.st_mode & 0o020 and st.st_gid != gid:
            return f"{path} ist für eine fremde Gruppe beschreibbar"
        return None

    checks = [
        (os.path.dirname(venv_dir), True, "dir"),
        (venv_dir, True, "dir"),
        (os.path.join(venv_dir, "bin"), True, "dir"),
        (venv_python, False, None),
    ]
    config = os.path.join(venv_dir, "pyvenv.cfg")
    if os.path.lexists(config):
        checks.append((config, False, "file"))
    try:
        lib_dir = os.path.join(venv_dir, "lib")
        for name in sorted(os.listdir(lib_dir)) if os.path.isdir(lib_dir) else ():
            site_packages = os.path.join(lib_dir, name, "site-packages")
            if os.path.lexists(site_packages):
                checks.append((site_packages, True, "dir"))
    except OSError as e:
        return f"{venv_dir}/lib ist nicht lesbar ({type(e).__name__})"
    marker = os.path.join(venv_dir, _VENV_MARKER_NAME)
    if os.path.lexists(marker):
        checks.append((marker, False, "file"))
    elif require_marker:
        return f"die Markierung {_VENV_MARKER_NAME} von install.sh fehlt"
    for path, follow, kind in checks:
        problem = check(path, follow, kind)
        if problem:
            return problem
    return None


def _venv_is_trustworthy(venv_python):
    """True, wenn in dieses Venv gewechselt werden darf; sonst wird der Grund gemeldet."""
    problem = _venv_trust_problem(venv_python)
    if problem is None:
        return True
    if sys.stderr is not None:
        print(f"[YPlayer] Das Venv wird nicht benutzt: {problem}. "
              "Bitte prüfen und ./install.sh erneut ausführen.", file=sys.stderr)
    log.warning("Start: Venv wird nicht benutzt: %s", problem)
    return False


def _reexec_in_venv():
    after_reexec = bool(os.environ.get(_VENV_REEXEC_GUARD))
    venv_python = _venv_python_for_reexec()
    venv_python = venv_python if venv_python and _venv_is_trustworthy(venv_python) else None
    if not venv_python:
        log.debug("Start: kein Wechsel ins Venv (nach Neustart im Venv: %s, gepackt: %s, Präfix: %s)",
                  after_reexec, bool(getattr(sys, "frozen", False)), sys.prefix)
        return
    os.environ[_VENV_REEXEC_GUARD] = "1"
    try:
        os.execv(venv_python, [venv_python] + _interpreter_flags() + sys.argv)
    except OSError as e:
        # Defektes Venv: mit dem aktuellen Interpreter weitermachen
        os.environ.pop(_VENV_REEXEC_GUARD, None)
        # Die Schwärzung ist hier noch nicht geladen: nur Typ und Fehlernummer, kein Pfad
        if sys.stderr is not None:
            print("[YPlayer] Wechsel in das Venv fehlgeschlagen: %s (errno %s)" % (type(e).__name__, e.errno),
                  file=sys.stderr)
        log.warning("Start: Wechsel in das Venv %s fehlgeschlagen: %s", venv_python, e)


def _handle_version_flag(argv=None, entry_point=None):
    """`--version`: Version ausgeben und beenden - vor Venv-Wechsel, Qt und allen Importen."""
    argv = sys.argv if argv is None else argv
    if "--version" not in argv[1:]:
        return
    if not (_is_app_entry_point() if entry_point is None else entry_point):
        return
    # Fensteranwendung unter Windows (pythonw, PyInstaller --windowed): kein stdout.
    if sys.stdout is not None:
        print(f"YPlayer {__version__}")
    sys.exit(0)


_handle_version_flag()
_reexec_in_venv()

import atexit
import faulthandler
import functools
import hashlib
import json
import ctypes
import importlib.util
import ipaddress
import itertools
import logging.handlers
import math
import operator
import random
import platform
import re
import shutil
import sqlite3
import stat
import tempfile
import datetime
import time
import traceback
import socket
import struct
import uuid
import threading
import subprocess
import unicodedata
import sysconfig
import urllib.error
import urllib.request
import urllib.parse
from pathlib import Path
from typing import Any, Callable, TypedDict

# PyQt6 & QtSvg Imports
from PyQt6.QtCore import (
    Qt, QThread, pyqtSignal, QUrl, QSize, QRunnable, QThreadPool, QByteArray, QTimer, QBuffer, QIODevice
)
from PyQt6.QtCore import PYQT_VERSION_STR, QT_VERSION_STR, QtMsgType, qInstallMessageHandler
from PyQt6.QtGui import (
    QPixmap, QImage, QImageReader, QFont, QKeySequence, QShortcut, QIcon, QPainter, QPainterPath
)
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QSlider, QListWidget, QListWidgetItem,
    QStackedWidget, QFrame, QSizePolicy, QMessageBox, QScrollArea, QGridLayout, QAbstractSlider
)
from PyQt6.QtMultimedia import QMediaPlayer, QAudioOutput, QMediaDevices

# yt-dlp & ytmusicapi
# yt-dlp lädt als Bibliothek von sich aus "Plugins": beliebige Python-Dateien aus
# ~/.config/yt-dlp/plugins/, ~/.yt-dlp/plugins/, /etc/yt-dlp/plugins/ und jedem Ordner
# "yt_dlp_plugins" in sys.path. Sie liefen in diesem Prozess, der die Google-Sitzung
# hält. YPlayer braucht keine davon und schaltet sie ab. Die Variable wird bei jedem
# Laden ausgewertet (yt_dlp/plugins.py: load_plugins) und muss deshalb gesetzt sein,
# bevor yt_dlp importiert und der erste YoutubeDL angelegt wird.
YTDLP_NO_PLUGINS_ENV = "YTDLP_NO_PLUGINS"
os.environ[YTDLP_NO_PLUGINS_ENV] = "1"

import yt_dlp
import yt_dlp.cookies as _ytdlp_cookies
from yt_dlp.cookies import extract_cookies_from_browser
from ytmusicapi.auth.browser import sapisid_from_cookie, get_authorization, YTM_DOMAIN, initialize_headers
from ytmusicapi import YTMusic
try:
    from ytmusicapi.exceptions import YTMusicServerError
except ImportError:      # sehr alte ytmusicapi-Versionen kennen die Ausnahmeklassen nicht
    class YTMusicServerError(Exception):    # type: ignore[no-redef]
        """Platzhalter: von alten ytmusicapi-Versionen wird diese Klasse nie ausgelöst."""



def _disable_ytdlp_plugins():
    """Zweite Sicherung neben YTDLP_NO_PLUGINS: yt-dlp kennt danach keinen Plugin-Ordner mehr."""
    os.environ[YTDLP_NO_PLUGINS_ENV] = "1"
    try:
        from yt_dlp.globals import plugin_dirs
        plugin_dirs.value = []
    except Exception:
        # Ältere yt-dlp-Versionen kennen yt_dlp.globals nicht; dort gilt allein die Variable.
        pass


_disable_ytdlp_plugins()

# Nur diese Extraktoren von yt-dlp darf YPlayer benutzen (reguläre Ausdrücke auf den
# Extraktornamen, Option "allowed_extractors"). Alles andere - der generische Extraktor
# für beliebige Webseiten, file://, die rund 1800 übrigen Seiten - bleibt ausgesperrt,
# selbst wenn doch einmal eine fremde Adresse bei yt-dlp ankäme.
YTDLP_EXTRACTORS_VIDEO = ("youtube",)                       # https://www.youtube.com/watch?v=<id>
YTDLP_EXTRACTORS_SEARCH = ("youtube", "youtube:search")     # zusätzlich "ytsearchN:<Text>"


# -----------------------------------------------------------------------------
# Hilfsprogramme von yt-dlp (deno, ffmpeg/ffprobe)
#
# yt-dlp startet sie von sich aus über ihren bloßen Namen. Unter Windows sucht es
# "deno" dabei ausdrücklich auch im aktuellen Arbeitsverzeichnis (yt_dlp/utils/
# _jsruntime.py: _find_exe, samt .bat/.cmd), und Windows selbst löst "ffmpeg" ebenfalls
# zuerst über das Arbeitsverzeichnis auf. Eine dort abgelegte deno.exe/ffmpeg.exe -
# etwa im Download-Ordner, aus dem der portable Build gestartet wird - liefe beim
# ersten Titel. Deshalb sucht YPlayer die Programme selbst (nie im Arbeitsverzeichnis)
# und übergibt yt-dlp nur absolute Pfade; zusätzlich verlässt main() unter Windows
# das Arbeitsverzeichnis (siehe _leave_untrusted_cwd).
# -----------------------------------------------------------------------------
# Unter Windows nur echte Programme - keine .bat/.cmd, die über cmd.exe liefen
_HELPER_EXTENSIONS_WINDOWS = (".exe", ".com")
# ffmpeg nicht gefunden: yt-dlp bekommt einen Ort, den es nicht geben kann (unterhalb
# einer Datei), und arbeitet dann ohne ffmpeg, statt den bloßen Namen zu starten.
_NO_FFMPEG_LOCATION = os.path.join(os.path.abspath(__file__), "ffmpeg-nicht-gefunden")
_HELPER_OPTIONS_LOCK = threading.Lock()
_HELPER_OPTIONS: dict[str, Any] | None = None


def _helper_search_dirs(environ=None):
    """Ordner für Hilfsprogramme: Programmordner (gepackter Build), Skriptordner der
    Python-Umgebung (dorthin installiert pip "deno") und die absoluten Einträge von PATH.

    Relative PATH-Einträge ("", ".", "bin") hängen vom Arbeitsverzeichnis ab und entfallen.
    """
    environ = os.environ if environ is None else environ
    candidates: list[str | None] = []
    if getattr(sys, "frozen", False):
        candidates.append(os.path.dirname(os.path.abspath(sys.executable)))
    try:
        candidates.append(sysconfig.get_path("scripts"))
    except Exception:
        pass
    for entry in str(environ.get("PATH") or "").split(os.pathsep):
        entry = entry.strip().strip('"')
        # Unter Windows ist auch "\\tools" (ohne Laufwerk) vom aktuellen Laufwerk abhängig
        if entry and os.path.isabs(entry) and (os.name != "nt" or os.path.splitdrive(entry)[0]):
            candidates.append(entry)
    dirs: list[str] = []
    seen = set()
    for directory in candidates:
        if not directory or not os.path.isabs(directory):
            continue
        key = os.path.normcase(os.path.normpath(directory))
        if key not in seen:
            seen.add(key)
            dirs.append(directory)
    return dirs


def find_helper(name, environ=None, platform=None):
    """Absoluter Pfad eines Hilfsprogramms oder None - gesucht wird nie im Arbeitsverzeichnis."""
    platform = sys.platform if platform is None else platform
    if not isinstance(name, str) or not name or name != os.path.basename(name) or name in (".", ".."):
        return None                     # nur ein Dateiname: "/bin/sh" oder "../x" würden die Ordnerliste umgehen
    extensions = _HELPER_EXTENSIONS_WINDOWS if platform == "win32" else ("",)
    for directory in _helper_search_dirs(environ):
        for extension in extensions:
            candidate = os.path.join(directory, name + extension)
            try:
                if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                    return os.path.abspath(candidate)
            except (OSError, ValueError):
                continue
    return None


def ytdlp_helper_options():
    """Optionen für jeden YoutubeDL-Aufruf: deno und ffmpeg nur über absolute, selbst ermittelte Pfade.

    Die Suche läuft einmal je Programmlauf. Ohne deno gibt es keine JavaScript-Laufzeit
    (yt-dlp weicht dann wie bisher auf den eingeschränkten Abrufweg aus), ohne ffmpeg
    keine Nachbearbeitung - in beiden Fällen startet yt-dlp nichts über einen bloßen Namen.
    """
    global _HELPER_OPTIONS
    with _HELPER_OPTIONS_LOCK:
        if _HELPER_OPTIONS is None:
            deno, ffmpeg = find_helper("deno"), find_helper("ffmpeg")
            log.info("Hilfsprogramme: deno %s, ffmpeg %s",
                     "gefunden" if deno else "nicht gefunden", "gefunden" if ffmpeg else "nicht gefunden")
            _HELPER_OPTIONS = {
                "js_runtimes": {"deno": {"path": deno}} if deno else {},
                "ffmpeg_location": ffmpeg or _NO_FFMPEG_LOCATION,
            }
        # Kopie: yt-dlp verändert die übergebenen Wörterbücher
        return {"js_runtimes": {k: dict(v) for k, v in _HELPER_OPTIONS["js_runtimes"].items()},
                "ffmpeg_location": _HELPER_OPTIONS["ffmpeg_location"]}


def _leave_untrusted_cwd(platform=None):
    """Windows: wechselt beim Start in das Datenverzeichnis und liefert es (sonst None).

    Windows sucht Programme, die über ihren bloßen Namen gestartet werden, auch im
    aktuellen Arbeitsverzeichnis - und das ist der Ordner, aus dem YPlayer gestartet
    wurde (Downloads, ein USB-Stick, ein entpacktes Archiv). YPlayer selbst benutzt
    keine relativen Pfade; nach dem Wechsel kann auch keine Bibliothek mehr versehentlich
    etwas aus diesem Ordner ausführen. Unter Linux gilt das Arbeitsverzeichnis nicht als
    Suchort, dort bleibt alles wie es ist.
    """
    platform = sys.platform if platform is None else platform
    if platform != "win32":
        return None
    for candidate in (str(DATA_DIR), os.path.dirname(os.path.abspath(sys.executable))):
        try:
            os.chdir(candidate)
            return candidate
        except OSError as e:
            log.warning("Arbeitsverzeichnis konnte nicht gewechselt werden: %s", type(e).__name__)
    return None


# -----------------------------------------------------------------------------
# Pfade & Verzeichnisse (Plattformübergreifend Linux & Windows)
# -----------------------------------------------------------------------------
if sys.platform == "win32":
    # `or`: eine leer gesetzte Variable würde sonst einen relativen Pfad ergeben
    DATA_DIR = Path(os.environ.get("APPDATA") or Path.home()) / "YPlayer"
    CACHE_DIR = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "YPlayer" / "cache"
else:
    DATA_DIR = Path.home() / ".local" / "share" / "yplayer"
    CACHE_DIR = Path.home() / ".cache" / "yplayer"

CACHE_THUMBS = CACHE_DIR / "thumbs"
CACHE_AUDIO = CACHE_DIR / "audio"

FAVORITES_FILE = DATA_DIR / "favorites.json"
HISTORY_FILE = DATA_DIR / "history.json"
SESSION_FILE = DATA_DIR / "google_session.json"
GOOGLE_ACCOUNT_FILE = DATA_DIR / "google_account.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
DISCORD_SESSION_FILE = DATA_DIR / "discord_session.json"

# Dateien mit Sitzungs- bzw. Kontodaten: nur für den eigenen Benutzer lesbar
# (google_session.bin: per DPAPI geschützte Sitzung unter Windows)
PRIVATE_FILES = (SESSION_FILE, SESSION_FILE.with_suffix(".bin"), GOOGLE_ACCOUNT_FILE, DISCORD_SESSION_FILE)

# Probleme beim Start (z.B. nicht beschreibbares Datenverzeichnis); main() zeigt sie an
STARTUP_WARNINGS: list[str] = []


def _restrict_permissions(path, mode):
    """Setzt Dateirechte auf POSIX-Systemen; unter Windows und bei Fehlern wirkungslos."""
    if os.name != "posix":
        return
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _early_eprint(message):
    """Meldung auf stderr, geschwärzt sobald die Schwärzung (weiter unten) geladen ist."""
    printer = globals().get("_eprint")
    if printer is not None:
        printer(message)
    elif sys.stderr is not None:
        # Beim Laden des Moduls: der Text nennt Pfade, das Home-Verzeichnis wird wenigstens gekürzt
        print("[YPlayer] " + str(message).replace(os.path.expanduser("~"), "~"), file=sys.stderr)


def ensure_app_dirs():
    """Legt Daten- und Cache-Verzeichnisse an, ohne bei Fehlern den Start abzubrechen."""
    for directory in (DATA_DIR, CACHE_DIR, CACHE_THUMBS, CACHE_AUDIO):
        try:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        except OSError as e:
            msg = f"Verzeichnis {directory} konnte nicht angelegt werden: {e}"
            _early_eprint(msg)
            log.warning("%s", msg)
            STARTUP_WARNINGS.append(msg)
    # Das Datenverzeichnis enthält Google-Sitzungscookies -> für andere Benutzer sperren.
    # Auch Dateien nachziehen, die ältere Versionen mit Standardrechten angelegt haben.
    _restrict_permissions(DATA_DIR, 0o700)
    for private_file in PRIVATE_FILES:
        if private_file.is_file():
            _restrict_permissions(private_file, 0o600)
    # Auch der Cache verrät etwas über den Benutzer: die Dateinamen im Audio- und
    # Thumbnail-Cache sind Video-IDs (also der Hörverlauf), die Profilbilder tragen
    # Konto-Kennungen. Ordner, die ältere Versionen mit 0755 angelegt haben, werden
    # nachgezogen; damit sind auch alle darin liegenden Dateien für andere unerreichbar.
    for cache_dir in (CACHE_DIR, CACHE_THUMBS, CACHE_AUDIO):
        _restrict_permissions(cache_dir, 0o700)
    try:
        avatars = [p for p in CACHE_THUMBS.iterdir() if p.name.startswith(("google_avatar_", "discord_avatar_"))]
    except OSError:
        avatars = []
    for avatar in avatars:
        if avatar.is_file() and not avatar.is_symlink():
            _restrict_permissions(avatar, 0o600)


ensure_app_dirs()

# -----------------------------------------------------------------------------
# Diagnoseprotokoll (yplayer.log im Datenverzeichnis)
#
# Ziel: Fehlerberichte beantwortbar machen, ohne dass Geheimnisse oder
# persönliche Daten in der Datei landen. Dafür gelten zwei Ebenen:
#   1. Aufrufer protokollieren gar nicht erst Cookies, Header, Sitzungsinhalte,
#      Titel oder Suchanfragen - nur Video-IDs, Zähler, Fehlertypen und -texte.
#   2. Jede Meldung läuft zusätzlich durch RedactingFilter (schwärzt Cookie-
#      Paare, Authorization-Werte, lange Zeichenketten, Abfrage-Teile von URLs
#      und kürzt das Home-Verzeichnis zu "~"), weil Fehlertexte von yt-dlp und
#      ytmusicapi beliebigen Inhalt tragen können.
# Das Protokoll darf die App nie stören: Fehler beim Öffnen oder Schreiben
# werden verschluckt, dann gibt es eben keine Datei.
# -----------------------------------------------------------------------------
LOG_FILE = DATA_DIR / "yplayer.log"
LOG_MAX_BYTES = 1024 * 1024             # je Datei; mit den Sicherungen höchstens ~4 MB
LOG_BACKUP_COUNT = 3                    # yplayer.log.1 … yplayer.log.3
LOG_DEBUG_ENV = "YPLAYER_DEBUG"         # 1 | true | yes | on  (wie der Schalter --debug)
LOG_DEBUG_FLAG = "--debug"
LOG_FORMAT = "%(asctime)s %(levelname)-8s [%(threadName)s] %(message)s"
LOG_EXC_MAX_LEN = 200                   # Auszug eines Ausnahmetexts (log_exc, Traceback-Endzeilen)
LOG_EXC_INPUT_MAX_LEN = 2000            # so viel eines fremden Fehlertexts wird überhaupt angesehen
LOG_TEXT_MAX_LEN = 20000                # längere Meldungen/Tracebacks werden gekürzt (begrenzt auch die Filterzeit)
QT_LOG_MAX_MESSAGES = 200               # danach werden Qt-Meldungen nicht mehr protokolliert
QT_LOG_MESSAGE_MAX_LEN = 500
LOG_MAX_UNCAUGHT = 25                   # so viele unbehandelte Ausnahmen je Lauf erhalten einen Traceback
LOG_REDACTED = "[geschwärzt]"
LOG_MASKED = "[…]"                      # persönlicher Text (Titel, Namen, Suchanfragen), kein Geheimnis
LOG_TRUNCATED = " … [gekürzt]"
LOG_CHUNK_LEN = 4096                    # so viel Text sieht ein regulärer Ausdruck höchstens am Stück
LOG_TOKEN_MAX_LEN = 1024                # längere Zeichenketten ohne Leerraum werden als Ganzes geschwärzt
LOG_TRACEBACK_PREFIX = "  | "           # Folgezeilen eines Tracebacks: nie mit einem Zeitstempel verwechselbar
_LOG_MARKERS = (LOG_REDACTED, LOG_MASKED, "[E-Mail]", "[IP]", "[ID]", "[Benutzer]", "?…", "/…")

# --- Regeln für reguläre Ausdrücke in diesem Abschnitt -----------------------
# Python kennt kein Zeitlimit für `re`, und `re` hält die GIL: ein Muster mit
# mehrdeutigen Alternativen oder verschachtelten Wiederholungen friert die ganze
# Oberfläche ein. Deshalb gilt hier:
#   * keine verschachtelten Wiederholungen, keine überlappenden Alternativen;
#   * jede Wiederholung ist entweder begrenzt ({0,64}) oder das Muster kann nur
#     am Anfang eines Laufs beginnen (Lookbehind), sodass kein Zeichen von mehr
#     als einem Startpunkt aus mehrfach gelesen wird;
#   * Werte in Anführungszeichen und alles "bis zum Zeilenende" wird von Hand
#     durchlaufen (_log_value_end), nicht per Muster;
#   * zusätzlich sieht kein Muster mehr als LOG_CHUNK_LEN Zeichen am Stück.
# tests/test_security_logging.py misst die Laufzeit mit feindlichen Eingaben bis 1 MB.
# -----------------------------------------------------------------------------
_LOG_URL_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9+.-]{1,15})://([^\s'\"<>\\]{1,2048})")
_LOG_URL_PARTS_RE = re.compile(r"([^/?#]*)([^?#]*)(.*)", re.DOTALL)
_LOG_URL_VIDEO_RE = re.compile(r"[?&]v=([A-Za-z0-9_-]{11})(?:[&#]|$)")
_LOG_URL_SECRET_SEGMENTS = frozenset({"sig", "lsig", "signature", "ip", "token", "key", "expire", "ei", "id", "pot"})
_LOG_QUERY_RE = re.compile(r"\?[A-Za-z0-9_.~%-]{1,64}=[^\s'\"<>]{0,2048}")
# "ytsearch5:", "ytsearchdate:", "scsearchall:" - Suchpräfixe von yt-dlp; dahinter steht die Suchanfrage
_LOG_VIDEO_QUERY_RE = re.compile(r"\?v=[A-Za-z0-9_-]{11}[.,;:!)]{0,2}")
_LOG_SEARCH_PREFIX_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])((?:(?:yt|ytm|sc|gv|yv|nico|bili)search(?:date)?(?:[0-9]{1,4}|all)?"
    r"|[a-z]{2,12}search(?:date)?(?:[0-9]{1,4}|all)):)(?!//)")
_LOG_AUTH_SCHEME_RE = re.compile(r"(?i)\b(SAPISID(?:1P|3P)?HASH|Bearer|Basic)[ \t]{1,8}([^\s'\",;\[]{1,2048})")
_LOG_IDENT_RE = re.compile(r"[\w-]+")               # auch "ｔoken" und "Сookie" (siehe _log_key_tier)
# Cookie-Kopfzeile ohne Schlüsselwort davor: "a=1; b=2; c=3" (beginnt nur am Anfang eines Abschnitts)
_LOG_COOKIE_RUN_RE = re.compile(
    r"(?<![^\s;])[^\s;=]{1,64}=[^\s;]{0,1024};[ \t]{0,4}[^\s;=]{1,64}=[^\s;]{0,1024}(?:;[ \t]{0,4}[^\s;]{0,1024}){0,256}")
# Ohne Randbedingung: eine UUID direkt hinter weiteren Hex-Ziffern ("id3f…") ist immer noch eine UUID
_LOG_UUID_RE = re.compile(r"(?i)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_LOG_OPAQUE_RUN_RE = re.compile(r"[A-Za-z0-9_+/.-]+")
_LOG_OPAQUE_SPLIT_RE = re.compile(r"([./])")
_LOG_WORD_RE = re.compile(r"PyQt|Qt|Py(?=[A-Z])|DBus|[A-Z]?[a-z]{2,}|[A-Z]{3,}")
_LOG_HEX_ADDRESS_RE = re.compile(r"0[xX][0-9a-fA-F]{1,16}")
_LOG_PADDING_RE = re.compile(r"(\[geschwärzt\])={1,64}")
_LOG_USERINFO_RE = re.compile(r"(?<![\w.%+~-])[\w.%+~-]{1,64}:[^\s@/:'\"\[\]]{1,128}@(?=[\w\[])")
_LOG_EMAIL_RE = re.compile(r"(?<![\w.%+-])[\w.%+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63}){1,8}")
_LOG_IPV4_RE = re.compile(r"(?<![\w.])[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}(?![\w]|\.[0-9])")
_LOG_IPV6_RE = re.compile(r"(?<![\w:.])[0-9A-Fa-f:]{3,45}(?![\w:])")
_LOG_VERSION_CONTEXT_RE = re.compile(r"(?i)(?:version|ver\.?|qt|python|pyqt[0-9]?|yt-dlp|ytmusicapi|windows|kernel)[ :=]{1,3}\Z")
_LOG_LONG_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9])[0-9]{17,20}(?![A-Za-z0-9])")
# Der Name wird ganz ersetzt, auch ein sehr langer: bis zur Länge eines "Worts" (LOG_TOKEN_MAX_LEN, mehr
# sieht kein Muster) bzw. eines Dateinamens (255, wenn er Leerzeichen enthält und erst am Trenner endet).
# Die Muster beginnen nur hinter dem festen Präfix, der Name enthält keinen Trenner: lineare Laufzeit.
_LOG_POSIX_HOME_RE = re.compile(r"(?<![\w.-])(/home/|/Users/)(?!\[Benutzer\])[^/\s'\":]{1,1024}")
_LOG_WINDOWS_HOME_RE = re.compile(
    r"(?i)(?<![A-Za-z0-9])([A-Za-z]:[\\/]{1,2}Users[\\/]{1,2})(?!\[Benutzer\])"
    r"(?:[^\\/\r\n'\":*?<>|]{1,255}(?=[\\/])|[^\\/\s'\":*?<>|]{1,1024})")
_LOG_HANDLE_RE = re.compile(r"(?<![\w@.])@[\w.-]{3,30}")
_LOG_QUOTE_RE = re.compile(r"['\"]")
_LOG_QUOTE_STOP_RE = re.compile(r"['\"\\\n]")
_LOG_QUOTED_SAFE_MAX = 300              # längerer Inhalt in Anführungszeichen ist nie ein Bezeichner, eine Zahl oder ein Pfad
_LOG_SAFE_IDENT_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,59}(?:\.[A-Za-z_][A-Za-z0-9_]{0,59}){0,5}")
_LOG_SAFE_NUMBER_RE = re.compile(r"[-+]?[0-9]{1,12}(?:\.[0-9]{1,6})?")
_LOG_BRACKET_TAG_RE = re.compile(r"\[[^\[\]{}'\"\n]{1,24}\]")
_LOG_EXC_LINE_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_.]{0,100})(?:: (.*))?")
# Steuersequenzen eines Terminals (CSI, OSC samt Inhalt, Zeichensatzwahl, Einzelbefehle) - auch in der 8-Bit-Form
_LOG_ANSI_RE = re.compile(
    r"(?:\x1b\[|\x9b)[0-9;:<=>?]{0,32}[ -/]{0,4}[@-~]"
    r"|(?:\x1b\]|\x9d)[^\x07\x1b\x9c\n]{0,512}(?:\x07|\x1b\\|\x9c)"
    r"|\x1b[()*+][0-9A-Za-z]|\x1b[=>78cDEHMNOZ]")
# Unsichtbare Formatzeichen (weicher Trennstrich, Breite null, Schreibrichtung): Sie könnten
# ein Geheimnis in Stücke teilen, die keine Regel mehr erkennt, oder die Anzeige umkehren.
_LOG_FORMAT_CHARS_RE = re.compile("[\u00ad\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb]")
_LOG_NONPRINTABLE_RE = re.compile(r"[^ -~]")
_LOG_PLAIN_WORD_RE = re.compile(r"[A-Z]?[a-z]{1,40}|[A-Z]{1,40}")
_LOG_EXOTIC_RE = re.compile(r"[^ -~\n\r\t]")
_LOG_PLAIN_PAIR_RE = re.compile(r"[a-z]{1,8}|[0-9]{1,5}")
# Ein "Wert" nur aus Leerraum, auch in der Schreibweise, die _log_escape daraus macht (\\r, \\n, \\t)
_LOG_ESCAPED_SPACE_RE = re.compile(r"(?:\\[rnt]|\s){1,64}")
_LOG_ESCAPES = {"\n": "\\n", "\r": "\\r", "\t": "\\t"}

# Schlüsselnamen werden vor dem Vergleich kleingeschrieben und von "_" und "-" befreit:
# access_token, accessToken und Access-Token sind derselbe Schlüssel.
_LOG_HEADER_KEYS = frozenset({
    "authorization", "proxyauthorization", "cookie", "setcookie", "xgoogvisitorid", "xyoutubeidentitytoken",
    "xgoogpageid"})
_LOG_STRONG_PARTS = (
    "token", "secret", "passwor", "passwd", "passphrase", "nonce", "signature", "apikey", "visitordata", "visitorid",
    "credential", "apisid", "logininfo", "privatekey", "sessionkey", "authkey", "authorization",
    "sapisidhash", "sessionid", "bearer", "datasyncid", "oauthcode", "cookievalue")
_LOG_STRONG_KEYS = frozenset({"pwd", "pass", "pw", "jwt", "pot", "dsid"})
_LOG_COOKIE_KEYS = frozenset({
    "ysc", "sig", "lsig", "visitorinfo1live", "visitorprivacymetadata", "pref", "socs", "consent", "nid", "aec"})
_LOG_WEAK_KEYS = frozenset({
    "code", "key", "auth", "authcode", "otp", "pin", "challenge", "verifier", "codeverifier", "session", "continuation",
    "clicktrackingparams", "serializedshareentity", "s", "n", "xgoogauthuser"})
# Buchstaben anderer Schriften, die wie lateinische aussehen ("Сookie" mit kyrillischem С, "tοken" mit
# griechischem ο): Schlüsselnamen werden vor dem Vergleich darauf abgebildet. Vollbreite Formen, das
# Kelvin-Zeichen und das lange s erledigt die Unicode-Normalisierung (NFKD).
_LOG_CONFUSABLES = str.maketrans(
    "асԁеһіјкмоԛрѕтухАВЕНІЈКМОРЅСТУХαικνορτυΑΒΕΖΗΙΚΜΝΟΡΤΥΧ",
    "acdehijkmoqpstyxABEHIJKMOPSCTYXaikvoptuABEZHIKMNOPTYX")
_LOG_PII_KEYS = frozenset({
    "username", "globalname", "displayname", "nickname", "nick", "email", "mail", "phone", "accountname",
    "channelhandle", "handle", "firstname", "lastname", "fullname", "givenname", "familyname", "user",
    "discriminator"})
# Nur als Schlüssel in Anführungszeichen (dict-/JSON-Darstellungen von Server-Antworten)
_LOG_PII_QUOTED_KEYS = frozenset({
    "title", "name", "artist", "artists", "album", "author", "uploader", "channel", "description", "query", "q",
    "searchquery", "playlist", "text", "label", "subtitle", "byline", "owner"})
_LOG_VALUE_CONNECTORS = ("is ", "was ", "ist ", "war ", "lautet ", "value ", "wert ")
# Füllwörter zwischen Schlüssel und Wert bei freier Zuordnung: name='SID', value='…' / b'…' / !!str …
_LOG_LOOSE_FILLERS = tuple(connector.strip() for connector in _LOG_VALUE_CONNECTORS) + ("str", "b")
_LOG_LOOSE_WINDOW = 32                  # so weit hinter dem Schlüssel darf der Wert bei freier Zuordnung beginnen
_LOG_CONTINUATION_LINES = 64            # so viele Folgezeilen eines umbrochenen Werts werden mitgeschwärzt
_LOG_BARE_VALUE_END = frozenset(" \t\r\n;,&'\"})]>")
_LOG_LOOSE_VALUE_END = _LOG_BARE_VALUE_END | {"<"}
# Hinter "schlüssel:" oder "schlüssel=" beginnt mit diesen Zeichen kein Wert, sondern Syntax ("=> ", ": [", ": >-")
_LOG_JUNK_VALUE_START = frozenset(" \t\r\n<>([{|=:")
_LOG_COOKIE_VALUE_END = frozenset(" \t\r\n;'\"")       # Cookie-Werte enthalten "&", "," und Klammern
_LOG_PLAIN_VALUES = frozenset({"none", "null", "true", "false", "nil", "undefined", "unknown", "unbekannt"})
# Ausnahmen, deren Text Bezeichner in Anführungszeichen nennt ('NoneType', 'keyring'), keine Inhalte
_LOG_IDENTIFIER_EXCEPTIONS = frozenset({
    "AttributeError", "TypeError", "NameError", "ImportError", "ModuleNotFoundError", "UnboundLocalError",
    "NotImplementedError"})
# Kennzeichnet in einem selbst erzeugten Traceback jede Zeile, die aus dem Text einer Ausnahme stammt
# (siehe _format_exception_marked). NUL kommt in keinem Quelltext vor; steht die Marke in einem
# Ausnahmetext selbst, wird dadurch nur mehr maskiert, nie weniger.
_LOG_TB_MARK = "\x00yplayer-text\x00"
_LOG_TRACEBACK_HEADERS = ("Traceback (most recent call last):", "Stack (most recent call last):")
_LOG_TRACEBACK_FIXED_LINES = (
    "Traceback (most recent call last):", "Stack (most recent call last):",
    "The above exception was the direct cause of the following exception:",
    "During handling of the above exception, another exception occurred:")


def _log_key_tier(name):
    """Ordnet einen Schlüsselnamen ein: header, strong, cookie, weak, pii, pii_quoted oder None."""
    if len(name) > 64:
        return None
    if not name.isascii():
        name = unicodedata.normalize("NFKD", name).translate(_LOG_CONFUSABLES)
        name = "".join(ch for ch in name if not unicodedata.combining(ch))
    lowered = name.lower()
    key = lowered.replace("_", "").replace("-", "")
    if len(key) < 1 or key.isdigit():
        return None
    if key in _LOG_HEADER_KEYS:
        return "header"
    if lowered.startswith(("__secure-", "__host-")):
        return "cookie"
    if key in _LOG_STRONG_KEYS:
        return "strong"
    for part in _LOG_STRONG_PARTS:
        if part in key:
            return "strong"
    if key in _LOG_COOKIE_KEYS or key.endswith(("sid", "sidcc", "sidts")) or "visitorinfo" in key:
        return "cookie"
    if key in _LOG_WEAK_KEYS:
        return "weak"
    if key in _LOG_PII_KEYS:
        return "pii"
    if key in _LOG_PII_QUOTED_KEYS:
        return "pii_quoted"
    return None


_log_key_tiers: dict[str, str | None] = {}


def _log_cached_key_tier(name):
    try:
        return _log_key_tiers[name]
    except KeyError:
        if len(_log_key_tiers) > 4096:
            _log_key_tiers.clear()
        tier = _log_key_tiers[name] = _log_key_tier(name)
        return tier


def _log_line_end(text, start):
    end = text.find("\n", start)
    return len(text) if end < 0 else end


def _log_value_end(text, start, to_line_end=False, stops=None):
    """Ende des Werts, der bei `start` beginnt: (Index, reicht bis zum Zeilenende).

    Von Hand statt per Muster: Ein Wert in Anführungszeichen mit Rückstrichen ist
    für `re` die klassische Falle (exponentielle Laufzeit bei fehlendem Abschluss).
    Fehlt das schließende Anführungszeichen, gilt der Rest der Zeile als Wert.
    """
    n = len(text)
    pos = start
    if pos < n and text[pos] in "bB" and pos + 1 < n and text[pos + 1] in "\"'":
        pos += 1                                    # b'…' (bytes-Darstellung)
    quote = ""
    if text.startswith(('\\"', "\\'"), pos):
        quote = text[pos:pos + 2]                   # \"…\" (JSON innerhalb einer Zeichenkette)
    elif pos < n and text[pos] in "\"'":
        quote = text[pos]
    if quote:
        i = pos + len(quote)
        limit = min(n, i + LOG_CHUNK_LEN)
        while i < limit:
            ch = text[i]
            if ch == "\n":
                break
            if len(quote) == 2:
                if text.startswith(quote, i):
                    return i + 2, False
            elif ch == "\\":
                i += 2
                continue
            elif ch == quote:
                return i + 1, False
            i += 1
        end = _log_line_end(text, start)
        return end, True
    if to_line_end:
        return _log_line_end(text, start), True
    i = start
    limit = min(n, start + LOG_TOKEN_MAX_LEN)
    stops = _LOG_BARE_VALUE_END if stops is None else stops
    while i < limit and text[i] not in stops:
        if text[i] == "\\" and i + 1 < n and text[i + 1] in "rnt":
            break                       # "\\r", "\\n", "\\t": Leerraum in der Schreibweise von repr() und _log_escape
        if text[i] == "[":
            # Eine bereits eingesetzte Marke ("[Benutzer]") gehört als Ganzes zum Wert
            marker = next((m for m in _LOG_MARKERS if text.startswith(m, i)), "")
            i += max(1, len(marker))
            continue
        i += 1
    return i, False


def _log_skip_blanks(text, pos):
    """Überspringt bis zu 8 Leerzeichen/Tabulatoren - auch "\\t" in der Schreibweise von _log_escape."""
    n = len(text)
    i = pos
    for _ in range(8):
        if i < n and text[i] in " \t":
            i += 1
        elif text.startswith("\\t", i):
            i += 2
        else:
            break
    return i


def _log_separator(text, pos):
    """Trenner nach einem Schlüsselnamen: (Beginn des Werts, "eq" | "ws") oder None."""
    n = len(text)
    i = pos
    quoted = False
    if text.startswith(('\\"', "\\'"), i):
        i += 2
        quoted = True
    elif i < n and text[i] in "\"'":
        i += 1
        quoted = True
    j = _log_skip_blanks(text, i)
    if j < n and text[j] in ":=":
        return _log_skip_blanks(text, j + 1), "eq"
    if j > i and not quoted:
        for connector in _LOG_VALUE_CONNECTORS:
            if text.startswith(connector, j):
                j += len(connector)
                break
        return j, "ws"
    return None


def _log_looks_random(value):
    """Für "token <wert>" ohne festes Trennzeichen: sieht das nächste Wort wie ein Wert aus (nicht wie Prosa)?"""
    core = value.strip("\"'\\")
    if len(core) < 4:
        return False
    if any(ch.isdigit() for ch in core):
        return True
    # Hinter einem Schlüsselnamen genügt wenig: "gefunden" und "expired" bleiben, "cagushjZAnz" nicht
    return len(core) >= 8 and sum(ch.isalpha() for ch in core) >= 4 and _log_naturalness(core) < _LOG_LM_KEYED_BELOW


def _log_loose_value_start(text, pos):
    """Freie Zuordnung: Beginn des nächsten Worts hinter einem Schlüsselnamen oder None.

    Für Formen ohne ":" oder "=" direkt am Schlüssel: ('SAPISID', '…'), name='SAPISID', value='…',
    <SAPISID>…, "SAPISID\t…", "SAPISID => …", "--password …", "token:\n    …", vollbreite Trenner.
    Übersprungen werden höchstens _LOG_LOOSE_WINDOW Zeichen, die weder Buchstabe noch Ziffer sind
    (darunter ein Zeilenumbruch), dazu Füllwörter wie "value". Der Aufrufer schwärzt nur, wenn das
    gefundene Wort wie ein Zufallswert aussieht - "Token (HTTP 403)" bleibt also stehen.
    """
    n = len(text)
    limit = min(n, pos + _LOG_LOOSE_WINDOW)
    i = pos
    newlines = 0
    while i < limit:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in "tnr\"'":
            i += 2                      # "\t", "\n" und \" in der Darstellung einer Zeichenkette
            continue
        if not (ch.isalnum() or ch == "_"):
            if ch == "[" and text.startswith(_LOG_MARKERS, i):
                return None             # bereits ersetzt
            if ch == "\n":
                newlines += 1
                if newlines > 1:
                    return None
            i += 1
            continue
        for filler in _LOG_LOOSE_FILLERS:
            after = i + len(filler)
            if text.startswith(filler, i) and after < n and not (text[after].isalnum() or text[after] == "_"):
                i = after
                break
        else:
            # Ein Anführungszeichen direkt davor gehört zum Wert (dann endet er am schließenden)
            if i >= pos + 2 and text[i - 2:i] in ('\\"', "\\'"):
                return i - 2
            if i > pos and text[i - 1] in "\"'":
                return i - 1
            return i
    return None


def _log_continuation_end(text, end):
    """Ende eines Werts, der über mehrere Zeilen umbrochen ist (gefaltete Kopfzeile, MIME, "\\" am Zeilenende).

    Eine Folgezeile zählt dazu, wenn sie aus einem einzigen Wort besteht, das wie ein Zufallswert
    aussieht - eingerückt (RFC-5322-Faltung) genügt, dass es kein lesbares Wort ist.
    """
    n = len(text)
    for _ in range(_LOG_CONTINUATION_LINES):
        if text.startswith("\r\n", end):
            line = end + 2
        elif end < n and text[end] == "\n":
            line = end + 1
        else:
            break
        start = line
        while start < n and start - line < 16 and text[start] in " \t":
            start += 1
        stop = start
        limit = min(n, start + LOG_TOKEN_MAX_LEN)
        while stop < limit and not text[stop].isspace():
            stop += 1
        rest = stop
        while rest < n and rest - stop < 16 and text[rest] in " \t\r":
            rest += 1
        if stop == start or (rest < n and text[rest] != "\n"):
            break                       # leere Zeile oder mehrere Wörter: normale nächste Zeile
        word = text[start:stop]
        if word.startswith(_LOG_MARKERS):
            break
        if not (_log_looks_random(word) or (start > line and len(word) >= 8 and _log_naturalness(word) < len(word) // 2)):
            break
        end = stop
    return end


def _redact_key_values(text):
    """Schwärzt Werte hinter Schlüsselnamen (Kopfzeilen, Tokens, Cookies, Kontodaten).

    Liefert (Text, offen): `offen` meldet, dass die letzte Schwärzung bis zum Ende
    des Textes reichte, ohne dass die Zeile dort endete (siehe redact_log_text).
    """
    out = []
    last = 0
    pos = 0
    n = len(text)
    open_end = False
    while pos < n:
        match = _LOG_IDENT_RE.search(text, pos)
        if match is None:
            break
        pos = match.end()
        tier = _log_cached_key_tier(match.group())
        if tier is None:
            continue
        # Namen, die nur ein Geheimnis bezeichnen können, finden ihren Wert auch ohne ":" oder "="
        loose = tier in ("strong", "cookie")
        kind = None
        start = n
        separator = _log_separator(text, pos)
        if separator is not None:
            start, kind = separator
            if text.startswith((LOG_REDACTED, LOG_MASKED), start):
                continue
            if loose and (kind == "ws" or start >= n or text[start] in _LOG_JUNK_VALUE_START or text.startswith("!!", start)):
                kind = None
        if kind is None:
            found = _log_loose_value_start(text, pos) if loose else None
            if found is None:
                continue
            start, kind = found, "loose"
        if start >= n or text.startswith((LOG_REDACTED, LOG_MASKED), start):
            continue
        key_quoted = match.start() > 0 and text[match.start() - 1] in "\"'"
        if kind == "ws" and (tier != "pii" or len(match.group()) < 8):
            continue
        if tier == "pii_quoted" and not key_quoted:
            continue
        if text[start] in "{[(" and tier != "header":
            continue                    # verschachtelte Struktur: deren Schlüssel werden einzeln geprüft
        if tier == "pii" and kind == "ws":
            # "accountName Max Mustermann": bis zum nächsten Satzzeichen
            end = start
            limit = min(n, start + 80)
            while end < limit and text[end] not in ".;,:\n()[]{}":
                end += 1
            to_line_end = False
        elif kind == "loose":
            end, to_line_end = _log_value_end(text, start, stops=_LOG_LOOSE_VALUE_END)
        else:
            end, to_line_end = _log_value_end(text, start, to_line_end=tier == "header",
                                              stops=_LOG_COOKIE_VALUE_END if tier == "cookie" else None)
        value = text[start:end]
        if not value.strip() or _LOG_ESCAPED_SPACE_RE.fullmatch(value):
            continue
        if kind == "loose":
            if any(marker in value for marker in _LOG_MARKERS):
                continue                # diesen Wert hat eine andere Regel bereits ersetzt
            core = value.strip("\"'\\.,:;!?)")
            # Hinter einem Cookie-Namen (SID, VISITOR_INFO1_LIVE) bleibt nur ein gewöhnliches Wort stehen
            # ("SID fehlt"); hinter "token" oder "password" steht öfter Prosa, dort entscheidet das Sprachmodell.
            # In ".../SID/<wert>/info" zählt der erste Abschnitt.
            head = core.partition("/")[0]
            if not (_log_looks_random(value) or _log_looks_random(head)
                    or (tier == "cookie" and len(head) >= 8 and not _LOG_PLAIN_WORD_RE.fullmatch(head))):
                continue
        bare = value.strip("\"'").lower()
        if tier in ("weak", "pii", "pii_quoted") and bare in _LOG_PLAIN_VALUES:
            continue
        if tier == "weak":
            digits = sum(ch.isdigit() for ch in bare)
            if bare.isdigit() and digits <= 5:
                continue                # "code=403": kein Geheimnis
            if not digits and not (len(bare) >= 8 and _log_looks_random(bare)):
                continue                # "key=Space", "code=invalid_grant"
        if tier not in ("pii", "pii_quoted"):
            end = _log_continuation_end(text, end)
        out.append(text[last:start])
        out.append(LOG_MASKED if tier in ("pii", "pii_quoted") else LOG_REDACTED)
        last = pos = end
        open_end = to_line_end and end >= n
    if not out:
        return text, False
    out.append(text[last:])
    return "".join(out), open_end


def _redact_log_url(match):
    """Kürzt eine URL auf Schema, Host und Pfad; Zugangsdaten, Abfrage und Fragment entfallen."""
    scheme, rest = match.group(1), match.group(2)
    trailing = ""
    while rest and rest[-1] in ".,;:!)]}":
        trailing = rest[-1] + trailing
        rest = rest[:-1]
    parts = _LOG_URL_PARTS_RE.match(rest)
    assert parts is not None        # das Muster besteht nur aus *-Gruppen und passt auf jeden Text
    authority, path, tail = parts.groups()
    host = authority.rpartition("@")[2]         # "benutzer:passwort@" entfernen
    bare_host = host.lower().rsplit(":", 1)[0] if not host.endswith("]") else host.lower()
    if bare_host == "googlevideo.com" or bare_host.endswith(".googlevideo.com"):
        # Medien-URLs tragen ihre Signatur teils im Pfad
        path, tail = ("/…" if path or tail else ""), ""
    elif path.count("/") > 2:
        # ".../signature/<wert>/ip/<wert>": Wert-Abschnitte hinter sprechenden Namen entfernen
        segments = path.split("/")
        for i in range(1, len(segments)):
            if segments[i - 1].lower() in _LOG_URL_SECRET_SEGMENTS and segments[i]:
                segments[i] = "…"
        path = "/".join(segments)
    if tail:
        # Die Video-ID ist kein Geheimnis und für die Fehlersuche der wichtigste Teil
        video = _LOG_URL_VIDEO_RE.search(tail) if _is_youtube_domain(bare_host) or bare_host == "youtu.be" else None
        tail = f"?v={video.group(1)}" if video else "?…"
    return f"{scheme}://{host}{path}{tail}{trailing}"


def _redact_bare_query(match):
    """Abfrage-Teil ohne Schema davor: entfällt bis auf die Video-ID ("watch?v=<ID>&feature=share")."""
    query = match.group(0)
    if _LOG_VIDEO_QUERY_RE.fullmatch(query):
        return query
    video = _LOG_URL_VIDEO_RE.search(query.rstrip(".,;:!)"))
    return f"?v={video.group(1)}" if video else "?…"


def _log_plain_pair(name, value):
    """In einer "a=1; b=2"-Folge ohne bekannte Namen: Werte, die erkennbar kein Geheimnis sind.

    "id=dQw4w9WgXcQ; ext=webm" hat die Form einer Cookie-Kopfzeile, ist aber eine Diagnosezeile.
    """
    if _LOG_PLAIN_PAIR_RE.fullmatch(value):
        return True                     # kurzes Wort oder kleine Zahl: "ext=webm", "tries=3"
    key = name.strip().lower().replace("_", "").replace("-", "")
    return key in ("id", "videoid", "vid", "v") and re.fullmatch(r"[A-Za-z0-9_-]{11}", value) is not None


def _redact_cookie_run(match):
    parts = []
    segments = match.group(0).split(";")
    if any(marker in segment.partition("=")[0] for segment in segments for marker in _LOG_MARKERS[:6]):
        # Ein "Name" mit Marke ist das Ergebnis einer früheren Schwärzung, keine Cookie-Folge. (Ohne diese
        # Prüfung träfe das Muster erst im zweiten Durchlauf, wenn die Marke den Namen unter 64 Zeichen kürzt.)
        return match.group(0)
    for segment in segments:
        name, eq, value = segment.partition("=")
        if eq and value and not value.startswith((LOG_REDACTED, LOG_MASKED)) and not _log_plain_pair(name, value):
            segment = f"{name}={LOG_REDACTED}"
        parts.append(segment)
    return ";".join(parts)


def _log_word_coverage(text, letters):
    """Anteil der Buchstaben, die in wortartigen Läufen stehen ("YoutubeDL" ~1, "hJ8kLmN0" ~0)."""
    if not letters:
        return 1.0
    return sum(len(word) for word in _LOG_WORD_RE.findall(text)) / letters


# --- Sprachmodell: Bezeichner oder Zufallswert? ------------------------------
# Ohne Schlüsselwort davor muss die Schwärzung einem Abschnitt selbst ansehen, ob er ein Name ist
# ("QThreadPoolThread") oder ein Cookie/Token ("hJ8kLmN0pQrStUvW"). Dazu werden zwei Modelle Zeichen
# für Zeichen verglichen: "Bezeichner" (Häufigkeiten aus Quelltexten) gegen "gleichverteilter Zufall"
# über dem Base64-Alphabet. Jede Ziffer der Tabellen ist log2 des Wahrscheinlichkeitsverhältnisses + 5
# (also 0 = "32-mal eher Zufall", 9 = "16-mal eher Bezeichner"); die Summe über alle Zeichen ist die
# Wertung. Erzeugt mit tools/log_letter_model.py - nicht von Hand ändern.
_LOG_LM_START = "65665554523555562665544322"
_LOG_LM_CLASS = "6206550642776320"
_LOG_LM_PAIRS = (
    "05651250503756050767443340734472216507346405646120527142721750653282154752103063358330710513630554520230"
    "53674442402557243776243530623466208005337306556220405332815660054652066453102271138101702543710546500030"
    "44655450001658640566040304704180005031007503628000305344834170051553137442503073358310701623730155520050"
    "75238110602352670153500020626664725043245301674400204456244030466756075564530171337214602722650746512040"
    "20131001100544230454901000734583416044546304664320405152732560343356226762304062438306701432630665512152"
    "56545540500667360767100100723092217000326102311010007234730670042663166331310065657503600441370348220432"
    "3454643260065657247623411161019303600433630115503043"
)
_LOG_LM_OPAQUE_BELOW = -4               # unter dieser Wertung gilt ein Abschnitt als Zufallswert
_LOG_LM_KEYED_BELOW = 4                 # dasselbe für das Wort direkt hinter einem Schlüsselnamen (strenger)
_LOG_LM_START_BITS = tuple(int(digit) - 5 for digit in _LOG_LM_START)
_LOG_LM_CLASS_BITS = tuple(int(digit) - 5 for digit in _LOG_LM_CLASS)
_LOG_LM_PAIR_BITS = tuple(int(digit) - 5 for digit in "".join(_LOG_LM_PAIRS))


def _log_naturalness(text):
    """Wertung eines Abschnitts: deutlich positiv für Bezeichner und Wörter, deutlich negativ für Zufall.

    Gezählt werden die Abfolge der Zeichenklassen (klein, groß, Ziffer, sonstiges) und, innerhalb von
    Wörtern, die Abfolge der Buchstaben. Ein Durchlauf, keine Muster - die Laufzeit ist linear.
    """
    total = 0
    previous = letter = -1
    for ch in text:
        if "a" <= ch <= "z":
            kind, index = 0, ord(ch) - 97
        elif "A" <= ch <= "Z":
            kind, index = 1, ord(ch) - 65
        else:
            kind, index = (2 if ch.isdigit() else 3), -1
        if previous >= 0:
            total += _LOG_LM_CLASS_BITS[previous * 4 + kind]
        if index >= 0:
            if letter >= 0 and (kind == 0 or previous == 1):
                total += _LOG_LM_PAIR_BITS[letter * 26 + index]     # "ab", "Ab", "AB" - nicht über "aB" hinweg
            elif kind == 0:
                total += _LOG_LM_START_BITS[index]
        letter = index
        previous = kind
    return total


def _log_is_opaque(atom):
    """Sieht ein Abschnitt aus [A-Za-z0-9_+-] nach einem Zufallswert aus (Token, Cookie, Hash)?

    Video-IDs (11 Zeichen) bleiben lesbar, ebenso Wörter, Modul- und Dateinamen,
    Versionen und Speicheradressen. Ab 12 Zeichen entscheidet das Sprachmodell
    (_log_naturalness); ohne Ziffer nur bei gemischter Schreibung ab 16 Zeichen. Lange
    Hex-Werte gelten immer als Wert.
    """
    core = atom.strip("_-+")
    n = len(core)
    if n < 12 or _LOG_HEX_ADDRESS_RE.fullmatch(core):
        return False
    digits = lower = upper = 0
    for ch in core:
        if ch.isdigit():
            digits += 1
        elif ch.islower():
            lower += 1
        elif ch.isupper():
            upper += 1
    letters = lower + upper
    for piece in re.split(r"[_+-]", core) if n >= 32 else ():
        if len(piece) >= 32 and (not piece.isalpha() or all(ch in "abcdefABCDEF" for ch in piece)):
            return True                 # Hex-Hashes und lange Kennungen, auch als "a_<hash>"
    if letters < 6:
        return False                    # Zahlen, Zeitstempel
    if digits >= 4 and n >= 16 and letters == sum(ch in "abcdefABCDEF" for ch in core):
        return True                     # kürzere Hex-Werte ("cafe…" zählt sonst als Wort)
    if not digits and not (lower and upper and n >= 16):
        return False                    # reine Klein- oder Großschreibung ohne Ziffer: Wörter, Konstanten
    return _log_naturalness(core) < _LOG_LM_OPAQUE_BELOW


def _log_is_natural(part):
    letters = sum(ch.isalpha() for ch in part)
    return letters >= 3 and _log_word_coverage(part, letters) >= 0.75


def _redact_opaque_run(match):
    run = match.group(0)
    if len(run) < 12:
        return run
    pieces = _LOG_OPAQUE_SPLIT_RE.split(run)        # Abschnitt, Trenner, Abschnitt, …
    parts = pieces[0::2]
    marks = [_log_is_opaque(part) for part in parts]
    text = match.string
    before = text[match.start() - 1] if match.start() else ""
    # Base64 mit "/" (SAPISID: "<16 Zeichen>/<17 Zeichen>"), sofern es kein Pfad ist
    i = 0
    while i < len(parts):
        j = i
        while 2 * j + 1 < len(pieces) and pieces[2 * j + 1] == "/":
            j += 1
        if j > i:
            group = parts[i:j + 1]
            joined = "".join(group)
            prev = before if i == 0 else pieces[2 * i - 1]
            path_like = not group[0] or prev in ("/", ".", "~", "\\") or "" in group[1:-1] or any(
                _log_is_natural(part) for part in group)
            if not path_like and len(joined) >= 12:
                has_all = (any(ch.isdigit() for ch in joined) and any(ch.islower() for ch in joined)
                           and any(ch.isupper() for ch in joined))
                letters = sum(ch.isalpha() for ch in joined)
                if has_all and (len(joined) >= 24 or (len(group) <= 3 and _log_word_coverage(joined, letters) < 0.5)):
                    for k in range(i, j + 1):
                        marks[k] = True
        i = j + 1
    if not any(marks):
        return run
    # Die andere Hälfte eines "<zufall>/<zufall>"-Paars liest sich manchmal wie ein Wort ("obsvdodccaEst-ktk"):
    # neben einem geschwärzten Abschnitt genügt, dass sie kein klarer Bezeichner ist
    for i, part in enumerate(parts):
        if marks[i] or len(part) < 12:
            continue
        neighbours = [k for k in (i - 1, i + 1) if 0 <= k < len(parts) and pieces[2 * min(i, k) + 1] == "/"]
        if any(marks[k] for k in neighbours) and _log_naturalness(part) < len(part) // 2:
            marks[i] = True
    # "<zufall>.GaBcDe.<zufall>" (Discord-Token): kurze, nicht wortartige Nachbarn gehören dazu
    for i, part in enumerate(parts):
        if marks[i] or len(part) < 4 or not any(ch.isalpha() for ch in part) or _log_is_natural(part):
            continue
        neighbours = [k for k in (i - 1, i + 1) if 0 <= k < len(parts) and pieces[2 * min(i, k) + 1] == "."]
        if any(marks[k] and _log_is_opaque(parts[k]) for k in neighbours):
            marks[i] = True
    out = []
    previous_marked = False
    for i, part in enumerate(parts):
        separator = pieces[2 * i - 1] if i else ""
        if marks[i]:
            if not previous_marked:
                out.append(separator)
                out.append(LOG_REDACTED)
        else:
            out.append(separator)
            out.append(part)
        previous_marked = marks[i]
    return "".join(out)


def _redact_ipv4(match):
    text = match.group(0)
    octets = text.split(".")
    if any(int(octet) > 255 for octet in octets) or octets[0] in ("127", "0"):
        return text                     # keine Adresse bzw. nur der eigene Rechner
    if _LOG_VERSION_CONTEXT_RE.search(match.string, max(0, match.start() - 16), match.start()):
        return text                     # "Version 6.8.1.0"
    return "[IP]"


def _redact_ipv6(match):
    text = match.group(0)
    if text.count(":") < 2 or text in ("::", "::1"):
        return text
    groups = text.split(":")
    if len(groups) == 6 and all(len(group) == 2 for group in groups):
        return "[IP]"                   # Hardware-Adresse einer Netzwerkkarte
    if "::" not in text and len(groups) != 8:
        return text                     # Uhrzeiten ("23:59:59"), C++-Namensräume
    try:
        ipaddress.IPv6Address(text)
    except ValueError:
        return text
    return "[IP]"


class _LogHome:
    """Schreibweisen des Home-Verzeichnisses (auch mit aufgelösten Symlinks) als fertiges Muster."""

    home: str | None = None
    pattern: re.Pattern[str] | None = None


def _log_home_dirs():
    """Schreibweisen des Home-Verzeichnisses (auch mit aufgelösten Symlinks), längste zuerst."""
    try:
        home = os.path.expanduser("~")
    except Exception:
        return []
    homes = {home}
    try:
        homes.add(os.path.realpath(home))
    except Exception:
        pass
    # Sehr kurze Pfade ("/", "C:\\") würden jeden Pfad verstümmeln
    return sorted((h.rstrip("/\\") for h in homes if len(h.rstrip("/\\")) >= 4 and h != "~"), key=len, reverse=True)


def _log_home_pattern():
    try:
        home = os.path.expanduser("~")
    except Exception:
        return None
    if _LogHome.home != home:
        dirs = _log_home_dirs()
        flags = re.IGNORECASE if sys.platform == "win32" else 0
        _LogHome.pattern = re.compile(
            "(?:" + "|".join(re.escape(d) for d in dirs) + r")(?![A-Za-z0-9_.-])", flags) if dirs else None
        _LogHome.home = home
    return _LogHome.pattern


def _redact_core(text):
    """Alle Regeln für einen Abschnitt von höchstens LOG_CHUNK_LEN Zeichen; liefert (Text, offen)."""
    open_end = False
    match = _LOG_SEARCH_PREFIX_RE.search(text)
    if match is not None:
        # yt-dlp wiederholt die Suchanfrage hinter "ytsearch5:": ab dort entfällt jede betroffene Zeile
        out = []
        last = 0
        while match is not None:
            end = _log_line_end(text, match.end())
            out.append(text[last:match.end()])
            if text[match.end():end].strip() not in ("", LOG_MASKED):
                out.append(LOG_MASKED)
                open_end = end >= len(text)
            else:
                out.append(text[match.end():end])
            last = end
            match = _LOG_SEARCH_PREFIX_RE.search(text, end)
        out.append(text[last:])
        text = "".join(out)
    home = _log_home_pattern()
    if home is not None:
        text = home.sub("~", text)
    text = _LOG_POSIX_HOME_RE.sub(r"\1[Benutzer]", text)
    text = _LOG_WINDOWS_HOME_RE.sub(r"\1[Benutzer]", text)
    text = _LOG_URL_RE.sub(_redact_log_url, text)
    # Abfrage-Teil ohne Schema davor ("/youtubei/v1/browse?alt=json&key=…"); "?v=<Video-ID>" bleibt
    text = _LOG_QUERY_RE.sub(_redact_bare_query, text)
    # Zugangsdaten und Adressen vor den Schlüssel- und Zufallswert-Regeln: sonst verschluckt eine
    # davon den Benutzernamen und "…:passwort@host" bliebe ohne erkennbaren Anfang stehen
    text = _LOG_USERINFO_RE.sub(LOG_REDACTED + "@", text)
    text = _LOG_EMAIL_RE.sub("[E-Mail]", text)
    text, open_values = _redact_key_values(text)
    open_end = open_end or open_values
    text = _LOG_AUTH_SCHEME_RE.sub(
        lambda m: m.group(0) if _LOG_ESCAPED_SPACE_RE.fullmatch(m.group(2)) else f"{m.group(1)} {LOG_REDACTED}", text)
    text = _LOG_COOKIE_RUN_RE.sub(_redact_cookie_run, text)
    text = _LOG_UUID_RE.sub(LOG_REDACTED, text)
    text = _LOG_OPAQUE_RUN_RE.sub(_redact_opaque_run, text)
    text = _LOG_PADDING_RE.sub(r"\1", text)
    text = _LOG_LONG_NUMBER_RE.sub("[ID]", text)
    text = _LOG_IPV4_RE.sub(_redact_ipv4, text)
    text = _LOG_IPV6_RE.sub(_redact_ipv6, text)
    return text, open_end


def _log_marker_count(text):
    return sum(text.count(marker) for marker in _LOG_MARKERS)


def _redact_percent_encoded(text):
    """Prüft Wörter mit %XX zusätzlich in dekodierter Form ("SAPISID%3D…", "%2F" in Base64)."""
    out = []
    last = 0
    for match in re.finditer(r"\S+", text):
        token = match.group(0)
        if "%" not in token or len(token) > LOG_TOKEN_MAX_LEN:
            continue
        decoded = token
        for _ in range(2):              # auch doppelt kodiert ("%253D")
            try:
                step = urllib.parse.unquote(decoded, errors="replace")
            except Exception:
                break
            if step == decoded:
                break
            decoded = step
        if decoded == token:
            continue
        plain = _redact_core(token)[0]
        revealed = _redact_core(decoded)[0]
        if _log_marker_count(revealed) > _log_marker_count(plain):
            out.append(text[last:match.start()])
            out.append(revealed)
            last = match.end()
    if not out:
        return text
    out.append(text[last:])
    return "".join(out)


def _log_precut(text, limit):
    """Kürzt auf höchstens `limit` Zeichen, ohne ein Wort zu zerteilen: (Text, gekürzt).

    Ein an der Grenze zerschnittenes Token würde von keiner Regel mehr erkannt und
    bliebe als Anfangsstück stehen - deshalb fällt das angeschnittene Wort ganz weg.
    """
    if len(text) <= limit:
        return text, False
    head = text[:limit + 1]
    i = len(head) - 1
    while i >= 0 and not head[i].isspace():
        i -= 1
    return (head[:i] if i >= 0 else LOG_REDACTED), True


def _log_chunks(text):
    """Zerlegt in Abschnitte von höchstens LOG_CHUNK_LEN Zeichen, bevorzugt an Zeilenenden.

    Sonst an Leerraum, vor dem kein Trennzeichen steht ("a=1; b=2" bleibt zusammen).
    Wörter sind hier höchstens LOG_TOKEN_MAX_LEN lang, es gibt also immer eine Stelle.
    """
    n = len(text)
    start = 0
    while n - start > LOG_CHUNK_LEN:
        window_end = start + LOG_CHUNK_LEN
        cut = text.rfind("\n", start + LOG_CHUNK_LEN // 2, window_end)
        if cut < 0:
            fallback = -1
            i = window_end - 1
            floor = start + LOG_CHUNK_LEN // 4
            while i > floor:
                if text[i].isspace():
                    if fallback < 0:
                        fallback = i
                    if text[i - 1] not in ";:=,& \t":
                        cut = i
                        break
                i -= 1
            if cut < 0:
                cut = fallback if fallback >= 0 else window_end - 1
        yield text[start:cut + 1]
        start = cut + 1
    if start < n:
        yield text[start:]


def _log_escape_char(match):
    ch = match.group(0)
    if ch.isprintable():
        return ch
    named = _LOG_ESCAPES.get(ch)
    if named:
        return named
    code = ord(ch)
    return f"\\x{code:02x}" if code < 0x100 else (f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}")


def _log_escape(text, keep_newlines):
    """Macht jedes nicht druckbare Zeichen sichtbar (Steuerzeichen, C1, Zeilentrenner, Schreibrichtung)."""
    if text.isprintable():
        return text
    if keep_newlines:
        return "\n".join(_LOG_NONPRINTABLE_RE.sub(_log_escape_char, line) for line in text.split("\n"))
    return _LOG_NONPRINTABLE_RE.sub(_log_escape_char, text)


def _redact_log_text(text, keep_newlines=True, limit=None):
    limit = LOG_TEXT_MAX_LEN if limit is None else limit
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return text
    text, cut = _log_precut(text, limit)
    if not text.isascii() or "\x1b" in text:
        text = _LOG_ANSI_RE.sub("", text)
        text = _LOG_FORMAT_CHARS_RE.sub("", text)
    if len(text) > LOG_TOKEN_MAX_LEN:
        # Ein "Wort" dieser Länge ist nie eine lesbare Diagnose - und kein Muster soll es ansehen müssen
        text = re.sub(r"\S+", lambda m: LOG_REDACTED if len(m.group(0)) > LOG_TOKEN_MAX_LEN else m.group(0), text)
    if not text.isascii() or not text.isprintable():
        # Nicht druckbare Zeichen schon jetzt sichtbar machen (Zeilenumbruch und Tabulator erst am Ende):
        # die Regeln sehen dann denselben Text wie bei einem zweiten Durchlauf - die Schwärzung bleibt
        # idempotent, auch wenn aus einem Surrogat "\ud800" wird.
        text = _LOG_EXOTIC_RE.sub(_log_escape_char, text)
    out = []
    skip_line = False
    for chunk in _log_chunks(text):
        if skip_line:
            # Die vorige Schwärzung reichte "bis zum Zeilenende", die Zeile geht hier weiter
            end = chunk.find("\n")
            if end < 0:
                continue
            chunk = chunk[end:]
        if "%" in chunk:
            chunk = _redact_percent_encoded(chunk)
        redacted, open_end = _redact_core(chunk)
        skip_line = open_end and not chunk.endswith("\n")
        out.append(redacted)
    text = _log_escape("".join(out), keep_newlines)
    if cut or len(text) > limit:
        room = max(0, limit - len(LOG_TRUNCATED))
        if len(text) > room:
            text = text[:room]
        text += LOG_TRUNCATED
    return text


def redact_log_text(text):
    """Entfernt Geheimnisse und persönliche Angaben aus einem Protokolltext, so gut es geht.

    Die Regeln sind bewusst großzügig: lieber wird ein harmloser Wert zu viel
    geschwärzt als ein Cookie zu wenig. Erst wird geschwärzt, dann gekürzt; nicht
    druckbare Zeichen erscheinen als \\xNN. Mehrfaches Anwenden ändert nichts mehr.
    Freier Text ohne erkennbare Form (ein Titel mitten im Satz) bleibt stehen -
    deshalb geben Aufrufer solche Texte gar nicht erst ins Protokoll.
    """
    try:
        return _redact_log_text(text)
    except Exception as e:
        # Ein Fehler in den Regeln darf weder die App stören noch Rohtext durchlassen
        return f"{LOG_REDACTED} (Schwärzung fehlgeschlagen: {type(e).__name__})"


def _log_quoted_is_safe(content, identifiers):
    if not content or content.startswith(_LOG_MARKERS):
        return True
    if _LOG_SAFE_NUMBER_RE.fullmatch(content):
        return True
    if content.startswith(("~/", "~\\", "/", "./")) or (len(content) > 2 and content[1] == ":" and content[2] in "\\/"):
        return True                     # Pfade (Home-Verzeichnis ist bereits ersetzt)
    if _LOG_SAFE_IDENT_RE.fullmatch(content):
        # dict-Schlüssel und Attributnamen ('videoId', 'runs'); Typnamen nur bei passenden Ausnahmen
        return identifiers or not content[0].isupper()
    return False


def _log_word_char(ch):
    return ch.isalnum() or ch == "_"


def _log_quoted_end(text, start):
    """Index des schließenden Anführungszeichens zu dem bei `start`, sonst -1.

    Der Inhalt endet am ersten gleichen Zeichen ohne Rückstrich davor; ein Zeilenende
    (auch hinter einem Rückstrich) beendet die Suche erfolglos.
    """
    quote = text[start]
    n = len(text)
    pos = start + 1
    while True:
        match = _LOG_QUOTE_STOP_RE.search(text, pos)
        if match is None:
            return -1
        i = match.start()
        ch = text[i]
        if ch == quote:
            return i
        if ch == "\n":
            return -1
        if ch == "\\":
            if i + 1 >= n or text[i + 1] == "\n":
                return -1
            pos = i + 2
        else:
            pos = i + 1                 # das andere Anführungszeichen gehört zum Inhalt


def _mask_quoted(text, identifiers=False):
    """Ersetzt den Inhalt von Zeichenketten in Fehlertexten durch […] (Titel, Kontonamen).

    Stehen bleiben Bezeichner ('videoId'), Zahlen und Pfade. Apostrophe in Wörtern
    ("you've") sind keine Anführungszeichen. Der Inhalt darf beliebig lang sein (eine
    Beschreibung, eine lange Suchanfrage) - mehr als _LOG_QUOTED_SAFE_MAX Zeichen werden
    immer ersetzt.

    Von Hand statt per Muster (siehe die Regeln oben): ein Durchlauf von links nach rechts.
    Scheitert ein öffnendes Zeichen (kein Abschluss in der Zeile, Buchstabe hinter dem
    Abschluss), geht es hinter ihm weiter. Die Laufzeit bleibt linear: eine gescheiterte
    Suche endet am nächsten gleichen Zeichen oder am Zeilenende, und dazwischen kann kein
    weiteres Zeichen derselben Art eine Suche beginnen - je Stelle des Textes gibt es also
    höchstens eine gescheiterte Suche je Anführungszeichen-Art.
    """
    if "'" not in text and '"' not in text:
        return text
    out = []
    last = 0
    pos = 0
    n = len(text)
    while True:
        match = _LOG_QUOTE_RE.search(text, pos)
        if match is None:
            break
        start = match.start()
        pos = start + 1
        if start and (text[start - 1] == "\\" or _log_word_char(text[start - 1])):
            continue
        end = _log_quoted_end(text, start)
        if end < 0 or (end + 1 < n and _log_word_char(text[end + 1])):
            continue
        pos = end + 1
        if end - start - 1 <= _LOG_QUOTED_SAFE_MAX and _log_quoted_is_safe(text[start + 1:end], identifiers):
            continue
        out.append(text[last:start + 1])
        out.append(LOG_MASKED)
        last = end
    if not out:
        return text
    out.append(text[last:])
    return "".join(out)


def _log_excerpt(text, limit=None):
    """Kurzer Auszug eines Fehlertexts: endet vor der ersten eingebetteten Datenstruktur.

    ytmusicapi und yt-dlp hängen an ihre Fehlertexte die Darstellung ganzer
    Server-Antworten an (Titel, Kontoname, Kanal). Alles ab der ersten "{" bzw. "["
    entfällt; kurze Marken wie "[youtube]", "[Errno 2]" oder "[geschwärzt]" zählen nicht.
    """
    limit = LOG_EXC_MAX_LEN if limit is None else limit
    cut = text.find("{")
    cut = len(text) if cut < 0 else cut
    pos = text.find("[")
    while 0 <= pos < cut:
        tag = _LOG_BRACKET_TAG_RE.match(text, pos)
        if tag is None:
            cut = pos
            break
        pos = text.find("[", tag.end())
    shortened = cut < len(text)
    text = text[:cut].rstrip()
    if len(text) > limit - 1:
        text, shortened = text[:limit - 1].rstrip(), True
    return text + "…" if shortened and text else text


def _log_exception_text(name, text, limit=None):
    """Geschwärzter, einzeiliger Auszug eines Ausnahmetexts (Typname `name` entscheidet über Bezeichner)."""
    text = _LOG_HANDLE_RE.sub("@" + LOG_MASKED, text)
    name = name.rpartition(".")[2]
    if name == "KeyError":
        text = _log_unwrap_key_error(text)
    return _log_excerpt(_mask_quoted(text, name in _LOG_IDENTIFIER_EXCEPTIONS), limit)


def _log_unwrap_key_error(text):
    """Ein KeyError zeigt sein Argument als repr(): ein ganzer Satz steht dann in Anführungszeichen.

    ytmusicapi meldet so "Unable to find 'x' using path [...] on {...}". Ist der gesamte Text eine
    einzige, überlange Zeichenkette, die selbst Zeichenketten oder Strukturen enthält, ist er ein
    solcher Satz und kein Schlüssel: dann wird sein Inhalt wie jeder Fehlertext behandelt (innere
    Zeichenketten maskiert, Ende vor der ersten Struktur). Ein einzelner langer Schlüssel ohne
    solche Teile bleibt eine Zeichenkette und wird als Ganzes maskiert.
    """
    if (len(text) - 2 > _LOG_QUOTED_SAFE_MAX and text[0] in "'\"" and _log_quoted_end(text, 0) == len(text) - 1
            and any(ch in text[1:-1] for ch in "'\"{[")):
        return text[1:-1]
    return text


def _log_hide_pattern(private):
    """Muster für einen zu verbergenden Text in allen Schreibweisen, in denen Bibliotheken ihn wiederholen.

    Leerraum beliebiger Art und Länge (auch "+" und %20), Groß-/Kleinschreibung,
    Prozent-Kodierung (quote/quote_plus) und \\x-/\\u-Darstellungen einzelner Zeichen.
    """
    words = private.split()
    if not words or len(private.strip()) < 2:
        return None
    parts = []
    for word in words[:40]:
        chars = []
        for ch in word[:200]:
            forms = {re.escape(ch)}
            for variant in {ch, ch.lower(), ch.upper()}:
                raw = variant.encode("utf-8", "surrogatepass")
                if not (variant.isascii() and variant.isalnum()):
                    forms.add("".join(f"%{b:02X}" for b in raw))
                    forms.add("".join(f"\\\\{{1,2}}x{b:02x}" for b in raw))
                if not variant.isascii() and len(variant) == 1:
                    forms.add(f"\\\\{{1,2}}u{ord(variant):04x}" if ord(variant) < 0x10000
                              else f"\\\\{{1,2}}U{ord(variant):08x}")
            chars.append(forms.pop() if len(forms) == 1 else "(?:" + "|".join(sorted(forms, key=len, reverse=True)) + ")")
        parts.append("".join(chars))
    try:
        return re.compile(r"(?:\s|\+|%20|%09|%0A|%0D|\\[ntr]){1,16}".join(parts), re.IGNORECASE)
    except re.error:
        return None


def log_exc(exc, hide=()):
    """Einzeilige, geschwärzte Kurzbeschreibung einer Ausnahme für das Protokoll.

    Typname plus ein kurzer, streng bereinigter Auszug des Texts (siehe
    _log_excerpt, _mask_quoted) - nie der volle Text einer Bibliothek. `hide`
    nennt Texte, die zusätzlich entfernt werden (z. B. eine Suchanfrage).
    """
    name = type(exc).__name__
    try:
        text = str(exc)
    except Exception:
        text = ""
    try:
        # Erst begrenzen (ohne ein Wort zu zerteilen), dann schwärzen: die Laufzeit hängt
        # nie von der Länge eines fremden Fehlertexts ab.
        text, _cut = _log_precut(text, LOG_EXC_INPUT_MAX_LEN)
        text = unicodedata.normalize("NFC", " ".join(text.split()))
        for private in hide:
            if not isinstance(private, str):
                continue
            pattern = _log_hide_pattern(unicodedata.normalize("NFC", private))
            if pattern is not None:
                text = pattern.sub(LOG_MASKED, text)
        text = _log_exception_text(name, _redact_log_text(text, keep_newlines=False))
    except Exception:
        text = ""
    return f"{name}: {text}" if text else name


def log_exc_type(exc, patterns):
    """Nur Typ und feste Einordnung einer Ausnahme - für Fehler, deren Text private Eingaben wiederholt.

    `patterns` ist eine Folge (Bezeichnung, Teiltexte); die erste passende Bezeichnung
    wird genannt. Vom Fehlertext selbst gelangt nichts ins Protokoll.
    """
    name = type(exc).__name__
    try:
        text = str(exc)[:LOG_EXC_INPUT_MAX_LEN].lower()
    except Exception:
        text = ""
    status = re.search(r"http(?: error)?:? ([1-5][0-9]{2})\b", text)
    for label, needles in patterns:
        if any(needle in text for needle in needles):
            return f"{name} ({label}{', HTTP ' + status.group(1) if status else ''})"
    return f"{name} (HTTP {status.group(1)})" if status else f"{name} (ohne Einordnung)"


def _marked_exception_only(original, *args, **kwargs):
    for chunk in original(*args, **kwargs):
        body = chunk[:-1] if chunk.endswith("\n") else chunk
        yield "".join(f"{_LOG_TB_MARK}{line}\n" for line in body.split("\n"))


def _format_exception_marked(exc_type, exc, tb):
    """Wie traceback.format_exception, aber mit _LOG_TB_MARK vor jeder Zeile aus einem Ausnahmetext.

    Dem fertigen Text ist nicht mehr anzusehen, was Quelltext ist (öffentlich) und was aus Daten
    stammt: ein mehrzeiliger Ausnahmetext kann Rahmenzeilen ("  File …"), Leerzeilen und ganze
    Tracebacks nachahmen. Deshalb wird die Unterscheidung hier festgehalten, wo sie noch bekannt
    ist: Ausnahmezeile, Folgezeilen und Notizen (add_note) jeder Ausnahme der Kette - auch in
    Ausnahmegruppen - kommen aus format_exception_only und werden markiert.
    """
    root = traceback.TracebackException(exc_type, exc, tb, compact=True)
    pending: list[traceback.TracebackException | None] = [root]
    seen = set()
    while pending:
        item = pending.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        # Nur dieses eine Objekt: der Eintrag im Instanz-Wörterbuch verdeckt die Methode der Klasse
        vars(item)["format_exception_only"] = functools.partial(_marked_exception_only, item.format_exception_only)
        pending.append(item.__cause__)
        pending.append(item.__context__)
        pending.extend(getattr(item, "exceptions", None) or ())
    return "".join(root.format()).rstrip("\n")


def _redact_traceback(text):
    """Schwärzt einen Traceback und kürzt die Texte der Ausnahmen darin auf bereinigte Auszüge.

    Quelltextzeilen und Dateinamen bleiben (der Quelltext ist öffentlich); der Text
    hinter "KeyError: " dagegen stammt aus Daten. Jede Zeile erhält ein Präfix, damit
    ein mehrzeiliger Ausnahmetext keine vollständige Protokollzeile vortäuschen kann.

    Was Ausnahmetext ist, sagen die Marken aus _format_exception_marked. Fehlen sie (fertig
    übergebener Text, stack_info), wird der Aufbau gelesen - und zwar streng: Rahmenzeilen gibt
    es nur direkt unter einer Kopfzeile "Traceback (most recent call last):"; nach der ersten
    Zeile am Zeilenanfang gilt alles als Ausnahmetext, bis eine Leerzeile oder eine feste Zeile
    ihn beendet. Eine eingerückte Zeile oder "  File …" mitten im Ausnahmetext bleibt also Text.
    """
    if not isinstance(text, str):
        text = str(text)
    marked = _LOG_TB_MARK in text
    blocks: list[tuple[bool, str, list[str]]] = []      # (Ausnahmetext?, Einrückung, Zeilen)
    state = "idle"
    size = 0
    cut = False
    for line in text.split("\n"):
        prefix = ""
        if marked:
            prefix, mark, body = line.partition(_LOG_TB_MARK)
            is_message = bool(mark)
            if is_message:
                line = body.replace(_LOG_TB_MARK, "")
            else:
                prefix = ""
        elif line.startswith(_LOG_TRACEBACK_FIXED_LINES):
            is_message = False
            state = "frames" if line.startswith(_LOG_TRACEBACK_HEADERS) else "idle"
        elif not line.strip():
            is_message, state = False, "idle"
        elif state == "frames" and line[:1] in (" ", "\t"):
            is_message = False
        else:
            is_message, state = True, "message"
        # Insgesamt höchstens LOG_TEXT_MAX_LEN Zeichen ansehen (begrenzt auch die Laufzeit)
        room = LOG_TEXT_MAX_LEN - size
        if len(line) > room:
            line, cut = _log_precut(line, max(0, room))[0], True
        size += len(line) + 1
        if blocks and blocks[-1][0] == is_message and blocks[-1][1] == prefix:
            blocks[-1][2].append(line)
        else:
            blocks.append((is_message, prefix, [line]))
        if cut:
            break
    lines = []
    for is_message, prefix, block in blocks:
        # Je Block schwärzen: ein über mehrere Zeilen umbrochener Wert wird innerhalb eines
        # Ausnahmetexts erkannt, greift aber nie vom Quelltext auf den Text über (oder umgekehrt)
        redacted = _redact_log_text("\n".join(block), keep_newlines=True).split("\n")
        if not is_message:
            lines.extend(redacted)
            continue
        for index, line in enumerate(redacted[:4]):     # Ausnahmezeile und höchstens drei Folgezeilen/Notizen
            if index:
                line = _log_exception_text("", line, LOG_EXC_MAX_LEN)
            else:
                match = _LOG_EXC_LINE_RE.fullmatch(line)
                if match is not None and match.group(2) is not None:
                    line = f"{match.group(1)}: {_log_exception_text(match.group(1), match.group(2), LOG_EXC_MAX_LEN)}"
                elif match is None:
                    line = _log_exception_text("", line, LOG_EXC_MAX_LEN)
            lines.append(prefix + line)
    if cut:
        lines.append(LOG_TRUNCATED.strip())
    return "\n".join(LOG_TRACEBACK_PREFIX + line for line in lines)


def log_id(value):
    """Video-ID fürs Protokoll; alles andere (Titel, freie Texte) wird nicht ausgegeben."""
    if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{11}", value):
        return value
    return "<ungültige ID>"


class RedactingFilter(logging.Filter):
    """Schwärzt jede Meldung samt Traceback, bevor ein Handler sie zu sehen bekommt.

    Der Filter hängt am Logger und an jedem Handler (für früh gepufferte Meldungen);
    eine Markierung am Datensatz sorgt dafür, dass trotzdem nur einmal geschwärzt wird.
    """

    _formatter = logging.Formatter()

    @staticmethod
    def _safe(function, text):
        try:
            return function(text)
        except Exception as e:
            return f"{LOG_REDACTED} (Schwärzung fehlgeschlagen: {type(e).__name__})"

    @staticmethod
    def _line(text):
        # Zeilenumbrüche aus Fremdtexten könnten sonst gefälschte Protokollzeilen einschleusen
        return _redact_log_text(text, keep_newlines=False)

    def filter(self, record):
        if getattr(record, "yplayer_redacted", False):
            return True
        try:
            message = record.getMessage()
        except Exception:
            try:
                message = str(record.msg)
            except Exception:
                # Auch __str__ der Meldung scheitert: der log-Aufruf darf trotzdem nicht fehlschlagen
                message = f"<Meldung nicht darstellbar: {type(record.msg).__name__}>"
        record.msg = self._safe(self._line, message)
        record.args = None
        # Auch der Thread-Name steht in jeder Zeile und kann von außen stammen
        name = record.threadName
        if isinstance(name, str) and not (name.isascii() and name.isprintable() and len(name) <= 48):
            record.threadName = self._safe(self._line, name[:48])
        if record.exc_info and not record.exc_text:
            try:
                record.exc_text = _format_exception_marked(*record.exc_info)
            except Exception:
                try:
                    record.exc_text = self._formatter.formatException(record.exc_info)
                except Exception:
                    record.exc_text = "Traceback nicht darstellbar"
        # Das Ausnahmeobjekt selbst (mit womöglich geheimen Argumenten) nicht weiterreichen
        record.exc_info = None
        if record.exc_text:
            record.exc_text = self._safe(_redact_traceback, record.exc_text)
        if record.stack_info:
            record.stack_info = self._safe(_redact_traceback, record.stack_info)
        record.yplayer_redacted = True
        return True


def _eprint(message):
    """Kurze Meldung auf stderr (Debug-Starter, Terminal) - geschwärzt wie das Protokoll.

    Wer YPlayer-debug.bat benutzt, kopiert diese Ausgabe in einen Fehlerbericht. Ohne
    Konsole (pythonw, gepackter Build) ist sys.stderr None; dann entfällt die Ausgabe.
    """
    stream = sys.stderr
    if stream is None:
        return
    try:
        stream.write(f"[YPlayer] {RedactingFilter._safe(RedactingFilter._line, str(message))}\n")
    except Exception:
        pass


def _eprint_traceback(exc_type, exc, tb, header=""):
    """Ersatz für die Standardausgabe einer unbehandelten Ausnahme: derselbe Traceback, aber geschwärzt."""
    stream = sys.stderr
    if stream is None:
        return
    try:
        try:
            text = _format_exception_marked(exc_type, exc, tb)
        except Exception:
            text = "".join(traceback.format_exception(exc_type, exc, tb))
        stream.write(header + RedactingFilter._safe(_redact_traceback, text.rstrip("\n")) + "\n")
    except Exception:
        pass


_REDACTING_FILTER = RedactingFilter()
log.addFilter(_REDACTING_FILTER)


def _clear_nonblocking(fd):
    """Stellt einen mit O_NONBLOCK geöffneten Dateideskriptor wieder auf blockierend (nur POSIX)."""
    # sys.platform, damit die Typprüfung den Zweig unter Windows ausblendet (dort gibt es kein O_NONBLOCK)
    if sys.platform != "win32":
        try:
            os.set_blocking(fd, True)
        except OSError:
            pass


class PrivateRotatingFileHandler(logging.handlers.RotatingFileHandler):
    """Rotierende Protokolldatei, die nur der eigene Benutzer lesen darf.

    Die Datei wird mit 0600 angelegt und nie über einen Symlink geöffnet: Das
    Datenverzeichnis ist zwar privat (0700), aber ein dort liegender Link
    (ältere Version, Backup-Werkzeug, anderes Programm desselben Benutzers)
    soll nicht dazu führen, dass eine fremde Datei beschrieben wird.
    """

    def _open(self):
        path = self.baseFilename
        if os.path.islink(path):
            raise OSError(f"{os.path.basename(path)} ist ein Symlink")
        # O_NONBLOCK: Liegt dort eine FIFO, wartete open() sonst für immer auf einen Leser
        # und der Programmstart hinge. Nach der Prüfung auf eine normale Datei wird es gelöscht.
        nonblock = getattr(os, "O_NONBLOCK", 0)
        flags = (os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0)
                 | nonblock)
        fd = os.open(path, flags, 0o600)
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise OSError(f"{os.path.basename(path)} ist keine normale Datei")
            if nonblock:
                _clear_nonblocking(fd)
            # sys.platform zusätzlich, damit die Typprüfung den Zweig unter Windows ausblendet
            if sys.platform != "win32" and os.name == "posix":
                if st.st_uid != os.geteuid() or st.st_nlink != 1:
                    raise OSError(f"{os.path.basename(path)} gehört nicht (allein) dem eigenen Benutzer")
                # Auch eine ältere, großzügiger angelegte Datei nachziehen
                os.fchmod(fd, 0o600)
            return os.fdopen(fd, "a", encoding=self.encoding or "utf-8", errors="backslashreplace")
        except BaseException:
            try:
                os.close(fd)
            except OSError:
                pass
            raise

    def handleError(self, record):
        # Volle Platte, gesperrte Datei beim Rotieren (Windows) …: nie melden, nie abbrechen
        pass


class _QuietStreamHandler(logging.StreamHandler):
    def handleError(self, record):
        pass


class _LogState(TypedDict):
    handlers: list[logging.Handler]
    sys_hook: Callable[..., Any] | None
    thread_hook: Callable[..., Any] | None
    qt_handler: bool
    qt_count: int
    file: Path | None
    atexit: bool
    uncaught: int


_log_state: _LogState = {"handlers": [], "sys_hook": None, "thread_hook": None, "qt_handler": False, "qt_count": 0,
              "file": None, "atexit": False, "uncaught": 0}


def debug_logging_requested(argv=None, environ=None):
    """True bei `--debug` auf der Kommandozeile oder YPLAYER_DEBUG=1 in der Umgebung."""
    argv = sys.argv if argv is None else argv
    environ = os.environ if environ is None else environ
    if LOG_DEBUG_FLAG in list(argv)[1:]:
        return True
    return (environ.get(LOG_DEBUG_ENV) or "").strip().lower() in ("1", "true", "yes", "on")


def _uncaught_within_budget():
    """Begrenzt die Tracebacks je Lauf: ein Fehler in einem Timer-Slot träte sonst hundertfach auf."""
    count = _log_state["uncaught"] = _log_state["uncaught"] + 1
    if count == LOG_MAX_UNCAUGHT + 1:
        log.critical("Weitere unbehandelte Ausnahmen werden in diesem Lauf nicht mehr protokolliert")
    return count <= LOG_MAX_UNCAUGHT


def _log_uncaught_exception(exc_type, exc, tb):
    # Hinweis: PyQt beendet das Programm bei einer Ausnahme in einem Slot nur, solange
    # sys.excepthook der Standard ist. Mit diesem Hook wird sie protokolliert und die
    # App läuft weiter (der Traceback erscheint wie bisher zusätzlich auf stderr).
    try:
        if not issubclass(exc_type, KeyboardInterrupt) and _uncaught_within_budget():
            log.critical("Unbehandelte Ausnahme", exc_info=(exc_type, exc, tb))
    except Exception:
        pass
    previous = _log_state["sys_hook"] or sys.__excepthook__
    if previous is sys.__excepthook__:
        # Die Standardausgabe schriebe den Traceback ungeschwärzt auf stderr
        _eprint_traceback(exc_type, exc, tb)
    else:
        previous(exc_type, exc, tb)


def _log_uncaught_thread_exception(args):
    try:
        if args.exc_type is not SystemExit and _uncaught_within_budget():
            name = getattr(args.thread, "name", None) or "?"
            log.critical("Unbehandelte Ausnahme im Thread %s", name,
                         exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
    except Exception:
        pass
    previous = _log_state["thread_hook"] or threading.__excepthook__
    if previous is threading.__excepthook__:
        if args.exc_type is not SystemExit:
            name = getattr(args.thread, "name", None) or "?"
            _eprint_traceback(args.exc_type, args.exc_value, args.exc_traceback,
                              f"Exception in thread {RedactingFilter._safe(RedactingFilter._line, str(name)[:48])}:\n")
    else:
        previous(args)


def _qt_message_to_log(msg_type, context, message):
    """Qt-Meldungen (Multimedia, Plattform-Plugin) ins Protokoll übernehmen.

    Die Meldung erscheint weiterhin auf stderr, wie ohne eigenen Handler. Wird
    aus beliebigen Qt-Threads aufgerufen und darf deshalb nie eine Ausnahme werfen.
    """
    try:
        # Qt nennt Dateien, URLs und Gerätenamen: wie jeden Fremdtext schwärzen, Zeichenketten maskieren
        message = _mask_quoted(RedactingFilter._safe(RedactingFilter._line, str(message)), identifiers=True)
        if len(message) > QT_LOG_MESSAGE_MAX_LEN:
            message = message[:QT_LOG_MESSAGE_MAX_LEN - 1] + "…"
        if sys.stderr is not None:
            try:
                sys.stderr.write(f"{message}\n")
            except Exception:
                pass
        count = _log_state["qt_count"] = _log_state["qt_count"] + 1
        if count > QT_LOG_MAX_MESSAGES:
            return
        level = {
            QtMsgType.QtDebugMsg: logging.DEBUG,
            QtMsgType.QtInfoMsg: logging.INFO,
            QtMsgType.QtWarningMsg: logging.WARNING,
            QtMsgType.QtCriticalMsg: logging.ERROR,
            QtMsgType.QtFatalMsg: logging.CRITICAL,
        }.get(msg_type, logging.WARNING)
        category = getattr(context, "category", None) or "default"
        log.log(level, "Qt [%s]: %s", category, message)
        if count == QT_LOG_MAX_MESSAGES:
            log.warning("Qt: weitere Meldungen werden in diesem Lauf nicht mehr protokolliert")
    except Exception:
        pass


def setup_logging(debug=False, qt_messages=False):
    """Richtet das Diagnoseprotokoll ein; liefert den Pfad der Datei oder None.

    Schlägt das Öffnen der Datei fehl (Verzeichnis fehlt, schreibgeschützt,
    Symlink), läuft die App ohne Protokolldatei weiter. Mit `debug` gilt die
    Stufe DEBUG und die Meldungen erscheinen zusätzlich auf stderr.
    """
    shutdown_logging()
    _log_state["uncaught"] = 0
    level = logging.DEBUG if debug else logging.INFO
    formatter = logging.Formatter(LOG_FORMAT)
    handlers: list[logging.Handler] = []
    file_problem = None
    try:
        handlers.append(PrivateRotatingFileHandler(
            str(LOG_FILE), maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUP_COUNT, encoding="utf-8"))
        _log_state["file"] = LOG_FILE
    except Exception as e:
        file_problem = e
    if debug and sys.stderr is not None:
        handlers.append(_QuietStreamHandler(sys.stderr))
    if not handlers:
        handlers.append(logging.NullHandler())      # sonst schriebe "lastResort" auf stderr
    try:
        log.setLevel(level)
        for handler in handlers:
            handler.setLevel(level)
            handler.setFormatter(formatter)
            # Zusätzlich am Handler: die frühen Meldungen entstanden vor dem Logger-Filter
            handler.addFilter(_REDACTING_FILTER)
            log.addHandler(handler)
        _log_state["handlers"] = handlers
        # Frühe Meldungen (vor main) nachreichen
        early, _EARLY_LOG.records = _EARLY_LOG.records, []
        log.removeHandler(_EARLY_LOG)
        for record in early:
            for handler in handlers:
                if record.levelno >= level:
                    handler.handle(record)
        if file_problem is not None:
            log.warning("Protokolldatei nicht nutzbar: %s", log_exc(file_problem))

        if sys.excepthook is not _log_uncaught_exception:
            _log_state["sys_hook"] = sys.excepthook
            sys.excepthook = _log_uncaught_exception
        if threading.excepthook is not _log_uncaught_thread_exception:
            _log_state["thread_hook"] = threading.excepthook
            threading.excepthook = _log_uncaught_thread_exception
        if qt_messages:
            _log_state["qt_count"] = 0
            qInstallMessageHandler(_qt_message_to_log)
            _log_state["qt_handler"] = True
        if not _log_state["atexit"]:
            _log_state["atexit"] = True
            atexit.register(shutdown_logging)
    except Exception:
        pass
    return _log_state["file"]


def shutdown_logging():
    """Macht setup_logging() rückgängig (Handler schließen, Hooks zurücksetzen). Mehrfach aufrufbar."""
    try:
        if _log_state["qt_handler"]:
            _log_state["qt_handler"] = False
            # Ohne Python-Handler: Qt darf nach dem Ende des Interpreters nie mehr hierher rufen
            qInstallMessageHandler(None)
    except Exception:
        pass
    if sys.excepthook is _log_uncaught_exception:
        sys.excepthook = _log_state["sys_hook"] or sys.__excepthook__
    if threading.excepthook is _log_uncaught_thread_exception:
        threading.excepthook = _log_state["thread_hook"] or threading.__excepthook__
    _log_state["sys_hook"] = _log_state["thread_hook"] = None
    handlers, _log_state["handlers"] = _log_state["handlers"], []
    for handler in handlers:
        try:
            log.removeHandler(handler)
            handler.close()
        except Exception:
            pass
    _log_state["file"] = None
    log.setLevel(logging.DEBUG)
    if _EARLY_LOG not in log.handlers:
        log.addHandler(_EARLY_LOG)


def _package_version(name):
    try:
        import importlib.metadata
        return importlib.metadata.version(name)
    except Exception:
        return "unbekannt"


def log_startup_info(debug=False):
    """Schreibt die Angaben, nach denen bei jedem Fehlerbericht gefragt wird."""
    try:
        log.info("YPlayer startet (Protokollstufe %s, PID %d)", "DEBUG" if debug else "INFO", os.getpid())
        log.info("System: %s, Python %s (%s)%s", platform.platform(), platform.python_version(),
                 platform.machine() or "?", ", gepackter Build" if getattr(sys, "frozen", False) else "")
        log.info("Bibliotheken: PyQt %s, Qt %s, yt-dlp %s, ytmusicapi %s",
                 PYQT_VERSION_STR, QT_VERSION_STR,
                 getattr(getattr(yt_dlp, "version", None), "__version__", None) or _package_version("yt-dlp"),
                 _package_version("ytmusicapi"))
        log.info("Interpreter: %s (Präfix %s)", sys.executable, sys.prefix)
        log.info("Datenverzeichnis: %s, Cache: %s", DATA_DIR, CACHE_DIR)
        log.info("Sitzungsablage: %s (Vorgabe %s=%s)", _preferred_session_store(), SESSION_STORE_ENV,
                 (os.environ.get(SESSION_STORE_ENV) or "auto").strip().lower()[:16])
        for warning in STARTUP_WARNINGS:
            log.warning("Startwarnung: %s", warning)
    except Exception:
        pass


DISCORD_CLIENT_ID = "1474703271959465994"

# -----------------------------------------------------------------------------
# Seiten-Indizes für QStackedWidget
# -----------------------------------------------------------------------------
PAGE_HOME = 0
PAGE_SEARCH = 1
PAGE_PLAYLISTS = 2
PAGE_PLAYLIST_DETAIL = 3
PAGE_ALBUMS = 4
PAGE_ALBUM_DETAIL = 5
PAGE_LIKED = 6
PAGE_QUEUE = 7
PAGE_FAVORITES = 8
PAGE_HISTORY = 9
PAGE_DISCORD_LOGIN = 10


def _quarantine_corrupt_file(filepath, reason):
    """Verschiebt eine unlesbare Datei nach `<name>.corrupt`, statt sie stillschweigend zu überschreiben."""
    backup = filepath.with_name(filepath.name + ".corrupt")
    try:
        os.replace(filepath, backup)
        _restrict_permissions(backup, 0o600)
        _eprint(f"{filepath.name} ist beschädigt; Sicherung unter {backup}")
        log.warning("%s ist beschädigt (%s); Sicherung unter %s", filepath.name, reason, backup.name)
    except OSError as e:
        _eprint(f"{filepath.name} ist beschädigt; Sicherung fehlgeschlagen: {log_exc(e)}")
        log.warning("%s ist beschädigt (%s); Sicherung fehlgeschlagen: %s", filepath.name, reason, log_exc(e))


# Größte JSON-Datei, die noch geladen wird. Alle Zustandsdateien sind im Normalfall
# wenige Kilobyte groß; selbst FAVORITES_MAX Favoriten mit voll ausgeschöpften
# Feldlängen bleiben darunter (siehe normalize_track). Eine größere Datei ist
# beschädigt oder untergeschoben und würde nur den Start ausbremsen.
JSON_MAX_BYTES = 8 * 1024 * 1024


# Fremdes JSON (Zustandsdateien, geschützte Sitzung, Discord-IPC) wird vor json.loads() auf seine
# Struktur geprüft. Der C-Parser von CPython steigt je "[" bzw. "{" eine Ebene tiefer in den
# C-Stack; Python 3.12 und 3.13 prüfen dabei nur das Rekursionslimit, nicht den verfügbaren Stack -
# in einem Thread mit kleinem Stack (QThread unter macOS: 512 kB) beendet "[" * 4100 den Prozess
# mit einem Speicherzugriffsfehler, bevor ein RecursionError entsteht. Eigene Daten sind höchstens
# eine Handvoll Ebenen tief. Die Obergrenze für Einträge begrenzt zudem den Speicher: 8 MB aus
# "[{},{},…" würden sonst zu Hunderten Megabyte an Python-Objekten (load_json liest bis JSON_MAX_BYTES).
JSON_MAX_DEPTH = 32
JSON_MAX_NODES = 100_000                # Klammern und Kommas; 2000 Favoriten kommen auf rund 15 000
# Zeichenkette samt Maskierungen; ein fehlendes Ende reicht bis zum Schluss ('"?'), damit das Muster an
# keiner Stelle scheitert und neu ansetzt (sonst quadratisch bei '"' + '\\"' * n).
_JSON_STRING_RE = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*"?', re.DOTALL)
_JSON_NON_BRACKETS = bytes(sorted(set(range(256)) - set(b"[]{}")))
_JSON_BRACKET_STEPS = bytes.maketrans(b"[{]}", b"\x02\x02\x00\x00")


def _json_structure_problem(raw):
    """Prüft JSON-Bytes ohne sie zu parsen: None oder der Grund, warum sie nicht geladen werden.

    Linear und ohne Python-Schleife über die Bytes. Gezählt wird außerhalb von Zeichenketten - Titel
    wie "Lied [Live, 2024" dürfen nicht mitzählen -, deshalb werden diese zuerst entfernt. Die Tiefe
    ist dann das Maximum der laufenden Summe über die Klammern (öffnend +1, schließend -1).
    """
    if raw.count(b"[") + raw.count(b"{") <= JSON_MAX_DEPTH and raw.count(b",") <= JSON_MAX_NODES:
        return None                     # der Normalfall kleiner Dateien und Frames
    if raw.count(b'"') - raw.count(b'\\"') > 4 * JSON_MAX_NODES:
        # Begrenzt zugleich den Aufwand des Entfernens (ein Treffer je Zeichenkette)
        return f"mehr als {2 * JSON_MAX_NODES} Zeichenketten"
    bare = _JSON_STRING_RE.sub(b"", raw)
    opened = bare.count(b"[") + bare.count(b"{")
    if opened + bare.count(b",") > JSON_MAX_NODES:
        return f"mehr als {JSON_MAX_NODES} Einträge"
    if opened <= JSON_MAX_DEPTH:
        return None
    steps = bare.translate(_JSON_BRACKET_STEPS, _JSON_NON_BRACKETS)
    depth = max(map(operator.sub, itertools.accumulate(steps), itertools.count(1)), default=0)
    if depth > JSON_MAX_DEPTH:
        return f"tiefer als {JSON_MAX_DEPTH} Ebenen verschachtelt"
    return None


def _json_loads(raw):
    """json.loads() für fremde Daten (Bytes oder Text); jeder Fehler ist ein ValueError.

    Ein UTF-8-BOM am Anfang (Windows-Editoren) wird akzeptiert.
    """
    if isinstance(raw, (bytes, bytearray)):
        raw = bytes(raw)
        text = raw.decode("utf-8-sig")
    else:
        text = raw[1:] if raw.startswith("\ufeff") else raw
        raw = text.encode("utf-8", "replace")
    problem = _json_structure_problem(raw)
    if problem:
        raise ValueError(f"JSON {problem}")
    try:
        return json.loads(text)
    except RecursionError as e:             # Verteidigung in der Tiefe; die Prüfung oben greift vorher
        raise ValueError("JSON zu tief verschachtelt") from e


def load_json(filepath, default_value):
    """Lädt JSON; bei fehlender, beschädigter, übergroßer oder typfremder Datei wird default_value geliefert."""
    filepath = Path(filepath)
    try:
        with open(filepath, "rb") as f:
            # Höchstens ein Byte mehr als erlaubt lesen: die Größe wird so an genau der
            # Datei geprüft, die auch gelesen wird (kein Wettlauf mit einem stat() davor).
            raw = f.read(JSON_MAX_BYTES + 1)
        if len(raw) > JSON_MAX_BYTES:
            _quarantine_corrupt_file(filepath, f"größer als {JSON_MAX_BYTES // (1024 * 1024)} MB")
            return default_value
        data = _json_loads(raw)
    except FileNotFoundError:
        return default_value
    except ValueError as e:
        # JSONDecodeError, UnicodeDecodeError, zu tief oder zu viele Einträge: Dateiinhalt ist defekt
        _quarantine_corrupt_file(filepath, str(e))
        return default_value
    except Exception as e:
        _eprint(f"Fehler beim Laden von {filepath.name}: {log_exc(e)}")
        log.warning("Fehler beim Laden von %s: %s", filepath.name, log_exc(e))
        return default_value
    # Aufrufer verlassen sich darauf, dass der Typ zum Standardwert passt (Liste bzw. Dict)
    if default_value is not None and not isinstance(data, type(default_value)):
        _quarantine_corrupt_file(filepath, f"unerwarteter Typ {type(data).__name__}")
        return default_value
    return data


def save_json(filepath, data):
    """Schreibt JSON atomar (Temp-Datei + os.replace) und nur für den Benutzer lesbar (0600).

    Ein Absturz während des Schreibens lässt die bisherige Datei unversehrt.
    Liefert True bei Erfolg, sonst False.
    """
    tmp_path = None
    try:
        # Symlinks auflösen, damit os.replace das Ziel und nicht den Link ersetzt
        target = Path(os.path.realpath(filepath))
        target.parent.mkdir(parents=True, exist_ok=True)
        # Erst serialisieren, dann die Temp-Datei anlegen: scheitert json.dumps, bleibt weder ein
        # offenes Handle (unter Windows lässt sich die Datei dann nicht löschen) noch eine Temp-Datei übrig.
        text = json.dumps(data, indent=2, ensure_ascii=False)
        try:
            encoded = text.encode("utf-8")
        except UnicodeEncodeError:
            # Ein einzelnes Surrogat (abgeschnittenes Emoji, Dateiname mit ungültigen Bytes) lässt sich
            # nicht als UTF-8 schreiben. Deshalb scheitert nicht die ganze Datei: mit \uXXXX-Schreibweise
            # bleibt jeder Wert erhalten und die Datei gültiges JSON.
            encoded = json.dumps(data, indent=2, ensure_ascii=True).encode("ascii")
        # mkstemp legt die Datei mit Modus 0600 an
        fd, tmp_path = tempfile.mkstemp(dir=str(target.parent), prefix=target.name + ".", suffix=".tmp")
        with os.fdopen(fd, "wb") as f:
            f.write(encoded)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
        return True
    except Exception as e:
        _eprint(f"Fehler beim Speichern von {Path(filepath).name}: {log_exc(e)}")
        log.warning("Fehler beim Speichern von %s: %s", Path(filepath).name, log_exc(e))
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        return False


# Discord-IDs (Snowflakes) und Avatar-Hashes landen in URLs und Dateinamen -> strikt prüfen
_DISCORD_ID_RE = re.compile(r"[0-9]{1,20}")
_DISCORD_AVATAR_HASH_RE = re.compile(r"(?:a_)?[0-9a-fA-F]{32}")
MAX_AVATAR_BYTES = 5 * 1024 * 1024


def is_valid_discord_id(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return False
    return _DISCORD_ID_RE.fullmatch(str(value)) is not None


def load_discord_session():
    """Liest die gespeicherte Discord-Sitzung; liefert nur geprüfte Felder (oder None).

    Die Datei kann von Hand oder von anderen Programmen verändert worden sein.
    Deshalb läuft ihr Inhalt durch dieselbe Prüfung wie die Daten aus dem
    Discord-Handshake; unbekannte Schlüssel (z. B. ein gespeicherter
    "avatar_path") werden verworfen. Der Avatar-Pfad wird stets aus der
    geprüften ID abgeleitet (discord_avatar_cache_path).
    """
    data = load_json(DISCORD_SESSION_FILE, {})
    if not isinstance(data, dict):
        return None
    # Die ID wird später in Dateinamen eingesetzt, daher nur gültige Snowflakes akzeptieren
    username = data.get("username")
    if not (is_valid_discord_id(data.get("id")) and isinstance(username, str) and username.strip()):
        return None
    user = sanitize_discord_user(data)
    if not user:
        return None
    # Optionale Felder, die in der Datei fehlen, nicht als None hinzuerfinden.
    user = {key: value for key, value in user.items() if value is not None or key in data}
    logged_in_at = data.get("logged_in_at")
    if isinstance(logged_in_at, int) and not isinstance(logged_in_at, bool) and 0 < logged_in_at < 10 ** 11:
        user["logged_in_at"] = logged_in_at
    return user


def save_discord_session(user_data):
    if not isinstance(user_data, dict):
        return False
    return save_json(DISCORD_SESSION_FILE, user_data)


def clear_discord_session():
    try:
        if DISCORD_SESSION_FILE.exists():
            DISCORD_SESSION_FILE.unlink()
    except Exception as e:
        _eprint(f"Fehler beim Löschen der Discord-Sitzung: {log_exc(e)}")
        log.warning("Fehler beim Löschen der Discord-Sitzung: %s", log_exc(e))


def make_circular_pixmap(pixmap, size=36):
    if not pixmap or pixmap.isNull() or size <= 0:
        return None
    rounded = QPixmap(size, size)
    rounded.fill(Qt.GlobalColor.transparent)
    painter = QPainter(rounded)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addEllipse(0, 0, size, size)
    painter.setClipPath(path)
    scaled = pixmap.scaled(size, size, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
    x = (size - scaled.width()) // 2
    y = (size - scaled.height()) // 2
    painter.drawPixmap(x, y, scaled)
    painter.end()
    return rounded


def download_discord_avatar(user_id, avatar_hash):
    # user_id/avatar_hash stammen aus der lokalen Discord-IPC bzw. der Sitzungsdatei und
    # werden in URL und Dateipfad eingesetzt -> niemals ungeprüft übernehmen.
    if not is_valid_discord_id(user_id):
        return None
    user_id = str(user_id)
    cache_path = CACHE_THUMBS / f"discord_avatar_{user_id}.png"
    if isinstance(avatar_hash, str) and _DISCORD_AVATAR_HASH_RE.fullmatch(avatar_hash):
        url = f"https://cdn.discordapp.com/avatars/{user_id}/{avatar_hash}.png?size=128"
    else:
        url = f"https://cdn.discordapp.com/embed/avatars/{int(user_id) % 5}.png"

    # Derselbe abgesicherte Weg wie für alle anderen Bilder: nur https, Größen- und
    # Zeitlimit, geprüfte Weiterleitungen und der gehärtete Dekoder (_decode_image).
    # cdn.discordapp.com ist ausschließlich für diesen Abruf freigegeben.
    data = _fetch_image_bytes(url, timeout=4, max_bytes=MAX_AVATAR_BYTES, hosts=DISCORD_AVATAR_HOSTS)
    # Atomar schreiben, damit ein Abbruch kein halbes Bild im Cache hinterlässt
    if data and _write_bytes_atomic(cache_path, data):
        return str(cache_path)
    _eprint("Discord-Avatar Download fehlgeschlagen.")
    log.debug("Discord-Avatar Download fehlgeschlagen")
    if cache_path.exists():
        return str(cache_path)
    return None


def format_duration(seconds):
    if not seconds:
        return "--:--"
    try:
        # float() akzeptiert auch Zeichenketten wie "125.7"; NaN/Inf lösen eine Ausnahme aus
        s = int(float(seconds))
    except Exception:
        return "--:--"
    if s < 0:
        return "--:--"
    m, sec = divmod(s, 60)
    if m >= 60:
        h, m = divmod(m, 60)
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


def find_app_icon():
    """Sucht das Programmsymbol neben dem Skript bzw. in einem PyInstaller-/AppImage-Build."""
    candidates: list[str | None] = [os.path.dirname(os.path.abspath(__file__))]
    if getattr(sys, "frozen", False):
        # --onedir: Module liegen in _internal (sys._MEIPASS), der Windows-Installer
        # kopiert yplayer.ico aber neben die EXE; im AppImage liegt yplayer.png in $APPDIR.
        candidates.append(os.path.dirname(os.path.abspath(sys.executable)))
        candidates.append(getattr(sys, "_MEIPASS", None))
        candidates.append(os.environ.get("APPDIR"))
    for base_dir in candidates:
        if not base_dir:
            continue
        for icon_name in ("yplayer.ico", "yplayer.png"):
            icon_path = os.path.join(base_dir, icon_name)
            if os.path.isfile(icon_path):
                return icon_path
    return None


# -----------------------------------------------------------------------------
# Vektor-Icon Factory (Pixelperfekte Vektoren ohne Emojis)
# -----------------------------------------------------------------------------
class IconFactory:
    @staticmethod
    def create(svg_body, size=24, viewBox="0 0 24 24"):
        full_svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{viewBox}">{svg_body}</svg>'
        renderer = QSvgRenderer(QByteArray(full_svg.encode("utf-8")))
        pix = QPixmap(size, size)
        pix.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pix)
        renderer.render(painter)
        painter.end()
        return QIcon(pix)

    @classmethod
    def play(cls, color="#090a0f", size=24):
        return cls.create(f'<polygon points="7,4 20,12 7,20 7,4" fill="{color}"/>', size)

    @classmethod
    def pause(cls, color="#090a0f", size=24):
        return cls.create(f'<rect x="6" y="4" width="4" height="16" rx="1.5" fill="{color}"/><rect x="14" y="4" width="4" height="16" rx="1.5" fill="{color}"/>', size)

    @classmethod
    def prev(cls, color="#94a3b8", size=24):
        return cls.create(f'<polygon points="19,20 9,12 19,4 19,20" fill="{color}"/><line x1="5" y1="19" x2="5" y2="5" stroke="{color}" stroke-width="2.5" stroke-linecap="round"/>', size)

    @classmethod
    def next(cls, color="#94a3b8", size=24):
        return cls.create(f'<polygon points="5,4 15,12 5,20 5,4" fill="{color}"/><line x1="19" y1="5" x2="19" y2="19" stroke="{color}" stroke-width="2.5" stroke-linecap="round"/>', size)

    @classmethod
    def shuffle(cls, color="#94a3b8", size=24):
        return cls.create(
            f'<polyline points="16 3 21 3 21 8" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
            f'<line x1="4" y1="20" x2="21" y2="3" stroke="{color}" stroke-width="2" stroke-linecap="round"/>'
            f'<polyline points="21 16 21 21 16 21" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
            f'<line x1="15" y1="15" x2="21" y2="21" stroke="{color}" stroke-width="2" stroke-linecap="round"/>'
            f'<line x1="4" y1="4" x2="9" y2="9" stroke="{color}" stroke-width="2" stroke-linecap="round"/>', size
        )

    @classmethod
    def repeat(cls, color="#94a3b8", size=24, one=False):
        badge = f'<text x="12" y="15" font-size="8" font-weight="bold" fill="{color}" text-anchor="middle">1</text>' if one else ""
        return cls.create(
            f'<polyline points="17 1 21 5 17 9" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
            f'<path d="M3 11V9a4 4 0 0 1 4-4h14" stroke="{color}" stroke-width="2" stroke-linecap="round" fill="none"/>'
            f'<polyline points="7 23 3 19 7 15" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none"/>'
            f'<path d="M21 13v2a4 4 0 0 1-4 4H3" stroke="{color}" stroke-width="2" stroke-linecap="round" fill="none"/>'
            f'{badge}', size
        )

    @classmethod
    def heart(cls, filled=False, color="#94a3b8", size=24):
        if filled:
            return cls.create(f'<path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z" fill="{color}" stroke="{color}" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>', size)
        return cls.create(f'<path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z" stroke="{color}" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>', size)

    @classmethod
    def volume(cls, muted=False, color="#94a3b8", size=24):
        if muted:
            return cls.create(f'<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" fill="{color}" stroke="{color}" stroke-width="1.5"/><line x1="23" y1="9" x2="17" y2="15" stroke="#ef4444" stroke-width="2" stroke-linecap="round"/><line x1="17" y1="9" x2="23" y2="15" stroke="#ef4444" stroke-width="2" stroke-linecap="round"/>', size)
        return cls.create(f'<polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" fill="{color}" stroke="{color}" stroke-width="1.5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07" stroke="{color}" stroke-width="2" stroke-linecap="round" fill="none"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14" stroke="{color}" stroke-width="2" stroke-linecap="round" fill="none"/>', size)

    @classmethod
    def plus(cls, color="#94a3b8", size=20):
        return cls.create(f'<line x1="12" y1="5" x2="12" y2="19" stroke="{color}" stroke-width="2.5" stroke-linecap="round"/><line x1="5" y1="12" x2="19" y2="12" stroke="{color}" stroke-width="2.5" stroke-linecap="round"/>', size)

    @classmethod
    def trash(cls, color="#94a3b8", size=20):
        return cls.create(f'<polyline points="3 6 5 6 21 6" stroke="{color}" stroke-width="2" stroke-linecap="round" fill="none"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none"/>', size)

    @classmethod
    def arrow_left(cls, color="#94a3b8", size=20):
        return cls.create(f'<line x1="19" y1="12" x2="5" y2="12" stroke="{color}" stroke-width="2" stroke-linecap="round"/><polyline points="12 19 5 12 12 5" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none"/>', size)

    @classmethod
    def home(cls, color="#94a3b8", size=20):
        return cls.create(
            f'<path d="M3 9.5L12 3l9 6.5v11a1.5 1.5 0 0 1-1.5 1.5H4.5A1.5 1.5 0 0 1 3 20.5v-11z" stroke="{color}" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M9 22V12h6v10" stroke="{color}" stroke-width="2" fill="none" stroke-linecap="round" stroke-linejoin="round"/>', size
        )

    @classmethod
    def search(cls, color="#94a3b8", size=20):
        return cls.create(
            f'<circle cx="11" cy="11" r="7" stroke="{color}" stroke-width="2" fill="none" stroke-linecap="round"/>'
            f'<line x1="21" y1="21" x2="16.5" y2="16.5" stroke="{color}" stroke-width="2" stroke-linecap="round"/>', size
        )

    @classmethod
    def playlist(cls, color="#94a3b8", size=20):
        return cls.create(
            f'<line x1="8" y1="6" x2="21" y2="6" stroke="{color}" stroke-width="2" stroke-linecap="round"/>'
            f'<line x1="8" y1="12" x2="21" y2="12" stroke="{color}" stroke-width="2" stroke-linecap="round"/>'
            f'<line x1="8" y1="18" x2="15" y2="18" stroke="{color}" stroke-width="2" stroke-linecap="round"/>'
            f'<circle cx="4" cy="6" r="1.5" fill="{color}"/>'
            f'<circle cx="4" cy="12" r="1.5" fill="{color}"/>'
            f'<circle cx="4" cy="18" r="1.5" fill="{color}"/>', size
        )

    @classmethod
    def disc(cls, color="#94a3b8", size=20):
        return cls.create(
            f'<circle cx="12" cy="12" r="9" stroke="{color}" stroke-width="2" fill="none"/>'
            f'<circle cx="12" cy="12" r="3" stroke="{color}" stroke-width="2" fill="none"/>', size
        )

    @classmethod
    def queue(cls, color="#94a3b8", size=20):
        return cls.create(
            f'<line x1="4" y1="6" x2="14" y2="6" stroke="{color}" stroke-width="2" stroke-linecap="round"/>'
            f'<line x1="4" y1="12" x2="11" y2="12" stroke="{color}" stroke-width="2" stroke-linecap="round"/>'
            f'<line x1="4" y1="18" x2="13" y2="18" stroke="{color}" stroke-width="2" stroke-linecap="round"/>'
            f'<polygon points="16,10 21,13.5 16,17" fill="{color}"/>', size
        )

    @classmethod
    def history(cls, color="#94a3b8", size=20):
        return cls.create(
            f'<circle cx="12" cy="12" r="9" stroke="{color}" stroke-width="2" fill="none"/>'
            f'<polyline points="12 7 12 12 15 14" stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" fill="none"/>', size
        )

    @classmethod
    def check(cls, color="#38bdf8", size=16):
        return cls.create(
            f'<polyline points="20 6 9 17 4 12" stroke="{color}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round" fill="none"/>', size
        )

    @classmethod
    def discord(cls, color="#5865f2", size=20):
        return cls.create(
            f'<path fill="{color}" d="M20.317 4.37a19.791 19.791 0 0 0-4.885-1.515.074.074 0 0 0-.079.037c-.21.375-.444.864-.608 1.25a18.27 18.27 0 0 0-5.487 0 12.64 12.64 0 0 0-.617-1.25.077.077 0 0 0-.079-.037A19.736 19.736 0 0 0 3.677 4.37a.07.07 0 0 0-.032.027C.533 9.046-.32 13.58.099 18.057a.082.082 0 0 0 .031.057 19.9 19.9 0 0 0 5.993 3.03.078.078 0 0 0 .084-.028c.462-.63.874-1.295 1.226-1.994.021-.041.001-.09-.041-.106a13.107 13.107 0 0 1-1.872-.892.077.077 0 0 1-.008-.128 10.2 10.2 0 0 0 .372-.292.074.074 0 0 1 .077-.01c3.929 1.793 8.18 1.793 12.061 0a.074.074 0 0 1 .078.01c.12.098.246.198.373.292a.077.077 0 0 1-.006.127 12.299 12.299 0 0 1-1.873.894.077.077 0 0 0-.041.107c.36.698.772 1.362 1.225 1.993a.076.076 0 0 0 .084.028 19.839 19.839 0 0 0 6.002-3.03.077.077 0 0 0 .032-.054c.5-5.177-.838-9.674-3.549-13.66a.061.061 0 0 0-.031-.028zM8.02 15.33c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.956-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.956 2.418-2.157 2.418zm7.975 0c-1.183 0-2.157-1.085-2.157-2.419 0-1.333.955-2.419 2.157-2.419 1.21 0 2.176 1.096 2.157 2.42 0 1.333-.946 2.418-2.157 2.418z"/>', size
        )

    @classmethod
    def google(cls, size=20):
        return cls.create(
            '<path d="M21.35 11.1h-9.17v2.98h5.27c-.23 1.22-.92 2.26-1.95 2.96v2.46h3.15c1.85-1.7 2.91-4.22 2.91-7.22 0-.41-.04-.81-.1-1.18z" fill="#4285F4"/>'
            '<path d="M12.18 21c2.65 0 4.88-.88 6.51-2.4l-3.15-2.46c-.88.59-2.01.94-3.36.94-2.58 0-4.77-1.74-5.55-4.08H3.37v2.54C5.01 18.78 8.35 21 12.18 21z" fill="#34A853"/>'
            '<path d="M6.63 13c-.2-.59-.31-1.22-.31-1.87s.11-1.28.31-1.87V6.72H3.37C2.7 8.05 2.32 9.54 2.32 11.13s.38 3.08 1.05 4.41l3.26-2.54z" fill="#FBBC05"/>'
            '<path d="M12.18 5.18c1.44 0 2.74.5 3.76 1.47l2.82-2.82C17.05 2.24 14.82 1.25 12.18 1.25 8.35 1.25 5.01 3.47 3.37 6.72l3.26 2.54c.78-2.34 2.97-4.08 5.55-4.08z" fill="#EA4335"/>',
            size
        )

    @classmethod
    def user(cls, color="#94a3b8", size=20):
        return cls.create(
            f'<path d="M12 12c2.21 0 4-1.79 4-4s-1.79-4-4-4-4 1.79-4 4 1.79 4 4 4zm0 2c-2.67 0-8 1.34-8 4v2h16v-2c0-2.66-5.33-4-8-4z" fill="{color}"/>',
            size
        )


# -----------------------------------------------------------------------------
# Klickbare Karte (für Home-Dashboard)
# -----------------------------------------------------------------------------
class ClickableCard(QFrame):
    clicked = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("home_card")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pressed = False

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self._pressed and event.button() == Qt.MouseButton.LeftButton:
            self._pressed = False
            if self.rect().contains(event.position().toPoint()):
                self.clicked.emit()
        super().mouseReleaseEvent(event)


# -----------------------------------------------------------------------------
# Google / YouTube Music Authentifizierung
# -----------------------------------------------------------------------------
def _is_youtube_domain(domain):
    """True nur für youtube.com und dessen Subdomains (kein loser Teilstring-Vergleich)."""
    if not isinstance(domain, str):
        return False
    domain = domain.lower().lstrip(".")
    return domain == "youtube.com" or domain.endswith(".youtube.com")


def _cookie_expiry_unix(cookie):
    """Ablaufzeit als Unix-Sekunden oder None (Sitzungs-Cookie bzw. unbekannt).

    yt-dlp reicht bei Chromium-Browsern `expires_utc` unverändert durch: Mikrosekunden
    seit 1601. Ohne Umrechnung gälte dort kein Cookie je als abgelaufen.
    """
    expires = getattr(cookie, "expires", None)
    if isinstance(expires, bool) or not isinstance(expires, (int, float)) or expires <= 0:
        return None
    if expires > 1e14:      # Chromium: Mikrosekunden seit 1601-01-01
        return expires / 1e6 - 11644473600
    if expires > 1e11:      # Millisekunden (neuere Firefox-Datenbanken)
        return expires / 1e3
    return expires


_COOKIE_NAME_RE = re.compile(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,256}")      # "token" nach RFC 6265/7230
_COOKIE_VALUE_RE = re.compile(r"[\x21-\x3a\x3c-\x7e]{0,4096}")          # sichtbares ASCII ohne ";"


def _is_safe_cookie(cookie):
    """Abgelaufene Cookies und solche mit unzulässigen Zeichen verwerfen.

    Der Name muss ein Token nach RFC 6265 sein, der Wert aus sichtbaren ASCII-Zeichen
    ohne ";" bestehen. Das schließt Header-Injection (CR, LF, NUL) aus, ebenso Tab und
    andere Steuerzeichen - und alles außerhalb von Latin-1: Ein "€" im Wert ließe
    http.client sonst erst beim Senden mit UnicodeEncodeError scheitern, also bei jeder
    Anfrage nach einer scheinbar gelungenen Anmeldung.
    """
    name, value = cookie.name, cookie.value
    value = "" if value is None else value
    if not isinstance(name, str) or not isinstance(value, str):
        return False
    if not _COOKIE_NAME_RE.fullmatch(name) or not _COOKIE_VALUE_RE.fullmatch(value):
        return False
    expiry = _cookie_expiry_unix(cookie)
    try:
        expired = cookie.is_expired()
    except Exception:
        return False            # Ablaufzeit von unbrauchbarem Typ
    return not (expired or (expiry is not None and expiry <= time.time()))


def _sapisid_or_none(cookie_str):
    # Je nach ytmusicapi-Version wird bei fehlendem Cookie eine Ausnahme geworfen
    try:
        return sapisid_from_cookie(cookie_str) or None
    except Exception:
        return None


# -----------------------------------------------------------------------------
# Ablage der Google-Sitzung (Cookies) - "so sicher wie ohne Passwort möglich"
#
#   dpapi    Windows: mit CryptProtectData an das Windows-Konto gebunden,
#            Ergebnis liegt als google_session.bin im Datenverzeichnis.
#   keyring  Linux: Schlüsselbund des Desktops (Secret Service / KWallet) über
#            das optionale Paket "keyring".
#   file     Rückfallebene überall: google_session.json (0600, Verzeichnis 0700).
#
# Das schützt die ruhenden Daten (andere Benutzer, Backups, kopierte Dateien),
# nicht aber vor Programmen, die unter demselben Benutzer laufen.
#
# Regeln, damit nie zwei Kopien gelten und nichts verloren geht:
#   * Existiert eine gültige google_session.json, ist sie maßgeblich. Sie
#     entsteht nur als Altbestand oder wenn die stärkere Ablage versagt hat,
#     und wird gelöscht, sobald die stärkere Ablage den Inhalt nachweislich
#     (Kontrolllesen) übernommen hat.
#   * Ließ sich ein Schlüsselbund-Eintrag nicht löschen (gesperrt, kein D-Bus),
#     merkt sich eine leere Markerdatei google_session.logout, dass er ungültig
#     ist; er wird dann nie mehr geladen und bei nächster Gelegenheit entfernt.
#   * Cookie-Werte werden nie protokolliert (Fehlermeldungen nennen nur den Typ).
# -----------------------------------------------------------------------------
SESSION_STORE_ENV = "YPLAYER_SESSION_STORE"     # file | keyring | dpapi | auto
KEYRING_SERVICE = "YPlayer"
KEYRING_ENTRY = "google-session"
# Schlüsselbund-Aufrufe können auf eine Entsperr-Abfrage warten. Im UI-Thread
# wird deshalb nur kurz gewartet, im Login-Worker deutlich länger.
KEYRING_UI_TIMEOUT = 3.0
KEYRING_WORKER_TIMEOUT = 60.0
# Nur echte Schlüsselbunde; "fail", "null", keyrings.alt (Klartext-/Passwortdateien)
# und unbekannte Backends von Drittanbietern werden abgelehnt.
_KEYRING_BACKEND_MODULES = frozenset({
    "keyring.backends.SecretService",
    "keyring.backends.libsecret",
    "keyring.backends.kwallet",
})
_SESSION_STORE_LABELS = {
    "keyring": "Sitzung geschützt gespeichert (Schlüsselbund)",
    "dpapi": "Sitzung geschützt gespeichert (Windows-Datenschutz DPAPI)",
    "file": "Sitzung als Datei gespeichert (nur für dich lesbar)",
}

_session_store_last = None      # Ablage, die zuletzt erfolgreich benutzt wurde
_session_log_seen: set[str] = set()
_keyring_lock = threading.Lock()
_keyring_stuck = None           # Thread eines Aufrufs, der noch auf den Schlüsselbund wartet


def _session_log(message):
    """Meldet ein Problem der Sitzungsablage einmal pro Programmlauf (nie mit Inhalten)."""
    if message not in _session_log_seen:
        _session_log_seen.add(message)
        _eprint(message)
        log.warning("Sitzungsablage: %s", message)


def _session_blob_file():
    return SESSION_FILE.with_suffix(".bin")


def _session_tombstone_file():
    return SESSION_FILE.with_suffix(".logout")


def _is_session_headers(headers):
    if not isinstance(headers, dict):
        return False
    cookie = headers.get("cookie")
    return isinstance(cookie, str) and bool(cookie)


def _decode_session(payload):
    """JSON-Text aus einer geschützten Ablage -> Header-Dict oder None."""
    if not isinstance(payload, str) or not payload:
        return None
    try:
        headers = _json_loads(payload)
    except ValueError:
        _session_log("Geschützt gespeicherte Google-Sitzung ist unlesbar.")
        return None
    return headers if _is_session_headers(headers) else None


def _remove_session_files(*bases):
    """Löscht die Dateien samt Kopien ("<name>.corrupt", "<name>.*.tmp"); True, wenn nichts übrig ist."""
    files = set()
    for base in bases:
        files.add(base)
        try:
            files.update(p for p in base.parent.glob(base.name + "*") if p.is_file() or p.is_symlink())
        except OSError:
            pass
    ok = True
    for f in sorted(files):
        try:
            f.unlink(missing_ok=True)
        except OSError as e:
            ok = False
            _eprint(f"Fehler beim Löschen von {f.name}: {log_exc(e)}")
            log.warning("Fehler beim Löschen von %s: %s", f.name, log_exc(e))
    return ok


def _write_private_bytes(filepath, data):
    """Schreibt Bytes atomar und nur für den Benutzer lesbar (wie save_json)."""
    tmp_path = None
    try:
        target = Path(os.path.realpath(filepath))
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=str(target.parent), prefix=target.name + ".", suffix=".tmp")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, target)
        return True
    except Exception as e:
        _eprint(f"Fehler beim Speichern von {Path(filepath).name}: {log_exc(e)}")
        log.warning("Fehler beim Speichern von %s: %s", Path(filepath).name, log_exc(e))
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        return False


def _keyring_installed():
    try:
        return importlib.util.find_spec("keyring") is not None
    except Exception:
        return False


def _preferred_session_store():
    """Welche Ablage versucht wird: "dpapi", "keyring" oder "file" (ohne den Schlüsselbund anzusprechen)."""
    choice = (os.environ.get(SESSION_STORE_ENV) or "auto").strip().lower()
    if choice not in ("auto", "file", "keyring", "dpapi"):
        _session_log(f"{SESSION_STORE_ENV} hat einen unbekannten Wert; verwende 'auto'.")
        choice = "auto"
    if choice == "file":
        return "file"
    if sys.platform == "win32":
        return "dpapi" if choice in ("auto", "dpapi") else "file"
    if choice in ("auto", "keyring") and _keyring_installed():
        return "keyring"
    return "file"


def google_session_storage_kind():
    """Für Anzeige/Protokoll: Ablage der aktuellen Sitzung ("dpapi", "keyring" oder "file")."""
    return _session_store_last or _preferred_session_store()


def google_session_storage_label():
    return _SESSION_STORE_LABELS.get(google_session_storage_kind(), _SESSION_STORE_LABELS["file"])


# --- Windows: DPAPI ----------------------------------------------------------
_CRYPTPROTECT_UI_FORBIDDEN = 0x1
# Zusätzliche "Entropie": bindet den Blob an YPlayer. Kein Geheimnis (steht im
# Quelltext) - hält nur Werkzeuge ab, die DPAPI-Blobs ohne Entropie entschlüsseln.
_DPAPI_ENTROPY = b"YPlayer/google-session/v1"
_DPAPI_DESCRIPTION = "YPlayer Google-Sitzung"


class _DataBlob(ctypes.Structure):
    """DATA_BLOB aus wincrypt.h: { DWORD cbData; BYTE *pbData; }"""
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]


def _dpapi_libs():
    # WinDLL existiert nur unter Windows (sonst AttributeError -> Rückfall auf die Datei)
    return (ctypes.WinDLL("crypt32", use_last_error=True),
            ctypes.WinDLL("kernel32", use_last_error=True))


def _dpapi_blob(data):
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    # Der Blob hält über den Zeiger eine Referenz auf den Puffer
    return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))


def _dpapi_crypt(data, protect, libs=None):
    """Schützt (protect=True) bzw. entschützt Bytes mit DPAPI für den aktuellen Windows-Benutzer.

    `libs` ist das Paar (crypt32, kernel32); Tests reichen hier Attrappen hinein.
    Wirft OSError/ValueError bei Fehlern. Der von Windows angelegte Ausgabepuffer
    wird auf jedem Weg mit LocalFree freigegeben.
    """
    if not isinstance(data, bytes) or not data:
        raise ValueError("keine Daten")
    crypt32, kernel32 = libs if libs is not None else _dpapi_libs()
    blob_p = ctypes.POINTER(_DataBlob)
    if protect:
        # BOOL CryptProtectData(DATA_BLOB*, LPCWSTR, DATA_BLOB*, PVOID, CRYPTPROTECT_PROMPTSTRUCT*, DWORD, DATA_BLOB*)
        func = crypt32.CryptProtectData
        func.argtypes = [blob_p, ctypes.c_wchar_p, blob_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, blob_p]
        description = _DPAPI_DESCRIPTION
    else:
        # BOOL CryptUnprotectData(DATA_BLOB*, LPWSTR*, DATA_BLOB*, PVOID, CRYPTPROTECT_PROMPTSTRUCT*, DWORD, DATA_BLOB*)
        func = crypt32.CryptUnprotectData
        func.argtypes = [blob_p, ctypes.c_void_p, blob_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, blob_p]
        description = None      # Beschreibung nicht anfordern -> nichts weiter freizugeben
    func.restype = ctypes.c_int
    # HLOCAL LocalFree(HLOCAL)
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    blob_in = _dpapi_blob(data)
    blob_entropy = _dpapi_blob(_DPAPI_ENTROPY)
    blob_out = _DataBlob()
    try:
        ok = func(ctypes.byref(blob_in), description, ctypes.byref(blob_entropy), None, None,
                  _CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(blob_out))
        if not ok:
            code = getattr(ctypes, "get_last_error", lambda: 0)()
            raise OSError(f"DPAPI-Aufruf fehlgeschlagen (Fehlercode {code})")
        if not blob_out.pbData or not blob_out.cbData:
            raise OSError("DPAPI lieferte keine Daten")
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        if blob_out.pbData:
            kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def _dpapi_save(payload):
    """Legt die Sitzung DPAPI-geschützt in google_session.bin ab; True nur nach Kontrolllesen."""
    blob_file = _session_blob_file()
    data = payload.encode("utf-8")
    written = False
    try:
        blob = _dpapi_crypt(data, True)
        if not _write_private_bytes(blob_file, blob):
            return False    # eine ältere, noch gültige Datei bleibt unangetastet
        written = True
        if _dpapi_crypt(blob_file.read_bytes(), False) != data:
            raise ValueError("Kontrolllesen fehlgeschlagen")
        return True
    except Exception as e:
        _session_log(f"Windows-Datenschutz (DPAPI) nicht nutzbar: {type(e).__name__}")
        if written:
            # Eine Datei, die sich nicht zurücklesen lässt, ist wertlos
            _remove_session_files(blob_file)
        return False


def _dpapi_load():
    blob_file = _session_blob_file()
    try:
        blob = blob_file.read_bytes()
    except OSError:
        return None
    try:
        return _dpapi_crypt(blob, False).decode("utf-8")
    except Exception as e:
        # z.B. Windows-Kennwort zurückgesetzt oder Datei von einem anderen Konto kopiert
        _session_log(f"Geschützte Google-Sitzung lässt sich nicht entschlüsseln: {type(e).__name__}")
        return None


# --- Linux: Schlüsselbund über das optionale Paket "keyring" ------------------
def _usable_keyring_backend():
    """Liefert ein vertrauenswürdiges Keyring-Backend oder None.

    Kann blockieren (D-Bus) und Ausnahmen werfen -> nur über _keyring_call aufrufen.
    """
    if sys.platform == "win32":
        return None     # unter Windows übernimmt DPAPI (Anmeldeinformationsverwaltung: Blob zu klein)
    import keyring
    backend = keyring.get_keyring()
    # Der "Chainer" bündelt mehrere Backends nach Priorität: direkt das beste nehmen
    chained = getattr(backend, "backends", None)
    if isinstance(chained, (list, tuple)) and chained:
        backend = chained[0]
    if type(backend).__module__ not in _KEYRING_BACKEND_MODULES:
        return None
    return backend


class _NoKeyringBackend(Exception):
    pass


def _require_keyring_backend():
    backend = _usable_keyring_backend()
    if backend is None:
        raise _NoKeyringBackend()
    return backend


def _keyring_op_load():
    return _require_keyring_backend().get_password(KEYRING_SERVICE, KEYRING_ENTRY)


def _keyring_op_delete():
    backend = _require_keyring_backend()
    if backend.get_password(KEYRING_SERVICE, KEYRING_ENTRY) is None:
        return True
    backend.delete_password(KEYRING_SERVICE, KEYRING_ENTRY)
    if backend.get_password(KEYRING_SERVICE, KEYRING_ENTRY) is not None:
        raise RuntimeError("Eintrag ließ sich nicht löschen")
    return True


def _keyring_op_save(payload):
    backend = _require_keyring_backend()
    backend.set_password(KEYRING_SERVICE, KEYRING_ENTRY, payload)
    try:
        if backend.get_password(KEYRING_SERVICE, KEYRING_ENTRY) != payload:
            raise RuntimeError("Kontrolllesen fehlgeschlagen")
    except Exception:
        # Nicht bestätigt (z.B. unvollständig gespeichert): nichts Halbes zurücklassen
        try:
            backend.delete_password(KEYRING_SERVICE, KEYRING_ENTRY)
        except Exception:
            pass
        raise
    return True


def _keyring_call(func, timeout, undo=None):
    """Führt einen Schlüsselbund-Aufruf mit Zeitlimit aus; liefert (erfolgreich, Ergebnis).

    Der Aufruf läuft in einem eigenen Daemon-Thread, weil er auf eine
    Entsperr-Abfrage warten kann. Nach Ablauf des Limits gilt er als
    fehlgeschlagen; kommt er später doch noch durch, macht `undo` seine Wirkung
    rückgängig. Solange ein solcher Aufruf hängt, wird der Schlüsselbund nicht
    erneut angesprochen (keine gestapelten Abfragen, keine weiteren Wartezeiten).
    """
    global _keyring_stuck
    with _keyring_lock:
        if _keyring_stuck is not None and _keyring_stuck.is_alive():
            return False, None
        _keyring_stuck = None
    state = {"done": False, "abandoned": False, "ok": False, "result": None}

    def runner():
        ok, result, problem = False, None, None
        try:
            result = func()
            ok = True
        except _NoKeyringBackend:
            problem = "kein Schlüsselbund-Dienst gefunden"
        except BaseException as e:
            problem = type(e).__name__
        with _keyring_lock:
            state.update(done=True, ok=ok, result=result)
            abandoned = state["abandoned"]
        if problem:
            _session_log(f"Schlüsselbund nicht nutzbar: {problem}")
        if abandoned and ok and undo is not None:
            try:
                undo()
            except Exception:
                pass

    try:
        thread = threading.Thread(target=runner, name="yplayer-keyring", daemon=True)
        thread.start()
        thread.join(timeout)
    except Exception as e:
        _session_log(f"Schlüsselbund nicht nutzbar: {type(e).__name__}")
        return False, None
    with _keyring_lock:
        if not state["done"]:
            state["abandoned"] = True
            _keyring_stuck = thread
            _session_log("Schlüsselbund antwortet nicht (gesperrt?); verwende die Sitzungsdatei.")
            return False, None
        return state["ok"], state["result"]


def _discard_keyring_entry(timeout, attempt=True):
    """Entfernt den Schlüsselbund-Eintrag; gelingt das nicht nachweislich, bleibt ein Marker zurück."""
    tombstone = _session_tombstone_file()
    if sys.platform == "win32" or not _keyring_installed():
        _remove_session_files(tombstone)
        return True
    if attempt and _keyring_call(_keyring_op_delete, timeout)[0]:
        _remove_session_files(tombstone)
        return True
    # Der Eintrag könnte noch existieren: als ungültig vormerken (siehe load_google_session)
    if not _write_private_bytes(tombstone, b""):
        _session_log("Ein veralteter Schlüsselbund-Eintrag konnte nicht als ungültig markiert werden.")
    return False


def _strong_session_save(kind, headers, timeout):
    """Speichert in der geschützten Ablage `kind`; True nur, wenn der Inhalt zurückgelesen werden konnte."""
    try:
        payload = json.dumps(headers, ensure_ascii=False)
    except (TypeError, ValueError):
        return False
    if kind == "dpapi":
        return _dpapi_save(payload)
    if kind == "keyring":
        ok, _ = _keyring_call(lambda: _keyring_op_save(payload), timeout, undo=_keyring_op_delete)
        if ok:
            _remove_session_files(_session_tombstone_file())
        return ok
    return False


def save_google_session(headers, timeout=KEYRING_UI_TIMEOUT):
    """Speichert die Google-Sitzung in der besten verfügbaren Ablage; True bei Erfolg.

    Reihenfolge: geschützte Ablage (DPAPI bzw. Schlüsselbund), sonst die 0600-Datei.
    Nach Erfolg existiert die Sitzung nur noch in dieser einen Ablage.
    """
    global _session_store_last
    if not _is_session_headers(headers):
        return False
    kind = _preferred_session_store()
    if kind != "file" and _strong_session_save(kind, headers, timeout):
        # Klartext-Altbestand und fremde Ablagen entfernen
        _remove_session_files(SESSION_FILE)
        if kind != "dpapi":
            _remove_session_files(_session_blob_file())
        _session_store_last = kind
        log.info("Google-Sitzung gespeichert (Ablage: %s)", kind)
        return True
    if kind != "file":
        log.warning("Geschützte Sitzungsablage %s nicht nutzbar; Rückfall auf die Sitzungsdatei", kind)
    if not save_json(SESSION_FILE, headers):
        log.error("Google-Sitzung konnte nicht gespeichert werden (Ablage: file)")
        return False
    _remove_session_files(_session_blob_file())
    # Ein älterer Schlüsselbund-Eintrag ist jetzt überholt. Hat der Schlüsselbund
    # eben erst versagt, wird er nicht noch einmal (mit Abfrage) bemüht.
    _discard_keyring_entry(timeout, attempt=(kind != "keyring"))
    _session_store_last = "file"
    log.info("Google-Sitzung gespeichert (Ablage: file)")
    return True


def load_google_session(timeout=KEYRING_UI_TIMEOUT):
    """Liefert die gespeicherten Sitzungs-Header oder None.

    Eine vorhandene Klartextdatei (Altbestand oder früherer Rückfall) wird dabei
    in die geschützte Ablage verschoben und erst nach bestätigtem Schreiben
    gelöscht. Ist die geschützte Ablage nicht erreichbar, bleibt alles, wie es ist.
    """
    global _session_store_last
    kind = _preferred_session_store()
    headers = load_json(SESSION_FILE, {}) if SESSION_FILE.exists() else None
    if _is_session_headers(headers):
        if kind == "file":
            _remove_session_files(_session_blob_file())
            _session_store_last = "file"
        elif _strong_session_save(kind, headers, timeout):
            _remove_session_files(SESSION_FILE)
            _session_store_last = kind
            log.info("Google-Sitzung aus der Sitzungsdatei in die Ablage %s verschoben", kind)
        else:
            _session_store_last = "file"
            log.warning("Google-Sitzung bleibt in der Sitzungsdatei (Ablage %s nicht nutzbar)", kind)
        log.debug("Google-Sitzung geladen (Ablage: %s)", _session_store_last)
        return headers

    payload = None
    if _session_tombstone_file().exists():
        # Abgemeldet, aber der Schlüsselbund-Eintrag ließ sich damals nicht löschen:
        # nicht mehr laden, nur das Löschen nachholen.
        _discard_keyring_entry(timeout)
    elif kind == "keyring":
        payload = _keyring_call(_keyring_op_load, timeout)[1]
    if kind == "dpapi":
        payload = _dpapi_load()
    headers = _decode_session(payload)
    if headers is None:
        log.debug("Keine gespeicherte Google-Sitzung gefunden (Ablage: %s)", kind)
        return None
    _session_store_last = kind
    log.debug("Google-Sitzung geladen (Ablage: %s)", kind)
    return headers


def clear_google_session_storage(timeout=KEYRING_UI_TIMEOUT):
    """Abmelden: entfernt die Sitzung aus allen Ablagen (Dateien samt Kopien, DPAPI-Datei, Schlüsselbund)."""
    global _session_store_last
    _session_store_last = None
    files_gone = _remove_session_files(SESSION_FILE, _session_blob_file())
    entry_gone = _discard_keyring_entry(timeout)
    log.info("Google-Sitzung entfernt (Dateien gelöscht: %s, Schlüsselbund bereinigt: %s)", files_gone, entry_gone)
    return files_gone and entry_gone


# -----------------------------------------------------------------------------
# Browser-Anmeldung: YouTube-Cookies aus dem Browserprofil (über yt-dlp)
#
# settings.json:
#   "google_browser"          "auto" (Standard) oder eine Kennung aus GOOGLE_BROWSERS
#   "google_browser_profile"  optional: Profilname oder Profilpfad (nur bei fester
#                             Browserwahl; so lassen sich auch Firefox-Ableger nutzen)
#   "google_browser_container" optional, nur Firefox/LibreWolf: Name eines Containers
#                             ("Arbeit"). Standard "none": nur die Anmeldung außerhalb
#                             aller Container - nie ein Gemisch mehrerer Konten.
#   "google_browser_last"     von YPlayer gepflegt: Browser der letzten Anmeldung
#
# "auto" probiert die Browser der Reihe nach und nimmt den ersten, in dem
# tatsächlich jemand bei YouTube angemeldet ist - nicht den ersten, der existiert.
# Es verlassen nur Cookies diese Funktionen, die ein Browser an
# https://music.youtube.com/ senden würde (Domain, Pfad, Secure-Präfixe, nicht
# partitioniert); der Rest des Cookie-Bestands wird sofort verworfen. Cookie-Werte
# werden nie protokolliert.
# -----------------------------------------------------------------------------
GOOGLE_BROWSERS = {
    "firefox": "Firefox",
    "librewolf": "LibreWolf",
    "chrome": "Chrome",
    "chromium": "Chromium",
    "edge": "Edge",
    "brave": "Brave",
    "vivaldi": "Vivaldi",
    "opera": "Opera",
    "whale": "Whale",
}
GOOGLE_BROWSER_AUTO = "auto"
GOOGLE_BROWSER_FIREFOX_BASED = frozenset({"firefox", "librewolf"})
GOOGLE_BROWSER_PROFILE_MAX_LEN = 1024
GOOGLE_BROWSER_NO_CONTAINER = "none"            # Firefox: nur Cookies außerhalb aller Container (Standard)
GOOGLE_BROWSER_CONTAINER_MAX_LEN = 64
YTM_COOKIE_HOST = "music.youtube.com"           # an diesen Host gehen die Cookies (siehe _cookie_matches_ytmusic)
GOOGLE_SESSION_COOKIE = "__Secure-3PAPISID"   # daraus leitet ytmusicapi den Authorization-Header ab
# Je Browser: yt-dlp kann auf den Schlüsselbund bzw. kwallet-query warten (kein eigenes Zeitlimit)
BROWSER_COOKIE_TIMEOUT = 30.0

# yt-dlp-Meldungen, die auf nicht entschlüsselbare Chromium-Cookies hinweisen
_COOKIE_DECRYPT_HINTS = (
    "could not be decrypted", "cannot decrypt", "failed to decrypt", "secretstorage not available",
    "kwallet-query", "failed to read from keyring", "no encrypted key", "could not find local state",
    "invalid key", "unknown cookie version",
)


class _BrowserCookieError(Exception):
    """Cookies eines Browsers nicht nutzbar; `code` benennt den Grund (ohne Inhalte)."""

    def __init__(self, code, detail=""):
        super().__init__(code)
        self.code = code
        self.detail = detail


class _CookieExtractLog:
    """Logger für yt-dlp: sammelt Hinweise zur Einordnung, gibt nichts aus."""

    _DATABASE_RE = re.compile(r'Extracting cookies from: "([^"\n]{1,4096})"')

    def __init__(self):
        self.notes = []
        self.database = None        # Pfad der Cookie-Datenbank, die yt-dlp gewählt hat

    def _note(self, message, *args, **kwargs):
        if len(self.notes) < 50:
            self.notes.append(str(message).lower())

    def debug(self, message, *args, **kwargs):
        if self.database is None and isinstance(message, str):
            match = self._DATABASE_RE.search(message[:8192])
            if match:
                self.database = match.group(1)

    info = warning = error = _note


def sanitize_google_browser(value):
    """Browser-Kennung aus den Einstellungen; alles Unbekannte wird zu "auto"."""
    if isinstance(value, str):
        value = value.strip().lower()
        if value in GOOGLE_BROWSERS:
            return value
    return GOOGLE_BROWSER_AUTO


def sanitize_google_browser_profile(value):
    """Profilname oder -pfad aus den Einstellungen; unbrauchbare Werte werden zu ""."""
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if len(value) > GOOGLE_BROWSER_PROFILE_MAX_LEN or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        return ""
    return value


def sanitize_google_browser_container(value):
    """Firefox-Container aus den Einstellungen (Name wie in Firefox); alles Unbrauchbare wird zu "none".

    "none" (Standard) liest nur Cookies, die zu keinem Container gehören - also die
    Anmeldung im normalen Fenster. Ein Name wählt genau diesen Container.
    """
    if not isinstance(value, str):
        return GOOGLE_BROWSER_NO_CONTAINER
    value = value.strip()
    if (not value or len(value) > GOOGLE_BROWSER_CONTAINER_MAX_LEN or not value.isprintable()
            or value.lower() == GOOGLE_BROWSER_NO_CONTAINER):
        return GOOGLE_BROWSER_NO_CONTAINER
    return value


def google_browser_container_setting():
    """Liest "google_browser_container" aus settings.json (optional, ohne Eintrag in der Oberfläche)."""
    try:
        settings = load_json(SETTINGS_FILE, {})
        value = settings.get("google_browser_container") if isinstance(settings, dict) else None
    except Exception:
        value = None
    return sanitize_google_browser_container(value)


def google_browser_label(browser):
    return GOOGLE_BROWSERS.get(browser, "Browser")


def google_browser_order(browser=GOOGLE_BROWSER_AUTO, preferred=""):
    """Reihenfolge, in der die Browser probiert werden.

    Feste Wahl: nur dieser Browser. "auto": zuerst der Browser der letzten
    erfolgreichen Anmeldung, dann Firefox (liest sich auch bei laufendem Browser
    und ohne Schlüsselbund), dann die Chromium-Familie - unter Windows Edge zuerst.
    """
    browser = sanitize_google_browser(browser)
    if browser != GOOGLE_BROWSER_AUTO:
        return [browser]
    if sys.platform == "win32":
        order = ["firefox", "librewolf", "edge", "chrome", "brave", "vivaldi", "opera", "chromium", "whale"]
    else:
        order = ["firefox", "librewolf", "chrome", "chromium", "brave", "edge", "vivaldi", "opera", "whale"]
    preferred = sanitize_google_browser(preferred)
    if preferred in order:
        order.remove(preferred)
        order.insert(0, preferred)
    return order


def _expand_profile_path(profile):
    try:
        return os.path.expandvars(os.path.expanduser(profile))
    except (ValueError, KeyError, OSError):
        # "~<name>" mit einem Namen, den die Benutzerdatenbank nicht einmal entgegennimmt
        # (einzelnes Surrogat -> UnicodeEncodeError, NUL): dann eben ohne Ersetzung
        return profile


def _is_profile_path(profile):
    return any(sep in profile for sep in (os.path.sep, os.path.altsep) if sep)


def _librewolf_roots():
    """Profilordner von LibreWolf (yt-dlp kennt den Browser nicht unter eigenem Namen)."""
    if sys.platform == "win32":
        return [os.path.expandvars(r"%APPDATA%\librewolf\Profiles")]
    return [os.path.expanduser(p) for p in (
        "~/.librewolf",
        "~/.var/app/io.gitlab.librewolf-community/.librewolf",
    )]


def _browser_profile_roots(browser):
    """Ordner, unter denen die Profile eines Browsers üblicherweise liegen (laut yt-dlp)."""
    roots = []
    try:
        if browser == "librewolf":
            roots = list(_librewolf_roots())
        elif browser in GOOGLE_BROWSER_FIREFOX_BASED:
            roots = list(_ytdlp_cookies._firefox_browser_dirs())
        else:
            roots = [_ytdlp_cookies._get_chromium_based_browser_settings(browser)["browser_dir"]]
    except Exception:
        roots = []
    return [root for root in roots if isinstance(root, str) and root]


def _is_unc_path(path):
    return path.startswith(("\\\\", "//"))


def _checked_profile_path(browser, profile):
    """Prüft einen eingestellten Profil-PFAD und liefert ihn aufgelöst; sonst _BrowserCookieError("profile").

    yt-dlp durchsucht bei Chromium-Browsern den ganzen Baum unter dem Pfad nach einer
    Datei "Cookies". Mit "/" oder "~" liefe das über die gesamte Platte - und der Thread
    dafür lässt sich nicht abbrechen. Zulässig ist deshalb nur ein vorhandener Ordner,
    der die Cookie-Datenbank direkt enthält oder unter einem bekannten Profilordner des
    Browsers liegt. Netzwerkpfade (UNC) sind ausgeschlossen: schon das Auflösen spräche
    einen fremden Server an.
    """
    path = _expand_profile_path(profile)
    if _is_unc_path(path) or _is_unc_path(profile):
        raise _BrowserCookieError("profile")
    try:
        real = os.path.realpath(path)
        if _is_unc_path(real) or not os.path.isdir(real):
            raise _BrowserCookieError("profile")
        databases: tuple[str, ...] = ("Cookies", os.path.join("Network", "Cookies"))
        if browser in GOOGLE_BROWSER_FIREFOX_BASED:
            databases = ("cookies.sqlite",)
        if any(os.path.isfile(os.path.join(real, name)) for name in databases):
            return real
        for root in _browser_profile_roots(browser):
            root = os.path.realpath(root)
            if real == root or real.startswith(root.rstrip("/\\") + os.sep):
                return real
    except (OSError, ValueError):
        pass
    raise _BrowserCookieError("profile")


# Privates Arbeitsverzeichnis für yt-dlp: Es kopiert die Cookie-Datenbank des Browsers
# (bei Chromium alle Websites, bei Firefox im Klartext), bevor es sie liest - sonst nach
# $TMPDIR. Dort bliebe die Kopie liegen, wenn der Lesevorgang am Schlüsselbund hängt
# und die App beendet wird. Hier liegt sie unter dem 0700-Datenverzeichnis, wird nach
# jedem Lesen, beim Zeitlimit und beim Beenden entfernt, und Reste eines abgestürzten
# Laufs räumt der nächste Start weg.
BROWSER_TMP_DIR = DATA_DIR / "browser-tmp"
BROWSER_TMP_MAX_AGE = 600.0             # ältere Reste gehören keinem laufenden Lesevorgang mehr
_cookie_tmp_local = threading.local()
_cookie_tmp_lock = threading.Lock()
_cookie_tmp_active: set[str] = set()
_cookie_tmp_state = {"shim": False, "atexit": False}
# Verlassene Lesevorgänge (Zeitlimit/Abbruch), die noch laufen: Browser-Kennung -> Thread
_cookie_abandoned: dict[str, threading.Thread] = {}


class _CookieTempfile:
    """Stellvertreter für das Modul `tempfile` innerhalb von yt_dlp.cookies.

    Reicht alles durch; nur TemporaryDirectory() legt sein Verzeichnis im privaten
    Ordner des aufrufenden Threads an. Das ist je Thread getrennt - anders als
    tempfile.tempdir oder TMPDIR, die für den ganzen Prozess gälten und nebenläufige
    Downloads träfen.
    """

    def __init__(self, real):
        self._real = real

    def __getattr__(self, name):
        return getattr(self._real, name)

    def TemporaryDirectory(self, *args, **kwargs):
        private = getattr(_cookie_tmp_local, "dir", None)
        if private and len(args) < 3 and kwargs.get("dir") is None:
            kwargs["dir"] = private
        return self._real.TemporaryDirectory(*args, **kwargs)


def _install_cookie_tempfile():
    """Hängt _CookieTempfile einmalig in yt_dlp.cookies ein; False, wenn yt-dlp anders gebaut ist."""
    with _cookie_tmp_lock:
        if not _cookie_tmp_state["shim"]:
            current = getattr(_ytdlp_cookies, "tempfile", None)
            if current is tempfile:
                _ytdlp_cookies.tempfile = _CookieTempfile(tempfile)     # type: ignore[attr-defined]
                _cookie_tmp_state["shim"] = True
            elif isinstance(current, _CookieTempfile):
                _cookie_tmp_state["shim"] = True
        return _cookie_tmp_state["shim"]


def _remove_tree(path):
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass


def sweep_browser_tmp(max_age=BROWSER_TMP_MAX_AGE):
    """Entfernt liegen gebliebene Arbeitsverzeichnisse früherer Läufe; liefert deren Anzahl."""
    removed = 0
    try:
        entries = list(BROWSER_TMP_DIR.iterdir())
    except OSError:
        return 0
    now = time.time()
    for entry in entries:
        try:
            with _cookie_tmp_lock:
                if str(entry) in _cookie_tmp_active:
                    continue
            if entry.is_symlink() or not entry.is_dir():
                entry.unlink()
            elif now - entry.lstat().st_mtime >= max_age:
                _remove_tree(entry)
            else:
                continue
            removed += 1
        except OSError:
            pass
    return removed


def _remove_active_browser_tmp():
    with _cookie_tmp_lock:
        active = list(_cookie_tmp_active)
    for path in active:
        _remove_tree(path)


def _create_browser_tmp():
    """Legt das private Arbeitsverzeichnis eines Lesevorgangs an (0700); None, wenn das nicht geht."""
    if not _install_cookie_tempfile():
        log.debug("Browser-Cookies: yt-dlp nutzt kein umlenkbares tempfile; Kopie entsteht im System-Temp")
        return None
    try:
        BROWSER_TMP_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        if BROWSER_TMP_DIR.is_symlink():
            raise OSError("browser-tmp ist ein Symlink")
        _restrict_permissions(BROWSER_TMP_DIR, 0o700)
        path = tempfile.mkdtemp(prefix="read-", dir=str(BROWSER_TMP_DIR))
    except OSError as e:
        log.debug("Browser-Cookies: kein privates Arbeitsverzeichnis: %s", log_exc(e))
        return None
    with _cookie_tmp_lock:
        _cookie_tmp_active.add(path)
        if not _cookie_tmp_state["atexit"]:
            _cookie_tmp_state["atexit"] = True
            atexit.register(_remove_active_browser_tmp)
    return path


def _discard_browser_tmp(path):
    if not path:
        return
    _remove_tree(path)
    if not os.path.lexists(path):
        with _cookie_tmp_lock:
            _cookie_tmp_active.discard(path)


def _extract_browser_jar(browser, profile, log, container=GOOGLE_BROWSER_NO_CONTAINER):
    """Ruft yt-dlp für einen Browser auf; liefert dessen (ungefilterten) Cookie-Bestand."""
    if profile and _is_profile_path(profile):
        profile = _checked_profile_path(browser, profile)
    elif profile in (".", ".."):
        raise _BrowserCookieError("profile")
    if browser == "librewolf":
        # Firefox-Ableger: gleiche Datenbank, anderer Ordner -> als Profilpfad übergeben
        if profile and _is_profile_path(profile):
            roots = [profile]
        else:
            roots = [os.path.join(root, profile) if profile else root for root in _librewolf_roots()]
        roots = [root for root in roots if os.path.isdir(root)]
        if not roots:
            raise FileNotFoundError("kein LibreWolf-Profil")
        return extract_cookies_from_browser("firefox", roots[0], log, container=container)
    if browser in GOOGLE_BROWSER_FIREFOX_BASED:
        # Ohne `container` mischt yt-dlp die Cookies aller Firefox-Container (letzte Zeile
        # gewinnt): privates Konto und Arbeitskonto ergäben eine zufällige Identität.
        return extract_cookies_from_browser(browser, profile or None, log, container=container)
    return extract_cookies_from_browser(browser, profile or None, log)


def _origin_attributes(value):
    """Zerlegt Firefox' originAttributes ("^userContextId=2&partitionKey=…") in ein dict."""
    if not isinstance(value, str):
        return {}
    return dict(urllib.parse.parse_qsl(value.lstrip("^"), keep_blank_values=True))


def _unpartitioned_cookie_keys(browser, database, tmpdir, container):
    """Liest, welche Cookies NICHT partitioniert sind: ("allow", Menge) | ("deny", Menge) | None.

    Partitionierte Cookies (CHIPS, Firefox' partitionKey) gehören zu einer Einbettung
    auf einer fremden Website und wären beim direkten Aufruf von music.youtube.com nie
    dabei. yt-dlp liest sie mit und unterscheidet sie nicht. Dafür wird die Datenbank
    ein zweites Mal geöffnet (als Kopie im privaten Arbeitsverzeichnis) und nur nach
    den Schlüsselspalten gefragt:
      Firefox   "allow": (Host, Name, Pfad) -> Werte aller unpartitionierten Zeilen
      Chromium  "deny":  (Host, Name, Pfad) aller partitionierten Zeilen (die Werte
                sind verschlüsselt und lassen sich nicht vergleichen)
    None: Datenbank unbekannt oder nicht lesbar - dann bleibt es bei yt-dlps Auswahl.
    """
    if not database or not tmpdir or not os.path.isfile(database):
        return None
    copy = os.path.join(tmpdir, "partition-check.sqlite")
    connection = None
    try:
        shutil.copyfile(database, copy)
        connection = sqlite3.connect(copy)
        cursor = connection.cursor()
        if browser in GOOGLE_BROWSER_FIREFOX_BASED:
            columns = {row[1] for row in cursor.execute("PRAGMA table_info(moz_cookies)")}
            if "originAttributes" not in columns:
                return None
            allowed: dict[tuple[Any, Any, Any], set[Any]] = {}
            for host, name, path, value, attributes in cursor.execute(
                    "SELECT host, name, path, value, originAttributes FROM moz_cookies"):
                attrs = _origin_attributes(attributes)
                if attrs.get("partitionKey"):
                    continue
                if bool(attrs.get("userContextId")) != (container != GOOGLE_BROWSER_NO_CONTAINER):
                    continue
                allowed.setdefault((host, name, path), set()).add(value)
            return "allow", allowed
        columns = {row[1] for row in cursor.execute("PRAGMA table_info(cookies)")}
        if "top_frame_site_key" not in columns:
            return None
        connection.text_factory = lambda raw: raw.decode("utf-8", "replace")
        return "deny", set(cursor.execute(
            "SELECT host_key, name, path FROM cookies WHERE top_frame_site_key IS NOT NULL AND top_frame_site_key != ''"))
    except Exception as e:
        log.debug("Browser-Cookies: Partitionierung nicht prüfbar (%s)", type(e).__name__)
        return None
    finally:
        if connection is not None:
            try:
                connection.close()
            except Exception:
                pass
        try:
            os.unlink(copy)
        except OSError:
            pass


def _cookie_matches_ytmusic(cookie):
    """Würde ein Browser dieses Cookie an https://music.youtube.com/ senden? (RFC 6265, Abschnitt 5.4)

    Domain: Ein Cookie mit führendem Punkt gilt für die Domain und ihre Subdomains,
    eines ohne nur für genau diesen Host ("studio.youtube.com" also nicht). Pfad: nur
    "/" passt auf jede Anfrage. Secure: Die Verbindung ist HTTPS, also dürfen auch
    Cookies ohne Secure mit - außer sie tragen ein __Secure-/__Host-Präfix, das ohne
    Secure-Attribut nur von einer unverschlüsselten Seite untergeschoben sein kann.
    """
    domain = getattr(cookie, "domain", None)
    if not isinstance(domain, str) or not domain:
        return False
    domain = domain.lower()
    host = YTM_COOKIE_HOST
    if domain.startswith("."):
        # Genau ein führender Punkt, keine leeren Abschnitte: "..youtube.com" ist keine Domain
        bare = domain[1:]
        if "" in bare.split(".") or not _is_youtube_domain(bare) or not (host == bare or host.endswith("." + bare)):
            return False
    elif domain != host:
        return False
    if (getattr(cookie, "path", None) or "/") != "/":
        return False
    name = cookie.name.lower() if isinstance(cookie.name, str) else ""
    if name.startswith(("__secure-", "__host-")) and not getattr(cookie, "secure", False):
        return False
    if name.startswith("__host-") and domain.startswith("."):
        return False
    return True


def _select_youtube_cookies(jar, browser="", database=None, tmpdir=None, container=GOOGLE_BROWSER_NO_CONTAINER):
    """Die Cookies eines Browser-Bestands, die an music.youtube.com gehen dürfen."""
    partition = _unpartitioned_cookie_keys(browser, database, tmpdir, container)
    selected = []
    for cookie in jar:
        if not _cookie_matches_ytmusic(cookie) or not _is_safe_cookie(cookie):
            continue
        if partition is not None:
            mode, keys = partition
            key = (cookie.domain, cookie.name, getattr(cookie, "path", None))
            if mode == "deny" and key in keys:
                continue
            if mode == "allow":
                values = keys.get(key, ())
                if cookie.value not in values:
                    # yt-dlp behält je (Host, Name, Pfad) die zuletzt gelesene Zeile - das kann die
                    # partitionierte gewesen sein. Gibt es genau einen unpartitionierten Wert, gilt der.
                    if len(values) != 1:
                        continue
                    cookie.value = next(iter(values))
        selected.append(cookie)
    return selected


def _classify_cookie_exception(exc):
    """Ordnet eine Ausnahme aus yt-dlp einem Fehlercode zu (siehe _BROWSER_FAILURE_TEXT)."""
    if isinstance(exc, _BrowserCookieError):
        return exc.code
    text = str(exc).lower()
    modules = {cls.__module__.split(".")[0] for cls in type(exc).__mro__}
    if isinstance(exc, FileNotFoundError):
        return "container" if "containers.json" in text else "not_found"
    if isinstance(exc, ValueError) and "could not find firefox container" in text:
        return "container"
    # yt-dlp meldet beides als DownloadError mit Verweis auf seine Issues #7271 bzw. #10927
    if "could not copy chrome cookie database" in text:
        return "locked"
    if "failed to decrypt with dpapi" in text:
        return "app_bound"
    if isinstance(exc, PermissionError):
        return "locked" if sys.platform == "win32" else "no_access"
    if "sqlite3" in modules:
        return "locked" if "locked" in text else "unreadable"
    if modules & {"secretstorage", "jeepney", "dbus"}:
        return "keyring"
    if isinstance(exc, ValueError) and ("unknown browser" in text or "unsupported" in text):
        return "unsupported"
    return "error"


def _abandoned_reader_blocks(browser):
    """Läuft noch ein verlassener Lesevorgang, der denselben Browser bzw. denselben Schlüsselbund belegt?"""
    with _cookie_tmp_lock:
        for other, thread in list(_cookie_abandoned.items()):
            if not thread.is_alive():
                del _cookie_abandoned[other]
            elif other == browser or (browser not in GOOGLE_BROWSER_FIREFOX_BASED
                                      and other not in GOOGLE_BROWSER_FIREFOX_BASED):
                return True
    return False


def _read_browser_cookies(browser, profile="", timeout=BROWSER_COOKIE_TIMEOUT, cancel=None,
                          container=GOOGLE_BROWSER_NO_CONTAINER):
    """YouTube-Cookies eines Browsers mit Zeitlimit lesen; sonst _BrowserCookieError.

    Der Aufruf läuft in einem eigenen Daemon-Thread, weil yt-dlp ohne eigenes
    Zeitlimit auf den Schlüsselbund bzw. kwallet-query warten kann. Gefiltert wird
    noch in diesem Thread: der übrige Cookie-Bestand des Browsers verlässt ihn nie.

    Ein Thread lässt sich nicht abbrechen. Nach Zeitlimit oder Abbruch wird sein
    Ergebnis verworfen und seine Kopie der Cookie-Datenbank sofort gelöscht; solange
    er noch lebt, wird für denselben Browser (und für alle Chromium-Browser, die am
    selben Schlüsselbund hingen) kein weiterer gestartet - sonst sammelten sich mit
    jedem Versuch wartende Threads an.
    """
    if _abandoned_reader_blocks(browser):
        raise _BrowserCookieError("busy")
    lock = threading.Lock()
    state: dict[str, Any] = {"done": False, "abandoned": False, "cookies": None, "error": None, "notes": (),
                             "tmpdir": None}

    def runner():
        log = _CookieExtractLog()
        cookies, error = None, None
        tmpdir = _create_browser_tmp()
        with lock:
            state["tmpdir"] = tmpdir
        _cookie_tmp_local.dir = tmpdir
        try:
            jar = _extract_browser_jar(browser, profile, log, container)
            cookies = _select_youtube_cookies(jar, browser, log.database, tmpdir, container)
        except BaseException as e:
            error = e
        finally:
            _cookie_tmp_local.dir = None
            _discard_browser_tmp(tmpdir)
        with lock:
            if not state["abandoned"]:
                state.update(done=True, cookies=cookies, error=error, notes=tuple(log.notes))

    thread = threading.Thread(target=runner, name=f"yplayer-cookies-{browser}", daemon=True)
    thread.start()
    deadline = time.monotonic() + max(0.0, timeout)
    while thread.is_alive():
        remaining = deadline - time.monotonic()
        if remaining <= 0 or (cancel is not None and cancel.is_set()):
            break
        thread.join(min(0.1, remaining))
    with lock:
        if not state["done"]:
            # Der Thread lässt sich nicht abbrechen: sein Ergebnis wird verworfen
            state["abandoned"] = True
            tmpdir = state["tmpdir"]
            cancelled = cancel is not None and cancel.is_set()
            with _cookie_tmp_lock:
                _cookie_abandoned[browser] = thread
            # Die Kopie der Cookie-Datenbank nicht liegen lassen, bis der Schlüsselbund antwortet
            # (unter Windows scheitert das an der offenen Datei; dann räumen der Thread selbst,
            # das Programmende oder der nächste Start auf).
            _discard_browser_tmp(tmpdir)
            raise _BrowserCookieError("cancelled" if cancelled else "timeout")
        cookies, error, notes = state["cookies"], state["error"], state["notes"]
    if error is not None:
        # Nur der Typ wird weitergegeben; der Meldungstext von yt-dlp bleibt intern
        raise _BrowserCookieError(_classify_cookie_exception(error), type(error).__name__)
    if not any(c.name == GOOGLE_SESSION_COOKIE for c in cookies):
        undecryptable = browser not in GOOGLE_BROWSER_FIREFOX_BASED and any(
            hint in note for note in notes for hint in _COOKIE_DECRYPT_HINTS)
        raise _BrowserCookieError("decrypt" if undecryptable else "not_logged_in")
    return cookies


_BROWSER_FAILURE_TEXT = {
    "not_found": "{b}: kein Profil gefunden. Ist {b} installiert und wurde schon einmal gestartet?",
    "not_logged_in": "{b}: nicht bei YouTube angemeldet. In {b} auf youtube.com anmelden und erneut versuchen.",
    "locked": "{b} sperrt seine Cookie-Datenbank, solange der Browser läuft. {b} muss vollständig "
              "geschlossen sein (auch Hintergrundprozesse im Infobereich); danach erneut versuchen.",
    "app_bound": "{b}: Die Cookies lassen sich nicht entschlüsseln. Aktuelle Chromium-Browser binden sie "
                 "unter Windows an den Browser selbst (App-Bound Encryption). Bitte in Firefox auf "
                 "youtube.com anmelden.",
    "decrypt": "{b}: Die Cookies konnten nicht entschlüsselt werden. Schlüsselbund bzw. KWallet "
               "entsperren und erneut versuchen - oder in Firefox auf youtube.com anmelden.",
    "keyring": "{b}: Der Schlüsselbund ist gesperrt oder nicht erreichbar. Schlüsselbund entsperren "
               "und erneut versuchen - oder in Firefox auf youtube.com anmelden.",
    "timeout": "{b} hat nicht innerhalb von {t} Sekunden geantwortet. Vermutlich wartet der "
               "Schlüsselbund bzw. KWallet auf eine Freigabe: entsperren und erneut versuchen.",
    "no_access": "{b}: kein Lesezugriff auf das Browserprofil.",
    "unreadable": "{b}: Die Cookie-Datenbank ist nicht lesbar. {b} schließen und erneut versuchen.",
    "unsupported": "{b} wird auf diesem System nicht unterstützt.",
    "busy": "{b}: Ein früherer Leseversuch wartet noch (vermutlich auf den Schlüsselbund bzw. KWallet). "
            "Die Abfrage dort beantworten oder YPlayer neu starten, dann erneut versuchen.",
    "profile": "{b}: Der eingestellte Profilpfad (google_browser_profile) ist kein Browserprofil. Er muss "
               "auf den Profilordner zeigen, der die Cookie-Datenbank enthält, oder ein Profilname sein.",
    "container": "{b}: Der eingestellte Firefox-Container (google_browser_container) wurde im Profil "
                 "nicht gefunden.",
    "cancelled": "Anmeldung abgebrochen.",
    "error": "{b}: Die Cookies konnten nicht gelesen werden{d}.",
}


def describe_browser_failure(browser, code, detail=""):
    """Deutsche Meldung mit Handlungsanweisung für einen Fehlercode (nie mit Cookie-Inhalten)."""
    template = _BROWSER_FAILURE_TEXT.get(code, _BROWSER_FAILURE_TEXT["error"])
    detail = f" ({detail})" if detail and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", detail) else ""
    return template.format(b=google_browser_label(browser), t=int(BROWSER_COOKIE_TIMEOUT), d=detail)


def _describe_auto_failure(failures):
    """Fasst zusammen, warum in "auto" kein Browser eine YouTube-Anmeldung geliefert hat."""
    lines = ["In keinem Browser wurde eine YouTube-Anmeldung gefunden."]
    specific = [(b, code, detail) for b, code, detail in failures if code not in ("not_found", "not_logged_in")]
    lines.extend(describe_browser_failure(*failure) for failure in specific[:3])
    signed_out = [google_browser_label(b) for b, code, _ in failures if code == "not_logged_in"]
    if signed_out:
        lines.append("Nicht bei YouTube angemeldet: " + ", ".join(signed_out) + ".")
    if not specific:
        lines.append("In Firefox oder einem anderen unterstützten Browser auf youtube.com anmelden "
                     "und erneut versuchen.")
    return "\n".join(lines)


def find_youtube_cookies(browser=GOOGLE_BROWSER_AUTO, profile="", preferred="", cancel=None, container=None):
    """Sucht eine YouTube-Anmeldung im Browser; liefert (Browser-Kennung, Cookies, Fehlertext)."""
    container = google_browser_container_setting() if container is None else sanitize_google_browser_container(container)
    browser = sanitize_google_browser(browser)
    auto = browser == GOOGLE_BROWSER_AUTO
    profile = "" if auto else sanitize_google_browser_profile(profile)
    failures = []
    keyring_stuck = False
    for candidate in google_browser_order(browser, preferred):
        if cancel is not None and cancel.is_set():
            return None, None, describe_browser_failure(candidate, "cancelled")
        if keyring_stuck and candidate not in GOOGLE_BROWSER_FIREFOX_BASED:
            continue    # die übrigen Chromium-Browser würden am selben Schlüsselbund hängen
        try:
            return candidate, _read_browser_cookies(candidate, profile, BROWSER_COOKIE_TIMEOUT, cancel, container), None
        except _BrowserCookieError as e:
            if e.code == "cancelled":
                return None, None, describe_browser_failure(candidate, "cancelled")
            keyring_stuck = keyring_stuck or e.code in ("timeout", "busy")
            failures.append((candidate, e.code, e.detail))
            # Nur Browser und Grund protokollieren, nie Inhalte
            _eprint(f"Google-Anmeldung: {candidate}: {e.code}")
    if auto:
        return None, None, _describe_auto_failure(failures)
    return None, None, describe_browser_failure(*failures[0])


def login_with_browser_cookies(browser=GOOGLE_BROWSER_AUTO, profile="", preferred="", cancel=None, container=None):
    """Meldet über Browser-Cookies an; liefert (YTMusic, Fehlertext, Browser-Kennung)."""
    try:
        used, yt_cookies, err = find_youtube_cookies(browser, profile, preferred, cancel, container)
        if not yt_cookies:
            log.warning("Google-Anmeldung: keine nutzbare YouTube-Sitzung im Browser gefunden")
            return None, err, ""

        cookie_str = "; ".join([f"{c.name}={c.value}" for c in yt_cookies])
        sapisid = _sapisid_or_none(cookie_str)
        if not sapisid:
            log.warning("Google-Anmeldung: kein Sitzungsschlüssel unter %d YouTube-Cookies", len(yt_cookies))
            return None, describe_browser_failure(used, "not_logged_in"), ""

        headers = initialize_headers()
        headers["cookie"] = cookie_str
        headers["authorization"] = get_authorization(f"{sapisid} {YTM_DOMAIN}")
        headers["x-goog-authuser"] = "0"

        headers_dict = dict(headers)
        # Erst prüfen, ob sich die Sitzung aufbauen lässt, dann speichern
        yt = YTMusic(headers_dict)
        # Läuft im Login-Worker: hier darf eine Entsperr-Abfrage des Schlüsselbunds warten
        if not save_google_session(headers_dict, timeout=KEYRING_WORKER_TIMEOUT):
            return None, "Google-Sitzung konnte nicht gespeichert werden.", ""
        log.info("Google-Anmeldung erfolgreich (%d YouTube-Cookies aus %s übernommen)", len(yt_cookies), used)
        return yt, None, used
    except Exception as e:
        log.warning("Google-Anmeldung fehlgeschlagen: %s", log_exc(e), exc_info=log.isEnabledFor(logging.DEBUG))
        return None, _short_error(e), ""


def build_ytmusic_from_cookies(browser=GOOGLE_BROWSER_AUTO, profile="", preferred=""):
    yt, err, _used = login_with_browser_cookies(browser, profile, preferred)
    return yt, err


def build_ytmusic_from_saved():
    try:
        headers = load_google_session()
        if not headers:
            return None
        # Ohne Cookie samt Sitzungsschlüssel ist die gespeicherte Sitzung wertlos
        cookie_str = headers.get("cookie")
        if not isinstance(cookie_str, str) or not cookie_str:
            return None
        sapisid = _sapisid_or_none(cookie_str)
        if not sapisid:
            log.warning("Gespeicherte Google-Sitzung enthält keinen Sitzungsschlüssel")
            return None
        headers["authorization"] = get_authorization(f"{sapisid} {YTM_DOMAIN}")
        yt = YTMusic(headers)
        log.info("Gespeicherte Google-Sitzung wiederhergestellt (Ablage: %s)", google_session_storage_kind())
        return yt
    except Exception as e:
        _eprint(f"Gespeicherte Google-Sitzung konnte nicht geladen werden: {log_exc(e)}")
        log.warning("Gespeicherte Google-Sitzung konnte nicht geladen werden: %s", log_exc(e))
    return None


# -----------------------------------------------------------------------------
# Audio-Cache & Download Engine
# -----------------------------------------------------------------------------

# YouTube-Video-IDs bestehen aus genau 11 Zeichen dieses Zeichensatzes.
TRACK_ID_RE = re.compile(r'[A-Za-z0-9_-]{11}')
# Grenzen für einen einzelnen Audio-Download: Livestreams / 24h-Radios würden sonst
# aufzeichnen, bis die Festplatte voll ist (auch unbemerkt über das Vorladen).
AUDIO_MAX_DURATION_SECONDS = 4 * 60 * 60
AUDIO_MAX_FILE_BYTES = 500 * 1024 * 1024
# Endungen unfertiger/temporärer yt-dlp-Dateien (z.B. <id>.webm.part, <id>.webm.ytdl)
TEMP_AUDIO_EXTENSIONS = {"part", "ytdl", "tmp", "temp"}
# Nur Dateien mit diesen Endungen gelten als abspielbare Cache-Einträge. YouTube liefert
# für "bestaudio/best" webm (Opus) oder m4a (AAC), im Rückfall mp4, historisch 3gp/flv;
# die übrigen sind gängige Audio-Container, falls ein Cache von Hand befüllt wurde.
# Bewusst nicht dabei: Wiedergabelisten und Manifeste (m3u8, mpd, ...), die FFmpeg auf
# beliebige weitere Dateien und Adressen verweisen könnten, und alles Nicht-Mediale.
AUDIO_CACHE_EXTENSIONS = frozenset({
    "webm", "m4a", "mp4", "opus", "ogg", "oga", "weba", "mka", "mkv", "mp3", "aac", "flac", "wav", "3gp", "flv",
})
# Obergrenze des Audio-Caches (0 = unbegrenzt); überschreibbar per Einstellung "audio_cache_max_mb"
AUDIO_CACHE_MAX_BYTES = 2 * 1024 * 1024 * 1024
# Scheitern so viele Titel in Folge am Laden (Netzwerk), fehlt vermutlich die Verbindung:
# dann wird nicht weiter durch die Warteschlange gesprungen, sondern gewartet und der
# aktuelle Titel erneut versucht (NETWORK_WAIT_DELAYS_MS).
MAX_CONSECUTIVE_FAILURES = 3
AUTO_SKIP_DELAY_MS = 1500
# Nicht abspielbare Titel (gelöscht, gesperrt, defekte Datei) werden übersprungen -
# höchstens so viele in Folge, danach hält die Wiedergabe mit einer klaren Meldung an.
MAX_UNPLAYABLE_IN_A_ROW = 20
# Wartezeiten vor einem erneuten Ladeversuch desselben Titels nach einem vorübergehenden Fehler
DOWNLOAD_RETRY_DELAYS_MS = (2000, 6000)
# Wartezeiten zwischen den Versuchen, wenn die Verbindung vermutlich fehlt (zusammen 5 Minuten)
NETWORK_WAIT_DELAYS_MS = (10000, 20000, 30000, 60000, 60000, 120000)
# Wächter: prüft im Sekundentakt, ob die Wiedergabe bzw. der Download vorankommt. Gezählt
# werden Takte statt Uhrzeit, damit ein Ruhezustand des Rechners nicht als Hänger zählt.
PLAYBACK_WATCHDOG_INTERVAL_MS = 1000
# So viele Takte ohne Bewegung der Position (obwohl gespielt werden soll) = Hänger
PLAYBACK_STALL_TICKS = 8
# So viele Takte ohne jeden Fortschritt eines Downloads = hängt (yt-dlp ist nicht abbrechbar,
# solange es im Netzwerk wartet; der Titel wird dann übersprungen)
DOWNLOAD_STALL_TICKS = 90
# Suchläufe enden kurz vor dem Titelende: ein Sprung genau auf die Dauer lässt den Player
# bei manchen Dateien (z.B. WAV) "spielend" stehen, ohne je ein Titelende zu melden.
SEEK_END_MARGIN_MS = 250
# Meldet der Player einen Fehler und spielt danach nicht weiter, wird nach dieser Frist eingegriffen
PLAYER_ERROR_GRACE_MS = 1000
# Letzte Sicherung beim Beenden: so lange nach dem Schließen des Fensters darf der Prozess
# höchstens noch leben (hängende Threads, Verklemmung im Multimedia-Backend).
EXIT_WATCHDOG_SECONDS = 10
_EXIT_WATCHDOG_FILES: list[Any] = []
# Rückgabewert, wenn der Prozess mit hängenden Threads sofort beendet werden muss, main() aber
# keinen verwertbaren eigenen Rückgabewert hat: nie 0, ein Notausstieg sieht nie wie ein Erfolg aus.
EXIT_CODE_EMERGENCY = 70
# Gehört der Prozess YPlayer selbst? Nur main() setzt das, und nur als echter Einstiegspunkt
# (_is_app_entry_point). Ohne diese Marke gibt es weder einen Beenden-Wächter noch ein hartes
# os._exit: wer YPlayer nur importiert (pytest, ein einbettendes Programm), dessen Prozess darf
# die Anwendung nie beenden.
_PROCESS_OWNER = {"owned": False}


def process_is_owned():
    """True nur, solange main() als echter Einstiegspunkt läuft."""
    return _PROCESS_OWNER["owned"] is True


def arm_exit_watchdog(seconds=EXIT_WATCHDOG_SECONDS):
    """Beendet den Prozess hart, falls er `seconds` nach dem Schließen noch läuft.

    faulthandler arbeitet ohne die GIL, greift also auch dann, wenn der UI-Thread sie in
    einer Verklemmung festhält. Die Aufrufstapel aller Threads landen im Protokoll.
    Der Wächter endet mit Status 1 (faulthandler), nie mit 0. Er wird nur scharf, wenn der
    Prozess YPlayer gehört - sonst liefert die Funktion False und tut nichts.
    """
    if not process_is_owned():
        return False
    stream: Any = None
    owns_stream = True
    try:
        stream = open(LOG_FILE, "a", encoding="utf-8")  # noqa: SIM115 - bleibt bis zum Prozessende offen
        _restrict_permissions(LOG_FILE, 0o600)
    except OSError:
        try:
            if sys.stderr is not None:
                sys.stderr.fileno()
                stream = sys.stderr
                owns_stream = False
        except (OSError, ValueError, AttributeError):
            stream = None
    if stream is None:
        try:
            stream = open(os.devnull, "w")  # noqa: SIM115
        except OSError:
            return False
    try:
        faulthandler.dump_traceback_later(seconds, exit=True, file=stream)
    except (OSError, ValueError, RuntimeError):
        if owns_stream:
            _close_quietly(stream)
        return False
    _EXIT_WATCHDOG_FILES.append((stream, owns_stream))
    return True


def _close_quietly(stream):
    try:
        stream.close()
    except (OSError, ValueError):
        pass


def disarm_exit_watchdog():
    """Nimmt den Beenden-Wächter zurück und schließt seine Dateien. Gefahrlos mehrfach aufrufbar."""
    try:
        faulthandler.cancel_dump_traceback_later()
    except (OSError, ValueError, RuntimeError):
        pass
    while _EXIT_WATCHDOG_FILES:
        stream, owns_stream = _EXIT_WATCHDOG_FILES.pop()
        if owns_stream:
            _close_quietly(stream)

# Titel-IDs, die gerade heruntergeladen werden (id -> Event, das beim Ende gesetzt wird)
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT_DOWNLOADS: dict[str, threading.Event] = {}
# Titel-ID -> Zähler, der bei jedem Lebenszeichen eines laufenden Downloads steigt
_DOWNLOAD_ACTIVITY: dict[str, int] = {}
# Threads, die beim Schließen noch liefen: Referenz halten, damit Qt sie nicht zerstört
_ORPHANED_THREADS: set[object] = set()


class DownloadCancelled(Exception):
    """Wird ausgelöst, wenn ein Download kooperativ abgebrochen wurde."""


class DownloadRejected(Exception):
    """Der Titel wird bewusst nicht geladen (Livestream, zu lang, zu groß)."""


def audio_reject_reason(info):
    """Grund (deutsch), warum ein Titel nicht geladen wird; None, wenn er in Ordnung ist."""
    if not isinstance(info, dict):
        return None
    live_status = info.get("live_status")
    if info.get("is_live") or live_status == "is_live":
        return "Livestreams können nicht abgespielt werden"
    if live_status == "is_upcoming":
        return "Dieser Stream hat noch nicht begonnen"
    duration = info.get("duration")
    if isinstance(duration, (int, float)) and not isinstance(duration, bool) \
            and duration > AUDIO_MAX_DURATION_SECONDS:
        return f"Titel ist zu lang (mehr als {AUDIO_MAX_DURATION_SECONDS // 3600} Stunden)"
    return None


def _remove_partial_audio(track_id):
    """Entfernt alle (unfertigen) Cache-Dateien eines Titels, z.B. "<id>.webm.part"."""
    if not is_valid_track_id(track_id):
        return
    try:
        leftovers = list(CACHE_AUDIO.glob(f"{track_id}.*"))
    except OSError:
        return
    for path in leftovers:
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass


def _remove_blocking_cache_entries(track_id):
    """Räumt Einträge "<id>.<ext>" weg, die keine gewöhnliche, abspielbare Datei sind.

    get_cached_audio_path ignoriert Symlinks, Ordner und fremde Endungen. yt-dlp hält
    einen solchen Eintrag aber womöglich für "bereits heruntergeladen" und lädt nichts:
    der Titel bliebe dauerhaft unabspielbar. Unfertige Downloads (".part") bleiben
    liegen, damit yt-dlp sie fortsetzen kann.
    """
    if not is_valid_track_id(track_id):
        return
    try:
        entries = list(CACHE_AUDIO.glob(f"{track_id}.*"))
    except OSError:
        return
    for path in entries:
        prefix, _, ext = path.name.rpartition(".")
        try:
            st = os.lstat(path)
            if stat.S_ISREG(st.st_mode):
                # Gewöhnliche Datei: nur fertige Dateien mit fremder Endung stören
                # (z.B. "<id>.unknown_video"); leere Dateien ebenfalls.
                finished = prefix == track_id and ext.lower() not in TEMP_AUDIO_EXTENSIONS
                if not finished or (ext.lower() in AUDIO_CACHE_EXTENSIONS and st.st_size > 0):
                    continue
                os.unlink(path)
            elif stat.S_ISDIR(st.st_mode):
                # Echter Ordner im eigenen Cache (rmtree folgt keinen Symlinks)
                shutil.rmtree(path)
            else:
                # Symlink, FIFO, ...: nur den Eintrag selbst entfernen, nie das Ziel
                os.unlink(path)
            log.warning("Störenden Cache-Eintrag entfernt: id=%s (.%s)", track_id, ext)
        except OSError as e:
            log.warning("Störender Cache-Eintrag nicht entfernbar: id=%s: %s", track_id, log_exc(e))


def is_valid_track_id(track_id):
    return isinstance(track_id, str) and TRACK_ID_RE.fullmatch(track_id) is not None


def is_download_in_flight(track_id):
    with _INFLIGHT_LOCK:
        return track_id in _INFLIGHT_DOWNLOADS


def _note_download_activity(track_id):
    with _INFLIGHT_LOCK:
        _DOWNLOAD_ACTIVITY[track_id] = _DOWNLOAD_ACTIVITY.get(track_id, 0) + 1


def download_activity(track_id):
    """Fortschrittszähler des laufenden Downloads eines Titels (None, wenn keiner läuft).

    Ändert sich der Wert über längere Zeit nicht, hängt der Download.
    """
    with _INFLIGHT_LOCK:
        return _DOWNLOAD_ACTIVITY.get(track_id)


def _exception_chain(exc):
    """Die Ausnahme samt ihrer Auslöser (auch der von yt-dlp verpackten)."""
    seen: list[BaseException] = []
    stack = [exc]
    while stack and len(seen) < 16:
        item = stack.pop()
        if not isinstance(item, BaseException) or any(item is s for s in seen):
            continue
        seen.append(item)
        stack.extend((item.__cause__, item.__context__, getattr(item, "cause", None)))
        # yt-dlp: DownloadError/ExtractorError tragen den Auslöser als exc_info-Tripel
        exc_info = getattr(item, "exc_info", None)
        if isinstance(exc_info, tuple) and len(exc_info) == 3:
            stack.append(exc_info[1])
    return seen


def is_transient_download_error(exc):
    """True, wenn ein erneuter Ladeversuch sinnvoll ist (Netzwerk, Zeitüberschreitung).

    Endgültig sind nur Fehler, die sicher am Titel selbst liegen: von uns abgelehnt
    (Livestream, zu lang/groß), ungültige ID, oder von yt-dlp als "erwartet" gemeldet
    (nicht verfügbar, privat, Altersbeschränkung) - sofern kein Netzwerkfehler dahinter
    steckt. Alles Unbekannte gilt als vorübergehend: ein Versuch mehr schadet nicht.
    """
    if isinstance(exc, (DownloadRejected, DownloadCancelled, ValueError)):
        return False
    chain = _exception_chain(exc)
    network_error = getattr(getattr(getattr(yt_dlp, "networking", None), "exceptions", None), "RequestError", None)
    network_types: tuple[type, ...] = (OSError, TimeoutError, EOFError)
    if isinstance(network_error, type):
        network_types += (network_error,)
    if any(isinstance(item, network_types) for item in chain):
        return True
    extractor_error = getattr(getattr(yt_dlp, "utils", None), "ExtractorError", None)
    if isinstance(extractor_error, type):
        if any(isinstance(item, extractor_error) and getattr(item, "expected", False) for item in chain):
            return False
    return True


def get_cached_audio_path(track_id, min_size=1):
    # Jede nicht leere, fertige Datei zählt: yt-dlp benennt erst nach vollständigem
    # Download von ".part" um, und unfertige Dateien filtert die Namensprüfung unten aus.
    # (Sonst würde ein sehr kurzer Titel bei jedem Abspielen erneut heruntergeladen.)
    if not is_valid_track_id(track_id):
        return None
    try:
        matches = sorted(CACHE_AUDIO.glob(f"{track_id}.*"))
    except OSError:
        return None
    for m in matches:
        # Nur fertige Dateien "<id>.<ext>" akzeptieren. Unfertige Downloads heißen
        # "<id>.<ext>.part" / ".ytdl" / ".part-Frag1" und dürfen nie abgespielt werden.
        prefix, _, ext = m.name.rpartition(".")
        if prefix != track_id or ext.lower() not in AUDIO_CACHE_EXTENSIONS:
            continue
        try:
            # lstat: ein Symlink zählt nie, auch nicht auf eine echte Audiodatei - der
            # Pfad geht an FFmpeg und bekommt per os.utime einen neuen Zeitstempel.
            st = os.lstat(m)
            if stat.S_ISREG(st.st_mode) and st.st_size >= min_size:
                return str(m)
        except OSError:
            continue
    return None


def _yt_dlp_version():
    return getattr(getattr(yt_dlp, "version", None), "__version__", None) or "unbekannt"


def _log_download_result(track_id, path, started):
    """Protokolliert das Ende eines Downloads (Größe und Dauer, nie Titel)."""
    try:
        elapsed = time.monotonic() - started
        if path:
            log.info("Download fertig: id=%s, %d kB in %.1f s (%s)", track_id,
                     os.path.getsize(path) // 1024, elapsed, os.path.splitext(path)[1].lstrip(".") or "?")
        else:
            log.warning("Download ohne Ergebnis: id=%s nach %.1f s (keine Datei im Cache)", track_id, elapsed)
    except Exception:
        pass


def download_audio_to_cache(track_id, is_cancelled=None, wait_for_inflight=True):
    """Lädt einen Titel in den Audio-Cache und gibt den Dateipfad zurück (oder None).

    Pro Titel-ID läuft immer nur ein Download gleichzeitig. Läuft bereits einer,
    wird auf dessen Ende gewartet (wait_for_inflight=True) oder sofort None
    zurückgegeben (wait_for_inflight=False).
    """
    if not is_valid_track_id(track_id):
        raise ValueError("Ungültige Titel-ID")

    def cancelled():
        return bool(is_cancelled and is_cancelled())

    while True:
        cached = get_cached_audio_path(track_id)
        if cached:
            return cached
        if cancelled():
            raise DownloadCancelled()
        with _INFLIGHT_LOCK:
            other = _INFLIGHT_DOWNLOADS.get(track_id)
            if other is None:
                done_event = threading.Event()
                _INFLIGHT_DOWNLOADS[track_id] = done_event
                break
        if not wait_for_inflight:
            return None
        # Ein anderer Worker lädt denselben Titel: warten, danach Cache erneut prüfen
        while not other.wait(0.1):
            if cancelled():
                raise DownloadCancelled()

    started = time.monotonic()
    try:
        cached = get_cached_audio_path(track_id)
        if cached:
            return cached

        log.info("Download gestartet: id=%s (yt-dlp %s)", track_id, _yt_dlp_version())
        _note_download_activity(track_id)
        _remove_blocking_cache_entries(track_id)
        too_large = f"Titel ist zu groß (mehr als {AUDIO_MAX_FILE_BYTES // (1024 * 1024)} MB)"
        rejected = []

        def progress_hook(status):
            _note_download_activity(track_id)
            if cancelled():
                raise DownloadCancelled()
            # "max_filesize" greift nur, wenn der Server die Größe vorab nennt (nicht bei
            # HLS/Fragmenten) -> zusätzlich die tatsächlich geladenen Bytes begrenzen.
            if isinstance(status, dict):
                for key in ("downloaded_bytes", "total_bytes"):
                    value = status.get(key)
                    if isinstance(value, (int, float)) and value > AUDIO_MAX_FILE_BYTES:
                        raise DownloadRejected(too_large)

        def match_filter(info, *, incomplete=False):
            # Rückgabe eines Textes = yt-dlp überspringt den Titel (ohne Ausnahme)
            reason = audio_reject_reason(info)
            if reason:
                rejected.append(reason)
            return reason

        ydl_opts = {
            # "/best" bleibt als Rückfall für die seltenen Einträge ohne reine Audiospur;
            # die Größe ist in jedem Fall durch AUDIO_MAX_FILE_BYTES gedeckelt.
            "format": "bestaudio/best",
            "allowed_extractors": list(YTDLP_EXTRACTORS_VIDEO),
            **ytdlp_helper_options(),
            "match_filter": match_filter,
            "max_filesize": AUDIO_MAX_FILE_BYTES,
            "outtmpl": str(CACHE_AUDIO / f"{track_id}.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": 15,
            "retries": 3,
            "fragment_retries": 3,
            "progress_hooks": [progress_hook],
        }
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                if cancelled():
                    raise DownloadCancelled()
                ydl.download([f"https://www.youtube.com/watch?v={track_id}"])
        except DownloadRejected:
            # Zu groß: die angefangene Datei darf nicht liegen bleiben
            _remove_partial_audio(track_id)
            raise
        # Ein vom Filter abgelehnter Titel löst in yt-dlp keine Ausnahme aus:
        # download() kehrt normal zurück und es existiert schlicht keine Datei.
        if rejected:
            _remove_partial_audio(track_id)
            raise DownloadRejected(rejected[0])
        # yt-dlp benennt erst nach vollständigem Download von ".part" um,
        # daher gilt hier auch eine sehr kleine Datei als vollständig.
        path = get_cached_audio_path(track_id, min_size=1)
        if path:
            # yt-dlp legt Dateien mit der umask des Prozesses an (meist 0644)
            _restrict_permissions(path, 0o600)
            try:
                if os.path.getsize(path) > AUDIO_MAX_FILE_BYTES:
                    _remove_partial_audio(track_id)
                    raise DownloadRejected(too_large)
            except OSError:
                pass
        _log_download_result(track_id, path, started)
        return path
    except DownloadCancelled:
        log.debug("Download abgebrochen: id=%s", track_id)
        raise
    except DownloadRejected as e:
        log.info("Download abgelehnt: id=%s: %s", track_id, e)
        raise
    except Exception as e:
        log.warning("Download fehlgeschlagen: id=%s nach %.1f s (yt-dlp %s): %s", track_id,
                    time.monotonic() - started, _yt_dlp_version(), log_exc(e),
                    exc_info=log.isEnabledFor(logging.DEBUG))
        raise
    finally:
        with _INFLIGHT_LOCK:
            _INFLIGHT_DOWNLOADS.pop(track_id, None)
            _DOWNLOAD_ACTIVITY.pop(track_id, None)
        done_event.set()


def _prune_cache_dir(directory, max_bytes, is_protected=None):
    """Löscht die ältesten Dateien (mtime) eines Cache-Ordners, bis max_bytes eingehalten ist."""
    if not max_bytes or max_bytes <= 0:
        return []
    entries = []
    total = 0
    try:
        candidates = list(directory.iterdir())
    except OSError:
        return []
    for path in candidates:
        try:
            if not path.is_file():
                continue
            st = path.stat()
        except OSError:
            continue
        total += st.st_size
        entries.append((st.st_mtime, st.st_size, path))

    removed = []
    for _mtime, size, path in sorted(entries, key=lambda e: e[0]):
        if total <= max_bytes:
            break
        if is_protected is not None and is_protected(path):
            continue
        try:
            path.unlink()
        except OSError:
            continue
        total -= size
        removed.append(str(path))
    return removed


def prune_audio_cache(max_bytes=None, protected_ids=(), current_protected_ids=None):
    """Löscht die am längsten nicht gespielten Cache-Dateien, bis das Limit eingehalten ist.

    `current_protected_ids` (aufrufbar) liefert die geschützten IDs zum Zeitpunkt des
    Löschens: der Nutzer kann inzwischen zu einem anderen Titel gesprungen sein.
    """
    if max_bytes is None:
        max_bytes = AUDIO_CACHE_MAX_BYTES
    protected = {p for p in protected_ids if p}

    def is_protected(path):
        owner_id = path.name.split(".", 1)[0]
        # Niemals den laufenden Titel oder gerade ladende Dateien löschen
        if owner_id in protected or is_download_in_flight(owner_id):
            return True
        if current_protected_ids is not None:
            try:
                return owner_id in current_protected_ids()
            except Exception:
                return True     # im Zweifel behalten
        return False

    removed = _prune_cache_dir(CACHE_AUDIO, max_bytes, is_protected)
    if removed:
        log.info("Audio-Cache bereinigt: %d Dateien entfernt (Limit %d MB)", len(removed), max_bytes // (1024 * 1024))
    return removed


def prune_thumb_cache(max_bytes=None):
    """Begrenzt den Thumbnail-Cache; Profilbilder (Google/Discord) bleiben erhalten."""
    if max_bytes is None:
        max_bytes = THUMB_CACHE_MAX_BYTES
    removed = _prune_cache_dir(
        CACHE_THUMBS, max_bytes,
        lambda path: path.name.startswith(("google_avatar_", "discord_avatar_")),
    )
    if removed:
        log.info("Thumbnail-Cache bereinigt: %d Dateien entfernt (Limit %d MB)", len(removed), max_bytes // (1024 * 1024))
    return removed


class AudioDownloadWorker(QThread):
    ready = pyqtSignal(dict, str)
    error = pyqtSignal(str)

    def __init__(self, track):
        super().__init__()
        self.track = track
        self._cancel_event = threading.Event()
        # Gilt für das zuletzt gesendete "error": lohnt ein erneuter Versuch?
        self.error_transient = False

    def cancel(self):
        """Bittet den Download, sich bei nächster Gelegenheit selbst zu beenden."""
        self._cancel_event.set()

    def is_cancelled(self):
        return self._cancel_event.is_set()

    def run(self):
        track_id = self.track.get("id")
        if not is_valid_track_id(track_id):
            self.error.emit("Ungültige Titel-ID")
            return

        try:
            path = download_audio_to_cache(track_id, self.is_cancelled)
        except DownloadCancelled:
            return
        except Exception as e:
            if not self.is_cancelled():
                self.error_transient = is_transient_download_error(e)
                self.error.emit(str(e))
            return

        if self.is_cancelled():
            return
        if path:
            self.ready.emit(self.track, path)
        else:
            self.error.emit("Audio konnte nicht heruntergeladen werden")


class PrefetchWorker(QRunnable):
    def __init__(self, track_id, is_cancelled=None):
        super().__init__()
        self.track_id = track_id
        self.is_cancelled = is_cancelled

    def run(self):
        try:
            # Läuft für den Titel schon ein Download, ist nichts weiter zu tun
            download_audio_to_cache(self.track_id, self.is_cancelled, wait_for_inflight=False)
        except Exception as e:
            # Ursache steht bereits im Protokoll (download_audio_to_cache)
            log.debug("Vorladen beendet: id=%s: %s", log_id(self.track_id), type(e).__name__)


class CachePruneWorker(QRunnable):
    def __init__(self, max_bytes=None, protected_ids=(), current_protected_ids=None):
        super().__init__()
        self.max_bytes = max_bytes
        self.protected_ids = tuple(protected_ids)
        self.current_protected_ids = current_protected_ids

    def run(self):
        try:
            prune_audio_cache(self.max_bytes, self.protected_ids, self.current_protected_ids)
        except Exception as e:
            log.warning("Bereinigung des Audio-Caches fehlgeschlagen: %s", log_exc(e))


class ThumbCachePruneWorker(QRunnable):
    def run(self):
        try:
            prune_thumb_cache()
        except Exception as e:
            log.warning("Bereinigung des Thumbnail-Caches fehlgeschlagen: %s", log_exc(e))


# -----------------------------------------------------------------------------
# Weitere Asynchrone Worker
# -----------------------------------------------------------------------------
# Obergrenzen & Zeitlimits der Worker
SEARCH_MAX_RESULTS = 50                 # Obergrenze für ytsearchN
SEARCH_SOCKET_TIMEOUT = 15              # Sekunden pro Netzwerkzugriff von yt-dlp
LIBRARY_TRACK_LIMIT = 5000              # Playlists / Lieblingslieder (vorher still bei 200 abgeschnitten)
LIBRARY_COLLECTION_LIMIT = 1000         # Playlists bzw. Alben der Bibliothek (Abruf und Anzeige)
IMAGE_MAX_BYTES = 5 * 1024 * 1024       # Thumbnails & Avatare: maximal 5 MB
IMAGE_MAX_DIMENSION = 4096              # Größte akzeptierte Kantenlänge (maxres-Thumbnail: 1280x720)
IMAGE_ALLOC_LIMIT_MB = 128              # Obergrenze je dekodiertem Bild (4096x4096 RGBA = 64 MB)
IMAGE_FORMATS = frozenset({"jpeg", "jpg", "png", "webp", "gif"})   # ausdrücklich kein SVG
IMAGE_FETCH_DEADLINE = 15.0             # Sekunden für den gesamten Abruf eines Bildes
IMAGE_READ_CHUNK = 64 * 1024
IMAGE_MAX_REDIRECTS = 3
# Bilder werden nur von diesen Hosts (exakt oder als Subdomain) und nur über https geladen
IMAGE_HOST_SUFFIXES = ("ytimg.com", "ggpht.com", "googleusercontent.com", "youtube.com", "gstatic.com")
# Nur für das Discord-Profilbild (download_discord_avatar); bewusst nicht in der Liste oben,
# damit Suchergebnisse & Co. die App nicht zu Discords CDN schicken können.
DISCORD_AVATAR_HOSTS = ("cdn.discordapp.com",)
THUMB_CACHE_MAX_BYTES = 200 * 1024 * 1024   # Obergrenze des Thumbnail-Caches auf der Platte
THUMB_PRUNE_INTERVAL = 600              # Sekunden zwischen zwei Bereinigungen des Thumbnail-Caches
THUMB_PRUNE_TARGET = 0.8                # beim Überschreiten wird auf diesen Anteil der Obergrenze gekürzt
THUMB_WINDOW_SECONDS = 600              # Zeitfenster der Download-Begrenzung
THUMB_WINDOW_MAX_BYTES = THUMB_CACHE_MAX_BYTES          # so viel Bilddaten je Zeitfenster ...
THUMB_SESSION_MAX_BYTES = 5 * THUMB_CACHE_MAX_BYTES     # ... und so viel je Programmlauf
THUMB_KINDS = ("track", "playlist", "album")
ERROR_MAX_LEN = 200

_YOUTUBE_HOSTS = {"youtube.com", "music.youtube.com", "youtube-nocookie.com", "youtu.be"}
# Ein einziger Prüfausdruck für Video-IDs (Alias, damit die Prüfungen nicht auseinanderlaufen)
_VIDEO_ID_RE = TRACK_ID_RE

# Die YTMusic-Instanz (und ihre requests.Session) wird von mehreren Worker-Threads
# gleichzeitig benutzt. requests.Session ist nicht garantiert thread-sicher, daher
# laufen alle API-Aufrufe nacheinander über diese Sperre.
_YT_API_LOCK = threading.RLock()

# Laufende Worker werden hier referenziert, damit ein noch laufender QThread nicht
# vom Garbage Collector zerstört wird, wenn das Fenster sein Attribut überschreibt
# ("QThread: Destroyed while thread is still running" -> Absturz).
_ACTIVE_WORKERS: set[QThread] = set()


_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_ERROR_PREFIX_RE = re.compile(r"^(?:ERROR:\s*)+")


def _short_error(error, limit=ERROR_MAX_LEN):
    """Kurze, einzeilige Fehlermeldung für die Anzeige in einem Label.

    Nimmt eine Ausnahme oder einen Text (z. B. eine Meldung von yt-dlp) und liefert
    die erste aussagekräftige Zeile: ohne Farbcodes und Steuerzeichen, ohne das
    vorangestellte "ERROR:" und auf `limit` Zeichen gekürzt. Bleibt nichts übrig,
    steht dort der Name der Ausnahme bzw. "Unbekannter Fehler".
    """
    text = ""
    try:
        raw = str(error)[:LOG_EXC_INPUT_MAX_LEN]
    except Exception:
        raw = ""
    for line in _ANSI_ESCAPE_RE.sub("", raw).splitlines():
        line = _ERROR_PREFIX_RE.sub("", _CONTROL_CHARS_RE.sub(" ", line).strip()).strip()
        if line:
            # Wie im Protokoll: vor der ersten eingebetteten Datenstruktur enden. ytmusicapi hängt
            # an seine Fehlertexte ganze Server-Antworten an (Titel, Kontoname).
            # Besteht die Zeile nur aus Daten, nennt die Anzeige unten den Typ der Ausnahme.
            text = _log_excerpt(line, limit=len(line) + 2)
            break
    if not text:
        text = type(error).__name__ if isinstance(error, BaseException) else "Unbekannter Fehler"
    limit = max(1, int(limit))
    if len(text) > limit:
        text = text[:limit - 1] + "…"
    return text


# Grenzen für Track-Metadaten. Titel, Interpreten & Co. stammen von YouTube bzw. aus
# JSON-Dateien im Datenverzeichnis und landen in Labels, in der Warteschlange, bei
# Discord und wieder in den JSON-Dateien - also nie unbegrenzt und nie mit Steuerzeichen.
TRACK_TEXT_MAX = 300                    # Titel und Interpret
TRACK_SHORT_TEXT_MAX = 32               # Laufzeit-Text, Jahr, Titelanzahl
TRACK_URL_MAX = 1024                    # Thumbnail-Adresse
TRACK_MAX_SECONDS = 100 * 3600 - 1      # 99:59:59 - längere Angaben sind Unsinn
ACCOUNT_TEXT_MAX = 100                  # Kontoname / Handle des Google-Kontos
FAVORITES_MAX = 2000                    # Favoriten (Datei und Liste)
HISTORY_MAX = 100                       # Hörverlauf

# Steuerzeichen (C0, DEL, C1), Zeilen-/Absatztrenner und einzelne Surrogate (die sich
# nicht als UTF-8 speichern lassen) werden zu einem Leerzeichen.
_TEXT_CONTROL_RE = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029\ud800-\udfff]+")
# Bidi-Einbettungen, -Überschreibungen und -Isolate (U+202A-202E, U+2066-2069) können die
# Anzeige umkehren ("exe.gpj" statt "jpg.exe") und werden entfernt. Die harmlosen
# Richtungsmarken (LRM/RLM/ALM) und Joiner bleiben: echte Titel brauchen sie.
_TEXT_BIDI_RE = re.compile("[\u202a-\u202e\u2066-\u2069]")
_DURATION_TEXT_RE = re.compile(r"[0-9]{1,3}(?::[0-9]{2}){1,2}")


def clean_text(value, limit=TRACK_TEXT_MAX, default=""):
    """Einzeiliger Anzeigetext aus Fremddaten: ohne Steuerzeichen, begrenzt, sonst `default`.

    Zahlen werden zu Text, alles andere (None, Listen, Dicts, bool) ergibt `default`.
    Gültiges Unicode (Umlaute, CJK, Emoji) bleibt unverändert.
    """
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str):
        return default
    limit = max(1, int(limit))
    # Erst grob kürzen: die Arbeit hängt dann nicht mehr von der Eingabelänge ab
    text = _TEXT_CONTROL_RE.sub(" ", value[:limit * 4 + 64])
    text = _TEXT_BIDI_RE.sub("", text).strip()
    if len(text) > limit:
        text = text[:limit - 1].rstrip() + "…"
    return text or default


def normalize_track(entry):
    """Bringt einen Titel in das eine Format, das UI, Warteschlange und Dateien benutzen.

    Jede Quelle von Titeln läuft hier durch: Suchergebnisse (yt-dlp), die Bibliothek
    (ytmusicapi) und favorites.json / history.json. Das Ergebnis enthält nur die
    bekannten Schlüssel mit geprüften Typen und begrenzten Längen; ohne gültige
    Video-ID gibt es keinen Titel (None).
    """
    if not isinstance(entry, dict):
        return None
    track_id = entry.get("id")
    if not is_valid_track_id(track_id):
        return None
    seconds = _as_seconds(entry.get("duration_sec"))
    duration = entry.get("duration")
    if isinstance(duration, (int, float)) and not isinstance(duration, bool):
        # Ohne brauchbare eigene Zahl gilt duration_sec - wie beim Text unten; sonst ergäbe ein
        # zweiter Durchlauf (Datei laden, speichern, laden) einen anderen Wert als der erste.
        duration = format_duration(_as_seconds(duration) or seconds)
    else:
        duration = clean_text(duration, TRACK_SHORT_TEXT_MAX)
        if not _DURATION_TEXT_RE.fullmatch(duration):
            duration = format_duration(seconds)
    thumbnail = entry.get("thumbnail")
    if not isinstance(thumbnail, str) or len(thumbnail) > TRACK_URL_MAX:
        thumbnail = ""
    track = {
        "id": track_id,
        "title": clean_text(entry.get("title"), TRACK_TEXT_MAX, "Unbekannter Titel"),
        "uploader": clean_text(entry.get("uploader"), TRACK_TEXT_MAX, "Unbekannter Interpret"),
        "duration": duration,
        "thumbnail": _normalize_image_url(thumbnail),
    }
    if "duration_sec" in entry:
        track["duration_sec"] = seconds
    return track


def normalize_tracks(data, dedupe=True, limit=None):
    """Liste bereinigter Titel (siehe normalize_track); höchstens `limit` Einträge."""
    result: list[dict] = []
    if not isinstance(data, (list, tuple)):
        return result
    seen = set()
    for entry in data:
        if limit is not None and len(result) >= limit:
            break
        track = normalize_track(entry)
        if track is None:
            continue
        if dedupe:
            if track["id"] in seen:
                continue
            seen.add(track["id"])
        result.append(track)
    return result


# -----------------------------------------------------------------------------
# Meldungsdialoge
#
# Alle Dialoge laufen über message_information / message_warning / message_question.
# QMessageBox deutet seinen Text von sich aus als HTML, sobald er danach aussieht
# (Qt.TextFormat.AutoText) - samt anklickbarer Links und nachgeladener Bilder. Texte
# enthalten aber Fehlermeldungen fremder Bibliotheken und Server. Deshalb: immer
# reiner Text, keine Steuerzeichen, begrenzte Länge. Die statischen Funktionen
# QMessageBox.information/warning/question/critical werden nirgends direkt benutzt.
# -----------------------------------------------------------------------------
DIALOG_TEXT_MAX = 2000
DIALOG_LINE_MAX = 500


def dialog_text(text, limit=DIALOG_TEXT_MAX):
    """Mehrzeiliger Dialogtext: Zeilenumbrüche bleiben, alles andere wie bei clean_text."""
    raw = str(text if text is not None else "")[:limit * 4]
    lines = [clean_text(line, DIALOG_LINE_MAX) for line in raw.replace("\r\n", "\n").split("\n")]
    result = "\n".join(lines).strip("\n")
    if len(result) > limit:
        result = result[:limit - 1] + "…"
    return result


def _build_message_box(icon, parent, title, text, buttons, default):
    box = QMessageBox(parent)
    box.setIcon(icon)
    box.setWindowTitle(clean_text(title, 100))
    # Reihenfolge ist wichtig: erst das Format festlegen, dann den Text setzen
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(dialog_text(text))
    box.setStandardButtons(buttons)
    if default != QMessageBox.StandardButton.NoButton:
        box.setDefaultButton(default)
    return box


def _message_box(icon, parent, title, text, buttons=QMessageBox.StandardButton.Ok,
                 default=QMessageBox.StandardButton.NoButton):
    """Zeigt einen modalen Dialog mit reinem Text und liefert die gewählte Schaltfläche.

    Gehört der Dialog zu einem Fenster, das gerade geschlossen wird, erscheint er nicht mehr
    (Rückgabe: die Vorgabe `default`): ein modaler Dialog nach dem Schließen hielte den Prozess
    am Leben, ohne dass ihn jemand sieht.
    """
    if parent is not None and getattr(parent, "_closing", False) is True:
        log.debug("Dialog entfällt, das Fenster wird geschlossen")
        return QMessageBox.StandardButton(default)
    box = _build_message_box(icon, parent, title, text, buttons, default)
    try:
        return QMessageBox.StandardButton(box.exec())
    finally:
        box.deleteLater()


def message_information(parent, title, text):
    return _message_box(QMessageBox.Icon.Information, parent, title, text)


def message_warning(parent, title, text):
    return _message_box(QMessageBox.Icon.Warning, parent, title, text)


def message_question(parent, title, text,
                     buttons=QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                     default=QMessageBox.StandardButton.No):
    return _message_box(QMessageBox.Icon.Question, parent, title, text, buttons, default)


def _text(value, default=""):
    """Gibt value als nicht-leeren String zurück, sonst default."""
    if isinstance(value, str) and value.strip():
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return default


def _as_seconds(value):
    """Ganze Sekunden zwischen 0 und TRACK_MAX_SECONDS; alles Unbrauchbare (None, NaN, Inf, bool) ergibt 0."""
    if isinstance(value, bool):
        return 0
    try:
        seconds = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return min(seconds, TRACK_MAX_SECONDS) if seconds > 0 else 0


def _clean_dict_list(value):
    """Liefert nur die dict-Einträge einer Liste (None / falsche Typen -> [])."""
    if not isinstance(value, (list, tuple)):
        return []
    return [dict(v) for v in value if isinstance(v, dict)]


def _clean_artists(value):
    artists = []
    for artist in _clean_dict_list(value):
        name = clean_text(artist.get("name"))
        if not name:
            continue
        artist["name"] = name
        artists.append(artist)
    return artists


def _clean_thumbnails(value):
    thumbs = []
    for thumb in _clean_dict_list(value):
        url = _normalize_image_url(thumb.get("url"))
        if not url:
            continue
        thumb["url"] = url
        thumbs.append(thumb)
    return thumbs


def _clean_ytm_track(track):
    """Bereinigt einen ytmusicapi-Titel; None, wenn er nicht abspielbar ist."""
    if not isinstance(track, dict):
        return None
    video_id = track.get("videoId")
    # Nicht verfügbare Titel, Podcast-Episoden und lokale Uploads haben keine videoId
    if not isinstance(video_id, str):
        return None
    video_id = video_id.strip()
    # Die ID landet in URLs und Cache-Dateinamen -> nur echte Video-IDs durchlassen
    if not is_valid_track_id(video_id):
        return None
    clean = dict(track)
    clean["videoId"] = video_id
    clean["title"] = clean_text(track.get("title"), default="Unbekannter Titel")
    clean["artists"] = _clean_artists(track.get("artists"))
    clean["thumbnails"] = _clean_thumbnails(track.get("thumbnails"))
    duration = clean_text(track.get("duration"), TRACK_SHORT_TEXT_MAX)
    if not duration:
        seconds = _as_seconds(track.get("duration_seconds"))
        duration = format_duration(seconds) if seconds else ""
    if duration:
        clean["duration"] = duration
    else:
        clean.pop("duration", None)
    return clean


def _clean_ytm_tracks(tracks):
    if not isinstance(tracks, (list, tuple)):
        return []
    return [t for t in (_clean_ytm_track(raw) for raw in tracks) if t]


def _clean_ytm_collection(items, id_key, default_title, limit=LIBRARY_COLLECTION_LIMIT):
    """Bereinigt Playlist-/Album-Listen; Einträge ohne nutzbare ID entfallen, höchstens `limit` bleiben."""
    result: list[dict] = []
    seen = set()
    if not isinstance(items, (list, tuple)):
        return result
    for item in items:
        if len(result) >= limit:
            break
        if not isinstance(item, dict):
            continue
        item_id = item.get(id_key)
        if not isinstance(item_id, str) or not item_id.strip() or item_id in seen:
            continue
        seen.add(item_id)
        clean = dict(item)
        clean["title"] = clean_text(item.get("title"), default=default_title)
        clean["thumbnails"] = _clean_thumbnails(item.get("thumbnails"))
        if "artists" in item:
            clean["artists"] = _clean_artists(item.get("artists"))
        if "year" in item:
            clean["year"] = clean_text(item.get("year"), TRACK_SHORT_TEXT_MAX)
        if "count" in item:
            clean["count"] = clean_text(item.get("count"), TRACK_SHORT_TEXT_MAX)
        result.append(clean)
    return result


def _clean_ytm_detail(data, default_title):
    """Bereinigt das Ergebnis von get_playlist / get_album."""
    if not isinstance(data, dict):
        raise ValueError("Unerwartete Antwort von YouTube Music")
    clean = dict(data)
    clean["title"] = clean_text(data.get("title"), default=default_title)
    clean["artists"] = _clean_artists(data.get("artists"))
    clean["tracks"] = _clean_ytm_tracks(data.get("tracks"))
    return clean


def _is_allowed_image_host(host, hosts=IMAGE_HOST_SUFFIXES):
    if not isinstance(host, str) or not host:
        return False
    host = host.lower()
    return any(host == suffix or host.endswith("." + suffix) for suffix in hosts)


_HOST_LABEL_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _is_plain_hostname(host):
    """Nur ein gewöhnlicher DNS-Name in Kleinbuchstaben: Labels aus [a-z0-9-], durch Punkte getrennt.

    Insbesondere kein "%": urllib dekodiert Prozent-Folgen im Host erst beim Verbindungsaufbau
    ("evil.example%2Fi.ytimg.com" -> "evil.example/i.ytimg.com", über einen HTTP-Proxy als
    "CONNECT evil.example/i.ytimg.com:443") - geprüft würde dann ein anderer Name als der benutzte.
    """
    if not isinstance(host, str) or not 1 <= len(host) <= 253:
        return False
    return all(_HOST_LABEL_RE.fullmatch(label) for label in host.split("."))


def _normalize_image_url(url, hosts=IMAGE_HOST_SUFFIXES):
    """Nur https-URLs bekannter Bild-Hosts (`hosts`: exakt oder als Subdomain) sind erlaubt.

    Kein http://, file://, ftp://, data: und keine beliebigen Hosts: sonst könnten
    Suchergebnisse die App Anfragen an localhost / das LAN schicken lassen (SSRF).
    """
    if not isinstance(url, str):
        return ""
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    # Steuerzeichen, Leerraum und Backslashes werden von URL-Parsern uneinheitlich behandelt. Zeichen
    # außerhalb von ASCII kommen in diesen Adressen nicht vor; http.client könnte sie nicht senden,
    # und ein einzelnes Surrogat ließe sich nicht einmal speichern.
    if not url or not url.isascii() or re.search(r"[\x00-\x20\x7f\\]", url):
        return ""
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname
        port = parts.port
    except ValueError:
        return ""
    if parts.scheme.lower() != "https" or "@" in parts.netloc:
        return ""
    if port not in (None, 443) or not _is_plain_hostname(host) or not _is_allowed_image_host(host, hosts):
        return ""
    # Aus den geprüften Teilen neu zusammensetzen: Abgerufen wird genau der Host, der geprüft wurde -
    # ohne Fragment, ohne abweichende Schreibweise des Schemas oder der Autorität.
    netloc = host if port is None else f"{host}:{port}"
    return urllib.parse.urlunsplit(("https", netloc, parts.path, parts.query, ""))


class _ImageRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Prüft jedes Weiterleitungsziel, BEVOR es abgerufen wird."""
    max_redirections = IMAGE_MAX_REDIRECTS

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        # Die Host-Liste der ursprünglichen Anfrage gilt für die ganze Weiterleitungskette.
        hosts = getattr(req, "yplayer_image_hosts", IMAGE_HOST_SUFFIXES)
        checked = _normalize_image_url(newurl, hosts)
        if not checked:
            raise urllib.error.HTTPError(req.full_url, code, "Weiterleitung auf nicht erlaubte Adresse", headers, fp)
        new_req = super().redirect_request(req, fp, code, msg, headers, checked)
        if new_req is not None:
            new_req.yplayer_image_hosts = hosts
        return new_req


def _build_image_opener():
    """Opener, der ausschließlich https beherrscht (kein http/ftp/file/data-Handler)."""
    opener = urllib.request.OpenerDirector()
    for handler in (
        urllib.request.ProxyHandler(),          # System-Proxy wie bisher respektieren
        urllib.request.UnknownHandler(),        # alle anderen Schemata -> URLError
        urllib.request.HTTPDefaultErrorHandler(),
        _ImageRedirectHandler(),
        urllib.request.HTTPSHandler(),
        urllib.request.HTTPErrorProcessor(),
    ):
        opener.add_handler(handler)
    return opener


_IMAGE_OPENER = _build_image_opener()

try:
    # Statisch & prozessweit: Qt bricht das Dekodieren ab, wenn ein Bild mehr Speicher bräuchte
    QImageReader.setAllocationLimit(IMAGE_ALLOC_LIMIT_MB)
except Exception:
    pass


def _decode_image(data, max_edge=None):
    """Dekodiert Bilddaten aus dem Netz/Cache abgesichert zu einem QImage (oder None).

    Format und Abmessungen werden aus dem Header geprüft, bevor Pixel dekodiert werden:
    nur JPEG/PNG/WebP/GIF (kein SVG, das lokale Dateien einbinden kann) und höchstens
    IMAGE_MAX_DIMENSION Pixel Kantenlänge. Mit max_edge wird direkt verkleinert dekodiert.
    """
    if not data or len(data) > IMAGE_MAX_BYTES:
        return None
    try:
        raw = QByteArray(bytes(data))
        buffer = QBuffer(raw)
        if not buffer.open(QIODevice.OpenModeFlag.ReadOnly):
            return None
        reader = QImageReader(buffer)
        reader.setDecideFormatFromContent(True)
        if bytes(reader.format()).decode("ascii", "replace").lower() not in IMAGE_FORMATS:
            return None
        size = reader.size()
        if not size.isValid() or size.width() < 1 or size.height() < 1:
            return None
        if size.width() > IMAGE_MAX_DIMENSION or size.height() > IMAGE_MAX_DIMENSION:
            return None
        if max_edge and (size.width() > max_edge or size.height() > max_edge):
            target = size.scaled(int(max_edge), int(max_edge), Qt.AspectRatioMode.KeepAspectRatio)
            reader.setScaledSize(QSize(max(1, target.width()), max(1, target.height())))
        img = reader.read()
        if img.isNull():
            return None
        # Qt 6.5 meldet bei GIF vorab die Größe des ersten Teilbilds, liefert dann aber die (größere)
        # Bildfläche: das Limit deshalb auch am fertigen Bild prüfen.
        if img.width() > IMAGE_MAX_DIMENSION or img.height() > IMAGE_MAX_DIMENSION:
            return None
        return img
    except Exception:
        return None


def _is_valid_image(data):
    """True, wenn data ein erlaubtes, dekodierbares Bild in vernünftiger Größe ist."""
    return _decode_image(data, max_edge=64) is not None


def _fetch_image_bytes(url, timeout=4, max_bytes=IMAGE_MAX_BYTES, deadline=IMAGE_FETCH_DEADLINE,
                       hosts=IMAGE_HOST_SUFFIXES):
    """Lädt ein Bild über https; None bei Fehler, Übergröße, Zeitüberschreitung oder ungültigen Daten."""
    url = _normalize_image_url(url, hosts)
    if not url:
        return None
    # Gesamtfrist: das Socket-Timeout gilt nur je Lesevorgang und würde einen
    # tröpfelnden Server (1 Byte alle paar Sekunden) praktisch nie abbrechen.
    stop_at = time.monotonic() + deadline
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        req.yplayer_image_hosts = hosts
        resp = _IMAGE_OPENER.open(req, timeout=timeout)
        if resp is None:
            return None
        with resp:
            # Weiterleitungen prüft bereits _ImageRedirectHandler; dies ist nur ein Netz darunter
            if not _normalize_image_url(resp.geturl() or url, hosts):
                return None
            expected = None
            headers = getattr(resp, "headers", None)
            if headers is not None and not headers.get("Content-Encoding"):
                try:
                    expected = int(headers.get("Content-Length"))
                except (TypeError, ValueError):
                    expected = None
            if expected is not None and expected > max_bytes:
                return None
            # read1 liefert, was gerade da ist, statt bis zur vollen Blockgröße zu warten
            read_some = getattr(resp, "read1", None) or resp.read
            chunks = []
            total = 0
            while total <= max_bytes:
                if time.monotonic() > stop_at:
                    return None
                chunk = read_some(min(IMAGE_READ_CHUNK, max_bytes + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
            data = b"".join(chunks)
    except Exception:
        return None
    if not data or len(data) > max_bytes:
        return None
    # Abgebrochene Übertragung: weniger Daten als vom Server angekündigt
    if expected is not None and len(data) != expected:
        return None
    if not _is_valid_image(data):
        return None
    return data


def _write_bytes_atomic(path, data):
    """Schreibt erst in eine temporäre Datei (nur für den Benutzer lesbar) und ersetzt dann das Ziel."""
    tmp_path = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        # Modus 0600 schon beim Anlegen - unabhängig von der umask des Prozesses, die
        # sich zwischen mehreren Threads nicht gefahrlos umstellen lässt. O_EXCL: der
        # zufällige Name darf noch nicht existieren (auch nicht als Symlink).
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp_path, path)
        return True
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass
        return False


def _read_cached_image(path):
    """Liest ein gecachtes Bild; leere/defekte Dateien werden verworfen."""
    try:
        if not path.is_file():
            return None
        # Größe prüfen, bevor die Datei in den Speicher gelesen wird
        data = path.read_bytes() if path.stat().st_size <= IMAGE_MAX_BYTES else b""
    except Exception:
        return None
    if data and len(data) <= IMAGE_MAX_BYTES and _is_valid_image(data):
        return data
    try:
        path.unlink(missing_ok=True)
    except Exception:
        pass
    return None


def _cache_file_stem(raw_id):
    """Sicherer Dateiname (ohne Pfadtrenner, begrenzte Länge) für eine ID."""
    raw = str(raw_id)
    clean = re.sub(r'[^a-zA-Z0-9_-]', '_', raw)
    if clean != raw or len(clean) > 120:
        # Wurde die ID verändert oder gekürzt, hält ein Hash sie eindeutig:
        # sonst teilten sich z.B. "a/b" und "a_b" dieselbe Cache-Datei.
        # Wie uuid.uuid5(NAMESPACE_URL, raw), aber auch für Text, der kein gültiges UTF-8 ergibt
        # (einzelne Surrogate): bestehende Cache-Dateien behalten ihren Namen.
        digest = hashlib.sha1(uuid.NAMESPACE_URL.bytes + raw.encode("utf-8", "surrogatepass")).digest()
        clean = clean[:80] + "_" + uuid.UUID(bytes=digest[:16], version=5).hex
    return clean


def _safe_google_avatar_path(value):
    """Pfad eines Google-Profilbilds, sofern er wirklich im Thumbnail-Cache liegt (sonst None).

    Der Wert stammt aus google_account.json und kann manipuliert sein.
    """
    if not isinstance(value, str) or not value or "\x00" in value:
        return None
    try:
        path = Path(value)
        if not path.name.startswith("google_avatar_"):
            return None
        if path.resolve().parent != CACHE_THUMBS.resolve():
            return None
    except (OSError, ValueError, RuntimeError):
        return None
    return path


def _extract_youtube_video_id(query):
    """Liefert die Video-ID, wenn query eine YouTube-Video-URL ist, sonst None."""
    if not isinstance(query, str) or " " in query.strip():
        return None
    text = query.strip()
    if not re.match(r"^https?://", text, re.IGNORECASE):
        text = "https://" + text
    try:
        parts = urllib.parse.urlsplit(text)
        host = (parts.hostname or "").lower()
    except ValueError:
        return None
    for prefix in ("www.", "m."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    if host not in _YOUTUBE_HOSTS:
        return None

    candidate = None
    segments = [s for s in parts.path.split("/") if s]
    if host == "youtu.be":
        candidate = segments[0] if segments else None
    elif segments and segments[0] == "watch":
        candidate = (urllib.parse.parse_qs(parts.query).get("v") or [None])[0]
    elif len(segments) >= 2 and segments[0] in ("shorts", "embed", "live", "v"):
        candidate = segments[1]
    if candidate and _VIDEO_ID_RE.fullmatch(candidate):
        return candidate
    return None


# ytmusicapi meldet HTTP-Fehler als YTMusicServerError, dessen Text es selbst mit
# "Server returned HTTP <Status>: <Grund>." beginnt (ytmusic.py: _send_request); erst
# danach folgt Text vom Server. Einen Statuscode als Attribut gibt es nicht.
_YTM_HTTP_STATUS_RE = re.compile(r"\AServer returned HTTP ([0-9]{3}):")


def ytm_http_status(exc):
    """HTTP-Status eines ytmusicapi-Serverfehlers; None bei jeder anderen Ausnahme."""
    if not isinstance(exc, YTMusicServerError):
        return None
    match = _YTM_HTTP_STATUS_RE.match(str(exc))
    return int(match.group(1)) if match else None


def is_google_auth_rejection(exc):
    """True nur, wenn Google die Anfrage mit HTTP 401 abgelehnt hat.

    Entschieden wird am Typ der Ausnahme und am Statuscode - nie daran, ob irgendwo
    im Fehlertext "sign in" oder "unauthorized" vorkommt: Fehlertexte enthalten
    Fremddaten (z. B. den Titel einer Playlist in einem Parser-Fehler).
    """
    return ytm_http_status(exc) == 401


# Stack der Arbeits-Threads. Qt übernimmt sonst die Vorgabe des Systems: 512 kB unter macOS, 1 MB unter
# Windows - zu wenig für tief rekursive Bibliotheken (JSON-Parser, yt-dlp), deren Überlauf den ganzen
# Prozess beendet statt eine Ausnahme auszulösen. 8 MB ist die Vorgabe des Haupt-Threads und der
# Threads unter Linux; reserviert wird nur Adressraum.
WORKER_STACK_BYTES = 8 * 1024 * 1024


def _use_worker_stack(target):
    """Setzt die Stack-Größe eines QThread oder QThreadPool - nur vor dem Start, nie kleiner als gewählt."""
    try:
        if target.stackSize() < WORKER_STACK_BYTES and not (isinstance(target, QThread) and target.isRunning()):
            target.setStackSize(WORKER_STACK_BYTES)
    except RuntimeError:
        pass                            # Qt-Objekt bereits zerstört


class _WorkerThread(QThread):
    """Basis für die Worker: hält laufende Threads am Leben und sorgt dafür,
    dass keine Ausnahme aus run() entweicht (PyQt würde sonst abbrechen)."""

    def start(self, *args, **kwargs):
        # Wird im GUI-Thread aufgerufen: beendete Worker freigeben, sich selbst merken
        for worker in list(_ACTIVE_WORKERS):
            try:
                if worker.isFinished():
                    _ACTIVE_WORKERS.discard(worker)
            except RuntimeError:
                _ACTIVE_WORKERS.discard(worker)
        _ACTIVE_WORKERS.add(self)
        _use_worker_stack(self)
        super().start(*args, **kwargs)

    def _call_yt(self, method_name, *args, **kwargs):
        yt = getattr(self, "yt", None)
        if not yt:
            raise RuntimeError("Keine aktive Google-Sitzung")
        with _YT_API_LOCK:
            return getattr(yt, method_name)(*args, **kwargs)

    def _emit_google_error(self, exc):
        """Fehler eines Google-Workers: Kurztext plus das Merkmal "Sitzung abgelehnt (HTTP 401)"."""
        self._log_failure(exc)
        self.error.emit(_short_error(exc), is_google_auth_rejection(exc))    # type: ignore[attr-defined]

    def _log_failure(self, exc, hide=()):
        """Protokolliert einen Worker-Fehler; mit --debug samt Traceback."""
        log.warning("%s fehlgeschlagen: %s", type(self).__name__, log_exc(exc, hide),
                    exc_info=log.isEnabledFor(logging.DEBUG) and not hide)


# Einordnung von Suchfehlern fürs Protokoll (log_exc_type): Bezeichnung, Teiltexte in Kleinbuchstaben
SEARCH_ERROR_KINDS = (
    ("Zeitüberschreitung", ("timed out", "timeout")),
    ("keine Namensauflösung", ("getaddrinfo", "name resolution", "name or service not known", "nodename nor servname")),
    ("Zertifikatsfehler", ("certificate", "ssl:")),
    ("keine Verbindung", ("connection refused", "connection reset", "network is unreachable", "no route to host",
                          "connection aborted", "remote end closed", "urlopen error")),
    ("Anmeldung oder Bestätigung verlangt", ("sign in", "not a bot", "login required", "confirm you")),
    ("zu viele Anfragen", ("too many requests", "rate limit")),
    ("Seite nicht abrufbar", ("unable to download",)),
    ("Antwort nicht auswertbar", ("unable to extract", "failed to parse", "unsupported url")),
)


class SearchWorker(_WorkerThread):
    finished = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(self, query, limit=20):
        super().__init__()
        self.query = (query or "").strip() if isinstance(query, str) else ""
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = 20
        self.limit = max(1, min(limit, SEARCH_MAX_RESULTS))

    @staticmethod
    def _normalize_entry(entry):
        """Wandelt einen yt-dlp-Eintrag in das Track-Format der UI um (oder None)."""
        if not isinstance(entry, dict):
            return None
        video_id = entry.get("id")
        # Nur echte Video-IDs: Kanäle/Playlists lassen sich nicht abspielen
        if not isinstance(video_id, str) or not _VIDEO_ID_RE.fullmatch(video_id):
            return None
        dur = _as_seconds(entry.get("duration"))
        thumb = _normalize_image_url(entry.get("thumbnail"))
        if not thumb:
            thumb = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        return normalize_track({
            "id": video_id,
            "title": entry.get("title"),
            "uploader": clean_text(entry.get("uploader")) or entry.get("channel"),
            "duration": format_duration(dur),
            "duration_sec": dur,
            "thumbnail": thumb
        })

    def _search(self):
        if not self.query:
            return []

        video_id = _extract_youtube_video_id(self.query)
        # Das Präfix "ytsearchN:" erzwingt eine reine Textsuche; die Eingabe wird
        # dadurch nie als URL / anderer Extraktor (z.B. file://) interpretiert.
        target = f"https://www.youtube.com/watch?v={video_id}" if video_id else f"ytsearch{self.limit}:{self.query}"

        ydl_opts = {
            "quiet": True,
            "skip_download": True,
            "extract_flat": True,
            "no_warnings": True,
            "noplaylist": True,
            "socket_timeout": SEARCH_SOCKET_TIMEOUT,
            "allowed_extractors": list(YTDLP_EXTRACTORS_SEARCH),
            **ytdlp_helper_options(),
        }
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target, download=False)
            if not isinstance(info, dict):
                return []

            entries = info.get("entries") if "entries" in info else [info]
            results = []
            seen = set()
            for entry in entries or []:
                track = self._normalize_entry(entry)
                if not track or track["id"] in seen:
                    continue
                seen.add(track["id"])
                results.append(track)
                if len(results) >= self.limit:
                    break
            return results

    def run(self):
        try:
            results = self._search()
        except Exception as e:
            # Der Fehlertext von yt-dlp wiederholt die Suchanfrage (auch gekürzt, kodiert oder
            # umgebrochen): ins Protokoll gelangen deshalb nur Typ und feste Einordnung.
            log.warning("%s fehlgeschlagen: %s", type(self).__name__, log_exc_type(e, SEARCH_ERROR_KINDS))
            self.error.emit(_short_error(e))
            return
        self.finished.emit(results)


class GoogleLoginWorker(_WorkerThread):
    finished = pyqtSignal(bool, str)

    def __init__(self, browser=GOOGLE_BROWSER_AUTO, profile="", preferred="", container=None):
        super().__init__()
        self.browser = sanitize_google_browser(browser)
        self.profile = sanitize_google_browser_profile(profile)
        # None: login_with_browser_cookies liest "google_browser_container" selbst aus settings.json
        self.container = None if container is None else sanitize_google_browser_container(container)
        self.preferred = preferred
        self.browser_used = ""      # nach Erfolg: Kennung des Browsers, der die Sitzung geliefert hat
        self._cancel_event = threading.Event()

    def cancel(self):
        """Beim Beenden: nicht weiter auf einen Browser/Schlüsselbund warten."""
        self._cancel_event.set()

    def run(self):
        try:
            extra = {} if self.container is None else {"container": self.container}
            yt, err, used = login_with_browser_cookies(
                self.browser, self.profile, self.preferred, self._cancel_event, **extra)
        except Exception as e:
            self._log_failure(e)
            yt, err, used = None, _short_error(e), ""
        if yt:
            self.browser_used = used
        if yt:
            self.finished.emit(True, "Erfolgreich mit Google angemeldet")
        else:
            self.finished.emit(False, _text(err, "Anmeldung fehlgeschlagen"))


def _clean_account_value(key, value):
    """Textfeld der Google-Kontodaten: Name und Handle kurz, alles andere (Adressen) begrenzt."""
    return clean_text(value, ACCOUNT_TEXT_MAX if key in ("accountName", "channelHandle") else TRACK_URL_MAX)


class GoogleAccountWorker(_WorkerThread):
    finished = pyqtSignal(dict)
    # (Kurztext, Sitzung von Google mit HTTP 401 abgelehnt)
    error = pyqtSignal(str, bool)

    def __init__(self, yt_instance):
        super().__init__()
        self.yt = yt_instance

    def _load_avatar(self, info):
        """Lädt das Profilbild in den Cache; liefert den Pfad oder None."""
        photo_url = _normalize_image_url(info.get("accountPhotoUrl"))
        if not photo_url:
            return None
        handle_str = _text(info.get("channelHandle")) or _text(info.get("accountName")) or "google_user"
        avatar_path = CACHE_THUMBS / f"google_avatar_{_cache_file_stem(handle_str)}.png"
        if _read_cached_image(avatar_path) is not None:
            return str(avatar_path)
        data = _fetch_image_bytes(photo_url, timeout=10)
        if data and _write_bytes_atomic(avatar_path, data):
            return str(avatar_path)
        return None

    def _fetch(self):
        raw = self._call_yt("get_account_info")
        if not raw or not isinstance(raw, dict):
            return None
        # Nur JSON-taugliche Textfelder übernehmen (wird als google_account.json gespeichert)
        info = {}
        for key, value in raw.items():
            if not isinstance(key, str) or key == "avatar_path":
                continue
            if isinstance(value, str):
                info[key] = _clean_account_value(key, value)
            elif value is None or isinstance(value, (int, float, bool)):
                info[key] = value
        try:
            avatar_path = self._load_avatar(info)
        except Exception as e:
            log.debug("Google-Profilbild konnte nicht geladen werden: %s", log_exc(e))
            avatar_path = None
        if avatar_path:
            info["avatar_path"] = avatar_path
        return info

    def run(self):
        if not self.yt:
            self.error.emit("Keine aktive Google-Sitzung", False)
            return
        try:
            info = self._fetch()
        except Exception as e:
            self._emit_google_error(e)
            return
        if info:
            self.finished.emit(info)
        else:
            self.error.emit("Keine Kontoinformationen erhalten", False)


class PlaylistsWorker(_WorkerThread):
    finished = pyqtSignal(list)
    # (Kurztext, Sitzung von Google mit HTTP 401 abgelehnt)
    error = pyqtSignal(str, bool)

    def __init__(self, yt_instance):
        super().__init__()
        self.yt = yt_instance

    def run(self):
        try:
            # Begrenzt: der Abruf hält _YT_API_LOCK, und "alle" (limit=None) wäre bei
            # einer riesigen oder manipulierten Bibliothek ein Abruf ohne Ende.
            raw = self._call_yt("get_library_playlists", limit=LIBRARY_COLLECTION_LIMIT)
            playlists = _clean_ytm_collection(raw, "playlistId", "Unbenannte Playlist")
        except Exception as e:
            self._emit_google_error(e)
            return
        self.finished.emit(playlists)


class PlaylistTracksWorker(_WorkerThread):
    finished = pyqtSignal(dict)
    # (Kurztext, Sitzung von Google mit HTTP 401 abgelehnt)
    error = pyqtSignal(str, bool)

    def __init__(self, yt_instance, playlist_id):
        super().__init__()
        self.yt = yt_instance
        self.playlist_id = playlist_id

    def run(self):
        if not isinstance(self.playlist_id, str) or not self.playlist_id.strip():
            self.error.emit("Ungültige Playlist-ID", False)
            return
        try:
            raw = self._call_yt("get_playlist", self.playlist_id, limit=LIBRARY_TRACK_LIMIT)
            data = _clean_ytm_detail(raw, "Playlist")
        except Exception as e:
            self._emit_google_error(e)
            return
        self.finished.emit(data)


class AlbumsWorker(_WorkerThread):
    finished = pyqtSignal(list)
    # (Kurztext, Sitzung von Google mit HTTP 401 abgelehnt)
    error = pyqtSignal(str, bool)

    def __init__(self, yt_instance):
        super().__init__()
        self.yt = yt_instance

    def run(self):
        try:
            # Begrenzt wie die Playlists (siehe PlaylistsWorker)
            raw = self._call_yt("get_library_albums", limit=LIBRARY_COLLECTION_LIMIT)
            albums = _clean_ytm_collection(raw, "browseId", "Unbekanntes Album")
        except Exception as e:
            self._emit_google_error(e)
            return
        self.finished.emit(albums)


class AlbumTracksWorker(_WorkerThread):
    finished = pyqtSignal(dict)
    # (Kurztext, Sitzung von Google mit HTTP 401 abgelehnt)
    error = pyqtSignal(str, bool)

    def __init__(self, yt_instance, browse_id):
        super().__init__()
        self.yt = yt_instance
        self.browse_id = browse_id

    def run(self):
        if not isinstance(self.browse_id, str) or not self.browse_id.strip():
            self.error.emit("Ungültige Album-ID", False)
            return
        try:
            raw = self._call_yt("get_album", self.browse_id)
            data = _clean_ytm_detail(raw, "Album")
        except Exception as e:
            self._emit_google_error(e)
            return
        self.finished.emit(data)


class LikedSongsWorker(_WorkerThread):
    finished = pyqtSignal(list)
    # (Kurztext, Sitzung von Google mit HTTP 401 abgelehnt)
    error = pyqtSignal(str, bool)

    def __init__(self, yt_instance):
        super().__init__()
        self.yt = yt_instance

    def run(self):
        try:
            raw = self._call_yt("get_liked_songs", limit=LIBRARY_TRACK_LIMIT)
            if not isinstance(raw, dict):
                raise ValueError("Unerwartete Antwort von YouTube Music")
            tracks = _clean_ytm_tracks(raw.get("tracks"))
        except Exception as e:
            self._emit_google_error(e)
            return
        self.finished.emit(tracks)


class GoogleSessionCheckWorker(_WorkerThread):
    """Fragt Google mit einem einzelnen, leichten Aufruf, ob die Sitzung noch gilt.

    Läuft nur, nachdem ein anderer Aufruf mit HTTP 401 gescheitert ist. Erst wenn auch
    diese Gegenprobe ein 401 ergibt, darf die gespeicherte Sitzung gelöscht werden.
    """
    finished = pyqtSignal(bool)     # True = Google lehnt die Sitzung ab

    def __init__(self, yt_instance):
        super().__init__()
        self.yt = yt_instance

    def run(self):
        rejected = False
        try:
            self._call_yt("get_account_info")
        except Exception as e:
            rejected = is_google_auth_rejection(e)
            log.info("Prüfung der Google-Sitzung: %s", "abgelehnt (HTTP 401)" if rejected else log_exc(e))
        self.finished.emit(rejected)


def _dir_size(directory):
    """Summe der Dateigrößen eines Ordners (ohne Unterordner, ohne Symlinks zu folgen)."""
    total = 0
    try:
        with os.scandir(directory) as entries:
            for entry in entries:
                try:
                    if entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                except OSError:
                    continue
    except OSError:
        return 0
    return total


class _ThumbCacheBudget:
    """Hält den Thumbnail-Cache auch zwischen den regelmäßigen Bereinigungen in Grenzen.

    Zwei Zähler, beide threadsicher (die Lader laufen in einem Thread-Pool):
      - geschriebene Bytes auf der Platte: überschreitet die laufende Summe
        THUMB_CACHE_MAX_BYTES, wird sofort - im Lader-Thread, nie im UI-Thread -
        mit prune_thumb_cache auf THUMB_PRUNE_TARGET der Obergrenze gekürzt. Der
        Ordner wird dafür nur beim ersten Schreiben und nach einer Bereinigung
        durchgezählt, sonst wird bloß addiert.
      - geladene Bytes aus dem Netz: höchstens THUMB_WINDOW_MAX_BYTES je
        THUMB_WINDOW_SECONDS und THUMB_SESSION_MAX_BYTES je Programmlauf. Danach
        werden keine weiteren Bilder geladen (bereits gecachte erscheinen weiter).
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._prune_lock = threading.Lock()
        self.reset()

    def reset(self):
        with self._lock:
            self._disk_total = None         # None = unbekannt, wird beim nächsten Schreiben gezählt
            self._session_bytes = 0
            self._window_start = None
            self._window_bytes = 0

    def allow_download(self):
        now = time.monotonic()
        with self._lock:
            if self._session_bytes >= THUMB_SESSION_MAX_BYTES:
                return False
            if self._window_start is None or now - self._window_start >= THUMB_WINDOW_SECONDS:
                self._window_start = now
                self._window_bytes = 0
            return self._window_bytes < THUMB_WINDOW_MAX_BYTES

    def note_download(self, size):
        with self._lock:
            self._session_bytes += size
            self._window_bytes += size

    def note_write(self, size):
        """Nach jedem geschriebenen Bild aufrufen; bereinigt, sobald die Obergrenze überschritten ist."""
        with self._lock:
            if self._disk_total is None:
                self._disk_total = _dir_size(CACHE_THUMBS)     # enthält die neue Datei bereits
            else:
                self._disk_total += size
            over = self._disk_total > THUMB_CACHE_MAX_BYTES
        # Nur eine Bereinigung gleichzeitig; die anderen Lader warten nicht darauf
        if not over or not self._prune_lock.acquire(blocking=False):
            return False
        try:
            prune_thumb_cache(int(THUMB_CACHE_MAX_BYTES * THUMB_PRUNE_TARGET))
        except Exception as e:
            log.warning("Bereinigung des Thumbnail-Caches fehlgeschlagen: %s", log_exc(e))
        finally:
            with self._lock:
                self._disk_total = None
            self._prune_lock.release()
        return True


_THUMB_BUDGET = _ThumbCacheBudget()


def thumb_cache_path(kind, item_id, url):
    """Cache-Datei eines Vorschaubilds: Art + ID + Kurz-Hash der (geprüften) Bildadresse.

    Titel, Playlists und Alben teilen sich so keinen Namensraum mehr, und unter
    derselben ID kann nicht das Bild einer anderen Adresse liegen bleiben. Dateien
    nach dem alten Schema "<id>.jpg" werden nicht mehr gelesen und altern heraus.
    """
    if kind not in THUMB_KINDS:
        kind = THUMB_KINDS[0]
    digest = hashlib.sha256(_normalize_image_url(url).encode("utf-8")).hexdigest()[:12]
    return CACHE_THUMBS / f"{kind}_{_cache_file_stem(item_id)}_{digest}.jpg"


class ThumbnailLoader(QRunnable):
    def __init__(self, url, track_id, callback, kind="track"):
        super().__init__()
        self.url = url
        self.track_id = track_id
        self.callback = callback
        self.kind = kind

    def run(self):
        # Keine Ausnahme darf den Threadpool-Thread verlassen (PyQt bricht sonst ab)
        try:
            self._load()
        except Exception as e:
            _eprint(f"Thumbnail konnte nicht geladen werden: {log_exc(e)}")
            log.debug("Thumbnail konnte nicht geladen werden: %s", log_exc(e))

    def _load(self):
        if not self.track_id or not isinstance(self.track_id, str):
            return
        cache_file = thumb_cache_path(self.kind, self.track_id, self.url)

        data = _read_cached_image(cache_file)
        if data is not None:
            # Benutzte Bilder gelten wieder als "frisch", damit prune_thumb_cache
            # zuerst die lange nicht mehr angezeigten löscht (höchstens 1x täglich).
            try:
                if time.time() - cache_file.stat().st_mtime > 86400:
                    os.utime(cache_file, None)
            except OSError:
                pass
        elif _THUMB_BUDGET.allow_download():
            data = _fetch_image_bytes(self.url, timeout=4)
            if data:
                _THUMB_BUDGET.note_download(len(data))
                if _write_bytes_atomic(cache_file, data):
                    _THUMB_BUDGET.note_write(len(data))

        if data:
            self.callback(self.track_id, data)


# -----------------------------------------------------------------------------
# Discord Socket & Process Helpers (Plattformübergreifend Linux & Windows)
# -----------------------------------------------------------------------------
# Discord-IPC-Frames: Header "<II" (Opcode, Länge; Little Endian) + JSON-Payload
DISCORD_OP_HANDSHAKE = 0
DISCORD_OP_FRAME = 1
DISCORD_OP_CLOSE = 2
DISCORD_OP_PING = 3
DISCORD_OP_PONG = 4

DISCORD_IPC_TIMEOUT = 3.0               # Sekunden pro Anfrage/Antwort
DISCORD_IPC_POLL_INTERVAL = 0.05        # Abbruch-Prüfintervall beim Lesen/Schreiben
# Frist für das Löschen der Aktivität beim Beenden. Antwortet Discord nicht sofort,
# wird darauf verzichtet: Mit dem Schließen der Verbindung entfernt Discord die
# Aktivität ohnehin, und das Beenden der App darf nicht an Discord hängen.
DISCORD_IPC_EXIT_TIMEOUT = 0.25
DISCORD_IPC_MAX_PAYLOAD = 1024 * 1024   # Obergrenze für eine Frame-Payload (Bytes)

DISCORD_TEXT_MIN = 2
DISCORD_TEXT_MAX = 128
DISCORD_BUTTON_LABEL_MAX = 32
DISCORD_URL_MAX = 512
DISCORD_IMAGE_KEY_MAX = 256

DISCORD_RECONNECT_MIN = 4.0
DISCORD_RECONNECT_MAX = 30.0

_DISCORD_AVATAR_RE = re.compile(r"[A-Za-z0-9_]{1,64}")


class DiscordIPCError(Exception):
    """Protokoll-, Zeit- oder Verbindungsfehler der Discord-IPC-Schnittstelle."""


def _utf16_len(text):
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _discord_clean_text(value, max_len=DISCORD_TEXT_MAX):
    """Wandelt beliebige Werte in einen einzeiligen, längenbegrenzten String um."""
    if value is None:
        return ""
    text = str(value)
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    text = " ".join(text.split())
    # Discord zählt UTF-16-Einheiten (Emoji = 2), daher nicht nur nach Codepoints kürzen
    if _utf16_len(text) > max_len:
        text = text[:max_len]
        while text and _utf16_len(text) > max_len - 1:
            text = text[:-1]
        text = text.rstrip() + "…"
    return text


def _discord_activity_text(value, fallback):
    """Text für details/state: 2 bis 128 Zeichen, niemals leer."""
    text = _discord_clean_text(value) or fallback
    while _utf16_len(text) < DISCORD_TEXT_MIN:
        text += "\u200b"
    return text


def _safe_int(value, default=0):
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


# Nur Vorschaubilder von YouTube/Google werden an Discord weitergereicht. Jede
# andere Adresse würde Discord (und damit die Clients aller Betrachter) zu einem
# fremden Server schicken.
_DISCORD_IMAGE_HOSTS = ("i.ytimg.com",)
_DISCORD_IMAGE_HOST_SUFFIXES = (".ytimg.com", ".googleusercontent.com", ".ggpht.com")


def _is_discord_image_url(url):
    """True für https-Vorschaubilder von YouTube/Google (Prüfung des Hostnamens)."""
    if not isinstance(url, str) or not url.startswith("https://"):
        return False
    if len(url) > DISCORD_IMAGE_KEY_MAX or not url.isascii() or not url.isprintable():
        return False
    if any(ch in url for ch in " \\\"<>"):
        return False
    try:
        parts = urllib.parse.urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username is not None or parts.password is not None:
        return False
    if port not in (None, 443):
        return False
    # Der Hostname muss exakt so in der Adresse stehen (keine Tricks mit "@" o. Ä.)
    netloc = parts.netloc.lower()
    if netloc not in (host, f"{host}:443") or not _is_plain_hostname(host):
        return False                    # auch kein "%40" oder "*" im Namen: Discord ruft die Adresse selbst ab
    return host in _DISCORD_IMAGE_HOSTS or host.endswith(_DISCORD_IMAGE_HOST_SUFFIXES)


def build_discord_activity(track, is_playing, position_ms=0, duration_ms=0, now=None):
    """Erzeugt eine von Discord akzeptierte Activity-Payload für einen Track."""
    if not isinstance(track, dict):
        return None

    title = _discord_activity_text(track.get("title"), "Unbekannter Titel")
    artist = _discord_clean_text(track.get("uploader"))
    track_id = str(track.get("id") or "").strip()
    thumb = track.get("thumbnail")

    now = int(time.time()) if now is None else int(now)
    pos_sec = max(0, _safe_int(position_ms) // 1000)
    dur_sec = max(0, _safe_int(duration_ms) // 1000)
    if dur_sec > 0:
        pos_sec = min(pos_sec, dur_sec)

    large_image = "youtube_music"
    if _is_discord_image_url(thumb):
        large_image = thumb

    activity = {
        "details": title,
        "assets": {
            "large_image": large_image,
            "large_text": "YPlayer",
        }
    }

    if track_id:
        # errors="replace": eine ID mit einzelnem Surrogat ergäbe sonst einen UnicodeEncodeError
        url = "https://www.youtube.com/watch?" + urllib.parse.urlencode({"v": track_id}, errors="replace")
        label = "Auf YouTube anhören"
        if len(url) <= DISCORD_URL_MAX and len(label) <= DISCORD_BUTTON_LABEL_MAX:
            activity["buttons"] = [{"label": label, "url": url}]

    if is_playing:
        activity["state"] = _discord_activity_text(f"von {artist}" if artist else "", "YPlayer")
        activity["assets"]["small_image"] = "play"
        activity["assets"]["small_text"] = "Wiedergabe"
        start_ts = now - pos_sec
        activity["timestamps"] = {"start": start_ts}
        if dur_sec > 0:
            activity["timestamps"]["end"] = start_ts + dur_sec
    else:
        activity["state"] = _discord_activity_text(f"Pausiert • {artist}" if artist else "", "Pausiert")
        activity["assets"]["small_image"] = "pause"
        activity["assets"]["small_text"] = "Pausiert"

    return activity


def sanitize_discord_user(user):
    """Übernimmt nur geprüfte Felder aus dem READY-Handshake (oder None).

    Die Daten stammen von einem lokalen Socket und landen später in Dateipfaden,
    URLs und der Sitzungsdatei – deshalb strikt validieren und nichts
    Unbekanntes durchreichen.
    """
    if not isinstance(user, dict):
        return None
    uid = user.get("id")
    if isinstance(uid, bool) or not isinstance(uid, (str, int)):
        return None
    uid = str(uid)
    if not _DISCORD_ID_RE.fullmatch(uid):
        return None

    username = user.get("username")
    username = _discord_clean_text(username, 64) if isinstance(username, str) else ""
    global_name = user.get("global_name")
    global_name = _discord_clean_text(global_name, 64) if isinstance(global_name, str) else ""
    avatar = user.get("avatar")
    if not (isinstance(avatar, str) and _DISCORD_AVATAR_RE.fullmatch(avatar)):
        avatar = None

    return {
        "id": uid,
        "username": username or "Benutzer",
        "global_name": global_name or None,
        "avatar": avatar,
    }


def discord_avatar_cache_path(user_id):
    """Cache-Pfad des Avatars; None, wenn die ID nicht pfadsicher ist."""
    if not is_valid_discord_id(user_id):
        return None                     # dieselbe Prüfung wie überall sonst (auch für die Zahl 0)
    return CACHE_THUMBS / f"discord_avatar_{user_id}.png"


# --- Windows: Named Pipe ------------------------------------------------------
# Achtung: Dieser Zweig läuft nur unter Windows (sys.platform == "win32").
# Konstanten aus winbase.h / winnt.h / winerror.h.
_WIN_GENERIC_READ = 0x80000000
_WIN_GENERIC_WRITE = 0x40000000
_WIN_OPEN_EXISTING = 3
_WIN_FILE_FLAG_OVERLAPPED = 0x40000000
# Ohne SECURITY_SQOS_PRESENT dürfte der Pipe-Server den Client mit
# SecurityImpersonation nachahmen (ImpersonateNamedPipeClient). Mit
# SECURITY_IDENTIFICATION kann er die Identität nur noch abfragen.
_WIN_SECURITY_SQOS_PRESENT = 0x00100000
_WIN_SECURITY_IDENTIFICATION = 0x00010000
_WIN_PIPE_OPEN_FLAGS = _WIN_FILE_FLAG_OVERLAPPED | _WIN_SECURITY_SQOS_PRESENT | _WIN_SECURITY_IDENTIFICATION
_WIN_ERROR_IO_PENDING = 997
_WIN_ERROR_OPERATION_ABORTED = 995
_WIN_WAIT_TIMEOUT = 0x102
_WIN_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WIN_TOKEN_QUERY = 0x0008
_WIN_TOKEN_USER_CLASS = 1               # TOKEN_INFORMATION_CLASS.TokenUser
_WIN_TOKEN_USER_BUFFER = 256            # > sizeof(TOKEN_USER) + SECURITY_MAX_SID_SIZE (68)

_win_security_dll_cache = None


def _win_security_dlls():
    """kernel32/advapi32 mit vollständig deklarierten Signaturen (nur Windows)."""
    global _win_security_dll_cache
    if _win_security_dll_cache is None:
        import ctypes
        from ctypes import wintypes

        # Eigene WinDLL-Instanzen: die Deklarationen verändern ctypes.windll nicht.
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

        kernel32.GetNamedPipeServerProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
        kernel32.GetNamedPipeServerProcessId.restype = wintypes.BOOL
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        advapi32.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        advapi32.EqualSid.restype = wintypes.BOOL
        _win_security_dll_cache = (kernel32, advapi32)
    return _win_security_dll_cache


def _win_process_user_sid(process, kernel32, advapi32):
    """Liest die Benutzer-SID eines Prozesses.

    Liefert (Puffer, SID-Zeiger) oder None. Die SID liegt *im* Puffer – er muss
    so lange referenziert bleiben, wie der Zeiger benutzt wird.
    """
    import ctypes
    from ctypes import wintypes

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(process, _WIN_TOKEN_QUERY, ctypes.byref(token)):
        return None
    if not token.value:
        return None
    try:
        buf = ctypes.create_string_buffer(_WIN_TOKEN_USER_BUFFER)
        needed = wintypes.DWORD(0)
        if not advapi32.GetTokenInformation(
            token, _WIN_TOKEN_USER_CLASS, buf, _WIN_TOKEN_USER_BUFFER, ctypes.byref(needed)
        ):
            return None
        # TOKEN_USER beginnt mit SID_AND_ATTRIBUTES.Sid (PSID an Offset 0).
        sid = ctypes.c_void_p.from_buffer(buf).value
        if not sid:
            return None
        return buf, sid
    finally:
        kernel32.CloseHandle(token)


def _win_pipe_server_is_current_user(pipe_handle, kernel32=None, advapi32=None):
    """True, wenn der Serverprozess der Pipe dem aktuellen Benutzer gehört.

    Unter Windows darf jeder lokale Benutzer eine Pipe namens "discord-ipc-N"
    anlegen. Bevor irgendetwas gesendet wird, wird deshalb der Besitzer des
    Serverprozesses mit dem eigenen Benutzer verglichen. Jeder Fehler (auch
    "Zugriff verweigert" beim Öffnen des fremden Prozesses) gilt als "nein".
    """
    import ctypes
    from ctypes import wintypes

    try:
        if kernel32 is None or advapi32 is None:
            kernel32, advapi32 = _win_security_dlls()

        pid = wintypes.ULONG(0)
        if not kernel32.GetNamedPipeServerProcessId(pipe_handle, ctypes.byref(pid)):
            return False
        if not pid.value:
            return False

        process = kernel32.OpenProcess(_WIN_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not process:
            return False
        try:
            server = _win_process_user_sid(process, kernel32, advapi32)
        finally:
            kernel32.CloseHandle(process)
        if server is None:
            return False

        # GetCurrentProcess liefert ein Pseudo-Handle, das nicht geschlossen wird.
        own = _win_process_user_sid(kernel32.GetCurrentProcess(), kernel32, advapi32)
        if own is None:
            return False
        return bool(advapi32.EqualSid(server[1], own[1]))
    except Exception:
        return False


class _WinPipe:
    """Client-Ende einer Named Pipe mit überlappter E/A (nur Windows).

    - Geöffnet mit SECURITY_SQOS_PRESENT | SECURITY_IDENTIFICATION.
    - Der Serverprozess muss dem eigenen Benutzer gehören (sonst DiscordIPCError).
    - Lesen und Schreiben haben eine Frist; ein Server, der nie liest, kann
      den Thread nicht dauerhaft in WriteFile festhalten (CancelIoEx).

    Die E/A läuft über das CPython-Modul _winapi – dieselben Aufrufe, die auch
    multiprocessing.connection.PipeConnection verwendet.
    """

    def __init__(self, path, timeout=DISCORD_IPC_TIMEOUT, cancel_event=None, winapi=None, owner_check=None):
        if winapi is None:
            import _winapi as winapi
        self._api = winapi
        self.timeout = timeout
        self._cancel_event = cancel_event
        self._handle = None
        # Wirft OSError, wenn die Pipe fehlt oder belegt ist (INVALID_HANDLE_VALUE).
        self._handle = winapi.CreateFile(
            path, _WIN_GENERIC_READ | _WIN_GENERIC_WRITE, 0, 0, _WIN_OPEN_EXISTING, _WIN_PIPE_OPEN_FLAGS, 0
        )
        try:
            check = _win_pipe_server_is_current_user if owner_check is None else owner_check
            if not check(self._handle):
                raise DiscordIPCError("Discord-Pipe gehört einem anderen Benutzer.")
        except BaseException:
            self.close()
            raise

    def _require_handle(self):
        if self._handle is None:
            raise DiscordIPCError("Discord-Pipe wurde geschlossen.")
        return self._handle

    def _finish(self, ov, err, timeout=None, cancellable=True):
        """Wartet (mit Frist) auf eine überlappte Operation; liefert (Bytes, Fehlercode).

        Abbruch und Fristablauf beenden die Operation über CancelIoEx (ov.cancel());
        das Abbruch-Ereignis wird alle DISCORD_IPC_POLL_INTERVAL Sekunden geprüft.
        Mit cancellable=False zählt nur die Frist (Abschiedsnachricht beim Beenden).
        """
        try:
            if err == _WIN_ERROR_IO_PENDING:
                deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
                while True:
                    remaining = deadline - time.monotonic()
                    cancelled = cancellable and self._cancel_event is not None and self._cancel_event.is_set()
                    if cancelled or remaining <= 0:
                        ov.cancel()
                        break
                    wait_ms = max(1, int(min(remaining, DISCORD_IPC_POLL_INTERVAL) * 1000))
                    if self._api.WaitForMultipleObjects([ov.event], False, wait_ms) != _WIN_WAIT_TIMEOUT:
                        break
        except BaseException:
            ov.cancel()
            raise
        finally:
            # Erst zurückkehren, wenn der Kernel die Operation wirklich beendet
            # (oder abgebrochen) hat – vorher dürfen die Puffer nicht freigegeben werden.
            transferred, err = ov.GetOverlappedResult(True)
        return transferred, err

    def bytes_available(self):
        """Anzahl der ohne Blockieren lesbaren Bytes (OSError, wenn die Pipe zu ist)."""
        return self._api.PeekNamedPipe(self._require_handle(), 0)[0]

    def read(self, size):
        ov, err = self._api.ReadFile(self._require_handle(), size, overlapped=True)
        transferred, err = self._finish(ov, err)
        if err == _WIN_ERROR_OPERATION_ABORTED:
            raise DiscordIPCError("Zeitüberschreitung beim Lesen von der Discord-Pipe.")
        data = ov.getbuffer() or b""
        return bytes(data[:transferred])

    def write(self, data, timeout=None, cancellable=True):
        ov, err = self._api.WriteFile(self._require_handle(), bytes(data), overlapped=True)
        transferred, err = self._finish(ov, err, timeout=timeout, cancellable=cancellable)
        if err == _WIN_ERROR_OPERATION_ABORTED:
            raise DiscordIPCError("Zeitüberschreitung beim Schreiben auf die Discord-Pipe.")
        return transferred

    def close(self):
        handle, self._handle = self._handle, None
        if handle is not None:
            try:
                self._api.CloseHandle(handle)
            except Exception:
                pass


# --- POSIX: Besitzer der Gegenstelle -------------------------------------------
def _getpeereid_uid(fd, libc=None):
    """Effektive UID der Gegenstelle über getpeereid(3) (macOS/BSD); sonst None."""
    import ctypes

    try:
        if libc is None:
            libc = ctypes.CDLL(None, use_errno=True)
        getpeereid = libc.getpeereid
    except (OSError, AttributeError):
        return None
    # int getpeereid(int s, uid_t *euid, gid_t *egid); uid_t/gid_t sind dort 32 Bit ohne Vorzeichen.
    uid = ctypes.c_uint32(0)
    gid = ctypes.c_uint32(0)
    try:
        getpeereid.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)]
        getpeereid.restype = ctypes.c_int
    except (AttributeError, TypeError):
        pass
    try:
        if getpeereid(fd, ctypes.byref(uid), ctypes.byref(gid)) != 0:
            return None
    except Exception:
        return None
    return uid.value


def _is_private_directory(path):
    """True, wenn das Verzeichnis dem Benutzer gehört und nur er darin schreiben darf."""
    import stat
    try:
        st = os.stat(path)
    except (OSError, ValueError, TypeError):
        return False
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not (st.st_mode & 0o022)


class DiscordIPCConnection:
    def __init__(self, path, timeout=DISCORD_IPC_TIMEOUT, cancel_event=None):
        self.path = path
        self.timeout = timeout
        self.cancel_event = cancel_event
        self.is_win = (sys.platform == "win32")
        self.handle = None
        self.sock = None
        if self.is_win:
            # Prüft vor dem Handshake, dass der Pipe-Server dem eigenen Benutzer gehört.
            self.handle = _WinPipe(path, timeout=timeout, cancel_event=cancel_event)
        else:
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                self.sock.settimeout(timeout)
                self.sock.connect(path)
                self._verify_peer()
            except Exception:
                self.close()
                raise

    @classmethod
    def from_socket(cls, sock, timeout=DISCORD_IPC_TIMEOUT, cancel_event=None):
        """Verpackt einen bereits verbundenen Socket (z. B. für Tests)."""
        conn = cls.__new__(cls)
        conn.path = None
        conn.timeout = timeout
        conn.cancel_event = cancel_event
        conn.is_win = False
        conn.handle = None
        conn.sock = sock
        return conn

    # --- Sicherheit ---------------------------------------------------------
    def _peer_uid(self):
        """UID des Prozesses am anderen Ende; None, wenn das System sie nicht verrät."""
        if sys.platform.startswith("linux"):
            so_peercred = getattr(socket, "SO_PEERCRED", None)
            if so_peercred is None:
                return None
            # struct ucred (Linux): pid_t pid; uid_t uid; gid_t gid – uid/gid ohne
            # Vorzeichen, sonst würden UIDs ab 2^31 nie übereinstimmen.
            fmt = "iII"
            try:
                creds = self.sock.getsockopt(socket.SOL_SOCKET, so_peercred, struct.calcsize(fmt))
                _pid, uid, _gid = struct.unpack(fmt, creds)
            except (OSError, struct.error):
                return None
            return uid
        # macOS/BSD: SO_PEERCRED fehlt oder hat ein anderes Layout -> getpeereid(3).
        return _getpeereid_uid(self.sock.fileno())

    def _verify_peer(self):
        # Die Gegenstelle muss dem eigenen Benutzer gehören. Sonst könnte ein
        # anderer lokaler Benutzer z. B. in /tmp einen gefälschten Socket ablegen.
        uid = self._peer_uid()
        if uid is None:
            # Ohne Auskunft des Kernels zählt nur der Ort: Der Socket muss in einem
            # Verzeichnis liegen, in dem ausschließlich der eigene Benutzer Dateien
            # anlegen darf (z. B. $XDG_RUNTIME_DIR oder das private $TMPDIR von
            # macOS). In /tmp könnte jeder den Socket untergeschoben haben.
            if not (self.path and _is_private_directory(os.path.dirname(os.path.abspath(self.path)))):
                raise DiscordIPCError("Besitzer des Discord-Sockets lässt sich nicht prüfen.")
            return
        if uid != os.getuid():
            raise DiscordIPCError("Discord-Socket gehört einem anderen Benutzer.")

    # --- Rohdaten -----------------------------------------------------------
    def _check_cancelled(self):
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise DiscordIPCError("Abgebrochen.")

    def _win_bytes_available(self):
        try:
            return self.handle.bytes_available()
        except OSError as e:
            raise DiscordIPCError("Discord-Pipe wurde geschlossen.") from e

    def _recv_some(self, size, wait):
        """Liest bis zu `size` Bytes; None bei Zeitablauf, b"" bei Verbindungsende."""
        if self.is_win:
            # Ein blockierendes read() auf der Pipe hätte kein Timeout –
            # deshalb erst per PeekNamedPipe prüfen, ob Daten anliegen.
            avail = self._win_bytes_available()
            if avail <= 0:
                time.sleep(min(max(wait, 0.0), 0.02))
                return None
            return self.handle.read(min(size, avail))
        try:
            self.sock.settimeout(max(wait, 0.001))
            return self.sock.recv(size)
        except socket.timeout:
            return None
        except OSError as e:
            # ECONNRESET, EBADF nach close(): für Aufrufer ein Verbindungsfehler wie jeder andere
            raise DiscordIPCError(f"Verbindung zu Discord unterbrochen ({type(e).__name__}).") from e

    def _recv_exact(self, size, deadline):
        buf = bytearray()
        while len(buf) < size:
            self._check_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DiscordIPCError("Zeitüberschreitung beim Warten auf Discord.")
            chunk = self._recv_some(size - len(buf), min(remaining, DISCORD_IPC_POLL_INTERVAL))
            if chunk is None:
                continue
            if not chunk:
                raise DiscordIPCError("Discord hat die Verbindung geschlossen.")
            buf += chunk
        return bytes(buf)

    def sendall(self, data, timeout=None, cancellable=True):
        """Schreibt alle Bytes; bricht bei Fristablauf oder gesetztem Abbruch-Ereignis ab.

        Liest die Gegenstelle nicht (voller Puffer), blockiert der Aufruf höchstens
        DISCORD_IPC_POLL_INTERVAL Sekunden am Stück, bevor Abbruch und Frist erneut
        geprüft werden. cancellable=False ignoriert das Abbruch-Ereignis – nur für
        die kurze Abschiedsnachricht beim Beenden, die ihre eigene knappe Frist hat.
        """
        timeout = self.timeout if timeout is None else timeout
        deadline = time.monotonic() + timeout
        view = memoryview(data)
        while len(view):
            if cancellable:
                self._check_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DiscordIPCError("Zeitüberschreitung beim Schreiben an Discord.")
            try:
                if self.is_win:
                    # Jeder einzelne Schreibvorgang hat in _WinPipe eine Frist; zusätzlich
                    # begrenzt die Schleife die Summe aller Teil-Schreibvorgänge.
                    written = self.handle.write(view, timeout=remaining, cancellable=cancellable)
                    if not written:
                        raise DiscordIPCError("Schreiben auf die Discord-Pipe fehlgeschlagen.")
                else:
                    self.sock.settimeout(max(min(remaining, DISCORD_IPC_POLL_INTERVAL), 0.001))
                    try:
                        written = self.sock.send(view)
                    except socket.timeout:
                        continue
            except OSError as e:
                # EPIPE/ECONNRESET (Discord beendet), EBADF: nie als nackter OSError zum Aufrufer
                raise DiscordIPCError(f"Verbindung zu Discord unterbrochen ({type(e).__name__}).") from e
            view = view[written:]

    def recv(self, size):
        """Liest bis zu `size` Bytes (mit Timeout)."""
        deadline = time.monotonic() + self.timeout
        while True:
            self._check_cancelled()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DiscordIPCError("Zeitüberschreitung beim Warten auf Discord.")
            chunk = self._recv_some(size, min(remaining, DISCORD_IPC_POLL_INTERVAL))
            if chunk is not None:
                return chunk

    def has_data(self):
        """True, wenn ohne Blockieren gelesen werden kann (Daten oder Verbindungsende)."""
        if self.is_win:
            return self._win_bytes_available() > 0
        import select
        if hasattr(select, "poll"):
            # select.select() scheitert mit ValueError, sobald die Deskriptor-Nummer
            # FD_SETSIZE (1024) erreicht; poll() kennt diese Grenze nicht.
            try:
                poller = select.poll()
                poller.register(self.sock.fileno(), select.POLLIN | select.POLLPRI)
                return bool(poller.poll(0))
            except (OSError, ValueError):
                return True  # Socket bereits geschlossen: der nächste Lesevorgang meldet es
        # Ohne poll(): einen Blick in den Empfangspuffer werfen, ohne zu blockieren.
        self.sock.setblocking(False)
        try:
            self.sock.recv(1, socket.MSG_PEEK)
            return True
        except (BlockingIOError, InterruptedError):
            return False
        except OSError:
            return True  # Verbindungsfehler: der nächste Lesevorgang meldet ihn
        finally:
            self.sock.settimeout(self.timeout)

    # --- Frames -------------------------------------------------------------
    def send_frame(self, opcode, payload, timeout=None, cancellable=True):
        try:
            data = json.dumps(payload).encode("utf-8")
        except (TypeError, ValueError, RecursionError) as e:
            raise DiscordIPCError(f"Nachricht an Discord nicht darstellbar ({type(e).__name__}).") from e
        self.sendall(struct.pack("<II", opcode, len(data)) + data, timeout=timeout, cancellable=cancellable)

    def recv_frame(self, timeout=None):
        """Liest genau einen Frame und liefert (Opcode, dict)."""
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        header = self._recv_exact(8, deadline)
        opcode, length = struct.unpack("<II", header)
        if length > DISCORD_IPC_MAX_PAYLOAD:
            raise DiscordIPCError(f"Discord-Frame zu groß ({length} Bytes).")
        raw = self._recv_exact(length, deadline) if length else b""
        if not raw:
            return opcode, {}
        try:
            data = _json_loads(raw)
        except ValueError as e:
            raise DiscordIPCError(f"Ungültige Daten von Discord: {e}") from e
        if not isinstance(data, dict):
            raise DiscordIPCError("Ungültige Daten von Discord.")
        return opcode, data

    def _handle_control_frame(self, opcode, data):
        """Beantwortet PING, meldet CLOSE; True, wenn der Frame damit erledigt ist."""
        if opcode == DISCORD_OP_PING:
            self.send_frame(DISCORD_OP_PONG, data)
            return True
        if opcode == DISCORD_OP_CLOSE:
            reason = _discord_clean_text(data.get("message"), 120) or "ohne Angabe"
            raise DiscordIPCError(f"Discord hat die Verbindung beendet ({reason}).")
        return opcode != DISCORD_OP_FRAME

    def read_response(self, nonce=None, timeout=None):
        """Wartet auf die nächste (zur Nonce passende) Antwort und liefert sie als dict."""
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise DiscordIPCError("Zeitüberschreitung beim Warten auf Discord.")
            opcode, data = self.recv_frame(remaining)
            if self._handle_control_frame(opcode, data):
                continue
            if nonce is not None and data.get("nonce") != nonce:
                continue
            return data

    def drain(self, max_frames=32):
        """Verarbeitet anstehende Frames (PING/CLOSE/Events), ohne zu blockieren."""
        for _ in range(max_frames):
            if not self.has_data():
                return
            opcode, data = self.recv_frame()
            self._handle_control_frame(opcode, data)

    def handshake(self, client_id):
        """Führt den Handshake aus und liefert die (ungeprüften) Benutzerdaten."""
        self.send_frame(DISCORD_OP_HANDSHAKE, {"v": 1, "client_id": str(client_id)})
        resp = self.read_response()
        if resp.get("evt") != "READY":
            raise DiscordIPCError("Ungültige Antwort beim Discord-Handshake.")
        data = resp.get("data")
        user = data.get("user") if isinstance(data, dict) else None
        return user if isinstance(user, dict) else {}

    def close(self):
        try:
            if self.handle is not None:
                self.handle.close()
            if self.sock is not None:
                self.sock.close()
        except Exception:
            pass


def _is_own_discord_socket(path):
    """Nur echte Sockets akzeptieren, die dem aktuellen Benutzer gehören.

    lstat statt stat: ein Symlink namens "discord-ipc-N" (den in /tmp jeder
    anlegen kann) wird nicht verfolgt und damit nie akzeptiert.
    """
    import stat
    try:
        st = os.lstat(path)
    except (OSError, ValueError):
        return False
    return stat.S_ISSOCK(st.st_mode) and st.st_uid == os.getuid()


def find_discord_sockets():
    """Alle in Frage kommenden Discord-IPC-Endpunkte in Suchreihenfolge."""
    if sys.platform == "win32":
        found = []
        for i in range(10):
            pipe_name = rf"\\.\pipe\discord-ipc-{i}"
            if os.path.exists(pipe_name):
                found.append(pipe_name)
        return found

    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    base_dirs = [
        runtime_dir,
        os.path.join(runtime_dir, "app", "com.discordapp.Discord"),
        os.path.join(runtime_dir, "snap.discord"),
        os.path.expanduser("~/.var/app/com.discordapp.Discord/sandbox"),
        os.path.join(runtime_dir, "app", "dev.vencord.Vesktop"),
        os.path.join(runtime_dir, "app", "io.github.spacingbat3.webcord"),
    ]
    for var in ("TMPDIR", "TMP", "TEMP"):
        tmp_dir = os.environ.get(var)
        if tmp_dir:
            base_dirs.append(tmp_dir)
    base_dirs.append("/tmp")

    found = []
    for i in range(10):
        for base in base_dirs:
            path = os.path.join(base, f"discord-ipc-{i}")
            if path not in found and _is_own_discord_socket(path):
                found.append(path)
    return found


def find_discord_socket():
    sockets = find_discord_sockets()
    return sockets[0] if sockets else None


def open_discord_connection(client_id, cancel_event=None):
    """Verbindet sich mit der ersten antwortenden Discord-Instanz.

    Liefert (Verbindung, Benutzerdaten) oder None, wenn gar kein Socket existiert.
    Verwaiste Sockets (z. B. nach einem Discord-Absturz) werden übersprungen.
    """
    last_error = None
    for path in find_discord_sockets():
        if cancel_event is not None and cancel_event.is_set():
            raise DiscordIPCError("Abgebrochen.")
        conn = None
        try:
            conn = DiscordIPCConnection(path, cancel_event=cancel_event)
            user = conn.handshake(client_id)
            return conn, user
        except Exception as e:
            last_error = e
            log.debug("Discord-IPC: %s antwortet nicht: %s", os.path.basename(str(path)), log_exc(e))
            if conn is not None:
                conn.close()
    if last_error is not None:
        if isinstance(last_error, DiscordIPCError):
            raise last_error
        raise DiscordIPCError(str(last_error)) from last_error
    return None


def _is_path_inside(path, root):
    try:
        path = os.path.realpath(path)
        root = os.path.realpath(root)
        return path == root or os.path.commonpath([path, root]) == root
    except (OSError, ValueError):
        return False


def _child_process_env(environ=None, frozen=None):
    """Umgebung für fremde Programme (z. B. Discord); None = unverändert erben.

    Im PyInstaller-Build/AppImage zeigt LD_LIBRARY_PATH auf die mitgelieferten
    Bibliotheken. Ein damit gestartetes System-Programm würde diese statt
    seiner eigenen laden und abstürzen (oder Fremdcode laden). PyInstaller
    sichert den ursprünglichen Wert in LD_LIBRARY_PATH_ORIG (fehlt, wenn die
    Variable vorher nicht gesetzt war); AppRun stellt zusätzlich Pfade unter
    $APPDIR voran – beide Anteile werden hier entfernt.
    """
    environ = os.environ if environ is None else environ
    frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    appdir = environ.get("APPDIR") or ""
    if os.name != "posix" or not (frozen or appdir):
        return None

    env = dict(environ)
    if frozen:
        value = env.get("LD_LIBRARY_PATH_ORIG")
    else:
        value = env.get("LD_LIBRARY_PATH")
    entries = []
    for entry in (value or "").split(":"):
        # Leere Einträge bedeuten "aktuelles Verzeichnis" und werden nie weitergegeben.
        if not entry:
            continue
        if appdir and os.path.isabs(appdir) and _is_path_inside(entry, appdir):
            continue
        entries.append(entry)
    if entries:
        env["LD_LIBRARY_PATH"] = ":".join(entries)
    else:
        env.pop("LD_LIBRARY_PATH", None)
    return env


def _spawn_detached(args):
    """Startet einen Prozess losgelöst von YPlayer, ohne auf ihn zu warten."""
    kwargs = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    child_env = _child_process_env()
    if child_env is not None:
        kwargs["env"] = child_env
    if sys.platform == "win32":
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(args, **kwargs)


def _flatpak_discord_installed():
    candidates = [
        "/var/lib/flatpak/app/com.discordapp.Discord",
        os.path.expanduser("~/.local/share/flatpak/app/com.discordapp.Discord"),
    ]
    return any(os.path.isdir(p) for p in candidates)


def launch_discord_app():
    import shutil

    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        if local_app:
            for folder in ("Discord", "DiscordPTB", "DiscordCanary"):
                discord_exe = os.path.join(local_app, folder, "Update.exe")
                if os.path.isfile(discord_exe):
                    try:
                        _spawn_detached([discord_exe, "--processStart", f"{folder}.exe"])
                        return True
                    except Exception as e:
                        log.debug("Discord-Start über %s fehlgeschlagen: %s", folder, log_exc(e))
        try:
            os.startfile("discord:")
            return True
        except Exception as e:
            log.debug("Discord-Start über das Protokoll discord: fehlgeschlagen: %s", log_exc(e))
        return False

    # Flatpak nur verwenden, wenn Discord dort wirklich installiert ist –
    # sonst meldet "flatpak run" einen Fehler und die native App würde nie probiert.
    flatpak = shutil.which("flatpak")
    if flatpak and _flatpak_discord_installed():
        try:
            _spawn_detached([flatpak, "run", "com.discordapp.Discord"])
            return True
        except Exception as e:
            log.debug("Discord-Start über Flatpak fehlgeschlagen: %s", log_exc(e))

    for name in ("discord", "Discord"):
        exe = shutil.which(name)
        if not exe:
            continue
        try:
            _spawn_detached([exe])
            return True
        except Exception as e:
            log.debug("Discord-Start über %s fehlgeschlagen: %s", name, log_exc(e))

    return False


class DiscordLoginWorker(QThread):
    status_updated = pyqtSignal(str)
    finished = pyqtSignal(bool, dict, str)

    LAUNCH_WAIT_SECONDS = 14.0

    def __init__(self, client_id=DISCORD_CLIENT_ID):
        super().__init__()
        _use_worker_stack(self)
        self.client_id = str(client_id)
        self._cancel_event = threading.Event()

    def cancel(self):
        """Bricht die Anmeldung ab (thread-sicher, kehrt sofort zurück)."""
        self._cancel_event.set()

    def is_cancelled(self):
        return self._cancel_event.is_set()

    def stop(self, wait_ms=1500):
        self.cancel()
        return self.wait(wait_ms)

    def run(self):
        try:
            success, user, message = self._login()
        except Exception as e:
            log.warning("Discord-Anmeldung fehlgeschlagen: %s", log_exc(e), exc_info=log.isEnabledFor(logging.DEBUG))
            success, user, message = False, {}, f"Verbindungsfehler zu Discord: {e}"
        if self.is_cancelled():
            success, user, message = False, {}, "Anmeldung abgebrochen."
        log.info("Discord-Anmeldung beendet: %s", "erfolgreich" if success else "nicht angemeldet")
        self.finished.emit(success, user, message)

    def _login(self):
        cancelled = (False, {}, "Anmeldung abgebrochen.")

        self.status_updated.emit("Suche nach aktiver Discord-Instanz...")
        if not find_discord_sockets():
            self.status_updated.emit("Discord ist nicht gestartet. Starte Discord Desktop-App...")
            if not launch_discord_app():
                return False, {}, "Discord konnte nicht automatisch gestartet werden. Bitte starte Discord manuell."

            deadline = time.monotonic() + self.LAUNCH_WAIT_SECONDS
            while time.monotonic() < deadline:
                if self._cancel_event.wait(0.6):
                    return cancelled
                if find_discord_sockets():
                    break

        if self.is_cancelled():
            return cancelled

        self.status_updated.emit("Verbinde mit lokalem Discord IPC-Socket...")
        try:
            result = open_discord_connection(self.client_id, cancel_event=self._cancel_event)
        except Exception as e:
            if self.is_cancelled():
                return cancelled
            log.warning("Discord-Anmeldung: Verbindungsfehler: %s", log_exc(e))
            return False, {}, f"Verbindungsfehler zu Discord: {e}"
        if result is None:
            return False, {}, "Keine aktive Discord-Instanz gefunden. Bitte öffne Discord und versuche es erneut."

        conn, raw_user = result
        conn.close()

        user = sanitize_discord_user(raw_user)
        if not user:
            return False, {}, "Ungültige Antwort beim Discord-Handshake."
        if self.is_cancelled():
            return cancelled

        name = user.get("global_name") or user.get("username") or "Benutzer"
        self.status_updated.emit(f"Angemeldet als {name}. Lade Avatar...")
        av_path = download_discord_avatar(user["id"], user.get("avatar"))
        if av_path:
            user["avatar_path"] = av_path
        user["logged_in_at"] = int(time.time())
        # Gespeichert wird im UI-Thread (on_discord_login_finished), damit ein
        # Abbruch in letzter Sekunde keine Sitzung auf der Platte hinterlässt.
        return True, user, f"Erfolgreich als {name} angemeldet!"


# -----------------------------------------------------------------------------
# Discord Rich Presence Engine (Asynchron, Thread-Safe & Robust)
# -----------------------------------------------------------------------------
class DiscordRPCWorker(QThread):
    connection_changed = pyqtSignal(bool)
    user_authenticated = pyqtSignal(dict)

    def __init__(self, client_id=DISCORD_CLIENT_ID):
        super().__init__()
        _use_worker_stack(self)
        self.client_id = str(client_id)
        self.enabled = True
        self.running = True
        self.sock = None
        self.is_connected = False
        self.current_activity = None
        self._lock = threading.Lock()
        self._wake_event = threading.Event()
        self._stop_event = threading.Event()
        self._reset_backoff = False
        # True, solange eine eigene Nachricht nur teilweise geschrieben sein kann: dann lässt sich auf
        # dieser Verbindung nichts mehr senden (auch kein Abschied), ohne den Rahmen zu zerstören
        self._mid_frame = False

    def set_enabled(self, enabled):
        with self._lock:
            self.enabled = bool(enabled)
            self._reset_backoff = True
        self._wake_event.set()

    def update_track(self, track, is_playing, position_ms=0, duration_ms=0):
        activity = build_discord_activity(track, is_playing, position_ms, duration_ms) if track else None
        with self._lock:
            self.current_activity = activity
        self._wake_event.set()

    def clear_track(self):
        with self._lock:
            self.current_activity = None
        self._wake_event.set()

    def request_avatar(self, user):
        """Lädt den Avatar im Hintergrund und meldet ihn über user_authenticated.

        Der erneut gesendete Datensatz trägt "avatar_path"; so bleibt der
        UI-Thread frei von Netzwerkzugriffen.
        """
        user = sanitize_discord_user(user)
        if not user:
            return None

        def fetch():
            try:
                path = download_discord_avatar(user["id"], user.get("avatar"))
                if path and not self._stop_event.is_set():
                    self.user_authenticated.emit(dict(user, avatar_path=path))
            except Exception as e:
                log.debug("Discord-Avatar konnte nicht geladen werden: %s", log_exc(e))

        thread = threading.Thread(target=fetch, name="yplayer-discord-avatar", daemon=True)
        thread.start()
        return thread

    def stop(self):
        with self._lock:
            self.running = False
        # Unterbricht auch laufende Lesevorgänge, damit das Beenden nicht hängt
        self._stop_event.set()
        self._wake_event.set()
        self.wait(2000)

    def run(self):
        last_sent_activity = None
        next_connect_at = 0.0
        reconnect_delay = DISCORD_RECONNECT_MIN

        try:
            while True:
                with self._lock:
                    running = self.running
                    enabled = self.enabled
                    target_activity = self.current_activity
                    if self._reset_backoff:
                        self._reset_backoff = False
                        next_connect_at = 0.0
                        reconnect_delay = DISCORD_RECONNECT_MIN
                if not running:
                    break

                if not enabled:
                    if self.is_connected:
                        self._clear_activity()
                        self._disconnect()
                    last_sent_activity = None
                    self._wake_event.wait(timeout=3.0)
                    self._wake_event.clear()
                    continue

                # Verbindung prüfen / aufbauen (mit wachsendem Abstand)
                if not self.is_connected:
                    now = time.monotonic()
                    if now >= next_connect_at:
                        if self._find_and_connect():
                            last_sent_activity = None
                            reconnect_delay = DISCORD_RECONNECT_MIN
                        else:
                            next_connect_at = now + reconnect_delay
                            reconnect_delay = min(reconnect_delay * 2, DISCORD_RECONNECT_MAX)

                if self.is_connected:
                    # PINGs beantworten und bemerken, wenn Discord beendet wurde
                    success = self._service_connection()
                    if success and target_activity != last_sent_activity:
                        if target_activity:
                            success = self._send_activity(target_activity)
                        else:
                            success = self._clear_activity()
                        if success:
                            last_sent_activity = target_activity
                    if not success:
                        if self._stop_event.is_set() and not self._mid_frame:
                            # stop() hat nur das Warten (auf die Antwort, auf Daten) abgebrochen: die
                            # Verbindung steht noch, der Abschied unten löscht die Aktivität ausdrücklich
                            break
                        self._disconnect()
                        last_sent_activity = None
                        next_connect_at = time.monotonic() + DISCORD_RECONNECT_MIN

                self._wake_event.wait(timeout=4.0)
                self._wake_event.clear()
        finally:
            # Sauberes Ende: Aktivität löschen und Socket schließen. Die Nachricht ist
            # ein Versuch mit knapper Frist und ohne Warten auf die Antwort; nimmt ein
            # hängendes Discord sie nicht sofort an, entfällt sie (das Schließen der
            # Verbindung entfernt die Aktivität ebenfalls).
            if self.is_connected and not self._mid_frame:
                self._set_activity(None, wait_reply=False, timeout=DISCORD_IPC_EXIT_TIMEOUT, cancellable=False)
            self._disconnect()

    def _find_and_connect(self):
        try:
            result = open_discord_connection(self.client_id, cancel_event=self._stop_event)
        except Exception as e:
            log.debug("Discord-IPC: Verbindungsaufbau fehlgeschlagen: %s", log_exc(e))
            return False
        if result is None:
            return False
        self._on_ready(*result)
        return True

    def _connect(self, path):
        conn = None
        try:
            conn = DiscordIPCConnection(path, cancel_event=self._stop_event)
            raw_user = conn.handshake(self.client_id)
        except Exception as e:
            log.debug("Discord-IPC: Handshake fehlgeschlagen: %s", log_exc(e))
            if conn is not None:
                conn.close()
            return False
        self._on_ready(conn, raw_user)
        return True

    def _on_ready(self, conn, raw_user):
        self.sock = conn
        self.is_connected = True
        self._mid_frame = False
        log.info("Discord-IPC verbunden (%s)", os.path.basename(str(getattr(conn, "path", None) or "Socket")))
        user = sanitize_discord_user(raw_user)
        if user:
            self.user_authenticated.emit(user)
        self.connection_changed.emit(True)

    def _service_connection(self):
        if not self.sock or not self.is_connected:
            return False
        try:
            self.sock.drain()
            return True
        except Exception as e:
            log.info("Discord-IPC: Verbindung verloren: %s", log_exc(e))
            return False

    def _set_activity(self, activity, wait_reply=True, timeout=None, cancellable=True):
        if not self.sock or not self.is_connected:
            return False
        try:
            nonce = str(uuid.uuid4())
            req = {
                "cmd": "SET_ACTIVITY",
                "args": {
                    "pid": os.getpid(),
                    "activity": activity
                },
                "nonce": nonce
            }
            self._mid_frame = True
            self.sock.send_frame(DISCORD_OP_FRAME, req, timeout=timeout, cancellable=cancellable)
            self._mid_frame = False
            if wait_reply:
                resp = self.sock.read_response(nonce=nonce)
                if resp.get("evt") == "ERROR":
                    # Verbindung ist intakt, Discord lehnt nur diese Aktivität ab –
                    # nicht in einer Schleife erneut senden.
                    err = resp.get("data") if isinstance(resp.get("data"), dict) else {}
                    reason = _discord_clean_text(err.get("message"), 200)
                    _eprint(f"Discord hat die Aktivität abgelehnt: {reason}")
                    log.warning("Discord hat die Aktivität abgelehnt: %s", reason)
            return True
        except Exception as e:
            log.info("Discord-IPC: Aktivität konnte nicht gesendet werden: %s", log_exc(e))
            return False

    def _send_activity(self, activity):
        return self._set_activity(activity)

    def _clear_activity(self):
        return self._set_activity(None)

    def _disconnect(self):
        was_connected = self.is_connected
        self.is_connected = False
        if self.sock:
            try:
                self.sock.close()
            except Exception as e:
                log.debug("Discord-IPC: Fehler beim Schließen: %s", log_exc(e))
            self.sock = None
        if was_connected:
            log.info("Discord-IPC getrennt")
            self.connection_changed.emit(False)


# -----------------------------------------------------------------------------
# Track-Zeile
# -----------------------------------------------------------------------------
class TrackRowWidget(QWidget):
    play_requested = pyqtSignal(dict)
    queue_requested = pyqtSignal(dict)
    fav_requested = pyqtSignal(dict)
    remove_requested = pyqtSignal(dict)

    def __init__(self, track, is_queue=False, is_playing=False, is_fav=False):
        super().__init__()
        self.track = track if isinstance(track, dict) else {}
        self.is_queue = is_queue
        self.is_playing = is_playing
        self.is_fav = is_fav
        self.init_ui()

    def _text(self, key, default=""):
        # Metadaten stammen von YouTube bzw. aus JSON-Dateien: None/Zahlen abfangen
        value = self.track.get(key)
        if value is None or value == "":
            return default
        return value if isinstance(value, str) else str(value)

    def init_ui(self):
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(14)

        self.thumb_label = QLabel()
        self.thumb_label.setFixedSize(58, 36)
        self.thumb_label.setStyleSheet("background-color: #141720; border: 1px solid #1f232f; border-radius: 6px;")
        self.thumb_label.setScaledContents(True)
        layout.addWidget(self.thumb_label)

        info_layout = QVBoxLayout()
        info_layout.setSpacing(2)

        title_color = "#38bdf8" if self.is_playing else "#f8fafc"
        self.title_lbl = QLabel()
        # Fremdtexte niemals als Rich-Text/HTML interpretieren
        self.title_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.title_lbl.setText(self._text("title"))
        self.title_lbl.setStyleSheet(f"font-weight: 600; font-size: 13px; color: {title_color};")
        self.title_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.title_lbl.setWordWrap(False)

        self.artist_lbl = QLabel()
        self.artist_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.artist_lbl.setText(self._text("uploader"))
        self.artist_lbl.setStyleSheet("font-size: 11px; color: #8e99ac;")

        info_layout.addWidget(self.title_lbl)
        info_layout.addWidget(self.artist_lbl)
        layout.addLayout(info_layout, 1)

        dur_lbl = QLabel()
        dur_lbl.setTextFormat(Qt.TextFormat.PlainText)
        dur_lbl.setText(self._text("duration", "--:--"))
        dur_lbl.setStyleSheet("color: #64748b; font-size: 11px; font-family: monospace;")
        dur_lbl.setFixedWidth(52)
        dur_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(dur_lbl)

        self.play_btn = QPushButton()
        self.play_btn.setObjectName("btn_row_play")
        self.play_btn.setFixedSize(32, 32)
        self.play_btn.setIcon(IconFactory.play("#f8fafc", 16))
        self.play_btn.setIconSize(QSize(14, 14))
        self.play_btn.setToolTip("Abspielen")
        self.play_btn.clicked.connect(lambda: self.play_requested.emit(self.track))
        layout.addWidget(self.play_btn)

        if not self.is_queue:
            self.queue_btn = QPushButton()
            self.queue_btn.setObjectName("btn_row_icon")
            self.queue_btn.setFixedSize(32, 32)
            self.queue_btn.setIcon(IconFactory.plus("#8e99ac", 16))
            self.queue_btn.setIconSize(QSize(14, 14))
            self.queue_btn.setToolTip("Zur Warteschlange hinzufügen")
            self.queue_btn.clicked.connect(lambda: self.queue_requested.emit(self.track))
            layout.addWidget(self.queue_btn)

            self.fav_btn = QPushButton()
            self.fav_btn.setObjectName("btn_row_icon")
            self.fav_btn.setFixedSize(32, 32)
            self.update_fav_icon(self.is_fav)
            self.fav_btn.setToolTip("Favorit")
            self.fav_btn.clicked.connect(lambda: self.fav_requested.emit(self.track))
            layout.addWidget(self.fav_btn)
        else:
            self.del_btn = QPushButton()
            self.del_btn.setObjectName("btn_row_icon")
            self.del_btn.setFixedSize(32, 32)
            self.del_btn.setIcon(IconFactory.trash("#8e99ac", 16))
            self.del_btn.setIconSize(QSize(14, 14))
            self.del_btn.setToolTip("Aus Warteschlange entfernen")
            self.del_btn.clicked.connect(lambda: self.remove_requested.emit(self.track))
            layout.addWidget(self.del_btn)

    def update_fav_icon(self, is_fav):
        self.is_fav = is_fav
        if not hasattr(self, "fav_btn"):
            # Warteschlangen-Zeilen besitzen keinen Favoriten-Button
            return
        if self.is_fav:
            self.fav_btn.setIcon(IconFactory.heart(filled=True, color="#38bdf8", size=16))
            self.fav_btn.setStyleSheet("border-color: #38bdf8; background-color: rgba(56, 189, 248, 0.12);")
        else:
            self.fav_btn.setIcon(IconFactory.heart(filled=False, color="#8e99ac", size=16))
            self.fav_btn.setStyleSheet("")

    def set_thumbnail(self, pixmap):
        if pixmap is None or pixmap.isNull():
            return
        try:
            self.thumb_label.setPixmap(pixmap)
        except RuntimeError:
            # Zeile wurde inzwischen von Qt gelöscht (Liste neu aufgebaut)
            pass


# -----------------------------------------------------------------------------
# Hauptfenster
# -----------------------------------------------------------------------------
class YPlayerWindow(QMainWindow):
    thumb_loaded_signal = pyqtSignal(str, bytes)
    # Bereits im Pool-Thread dekodierte & verkleinerte Thumbnails (entlastet den UI-Thread)
    thumb_image_signal = pyqtSignal(str, QImage)
    # Steuerbefehle an den Player laufen über diese Signale (siehe _player_do)
    _player_play = pyqtSignal()
    _player_pause = pyqtSignal()
    _player_stop = pyqtSignal()
    _player_set_source = pyqtSignal(QUrl)
    _player_set_position = pyqtSignal("qint64")
    # Erst main() schaltet die Notbremse beim Beenden ein (Tests schließen viele Fenster)
    exit_watchdog_enabled = False

    THUMB_CACHE_MAX = 400        # Maximale Anzahl Pixmaps im Speicher (LRU)
    THUMB_MAX_EDGE = 240         # Thumbnails werden vor dem Cachen verkleinert
    THUMB_RETRY_SECONDS = 30     # Frühestens dann wird ein Thumbnail erneut angefordert
    POPULATE_BATCH = 100         # Zeilen-Widgets pro Durchlauf (Rest folgt asynchron)

    def __init__(self):
        super().__init__()
        self.setWindowTitle("YPlayer")
        self.resize(1160, 760)
        self.setMinimumSize(960, 640)

        # State
        self.queue = []
        self.current_index = -1
        self.favorites = normalize_tracks(load_json(FAVORITES_FILE, []), limit=FAVORITES_MAX)
        self.history = normalize_tracks(load_json(HISTORY_FILE, []), limit=HISTORY_MAX)
        self.repeat_mode = "off"
        self.is_shuffle = False
        self.is_seeking = False
        self.cached_pixmaps = {}
        self._thumb_waiters = {}        # Track-ID -> WeakSet wartender Zeilen
        self._thumb_requested_at = {}   # Track-ID -> Zeitpunkt der letzten Anfrage
        self._worker_tokens = {}        # Worker-Attribut -> aktuelle Anfrage-Nummer
        self._retired_workers = []      # Abgelöste, aber noch laufende Worker
        self.search_results = []

        # Einstellungen (Dateien können beschädigt/manipuliert sein -> validieren)
        self.settings = self._sanitize_settings(load_json(SETTINGS_FILE, None))
        self.google_account_info = self._sanitize_google_account(load_json(GOOGLE_ACCOUNT_FILE, None))

        # Google / YTMusic Instanz (Auto-Login standardmäßig AUS)
        if self.settings.get("google_auto_login", False):
            self.yt_instance = build_ytmusic_from_saved()
        else:
            self.yt_instance = None

        # Audio-Engine
        self.player = QMediaPlayer()
        self.audio_output = QAudioOutput()
        self.player.setAudioOutput(self.audio_output)
        self.audio_output.setVolume(0.8)

        self.player.positionChanged.connect(self.on_position_changed)
        self.player.durationChanged.connect(self.on_duration_changed)
        self.player.playbackStateChanged.connect(self.on_playback_state_changed)
        self.player.mediaStatusChanged.connect(self.on_media_status_changed)
        self.player.errorOccurred.connect(self.on_player_error)
        # Direkte Qt-Verbindungen zu den Slots des Players: beim Auslösen gibt PyQt die GIL frei.
        self._wired_player = self.player
        self._player_play.connect(self.player.play)
        self._player_pause.connect(self.player.pause)
        self._player_stop.connect(self.player.stop)
        self._player_set_source.connect(self.player.setSource)
        self._player_set_position.connect(self.player.setPosition)
        # Verschwindet das Ausgabegerät (Kopfhörer ab, Bluetooth weg), auf das neue Standardgerät wechseln
        self.media_devices = QMediaDevices(self)
        self.media_devices.audioOutputsChanged.connect(self.on_audio_outputs_changed)
        # Wächter: bemerkt, wenn Wiedergabe oder Download nicht mehr vorankommen
        self._watchdog_timer = QTimer(self)
        self._watchdog_timer.setInterval(PLAYBACK_WATCHDOG_INTERVAL_MS)
        self._watchdog_timer.timeout.connect(self._watchdog_tick)
        self._watchdog_timer.start()

        # Threading
        self.thread_pool = QThreadPool()
        self.thread_pool.setMaxThreadCount(4)
        _use_worker_stack(self.thread_pool)
        # Eigener Pool für Thumbnails: hängende Bild-Abrufe dürfen weder das Vorladen
        # des nächsten Titels noch die Cache-Bereinigung blockieren.
        self.thumb_pool = QThreadPool()
        self.thumb_pool.setMaxThreadCount(4)
        _use_worker_stack(self.thumb_pool)
        self._thumb_prune_at = None     # Zeitpunkt der letzten Thumbnail-Cache-Bereinigung
        self.thumb_loaded_signal.connect(self.on_thumb_loaded)
        self.thumb_image_signal.connect(self._apply_thumbnail)

        self.search_worker = None
        self.download_worker = None
        self.google_account_worker = None
        self.google_worker = None

        self.discord_user = load_discord_session()
        if not (isinstance(self.discord_user, dict)
                and self.discord_user.get("id") and isinstance(self.discord_user.get("username"), str)):
            self.discord_user = None

        # Discord Rich Presence Engine
        self.discord_worker = DiscordRPCWorker()
        # Nur mit eingeschalteter Rich Presence UND angemeldetem Discord-Konto
        # verbinden - im Gast-Modus wird Discord gar nicht erst angesprochen.
        self._sync_discord_worker_enabled()
        self.discord_worker.connection_changed.connect(self.on_discord_connection_changed)
        self.discord_worker.user_authenticated.connect(self.on_discord_user_authenticated)
        self.discord_worker.start()

        self.init_ui()
        self.apply_theme()
        self.setup_shortcuts()
        self.update_google_status_ui()
        self.update_discord_account_ui()

        # Start auf dem Home-Bildschirm oder Discord-Login falls nicht angemeldet
        if self.discord_user:
            self.switch_view(PAGE_HOME)
        else:
            self.switch_view(PAGE_DISCORD_LOGIN)

    @staticmethod
    def _sanitize_tracks(data, dedupe=True):
        """Bereinigt Track-Listen aus Dateien/Netzwerk (siehe normalize_track)."""
        return normalize_tracks(data, dedupe=dedupe)

    @staticmethod
    def _sanitize_google_account(data):
        """google_account.json kann beschädigt/manipuliert sein: nur ein Dict mit sicherem Avatar-Pfad."""
        if not isinstance(data, dict):
            return None
        info = {}
        for key, value in data.items():
            if not isinstance(key, str) or len(key) > ACCOUNT_TEXT_MAX:
                continue
            if key == "avatar_path":
                if _safe_google_avatar_path(value) is not None:
                    info[key] = value
            elif isinstance(value, str):
                info[key] = _clean_account_value(key, value)
            elif value is None or isinstance(value, (int, float, bool)):
                info[key] = value
        return info

    @staticmethod
    def _sanitize_settings(data):
        """Stellt sicher, dass die Einstellungen ein Dict mit gültigen Typen sind."""
        defaults = {"discord_rpc": True, "google_auto_login": False}
        if not isinstance(data, dict):
            return dict(defaults)
        settings = dict(data)
        for key, default in defaults.items():
            if not isinstance(settings.get(key), bool):
                settings[key] = default
        # Browser der Google-Anmeldung: nur vorhandene Schlüssel prüfen (fehlend = "auto")
        for key in ("google_browser", "google_browser_last"):
            if key in settings:
                settings[key] = sanitize_google_browser(settings[key])
        if "google_browser_profile" in settings:
            settings["google_browser_profile"] = sanitize_google_browser_profile(settings["google_browser_profile"])
        return settings

    def init_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        split_layout = QHBoxLayout()
        split_layout.setSpacing(0)

        # =====================================================================
        # 1. Sidebar (Minimalistisches Studio-Design)
        # =====================================================================
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(240)
        sb_layout = QVBoxLayout(sidebar)
        sb_layout.setContentsMargins(18, 22, 18, 18)
        sb_layout.setSpacing(8)

        logo_box = QHBoxLayout()
        logo_box.setSpacing(6)
        brand_lbl = QLabel("YPLAYER")
        brand_lbl.setObjectName("brand_label")
        dot_lbl = QLabel("●")
        dot_lbl.setStyleSheet("color: #38bdf8; font-size: 14px;")
        logo_box.addWidget(brand_lbl)
        logo_box.addWidget(dot_lbl)
        logo_box.addStretch()
        sb_layout.addLayout(logo_box)
        sb_layout.addSpacing(10)

        # Google Account & Status-Karte
        self.google_card = QFrame()
        self.google_card.setObjectName("google_card")
        gc_layout = QVBoxLayout(self.google_card)
        gc_layout.setContentsMargins(12, 10, 12, 10)
        gc_layout.setSpacing(6)

        gc_top = QHBoxLayout()
        gc_top.setSpacing(8)

        self.google_avatar_lbl = QLabel()
        self.google_avatar_lbl.setFixedSize(32, 32)
        self.google_avatar_lbl.setStyleSheet("background-color: #1a1e2b; border: 1px solid #282e40; border-radius: 16px;")
        self.google_avatar_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        gc_top.addWidget(self.google_avatar_lbl)

        gc_names = QVBoxLayout()
        gc_names.setSpacing(1)

        self.lbl_google_username = QLabel("GOOGLE KONTO")
        self.lbl_google_username.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_google_username.setStyleSheet("font-size: 11px; font-weight: 700; color: #f8fafc;")

        self.lbl_google_handle = QLabel("Nicht angemeldet")
        self.lbl_google_handle.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_google_handle.setStyleSheet("font-size: 10px; color: #8e99ac;")

        gc_names.addWidget(self.lbl_google_username)
        gc_names.addWidget(self.lbl_google_handle)
        gc_top.addLayout(gc_names, 1)

        self.btn_google_autologin = QPushButton("AUS")
        self.btn_google_autologin.setObjectName("btn_google_autologin")
        self.btn_google_autologin.setFixedSize(36, 22)
        self.btn_google_autologin.setToolTip("Automatische Anmeldung beim Programmstart ein-/ausschalten")
        self.btn_google_autologin.clicked.connect(self.toggle_google_auto_login)
        gc_top.addWidget(self.btn_google_autologin)

        gc_layout.addLayout(gc_top)

        self.lbl_google_status = QLabel("GOOGLE: NICHT ANGEMELDET")
        self.lbl_google_status.setObjectName("status_indicator")
        self.lbl_google_status.setStyleSheet("font-size: 10px; font-weight: 700; color: #64748b; letter-spacing: 0.5px;")
        gc_layout.addWidget(self.lbl_google_status)

        self.btn_google_auth = QPushButton("MIT GOOGLE ANMELDEN")
        self.btn_google_auth.setObjectName("btn_account_action")
        self.btn_google_auth.clicked.connect(self.handle_google_auth)
        gc_layout.addWidget(self.btn_google_auth)

        sb_layout.addWidget(self.google_card)

        # Discord Account & Rich Presence Status-Karte
        self.discord_card = QFrame()
        self.discord_card.setObjectName("discord_card")
        dc_layout = QVBoxLayout(self.discord_card)
        dc_layout.setContentsMargins(12, 10, 12, 10)
        dc_layout.setSpacing(6)

        dc_top = QHBoxLayout()
        dc_top.setSpacing(8)

        self.discord_avatar_lbl = QLabel()
        self.discord_avatar_lbl.setFixedSize(32, 32)
        self.discord_avatar_lbl.setStyleSheet("background-color: #1a1e2b; border: 1px solid #282e40; border-radius: 16px;")
        self.discord_avatar_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        dc_top.addWidget(self.discord_avatar_lbl)

        dc_names = QVBoxLayout()
        dc_names.setSpacing(1)

        self.lbl_discord_username = QLabel("DISCORD KONTO")
        self.lbl_discord_username.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_discord_username.setStyleSheet("font-size: 11px; font-weight: 700; color: #f8fafc;")

        self.lbl_discord_handle = QLabel("Nicht angemeldet")
        self.lbl_discord_handle.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_discord_handle.setStyleSheet("font-size: 10px; color: #8e99ac;")

        dc_names.addWidget(self.lbl_discord_username)
        dc_names.addWidget(self.lbl_discord_handle)
        dc_top.addLayout(dc_names, 1)

        self.btn_discord_toggle = QPushButton("AN")
        self.btn_discord_toggle.setObjectName("btn_discord_toggle")
        self.btn_discord_toggle.setFixedSize(34, 22)
        self.btn_discord_toggle.setToolTip("Rich Presence aktivieren / stummschalten")
        self.btn_discord_toggle.clicked.connect(self.toggle_discord_rpc)
        dc_top.addWidget(self.btn_discord_toggle)

        dc_layout.addLayout(dc_top)

        self.lbl_discord_status = QLabel("DISCORD: BEREIT")
        self.lbl_discord_status.setObjectName("discord_status_indicator")
        self.lbl_discord_status.setStyleSheet("font-size: 10px; font-weight: 700; color: #8e99ac; letter-spacing: 0.5px;")
        dc_layout.addWidget(self.lbl_discord_status)

        self.btn_discord_auth = QPushButton("MIT DISCORD ANMELDEN")
        self.btn_discord_auth.setObjectName("btn_account_action")
        self.btn_discord_auth.clicked.connect(self.handle_discord_auth_click)
        dc_layout.addWidget(self.btn_discord_auth)

        sb_layout.addWidget(self.discord_card)

        sb_layout.addSpacing(14)

        # Navigation
        lbl_nav = QLabel("M E D I A T H E K")
        lbl_nav.setObjectName("section_eyebrow")
        sb_layout.addWidget(lbl_nav)

        self.btn_nav_home = QPushButton("  Home")
        self.btn_nav_home.setIcon(IconFactory.home("#38bdf8", 18))
        self.btn_nav_home.setIconSize(QSize(18, 18))
        self.btn_nav_home.setObjectName("nav_button")
        self.btn_nav_home.clicked.connect(lambda: self.switch_view(PAGE_HOME))
        sb_layout.addWidget(self.btn_nav_home)

        self.btn_nav_search = QPushButton("  Suche && Entdecken")
        self.btn_nav_search.setIcon(IconFactory.search("#8e99ac", 18))
        self.btn_nav_search.setIconSize(QSize(18, 18))
        self.btn_nav_search.setObjectName("nav_button")
        self.btn_nav_search.clicked.connect(lambda: self.switch_view(PAGE_SEARCH))
        sb_layout.addWidget(self.btn_nav_search)

        self.btn_nav_playlists = QPushButton("  Meine Playlists")
        self.btn_nav_playlists.setIcon(IconFactory.playlist("#8e99ac", 18))
        self.btn_nav_playlists.setIconSize(QSize(18, 18))
        self.btn_nav_playlists.setObjectName("nav_button")
        self.btn_nav_playlists.clicked.connect(self.open_playlists_view)
        sb_layout.addWidget(self.btn_nav_playlists)

        self.btn_nav_albums = QPushButton("  Meine Alben")
        self.btn_nav_albums.setIcon(IconFactory.disc("#8e99ac", 18))
        self.btn_nav_albums.setIconSize(QSize(18, 18))
        self.btn_nav_albums.setObjectName("nav_button")
        self.btn_nav_albums.clicked.connect(self.open_albums_view)
        sb_layout.addWidget(self.btn_nav_albums)

        self.btn_nav_liked = QPushButton("  Lieblingslieder")
        self.btn_nav_liked.setIcon(IconFactory.heart(filled=True, color="#38bdf8", size=18))
        self.btn_nav_liked.setIconSize(QSize(18, 18))
        self.btn_nav_liked.setObjectName("nav_button")
        self.btn_nav_liked.clicked.connect(self.open_liked_songs_view)
        sb_layout.addWidget(self.btn_nav_liked)

        sb_layout.addSpacing(14)

        lbl_local = QLabel("L O K A L")
        lbl_local.setObjectName("section_eyebrow")
        sb_layout.addWidget(lbl_local)

        self.btn_nav_queue = QPushButton(f"  Warteschlange ({len(self.queue)})")
        self.btn_nav_queue.setIcon(IconFactory.queue("#8e99ac", 18))
        self.btn_nav_queue.setIconSize(QSize(18, 18))
        self.btn_nav_queue.setObjectName("nav_button")
        self.btn_nav_queue.clicked.connect(lambda: self.switch_view(PAGE_QUEUE))
        sb_layout.addWidget(self.btn_nav_queue)

        self.btn_nav_favs = QPushButton(f"  Favoriten ({len(self.favorites)})")
        self.btn_nav_favs.setIcon(IconFactory.heart(filled=False, color="#8e99ac", size=18))
        self.btn_nav_favs.setIconSize(QSize(18, 18))
        self.btn_nav_favs.setObjectName("nav_button")
        self.btn_nav_favs.clicked.connect(lambda: self.switch_view(PAGE_FAVORITES))
        sb_layout.addWidget(self.btn_nav_favs)

        self.btn_nav_hist = QPushButton("  Verlauf")
        self.btn_nav_hist.setIcon(IconFactory.history("#8e99ac", 18))
        self.btn_nav_hist.setIconSize(QSize(18, 18))
        self.btn_nav_hist.setObjectName("nav_button")
        self.btn_nav_hist.clicked.connect(lambda: self.switch_view(PAGE_HISTORY))
        sb_layout.addWidget(self.btn_nav_hist)

        self.nav_buttons = {
            PAGE_HOME: self.btn_nav_home,
            PAGE_SEARCH: self.btn_nav_search,
            PAGE_PLAYLISTS: self.btn_nav_playlists,
            PAGE_ALBUMS: self.btn_nav_albums,
            PAGE_LIKED: self.btn_nav_liked,
            PAGE_QUEUE: self.btn_nav_queue,
            PAGE_FAVORITES: self.btn_nav_favs,
            PAGE_HISTORY: self.btn_nav_hist,
        }

        sb_layout.addStretch()

        lbl_quick = QLabel("E N T D E C K E N")
        lbl_quick.setObjectName("section_eyebrow")
        sb_layout.addWidget(lbl_quick)

        genres = [
            ("Charts", "Top Charts 2026"),
            ("Lofi Beats", "Lofi Hip Hop chill beats"),
            ("Rock Classics", "Rock Classics"),
            ("Synthwave", "Synthwave Retrowave"),
            ("Gaming EDM", "Gaming Music EDM")
        ]
        for name, query in genres:
            chip = QPushButton(name)
            chip.setObjectName("btn_genre")
            chip.clicked.connect(lambda checked, q=query: self.trigger_quick_search(q))
            sb_layout.addWidget(chip)

        sidebar_scroll = QScrollArea()
        sidebar_scroll.setObjectName("sidebar_scroll")
        sidebar_scroll.setFixedWidth(240)
        sidebar_scroll.setWidgetResizable(True)
        sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        sidebar_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        sidebar_scroll.setWidget(sidebar)

        split_layout.addWidget(sidebar_scroll)

        # =====================================================================
        # 2. Main Content Stack
        # =====================================================================
        self.content_stack = QStackedWidget()
        self.content_stack.setObjectName("content_area")

        # Page 0: HOME-Bildschirm (Statischer robuster Aufbau)
        self.setup_home_view()
        self.content_stack.addWidget(self.view_home)

        # Page 1: Suche & Entdecken
        view_search = QWidget()
        vs_layout = QVBoxLayout(view_search)
        vs_layout.setContentsMargins(32, 24, 32, 20)
        vs_layout.setSpacing(16)

        search_bar = QHBoxLayout()
        search_bar.setSpacing(10)
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Titel, Interpret, Album oder YouTube-URL suchen...")
        self.search_input.setObjectName("search_input")
        self.search_input.returnPressed.connect(self.start_search)
        search_bar.addWidget(self.search_input)

        btn_search = QPushButton("Suchen")
        btn_search.setObjectName("btn_primary")
        btn_search.setFixedWidth(90)
        btn_search.clicked.connect(self.start_search)
        search_bar.addWidget(btn_search)
        vs_layout.addLayout(search_bar)

        s_header = QHBoxLayout()
        self.lbl_search_header = QLabel("SUCHERGEBNISSE")
        self.lbl_search_header.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_search_header.setObjectName("section_title")
        s_header.addWidget(self.lbl_search_header)
        s_header.addStretch()

        btn_play_all = QPushButton("Alle abspielen")
        btn_play_all.setObjectName("btn_secondary")
        btn_play_all.clicked.connect(self.play_all_search_results)
        s_header.addWidget(btn_play_all)
        vs_layout.addLayout(s_header)

        self.list_search = QListWidget()
        self.list_search.setObjectName("track_list")
        self.list_search.itemDoubleClicked.connect(self.on_search_item_double_clicked)
        vs_layout.addWidget(self.list_search)
        self.content_stack.addWidget(view_search)

        # Page 2: Google Playlists Übersicht
        view_playlists = QWidget()
        vp_layout = QVBoxLayout(view_playlists)
        vp_layout.setContentsMargins(32, 24, 32, 20)
        vp_layout.setSpacing(16)

        p_header = QHBoxLayout()
        self.lbl_playlists_title = QLabel("MEINE GOOGLE PLAYLISTS")
        self.lbl_playlists_title.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_playlists_title.setObjectName("section_title")
        p_header.addWidget(self.lbl_playlists_title)
        p_header.addStretch()

        btn_refresh_p = QPushButton("Aktualisieren")
        btn_refresh_p.setObjectName("btn_secondary")
        btn_refresh_p.clicked.connect(self.open_playlists_view)
        p_header.addWidget(btn_refresh_p)
        vp_layout.addLayout(p_header)

        self.list_playlists = QListWidget()
        self.list_playlists.setObjectName("track_list")
        self.list_playlists.itemClicked.connect(self.on_playlist_item_clicked)
        vp_layout.addWidget(self.list_playlists)
        self.content_stack.addWidget(view_playlists)

        # Page 3: Playlist Detail
        view_pdetail = QWidget()
        vpd_layout = QVBoxLayout(view_pdetail)
        vpd_layout.setContentsMargins(32, 24, 32, 20)
        vpd_layout.setSpacing(16)

        pd_header = QHBoxLayout()
        btn_back_p = QPushButton(" Zurück")
        btn_back_p.setObjectName("btn_secondary")
        btn_back_p.setIcon(IconFactory.arrow_left("#94a3b8", 16))
        btn_back_p.setIconSize(QSize(14, 14))
        btn_back_p.clicked.connect(lambda: self.switch_view(PAGE_PLAYLISTS))
        pd_header.addWidget(btn_back_p)

        self.lbl_pdetail_title = QLabel("PLAYLIST INHALT")
        self.lbl_pdetail_title.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_pdetail_title.setObjectName("section_title")
        pd_header.addWidget(self.lbl_pdetail_title)
        pd_header.addStretch()

        btn_play_all_p = QPushButton("Alle abspielen")
        btn_play_all_p.setObjectName("btn_primary")
        btn_play_all_p.clicked.connect(self.play_all_playlist_tracks)
        pd_header.addWidget(btn_play_all_p)
        vpd_layout.addLayout(pd_header)

        self.list_pdetail = QListWidget()
        self.list_pdetail.setObjectName("track_list")
        self.list_pdetail.itemDoubleClicked.connect(self.on_pdetail_item_double_clicked)
        vpd_layout.addWidget(self.list_pdetail)
        self.content_stack.addWidget(view_pdetail)

        # Page 4: Google Alben Übersicht
        view_albums = QWidget()
        va_layout = QVBoxLayout(view_albums)
        va_layout.setContentsMargins(32, 24, 32, 20)
        va_layout.setSpacing(16)

        a_header = QHBoxLayout()
        self.lbl_albums_title = QLabel("MEINE GOOGLE ALBEN")
        self.lbl_albums_title.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_albums_title.setObjectName("section_title")
        a_header.addWidget(self.lbl_albums_title)
        a_header.addStretch()

        btn_refresh_a = QPushButton("Aktualisieren")
        btn_refresh_a.setObjectName("btn_secondary")
        btn_refresh_a.clicked.connect(self.open_albums_view)
        a_header.addWidget(btn_refresh_a)
        va_layout.addLayout(a_header)

        self.list_albums = QListWidget()
        self.list_albums.setObjectName("track_list")
        self.list_albums.itemClicked.connect(self.on_album_item_clicked)
        va_layout.addWidget(self.list_albums)
        self.content_stack.addWidget(view_albums)

        # Page 5: Album Detail
        view_adetail = QWidget()
        vad_layout = QVBoxLayout(view_adetail)
        vad_layout.setContentsMargins(32, 24, 32, 20)
        vad_layout.setSpacing(16)

        ad_header = QHBoxLayout()
        btn_back_a = QPushButton(" Zurück")
        btn_back_a.setObjectName("btn_secondary")
        btn_back_a.setIcon(IconFactory.arrow_left("#94a3b8", 16))
        btn_back_a.setIconSize(QSize(14, 14))
        btn_back_a.clicked.connect(lambda: self.switch_view(PAGE_ALBUMS))
        ad_header.addWidget(btn_back_a)

        self.lbl_adetail_title = QLabel("ALBUM TITEL")
        self.lbl_adetail_title.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_adetail_title.setObjectName("section_title")
        ad_header.addWidget(self.lbl_adetail_title)
        ad_header.addStretch()

        btn_play_all_a = QPushButton("Alle abspielen")
        btn_play_all_a.setObjectName("btn_primary")
        btn_play_all_a.clicked.connect(self.play_all_album_tracks)
        ad_header.addWidget(btn_play_all_a)
        vad_layout.addLayout(ad_header)

        self.list_adetail = QListWidget()
        self.list_adetail.setObjectName("track_list")
        self.list_adetail.itemDoubleClicked.connect(self.on_adetail_item_double_clicked)
        vad_layout.addWidget(self.list_adetail)
        self.content_stack.addWidget(view_adetail)

        # Page 6: Lieblingslieder
        view_liked = QWidget()
        vl_layout = QVBoxLayout(view_liked)
        vl_layout.setContentsMargins(32, 24, 32, 20)
        vl_layout.setSpacing(16)

        l_header = QHBoxLayout()
        self.lbl_liked_title = QLabel("LIEBLINGSLIEDER")
        self.lbl_liked_title.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_liked_title.setObjectName("section_title")
        l_header.addWidget(self.lbl_liked_title)
        l_header.addStretch()

        btn_play_all_l = QPushButton("Alle abspielen")
        btn_play_all_l.setObjectName("btn_primary")
        btn_play_all_l.clicked.connect(self.play_all_liked_tracks)
        l_header.addWidget(btn_play_all_l)
        vl_layout.addLayout(l_header)

        self.list_liked = QListWidget()
        self.list_liked.setObjectName("track_list")
        self.list_liked.itemDoubleClicked.connect(self.on_liked_item_double_clicked)
        vl_layout.addWidget(self.list_liked)
        self.content_stack.addWidget(view_liked)

        # Page 7: Warteschlange
        view_queue = QWidget()
        vq_layout = QVBoxLayout(view_queue)
        vq_layout.setContentsMargins(32, 24, 32, 20)
        vq_layout.setSpacing(16)

        q_header = QHBoxLayout()
        self.lbl_queue_title = QLabel("WARTESCHLANGE")
        self.lbl_queue_title.setObjectName("section_title")
        q_header.addWidget(self.lbl_queue_title)
        q_header.addStretch()

        btn_clear_q = QPushButton("Leeren")
        btn_clear_q.setObjectName("btn_secondary")
        btn_clear_q.clicked.connect(self.clear_queue)
        q_header.addWidget(btn_clear_q)
        vq_layout.addLayout(q_header)

        self.list_queue = QListWidget()
        self.list_queue.setObjectName("track_list")
        self.list_queue.itemDoubleClicked.connect(self.on_queue_item_double_clicked)
        vq_layout.addWidget(self.list_queue)
        self.content_stack.addWidget(view_queue)

        # Page 8: Lokale Favoriten
        view_favs = QWidget()
        vf_layout = QVBoxLayout(view_favs)
        vf_layout.setContentsMargins(32, 24, 32, 20)
        vf_layout.setSpacing(16)

        f_header = QHBoxLayout()
        self.lbl_favs_title = QLabel("LOKALE FAVORITEN")
        self.lbl_favs_title.setObjectName("section_title")
        f_header.addWidget(self.lbl_favs_title)
        f_header.addStretch()

        btn_play_all_f = QPushButton("Alle abspielen")
        btn_play_all_f.setObjectName("btn_primary")
        btn_play_all_f.clicked.connect(self.play_all_favorites)
        f_header.addWidget(btn_play_all_f)
        vf_layout.addLayout(f_header)

        self.list_favs = QListWidget()
        self.list_favs.setObjectName("track_list")
        self.list_favs.itemDoubleClicked.connect(self.on_fav_item_double_clicked)
        vf_layout.addWidget(self.list_favs)
        self.content_stack.addWidget(view_favs)

        # Page 9: Verlauf
        view_hist = QWidget()
        vh_layout = QVBoxLayout(view_hist)
        vh_layout.setContentsMargins(32, 24, 32, 20)
        vh_layout.setSpacing(16)

        h_header = QHBoxLayout()
        lbl_h_title = QLabel("WIEDERGABEVERLAUF")
        lbl_h_title.setObjectName("section_title")
        h_header.addWidget(lbl_h_title)
        h_header.addStretch()

        btn_clear_h = QPushButton("Leeren")
        btn_clear_h.setObjectName("btn_secondary")
        btn_clear_h.clicked.connect(self.clear_history)
        h_header.addWidget(btn_clear_h)
        vh_layout.addLayout(h_header)

        self.list_hist = QListWidget()
        self.list_hist.setObjectName("track_list")
        self.list_hist.itemDoubleClicked.connect(self.on_hist_item_double_clicked)
        vh_layout.addWidget(self.list_hist)
        self.content_stack.addWidget(view_hist)

        # Page 10: Discord Login View
        self.setup_discord_login_view()
        self.content_stack.addWidget(self.view_discord_login)

        split_layout.addWidget(self.content_stack, 1)
        main_layout.addLayout(split_layout, 1)

        # =====================================================================
        # 3. Bottom Player Bar
        # =====================================================================
        player_bar = QFrame()
        player_bar.setObjectName("player_bar")
        player_bar.setFixedHeight(94)
        pb_layout = QHBoxLayout(player_bar)
        pb_layout.setContentsMargins(24, 12, 24, 12)
        pb_layout.setSpacing(20)

        left_box = QHBoxLayout()
        left_box.setSpacing(14)

        self.current_thumb = QLabel()
        self.current_thumb.setFixedSize(58, 58)
        self.current_thumb.setStyleSheet("background-color: #141720; border: 1px solid #232733; border-radius: 6px;")
        self.current_thumb.setScaledContents(True)
        left_box.addWidget(self.current_thumb)

        meta_box = QVBoxLayout()
        meta_box.setSpacing(3)
        meta_box.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        self.current_title_lbl = QLabel("Kein Titel ausgewählt")
        self.current_title_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.current_title_lbl.setStyleSheet("font-weight: 700; font-size: 14px; color: #f8fafc;")
        self.current_title_lbl.setFixedWidth(230)
        self.current_title_lbl.setWordWrap(False)

        self.current_artist_lbl = QLabel("Bereit zum Abspielen")
        self.current_artist_lbl.setTextFormat(Qt.TextFormat.PlainText)
        self.current_artist_lbl.setStyleSheet("font-size: 12px; color: #8e99ac;")
        self.current_artist_lbl.setFixedWidth(230)

        meta_box.addWidget(self.current_title_lbl)
        meta_box.addWidget(self.current_artist_lbl)
        left_box.addLayout(meta_box)

        self.btn_fav_current = QPushButton()
        self.btn_fav_current.setObjectName("btn_ctrl_round")
        self.btn_fav_current.setFixedSize(36, 36)
        self.btn_fav_current.setIcon(IconFactory.heart(filled=False, color="#8e99ac", size=18))
        self.btn_fav_current.setIconSize(QSize(18, 18))
        self.btn_fav_current.setToolTip("Zu Favoriten hinzufügen (F)")
        self.btn_fav_current.clicked.connect(self.toggle_current_favorite)
        left_box.addWidget(self.btn_fav_current)

        pb_layout.addLayout(left_box)

        center_box = QVBoxLayout()
        center_box.setSpacing(6)
        center_box.setAlignment(Qt.AlignmentFlag.AlignCenter)

        ctrl_row = QHBoxLayout()
        ctrl_row.setSpacing(14)
        ctrl_row.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.btn_shuffle = QPushButton()
        self.btn_shuffle.setObjectName("btn_ctrl_round")
        self.btn_shuffle.setFixedSize(36, 36)
        self.btn_shuffle.setIcon(IconFactory.shuffle("#8e99ac", 18))
        self.btn_shuffle.setIconSize(QSize(18, 18))
        self.btn_shuffle.setToolTip("Zufallswiedergabe")
        self.btn_shuffle.clicked.connect(self.toggle_shuffle)
        ctrl_row.addWidget(self.btn_shuffle)

        self.btn_prev = QPushButton()
        self.btn_prev.setObjectName("btn_ctrl_round")
        self.btn_prev.setFixedSize(38, 38)
        self.btn_prev.setIcon(IconFactory.prev("#cbd5e1", 20))
        self.btn_prev.setIconSize(QSize(18, 18))
        self.btn_prev.setToolTip("Vorheriger Titel (P)")
        self.btn_prev.clicked.connect(self.play_prev)
        ctrl_row.addWidget(self.btn_prev)

        self.btn_play_pause = QPushButton()
        self.btn_play_pause.setObjectName("btn_play_main")
        self.btn_play_pause.setFixedSize(50, 50)
        self.btn_play_pause.setIcon(IconFactory.play("#090a0f", 22))
        self.btn_play_pause.setIconSize(QSize(20, 20))
        self.btn_play_pause.setToolTip("Wiedergabe / Pause (Leertaste)")
        self.btn_play_pause.clicked.connect(self.toggle_play_pause)
        ctrl_row.addWidget(self.btn_play_pause)

        self.btn_next = QPushButton()
        self.btn_next.setObjectName("btn_ctrl_round")
        self.btn_next.setFixedSize(38, 38)
        self.btn_next.setIcon(IconFactory.next("#cbd5e1", 20))
        self.btn_next.setIconSize(QSize(18, 18))
        self.btn_next.setToolTip("Nächster Titel (N)")
        self.btn_next.clicked.connect(self.play_next)
        ctrl_row.addWidget(self.btn_next)

        self.btn_repeat = QPushButton()
        self.btn_repeat.setObjectName("btn_ctrl_round")
        self.btn_repeat.setFixedSize(36, 36)
        self.btn_repeat.setIcon(IconFactory.repeat("#8e99ac", 18, one=False))
        self.btn_repeat.setIconSize(QSize(18, 18))
        self.btn_repeat.setToolTip("Wiederholungsmodus")
        self.btn_repeat.clicked.connect(self.toggle_repeat)
        ctrl_row.addWidget(self.btn_repeat)

        center_box.addLayout(ctrl_row)

        time_row = QHBoxLayout()
        time_row.setSpacing(10)

        self.lbl_elapsed = QLabel("0:00")
        self.lbl_elapsed.setStyleSheet("font-size: 11px; color: #64748b; font-family: monospace;")
        time_row.addWidget(self.lbl_elapsed)

        self.slider_progress = QSlider(Qt.Orientation.Horizontal)
        self.slider_progress.setObjectName("progress_slider")
        self.slider_progress.setRange(0, 1000)
        self.slider_progress.sliderMoved.connect(self.on_seek_moved)
        self.slider_progress.sliderReleased.connect(self.on_seek_released)
        self.slider_progress.actionTriggered.connect(self.on_seek_action)
        time_row.addWidget(self.slider_progress)

        self.lbl_total = QLabel("0:00")
        self.lbl_total.setStyleSheet("font-size: 11px; color: #64748b; font-family: monospace;")
        time_row.addWidget(self.lbl_total)

        center_box.addLayout(time_row)
        pb_layout.addLayout(center_box, 1)

        right_box = QHBoxLayout()
        right_box.setSpacing(12)

        self.lbl_stream_status = QLabel("BEREIT")
        self.lbl_stream_status.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_stream_status.setStyleSheet("font-size: 11px; color: #64748b; font-weight: 700; letter-spacing: 0.5px;")
        right_box.addWidget(self.lbl_stream_status)

        self.btn_mute = QPushButton()
        self.btn_mute.setObjectName("btn_ctrl_round")
        self.btn_mute.setFixedSize(36, 36)
        self.btn_mute.setIcon(IconFactory.volume(muted=False, color="#8e99ac", size=18))
        self.btn_mute.setIconSize(QSize(18, 18))
        self.btn_mute.setToolTip("Stummschalten (M)")
        self.btn_mute.clicked.connect(self.toggle_mute)
        right_box.addWidget(self.btn_mute)

        self.slider_vol = QSlider(Qt.Orientation.Horizontal)
        self.slider_vol.setObjectName("vol_slider")
        self.slider_vol.setFixedWidth(86)
        self.slider_vol.setRange(0, 100)
        self.slider_vol.setValue(80)
        self.slider_vol.valueChanged.connect(self.on_volume_changed)
        right_box.addWidget(self.slider_vol)

        pb_layout.addLayout(right_box)
        main_layout.addWidget(player_bar)

    # -------------------------------------------------------------------------
    # Home-Bildschirm (Stabiler Aufbau & Live-Aktualisierung)
    # -------------------------------------------------------------------------
    def setup_home_view(self):
        self.view_home = QScrollArea()
        self.view_home.setObjectName("home_scroll")
        self.view_home.setWidgetResizable(True)
        self.view_home.setFrameShape(QFrame.Shape.NoFrame)

        home_container = QWidget()
        home_container.setObjectName("home_container")
        self.home_layout = QVBoxLayout(home_container)
        self.home_layout.setContentsMargins(36, 28, 36, 28)
        self.home_layout.setSpacing(22)

        # 1. Begrüßungs-Header
        header_box = QVBoxLayout()
        header_box.setSpacing(4)
        self.lbl_home_greeting = QLabel("Guten Tag")
        self.lbl_home_greeting.setStyleSheet("font-size: 26px; font-weight: 800; color: #f8fafc; letter-spacing: -0.5px;")
        self.lbl_home_sub = QLabel("Bereit für deine Musik")
        self.lbl_home_sub.setStyleSheet("font-size: 13px; color: #7e8b9f;")
        header_box.addWidget(self.lbl_home_greeting)
        header_box.addWidget(self.lbl_home_sub)
        self.home_layout.addLayout(header_box)

        # 2. Schnellzugriff-Karten (3 Spalten x 2 Zeilen)
        lbl_sec_quick = QLabel("SCHNELLZUGRIFF")
        lbl_sec_quick.setObjectName("section_eyebrow")
        self.home_layout.addWidget(lbl_sec_quick)

        grid_cards = QGridLayout()
        grid_cards.setSpacing(12)

        c_liked, self.lbl_card_liked_sub = self.create_quick_card(
            IconFactory.heart, filled=True, icon_color="#38bdf8",
            title="Lieblingslieder",
            desc="Aus YouTube Music",
            on_click=self.open_liked_songs_view
        )
        grid_cards.addWidget(c_liked, 0, 0)

        c_pl, self.lbl_card_playlists_sub = self.create_quick_card(
            IconFactory.playlist, filled=False, icon_color="#38bdf8",
            title="Meine Playlists",
            desc="Persönliche Listen",
            on_click=self.open_playlists_view
        )
        grid_cards.addWidget(c_pl, 0, 1)

        c_alb, self.lbl_card_albums_sub = self.create_quick_card(
            IconFactory.disc, filled=False, icon_color="#38bdf8",
            title="Meine Alben",
            desc="Gespeicherte Alben",
            on_click=self.open_albums_view
        )
        grid_cards.addWidget(c_alb, 0, 2)

        c_queue, self.lbl_card_queue_sub = self.create_quick_card(
            IconFactory.queue, filled=False, icon_color="#38bdf8",
            title="Warteschlange",
            desc=f"{len(self.queue)} Titel",
            on_click=lambda: self.switch_view(PAGE_QUEUE)
        )
        grid_cards.addWidget(c_queue, 1, 0)

        c_favs, self.lbl_card_favs_sub = self.create_quick_card(
            IconFactory.heart, filled=False, icon_color="#38bdf8",
            title="Lokale Favoriten",
            desc=f"{len(self.favorites)} Favoriten",
            on_click=lambda: self.switch_view(PAGE_FAVORITES)
        )
        grid_cards.addWidget(c_favs, 1, 1)

        c_search, _ = self.create_quick_card(
            IconFactory.search, filled=False, icon_color="#38bdf8",
            title="Suche & Entdecken",
            desc="Musik, Alben & mehr",
            on_click=lambda: self.switch_view(PAGE_SEARCH)
        )
        grid_cards.addWidget(c_search, 1, 2)

        self.home_layout.addLayout(grid_cards)

        # 3. Zuletzt gehört (Verlauf)
        lbl_sec_recent = QLabel("ZULETZT GEHÖRT")
        lbl_sec_recent.setObjectName("section_eyebrow")
        self.home_layout.addWidget(lbl_sec_recent)

        self.lbl_home_empty_recent = QLabel("Noch keine Titel im Verlauf. Nutze die Suche oder wähle eine Playlist.")
        self.lbl_home_empty_recent.setStyleSheet("color: #64748b; font-size: 12px; padding: 12px 4px;")
        self.home_layout.addWidget(self.lbl_home_empty_recent)

        self.list_home_recent = QListWidget()
        self.list_home_recent.setObjectName("track_list")
        self.list_home_recent.itemDoubleClicked.connect(self.on_home_recent_item_double_clicked)
        self.home_layout.addWidget(self.list_home_recent)

        # 4. Stimmungen & Mixe (3 Spalten x 2 Zeilen)
        lbl_sec_mixes = QLabel("STIMMUNGEN & MIXE")
        lbl_sec_mixes.setObjectName("section_eyebrow")
        self.home_layout.addWidget(lbl_sec_mixes)

        mix_grid = QGridLayout()
        mix_grid.setSpacing(12)

        mixes = [
            ("Lofi Chillout", "Entspannte Beats zum Konzentrieren", "Lofi Hip Hop chill beats"),
            ("Rock Classics", "Die größten Rock-Hymnen", "Rock Classics"),
            ("Synthwave & Retro", "Elektronische 80s Klangwelten", "Synthwave Retrowave"),
            ("Gaming High Energy", "Schneller Bass und EDM", "Gaming Music EDM"),
            ("Acoustic Sessions", "Ruhige akustische Titel", "Acoustic Chill Hits"),
            ("Top Charts", "Aktuelle weltweite Hits", "Top Charts 2026")
        ]

        for i, (m_title, m_desc, m_query) in enumerate(mixes):
            card = self.create_mix_card(m_title, m_desc, m_query)
            mix_grid.addWidget(card, i // 3, i % 3)

        self.home_layout.addLayout(mix_grid)
        self.home_layout.addStretch()

        self.view_home.setWidget(home_container)

    def create_quick_card(self, icon_func, filled=False, icon_color="#38bdf8", title="", desc="", on_click=None):
        card = ClickableCard()
        card.setFixedHeight(68)
        card_l = QHBoxLayout(card)
        card_l.setContentsMargins(14, 12, 14, 12)
        card_l.setSpacing(12)

        icon_box = QLabel()
        if icon_func == IconFactory.heart:
            pix = icon_func(filled=filled, color=icon_color, size=20).pixmap(20, 20)
        else:
            pix = icon_func(color=icon_color, size=20).pixmap(20, 20)
        icon_box.setPixmap(pix)
        icon_box.setFixedSize(36, 36)
        icon_box.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_box.setStyleSheet("background-color: rgba(56, 189, 248, 0.1); border: 1px solid rgba(56, 189, 248, 0.2); border-radius: 8px;")
        icon_box.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        card_l.addWidget(icon_box)

        text_layout = QVBoxLayout()
        text_layout.setSpacing(2)
        text_layout.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        t_lbl = QLabel(title)
        t_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #f8fafc;")
        t_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        text_layout.addWidget(t_lbl)

        d_lbl = QLabel(desc)
        d_lbl.setStyleSheet("font-size: 11px; color: #7e8b9f;")
        d_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        text_layout.addWidget(d_lbl)

        card_l.addLayout(text_layout, 1)

        if on_click:
            card.clicked.connect(on_click)

        return card, d_lbl

    def create_mix_card(self, title, desc, query):
        card = ClickableCard()
        card.setFixedHeight(64)
        card_l = QVBoxLayout(card)
        card_l.setContentsMargins(14, 10, 14, 10)
        card_l.setSpacing(3)
        card_l.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        t_lbl = QLabel(title)
        t_lbl.setStyleSheet("font-size: 13px; font-weight: 700; color: #f8fafc;")
        t_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        card_l.addWidget(t_lbl)

        d_lbl = QLabel(desc)
        d_lbl.setStyleSheet("font-size: 11px; color: #7e8b9f;")
        d_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        card_l.addWidget(d_lbl)

        card.clicked.connect(lambda: self.trigger_quick_search(query))
        return card

    def refresh_home_view(self):
        hour = datetime.datetime.now().hour
        if 5 <= hour < 12:
            greeting = "Guten Morgen"
        elif 12 <= hour < 18:
            greeting = "Guten Tag"
        else:
            greeting = "Guten Abend"
        self.lbl_home_greeting.setText(greeting)

        if hasattr(self, "lbl_card_queue_sub"):
            self.lbl_card_queue_sub.setText(f"{len(self.queue)} Titel")
        if hasattr(self, "lbl_card_favs_sub"):
            self.lbl_card_favs_sub.setText(f"{len(self.favorites)} Favoriten")

        self.refresh_home_recent()

    def refresh_home_recent(self):
        recent_tracks = self.history[:5]
        if recent_tracks:
            self.lbl_home_empty_recent.hide()
            self.list_home_recent.show()
            self.list_home_recent.setFixedHeight(min(300, len(recent_tracks) * 58))
            self.populate_list(self.list_home_recent, recent_tracks, is_queue=False)
        else:
            self.list_home_recent.clear()
            self.list_home_recent.hide()
            self.lbl_home_empty_recent.show()

    def on_home_recent_item_double_clicked(self, item):
        widget = self.list_home_recent.itemWidget(item)
        if widget and hasattr(widget, "track"):
            self.play_track_now(widget.track)

    # -------------------------------------------------------------------------
    # Discord Login Bildschirm (Exklusiver Anmelde-View)
    # -------------------------------------------------------------------------
    def setup_discord_login_view(self):
        self.view_discord_login = QWidget()
        vdl_outer = QVBoxLayout(self.view_discord_login)
        vdl_outer.setContentsMargins(40, 40, 40, 40)
        vdl_outer.setAlignment(Qt.AlignmentFlag.AlignCenter)

        card = QFrame()
        card.setObjectName("discord_login_card")
        card.setFixedWidth(540)
        card_l = QVBoxLayout(card)
        card_l.setContentsMargins(36, 32, 36, 32)
        card_l.setSpacing(16)
        card_l.setAlignment(Qt.AlignmentFlag.AlignCenter)

        # Discord Logo
        icon_lbl = QLabel()
        icon_lbl.setPixmap(IconFactory.discord(color="#5865f2", size=56).pixmap(56, 56))
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_l.addWidget(icon_lbl)

        # Title & Subtitle
        lbl_title = QLabel("YPlayer Discord-Anmeldung")
        lbl_title.setStyleSheet("font-size: 20px; font-weight: 800; color: #f8fafc; letter-spacing: 0.5px;")
        lbl_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_l.addWidget(lbl_title)

        lbl_desc = QLabel(
            "Melde dich mit deinem Discord-Account an, um YPlayer mit synchronisierter "
            "Rich-Presence-Anzeige und YouTube-Track-Verknüpfung zu nutzen."
        )
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet("font-size: 12px; color: #94a3b8; line-height: 1.4;")
        lbl_desc.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_l.addWidget(lbl_desc)

        card_l.addSpacing(4)

        # Features
        feats_box = QVBoxLayout()
        feats_box.setSpacing(8)

        feats = [
            "Echtzeit-Anzeige deines aktuellen Musiktitels & Interpreten in Discord",
            "Direkter 'Auf YouTube anhören'-Button in deinem Profil",
            "Profil-Avatar & Nutzername-Synchronisation im Player",
            "Native Kopplung ohne externe Webseiten oder Passwörter"
        ]
        for f in feats:
            row = QHBoxLayout()
            row.setSpacing(10)
            c_icon = QLabel()
            c_icon.setPixmap(IconFactory.check("#38bdf8", 16).pixmap(16, 16))
            c_icon.setFixedSize(16, 16)
            row.addWidget(c_icon)
            f_lbl = QLabel(f)
            f_lbl.setStyleSheet("font-size: 12px; color: #cbd5e1;")
            row.addWidget(f_lbl)
            row.addStretch()
            feats_box.addLayout(row)

        card_l.addLayout(feats_box)
        card_l.addSpacing(6)

        # Status Label
        self.lbl_login_status = QLabel("Bereit zur Anmeldung")
        self.lbl_login_status.setTextFormat(Qt.TextFormat.PlainText)
        self.lbl_login_status.setObjectName("login_status_lbl")
        self.lbl_login_status.setStyleSheet("font-size: 11px; color: #8e99ac; font-weight: 600;")
        self.lbl_login_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_l.addWidget(self.lbl_login_status)

        # Primary Button: Mit Discord anmelden
        self.btn_login_discord = QPushButton("  Mit Discord anmelden")
        self.btn_login_discord.setObjectName("btn_discord_login_primary")
        self.btn_login_discord.setIcon(IconFactory.discord(color="#ffffff", size=18))
        self.btn_login_discord.setIconSize(QSize(18, 18))
        self.btn_login_discord.setFixedHeight(44)
        self.btn_login_discord.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_login_discord.clicked.connect(self.start_discord_login)
        card_l.addWidget(self.btn_login_discord)

        # Secondary Button: Gast / Später
        self.btn_login_skip = QPushButton("Ohne Discord fortfahren (Gast-Modus)")
        self.btn_login_skip.setObjectName("btn_login_skip")
        self.btn_login_skip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_login_skip.clicked.connect(self.skip_discord_login)
        card_l.addWidget(self.btn_login_skip)

        vdl_outer.addWidget(card)

    # -------------------------------------------------------------------------
    # Styling: Schlicht, Dunkel, Hochwertig
    # -------------------------------------------------------------------------
    def apply_theme(self):
        qss = """
        QMainWindow {
            background-color: #090a0f;
            color: #f1f5f9;
        }
        #sidebar_scroll {
            background-color: #0e1017;
            border-right: 1px solid #1a1d26;
        }
        #sidebar {
            background-color: #0e1017;
            border: none;
        }
        #brand_label {
            font-size: 16px;
            font-weight: 800;
            color: #f8fafc;
            letter-spacing: 2px;
        }
        #account_card {
            background-color: #131620;
            border: 1px solid #202432;
            border-radius: 6px;
        }
        #status_indicator {
            font-size: 10px;
            font-weight: 700;
            color: #38bdf8;
            letter-spacing: 0.5px;
        }
        #btn_account_action {
            background-color: #1a1e2b;
            border: 1px solid #282e40;
            border-radius: 4px;
            color: #cbd5e1;
            font-size: 11px;
            font-weight: 600;
            padding: 5px 8px;
        }
        #btn_account_action:hover {
            background-color: #242a3c;
            border-color: #38bdf8;
            color: #ffffff;
        }
        #google_card, #discord_card {
            background-color: #131620;
            border: 1px solid #202432;
            border-radius: 6px;
        }
        #btn_google_autologin {
            background-color: #1a1e2b;
            border: 1px solid #282e40;
            border-radius: 4px;
            color: #64748b;
            font-size: 10px;
            font-weight: 700;
        }
        #btn_google_autologin:hover {
            background-color: #242a3c;
            border-color: #38bdf8;
            color: #ffffff;
        }
        #btn_discord_toggle {
            background-color: #1a1e2b;
            border: 1px solid #282e40;
            border-radius: 4px;
            color: #5865f2;
            font-size: 10px;
            font-weight: 700;
        }
        #btn_discord_toggle:hover {
            background-color: #242a3c;
            border-color: #5865f2;
            color: #ffffff;
        }
        #discord_login_card {
            background-color: #11141f;
            border: 1px solid #23293a;
            border-radius: 12px;
        }
        #btn_discord_login_primary {
            background-color: #5865f2;
            color: #ffffff;
            border-radius: 8px;
            font-size: 13px;
            font-weight: 700;
            border: none;
            padding: 8px 16px;
        }
        #btn_discord_login_primary:hover {
            background-color: #4752c4;
        }
        #btn_discord_login_primary:pressed {
            background-color: #3c45a5;
        }
        #btn_login_skip {
            background: transparent;
            color: #64748b;
            border: none;
            font-size: 11px;
            padding: 4px;
        }
        #btn_login_skip:hover {
            color: #94a3b8;
            text-decoration: underline;
        }
        #section_eyebrow {
            font-size: 10px;
            font-weight: 700;
            color: #555e6d;
            letter-spacing: 1.5px;
            padding-left: 2px;
        }
        #nav_button {
            text-align: left;
            padding: 9px 12px;
            border-radius: 6px;
            background: transparent;
            color: #94a3b8;
            font-size: 13px;
            font-weight: 600;
            border: 1px solid transparent;
        }
        #nav_button:hover {
            background-color: #151822;
            color: #f8fafc;
            border-color: #222634;
        }
        #btn_genre {
            text-align: left;
            padding: 6px 12px;
            border-radius: 4px;
            background-color: #131620;
            color: #717d91;
            font-size: 11px;
            font-weight: 600;
            border: 1px solid #1b1e2a;
        }
        #btn_genre:hover {
            background-color: #1b1f2d;
            color: #e2e8f0;
            border-color: #2b3142;
        }
        #content_area {
            background-color: #090a0f;
        }
        #home_scroll {
            background-color: #090a0f;
            border: none;
        }
        #home_container {
            background-color: #090a0f;
        }
        #home_card {
            background-color: #12151e;
            border: 1px solid #1e222e;
            border-radius: 8px;
        }
        #home_card:hover {
            background-color: #181c28;
            border-color: #38bdf8;
        }
        QScrollBar:vertical {
            background: #090a0f;
            width: 8px;
            margin: 0px;
        }
        QScrollBar::handle:vertical {
            background: #1c202d;
            min-height: 24px;
            border-radius: 4px;
        }
        QScrollBar::handle:vertical:hover {
            background: #2a3144;
        }
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
            height: 0px;
        }
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
            background: none;
        }
        #section_title {
            font-size: 17px;
            font-weight: 800;
            color: #f8fafc;
            letter-spacing: 0.5px;
        }
        #search_input {
            background-color: #12151e;
            border: 1px solid #202432;
            border-radius: 6px;
            padding: 10px 16px;
            color: #f8fafc;
            font-size: 13px;
        }
        #search_input:focus {
            border: 1px solid #38bdf8;
            background-color: #151824;
        }
        #btn_primary {
            background-color: #f8fafc;
            color: #090a0f;
            border-radius: 6px;
            font-weight: 700;
            font-size: 12px;
            padding: 8px 16px;
            border: none;
        }
        #btn_primary:hover {
            background-color: #38bdf8;
        }
        #btn_secondary {
            background-color: #131620;
            color: #94a3b8;
            border: 1px solid #202432;
            border-radius: 6px;
            font-weight: 600;
            font-size: 12px;
            padding: 7px 14px;
        }
        #btn_secondary:hover {
            background-color: #1b1f2d;
            color: #f8fafc;
            border-color: #38bdf8;
        }
        #track_list {
            background-color: transparent;
            border: none;
            outline: none;
        }
        #track_list::item {
            background-color: #11141b;
            border: 1px solid #1a1e28;
            border-radius: 6px;
            margin-bottom: 5px;
            padding: 2px;
        }
        #track_list::item:hover {
            background-color: #161a25;
            border-color: #252a3a;
        }
        #track_list::item:selected {
            background-color: #172030;
            border-color: #38bdf8;
        }
        #btn_row_play {
            background-color: #1c212e;
            border: 1px solid #2a3144;
            border-radius: 16px;
        }
        #btn_row_play:hover {
            background-color: #38bdf8;
            border-color: #38bdf8;
        }
        #btn_row_icon {
            background-color: #141720;
            border: 1px solid #202534;
            border-radius: 16px;
        }
        #btn_row_icon:hover {
            background-color: #202535;
            border-color: #38bdf8;
        }
        #player_bar {
            background-color: #0e1017;
            border-top: 1px solid #1a1d26;
        }
        #btn_play_main {
            background-color: #f8fafc;
            border-radius: 25px;
            border: none;
        }
        #btn_play_main:hover {
            background-color: #38bdf8;
        }
        #btn_ctrl_round {
            background-color: #131620;
            border: 1px solid #202432;
            border-radius: 18px;
        }
        #btn_ctrl_round:hover {
            background-color: #1d212f;
            border-color: #38bdf8;
        }
        QSlider::groove:horizontal {
            height: 4px;
            background: #202432;
            border-radius: 2px;
        }
        QSlider::sub-page:horizontal {
            background: #38bdf8;
            border-radius: 2px;
        }
        QSlider::handle:horizontal {
            background: #f8fafc;
            width: 12px;
            margin-top: -4px;
            margin-bottom: -4px;
            border-radius: 3px;
        }
        """
        self.setStyleSheet(qss)

    # -------------------------------------------------------------------------
    # Shortcuts
    # -------------------------------------------------------------------------
    def setup_shortcuts(self):
        # Hinweis: Solange das Suchfeld den Fokus hat, beansprucht QLineEdit diese
        # Tasten selbst (ShortcutOverride) - Tippen löst also keine Shortcuts aus.
        self.shortcuts = []
        bindings = [
            (Qt.Key.Key_Space, self.toggle_play_pause, False),
            (Qt.Key.Key_Right, lambda: self.seek_relative(5000), True),
            (Qt.Key.Key_Left, lambda: self.seek_relative(-5000), True),
            (Qt.Key.Key_N, self.play_next, False),
            (Qt.Key.Key_P, self.play_prev, False),
            (Qt.Key.Key_M, self.toggle_mute, False),
            (Qt.Key.Key_F, self.toggle_current_favorite, False),
        ]
        for key, handler, auto_repeat in bindings:
            shortcut = QShortcut(QKeySequence(key), self, handler)
            shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
            # Gedrückt gehaltene Tasten sollen nicht dauernd umschalten/überspringen
            shortcut.setAutoRepeat(auto_repeat)
            self.shortcuts.append(shortcut)

    # -------------------------------------------------------------------------
    # Google Account Handhabung
    # -------------------------------------------------------------------------
    def get_google_avatar_pixmap(self, size=32):
        if isinstance(self.google_account_info, dict):
            # Nur Dateien aus dem eigenen Cache und nur über den abgesicherten Dekoder
            av_file = _safe_google_avatar_path(self.google_account_info.get("avatar_path"))
            if av_file is not None:
                try:
                    data = _read_cached_image(av_file)
                    img = _decode_image(data, max_edge=max(256, int(size) * 2)) if data else None
                    if img is not None:
                        return make_circular_pixmap(QPixmap.fromImage(img), size)
                except Exception:
                    pass
        return None

    def _google_login_running(self):
        worker = getattr(self, "google_worker", None)
        try:
            return worker is not None and worker.isRunning()
        except RuntimeError:
            return False

    def update_google_status_ui(self):
        if not hasattr(self, "google_card"):
            return

        auto_login_on = self.settings.get("google_auto_login", False)
        if hasattr(self, "btn_google_autologin"):
            if auto_login_on:
                self.btn_google_autologin.setText("AN")
                self.btn_google_autologin.setStyleSheet("background-color: #0284c7; color: #ffffff; border: none; font-size: 10px; font-weight: 700; border-radius: 4px;")
            else:
                self.btn_google_autologin.setText("AUS")
                self.btn_google_autologin.setStyleSheet("background-color: #1a1e2b; color: #64748b; border: 1px solid #282e40; font-size: 10px; font-weight: 700; border-radius: 4px;")

        # Während ein Login läuft, darf kein zweiter gestartet werden
        self.btn_google_auth.setEnabled(not self._google_login_running())

        if self.yt_instance:
            username = "Google-Konto"
            handle = "Verbunden"
            if isinstance(self.google_account_info, dict):
                username = str(self.google_account_info.get("accountName") or username)
                handle = str(self.google_account_info.get("channelHandle") or handle)

            pix = self.get_google_avatar_pixmap(32)
            if not pix:
                pix = IconFactory.google(size=20).pixmap(20, 20)

            self.google_avatar_lbl.setPixmap(pix)
            self.lbl_google_username.setText(username)
            self.lbl_google_handle.setText(handle)
            self.lbl_google_status.setText("● GOOGLE VERBUNDEN")
            self.lbl_google_status.setStyleSheet("font-size: 10px; font-weight: 700; color: #38bdf8; letter-spacing: 0.5px;")
            self.btn_google_auth.setText("ABMELDEN")
            self.google_card.setToolTip(google_session_storage_label())
            self.btn_nav_playlists.setEnabled(True)
            self.btn_nav_albums.setEnabled(True)
            self.btn_nav_liked.setEnabled(True)
        else:
            pix = IconFactory.user("#64748b", size=20).pixmap(20, 20)
            self.google_avatar_lbl.setPixmap(pix)
            self.lbl_google_username.setText("GOOGLE KONTO")
            self.lbl_google_handle.setText("Nicht angemeldet")
            self.lbl_google_status.setText("○ NICHT ANGEMELDET")
            self.lbl_google_status.setStyleSheet("font-size: 10px; font-weight: 700; color: #64748b; letter-spacing: 0.5px;")
            self.btn_google_auth.setText("MIT GOOGLE ANMELDEN")
            self.google_card.setToolTip("")
            self.btn_nav_playlists.setEnabled(False)
            self.btn_nav_albums.setEnabled(False)
            self.btn_nav_liked.setEnabled(False)

    def toggle_google_auto_login(self):
        new_val = not self.settings.get("google_auto_login", False)
        self.settings["google_auto_login"] = new_val
        save_json(SETTINGS_FILE, self.settings)
        self.update_google_status_ui()
        status_txt = "aktiviert" if new_val else "deaktiviert"
        message_information(self, "Automatische Anmeldung", f"Automatische Google-Anmeldung beim Programmstart wurde {status_txt}.")

    def fetch_google_account_info(self):
        if not self.yt_instance:
            return
        self._start_worker(
            "google_account_worker", GoogleAccountWorker(self.yt_instance),
            self.on_google_account_info_loaded, self._on_google_account_error
        )

    def on_google_account_info_loaded(self, info):
        # Ergebnis verwerfen, falls inzwischen abgemeldet wurde oder Daten unbrauchbar sind
        if not self.yt_instance or not isinstance(info, dict):
            return
        self.google_account_info = info
        save_json(GOOGLE_ACCOUNT_FILE, info)
        self.update_google_status_ui()

    def _on_google_account_error(self, message, auth_rejected=False):
        if auth_rejected:
            self._suspend_google_session()

    def _clear_google_session(self):
        """Entfernt die Google-Sitzung vollständig: Speicher, Dateien, Avatar und geladene Listen."""
        self._invalidate_worker("google_check_worker")
        self._drop_google_session()

        # Sitzung aus allen Ablagen entfernen (Datei samt Kopien, DPAPI-Datei, Schlüsselbund)
        clear_google_session_storage()
        files = {GOOGLE_ACCOUNT_FILE}
        # Auch Kopien der Kontodaten entfernen: "<name>.corrupt" (Quarantäne aus
        # load_json) und liegen gebliebene "<name>.*.tmp" (abgebrochenes save_json).
        try:
            files.update(p for p in GOOGLE_ACCOUNT_FILE.parent.glob(GOOGLE_ACCOUNT_FILE.name + "*") if p.is_file() or p.is_symlink())
        except OSError:
            pass
        # Profilbilder: nur eigene Avatar-Dateien im Cache löschen (nie Pfade aus der JSON-Datei)
        try:
            files.update(p for p in CACHE_THUMBS.glob("google_avatar_*") if p.is_file() or p.is_symlink())
        except OSError:
            pass
        for f in sorted(files):
            try:
                f.unlink(missing_ok=True)
            except OSError as e:
                _eprint(f"Fehler beim Löschen von {f.name}: {log_exc(e)}")

        log.info("Google-Konto abgemeldet, lokale Kontodaten entfernt")

    def _drop_google_session(self):
        """Vergisst die Google-Sitzung im Arbeitsspeicher; gespeicherte Daten bleiben unberührt."""
        for attr in ("google_account_worker", "playlists_worker", "pdetail_worker",
                     "albums_worker", "adetail_worker", "liked_worker"):
            self._invalidate_worker(attr)
        self.yt_instance = None
        self.google_account_info = None
        self.playlists_data = []
        self.albums_data = []
        self.current_playlist_tracks = []
        self.current_album_tracks = []
        self.current_liked_tracks = []
        for list_w in (self.list_playlists, self.list_pdetail, self.list_albums, self.list_adetail, self.list_liked):
            self._clear_list(list_w)
        self.update_google_status_ui()

    def _suspend_google_session(self):
        """Google hat eine Anfrage mit HTTP 401 abgelehnt: abmelden, aber nichts löschen.

        Ein einzelnes 401 ist nur ein Verdacht. Die Sitzung wird deshalb lediglich aus
        dem Arbeitsspeicher genommen und der Benutzer um eine neue Anmeldung gebeten;
        die gespeicherte Sitzung bleibt liegen. Erst wenn eine eigene Gegenprobe
        (GoogleSessionCheckWorker) ebenfalls ein 401 liefert, wird sie gelöscht.
        """
        yt = self.yt_instance
        if not yt or self._is_closing():
            return                      # beim Schließen: keine Gegenprobe mehr starten, kein Dialog
        log.warning("Google hat die Sitzung abgelehnt (HTTP 401); neue Anmeldung nötig, gespeicherte Sitzung bleibt")
        self._drop_google_session()
        # Die nächste Anmeldung soll frische Cookies aus dem Browser holen, statt
        # dieselbe abgelehnte Sitzung noch einmal aus der Ablage zu laden.
        self._google_relogin_needed = True
        if self.content_stack.currentIndex() in (PAGE_PLAYLISTS, PAGE_PLAYLIST_DETAIL, PAGE_ALBUMS, PAGE_ALBUM_DETAIL, PAGE_LIKED):
            self.switch_view(PAGE_HOME)
        self._start_worker("google_check_worker", GoogleSessionCheckWorker(yt), self._on_google_session_checked)
        message_warning(
            self, "Google-Sitzung abgelaufen",
            "Google hat die Sitzung abgelehnt.\nBitte melde dich erneut an."
        )

    def _on_google_session_checked(self, rejected):
        """Ergebnis der Gegenprobe: nur ein bestätigtes 401 löscht die gespeicherte Sitzung."""
        if not rejected or self.yt_instance or not getattr(self, "_google_relogin_needed", False):
            return
        log.warning("Google-Sitzung ist bestätigt ungültig; gespeicherte Sitzung wird entfernt")
        self._clear_google_session()

    def handle_google_auth(self):
        if self._google_login_running():
            return

        if self.yt_instance:
            reply = message_question(
                self,
                "Google-Konto abmelden",
                "Möchtest du dich wirklich von deinem Google-Konto abmelden?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            if reply == QMessageBox.StandardButton.Yes:
                self._clear_google_session()
                message_information(self, "Abgemeldet", "Google-Konto wurde getrennt.")
                self.switch_view(PAGE_HOME)
            return

        # Anmelden: Falls bereits Sitzung gespeichert ist (Datei, DPAPI oder
        # Schlüsselbund), sofort wiederverwenden
        self.lbl_google_status.setText("● VERBINDE...")
        saved_yt = None if getattr(self, "_google_relogin_needed", False) else build_ytmusic_from_saved()
        if saved_yt:
            self.yt_instance = saved_yt
            self.update_google_status_ui()
            self.fetch_google_account_info()
            self.refresh_home_view()
            message_information(self, "Erfolg", "Erfolgreich mit deinem Google-Konto verbunden!\nDeine Playlists und Alben sind jetzt verfügbar.")
            return

        # Falls keine Sitzung existiert, aus den Browser-Cookies importieren
        self.lbl_google_status.setText("● VERBINDE MIT BROWSER...")
        worker = GoogleLoginWorker(
            self.settings.get("google_browser"), self.settings.get("google_browser_profile"),
            self.settings.get("google_browser_last"),
        )
        self._start_worker("google_worker", worker, self.on_google_login_finished)
        self.btn_google_auth.setEnabled(False)

    def on_google_login_finished(self, success, message):
        if self._is_closing():
            return                      # das Fenster wird geschlossen: nichts mehr laden, kein Dialog
        saved_yt = build_ytmusic_from_saved() if success else None
        if success and not saved_yt:
            message = "Die gespeicherte Sitzung konnte nicht geladen werden."
        if saved_yt:
            self.yt_instance = saved_yt
            # Frische Sitzung: ein älterer Verdacht (und dessen Gegenprobe) gilt nicht mehr
            self._google_relogin_needed = False
            self._invalidate_worker("google_check_worker")
            # Browser merken, der die Sitzung geliefert hat: "auto" probiert ihn künftig zuerst
            used = sanitize_google_browser(getattr(getattr(self, "google_worker", None), "browser_used", ""))
            source = ""
            if used != GOOGLE_BROWSER_AUTO:
                source = f"\nSitzung aus {google_browser_label(used)} übernommen."
                if self.settings.get("google_browser_last") != used:
                    self.settings.setdefault("google_browser", GOOGLE_BROWSER_AUTO)
                    self.settings["google_browser_last"] = used
                    save_json(SETTINGS_FILE, self.settings)
            self.update_google_status_ui()
            # Der Login-Worker ist an dieser Stelle fertig: Button wieder freigeben
            self.btn_google_auth.setEnabled(True)
            self.fetch_google_account_info()
            message_information(
                self, "Erfolg",
                "Erfolgreich mit deinem Google-Konto verbunden!\nDeine Playlists und Alben sind jetzt verfügbar."
                f"\n\n{google_session_storage_label()}.{source}"
            )
            self.refresh_home_view()
        else:
            self.update_google_status_ui()
            self.btn_google_auth.setEnabled(True)
            message_warning(self, "Anmeldung", f"Konnte nicht anmelden: {message}\n\nTipp: Stelle sicher, dass du in deinem Browser (am zuverlässigsten: Firefox) auf youtube.com angemeldet bist.")

    # -------------------------------------------------------------------------
    # Discord Authentifizierung & RPC Handhabung
    # -------------------------------------------------------------------------
    def get_discord_avatar_pixmap(self, user_data, size=32):
        # Liest ausschließlich aus dem lokalen Cache – kein Netzwerkzugriff im UI-Thread.
        if not isinstance(user_data, dict):
            return None
        # Ein in den Daten mitgeliefertes "avatar_path" wird bewusst ignoriert: der
        # Pfad wird immer aus der geprüften ID abgeleitet, damit weder die
        # Sitzungsdatei noch Discord eine beliebige Datei laden lassen können.
        cached = discord_avatar_cache_path(user_data.get("id"))
        if cached is None:
            return None
        try:
            # Wie alle anderen Bilder: Größenlimit und abgesicherter Dekoder
            data = _read_cached_image(cached)
            img = _decode_image(data, max_edge=max(256, int(size) * 2)) if data else None
            if img is not None:
                return make_circular_pixmap(QPixmap.fromImage(img), size)
        except Exception:
            pass
        return None

    def on_discord_user_authenticated(self, user):
        has_avatar = isinstance(user, dict) and bool(user.get("avatar_path"))
        user = sanitize_discord_user(user)
        if not user:
            return
        # Der RPC-Worker meldet den Discord-Benutzer bei jedem Verbindungsaufbau.
        # Ohne bestehende Anmeldung (Gast-Modus / nach "Abmelden") darf daraus
        # keine stille Neuanmeldung werden – dafür gibt es den Login-Bildschirm.
        if not self.discord_user:
            return

        if str(self.discord_user.get("id")) != user["id"]:
            # Der Discord-Client meldet ein anderes Konto als das in YPlayer angemeldete
            # (Kontowechsel in Discord - oder ein fremder Prozess, der sich als Discord
            # ausgibt). Die gespeicherte Identität wird nie stillschweigend ersetzt:
            # Rich Presence anhalten und eine ausdrückliche neue Anmeldung verlangen.
            # Ein verspätet eintreffendes Profilbild (mit "avatar_path") ist kein Handshake.
            if not has_avatar:
                self._on_discord_identity_mismatch()
            return
        logged_in_at = self.discord_user.get("logged_in_at")
        user["logged_in_at"] = logged_in_at if isinstance(logged_in_at, int) else int(time.time())

        if user != self.discord_user:
            save_discord_session(user)
        self.discord_user = user
        self.update_discord_account_ui()

        # Avatar im Hintergrund aktualisieren; das Ergebnis kommt erneut über
        # dieses Signal (dann mit "avatar_path") zurück.
        if not has_avatar and hasattr(self, "discord_worker"):
            self.discord_worker.request_avatar(user)

    def _on_discord_identity_mismatch(self):
        if getattr(self, "_discord_identity_mismatch", False):
            return
        log.warning("Discord meldet ein anderes Konto als das angemeldete; Rich Presence angehalten")
        self._discord_identity_mismatch = True
        if hasattr(self, "discord_worker"):
            self.discord_worker.clear_track()
        self._sync_discord_worker_enabled()
        self.update_discord_account_ui()

    def update_discord_account_ui(self):
        if not hasattr(self, "discord_card"):
            return

        enabled = self.settings.get("discord_rpc", True)
        connected = self.discord_worker.is_connected if hasattr(self, "discord_worker") else False

        # Status & Toggle-Button
        if enabled:
            self.btn_discord_toggle.setText("AN")
            self.btn_discord_toggle.setStyleSheet("color: #5865f2; border-color: #5865f2; background-color: rgba(88, 101, 242, 0.12);")
        else:
            self.btn_discord_toggle.setText("AUS")
            self.btn_discord_toggle.setStyleSheet("color: #64748b; border-color: #202432;")

        if self.discord_user:
            # Benutzer ist bei Discord angemeldet
            username = str(self.discord_user.get("username") or "")
            global_name = str(self.discord_user.get("global_name") or username or "Discord User")

            self.lbl_discord_username.setText(global_name[:16])
            self.lbl_discord_handle.setText(f"@{username}"[:18] if username else "")

            pix = self.get_discord_avatar_pixmap(self.discord_user, size=32)
            if pix:
                self.discord_avatar_lbl.setPixmap(pix)
            else:
                self.discord_avatar_lbl.setPixmap(IconFactory.discord(color="#5865f2", size=20).pixmap(20, 20))

            self.discord_card.setToolTip("")
            if getattr(self, "_discord_identity_mismatch", False):
                self.lbl_discord_status.setText("DISCORD: ANDERES KONTO")
                self.lbl_discord_status.setStyleSheet("font-size: 10px; font-weight: 700; color: #f43f5e; letter-spacing: 0.5px;")
                self.discord_card.setToolTip(
                    "Im Discord-Client ist ein anderes Konto angemeldet als in YPlayer.\n"
                    "Rich Presence ist angehalten. Zum Wechseln des Kontos hier abmelden und neu anmelden.")
            elif not enabled:
                self.lbl_discord_status.setText("DISCORD: STUMM")
                self.lbl_discord_status.setStyleSheet("font-size: 10px; font-weight: 700; color: #64748b; letter-spacing: 0.5px;")
            elif connected:
                self.lbl_discord_status.setText("● DISCORD VERBUNDEN")
                self.lbl_discord_status.setStyleSheet("font-size: 10px; font-weight: 700; color: #5865f2; letter-spacing: 0.5px;")
            else:
                self.lbl_discord_status.setText("DISCORD: BEREIT")
                self.lbl_discord_status.setStyleSheet("font-size: 10px; font-weight: 700; color: #8e99ac; letter-spacing: 0.5px;")

            self.btn_discord_auth.setText("ABMELDEN")
            self.btn_discord_auth.setStyleSheet("background-color: #1a1e2b; border: 1px solid #282e40; color: #f43f5e; font-size: 10px; font-weight: 700; padding: 4px;")
        else:
            # Nicht angemeldet
            self.lbl_discord_username.setText("DISCORD KONTO")
            self.lbl_discord_handle.setText("Nicht angemeldet")
            self.discord_avatar_lbl.setPixmap(IconFactory.discord(color="#64748b", size=20).pixmap(20, 20))
            self.lbl_discord_status.setText("DISCORD: GETRENNT")
            self.lbl_discord_status.setStyleSheet("font-size: 10px; font-weight: 700; color: #64748b; letter-spacing: 0.5px;")
            self.btn_discord_auth.setText("MIT DISCORD ANMELDEN")
            self.btn_discord_auth.setStyleSheet("background-color: #5865f2; border: none; color: #ffffff; font-size: 10px; font-weight: 700; padding: 5px; border-radius: 4px;")

    def on_discord_connection_changed(self, connected):
        self.update_discord_account_ui()
        if connected:
            self.update_discord_status(self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)

    def _sync_discord_worker_enabled(self):
        # Rich Presence läuft nur, wenn sie eingeschaltet UND ein Konto angemeldet ist.
        if hasattr(self, "discord_worker"):
            self.discord_worker.set_enabled(
                bool(self.settings.get("discord_rpc", True)) and bool(self.discord_user)
                and not getattr(self, "_discord_identity_mismatch", False))

    def toggle_discord_rpc(self):
        new_state = not self.settings.get("discord_rpc", True)
        self.settings["discord_rpc"] = new_state
        save_json(SETTINGS_FILE, self.settings)
        # Aus- und wieder Einschalten prüft erneut, welches Konto Discord meldet
        self._discord_identity_mismatch = False
        self._sync_discord_worker_enabled()
        self.update_discord_account_ui()
        if new_state:
            self.update_discord_status(self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)

    def handle_discord_auth_click(self):
        if self.discord_user:
            reply = message_question(
                self,
                "Discord-Konto abmelden",
                "Möchtest du dein Discord-Konto wirklich abmelden?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No
            )
            if reply == QMessageBox.StandardButton.Yes:
                self.logout_discord()
        else:
            self.switch_view(PAGE_DISCORD_LOGIN)
            self.start_discord_login()

    def start_discord_login(self):
        if getattr(self, "_discord_login_active", False):
            return
        self._retire_discord_login_worker()

        if not getattr(self, "_discord_login_quit_hooked", False):
            # Beim Beenden der App darf kein Login-Thread mehr laufen
            app = QApplication.instance()
            if app is not None:
                app.aboutToQuit.connect(self._stop_discord_login_workers)
                self._discord_login_quit_hooked = True

        self.btn_login_discord.setEnabled(False)
        self.lbl_login_status.setText("Verbindungsaufbau zu Discord...")
        self.lbl_login_status.setStyleSheet("font-size: 11px; color: #38bdf8; font-weight: 700;")

        self._discord_login_active = True
        self.discord_login_worker = DiscordLoginWorker()
        self.discord_login_worker.status_updated.connect(self.on_discord_login_status)
        self.discord_login_worker.finished.connect(self.on_discord_login_finished)
        self.discord_login_worker.start()

    def _retire_discord_login_worker(self):
        # Referenzen behalten, bis der Thread wirklich beendet ist (sonst
        # "QThread: Destroyed while thread is still running").
        retired = [w for w in getattr(self, "_discord_login_retired", []) if not w.isFinished()]
        worker = getattr(self, "discord_login_worker", None)
        if worker is not None:
            worker.cancel()
            if not worker.isFinished():
                retired.append(worker)
        self._discord_login_retired = retired
        self.discord_login_worker = None
        self._discord_login_active = False

    def _stop_discord_login_workers(self):
        workers = list(getattr(self, "_discord_login_retired", []))
        worker = getattr(self, "discord_login_worker", None)
        if worker is not None:
            workers.append(worker)
        for w in workers:
            w.cancel()
        for w in workers:
            w.wait(1500)
        self._discord_login_active = False

    def on_discord_login_status(self, text):
        sender = self.sender()
        if isinstance(sender, DiscordLoginWorker) and sender is not getattr(self, "discord_login_worker", None):
            return
        if hasattr(self, "lbl_login_status"):
            self.lbl_login_status.setText(text)

    def on_discord_login_finished(self, success, user, message):
        # Ergebnisse abgebrochener / ersetzter Worker ignorieren
        sender = self.sender()
        if isinstance(sender, DiscordLoginWorker):
            if sender is not getattr(self, "discord_login_worker", None) or sender.is_cancelled():
                return

        self._discord_login_active = False
        self.btn_login_discord.setEnabled(True)

        clean = sanitize_discord_user(user) if success else None
        if success and not clean:
            success = False
            message = "Ungültige Antwort beim Discord-Handshake."

        if success:
            clean["logged_in_at"] = int(time.time())
            save_discord_session(clean)
            self.discord_user = clean
            self._discord_identity_mismatch = False
            self._sync_discord_worker_enabled()
            self.update_discord_account_ui()
            self.lbl_login_status.setText(message)
            self.lbl_login_status.setStyleSheet("font-size: 11px; color: #10b981; font-weight: 700;")
            self.switch_view(PAGE_HOME)
            self.update_discord_status(self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)
        else:
            self.lbl_login_status.setText(message)
            self.lbl_login_status.setStyleSheet("font-size: 11px; color: #ef4444; font-weight: 600;")

    def _reset_discord_login_view(self):
        self._retire_discord_login_worker()
        self.btn_login_discord.setEnabled(True)
        self.lbl_login_status.setText("Bereit zur Anmeldung")
        self.lbl_login_status.setStyleSheet("font-size: 11px; color: #8e99ac; font-weight: 600;")

    def skip_discord_login(self):
        # Eine evtl. noch laufende Anmeldung abbrechen, damit sie den Gast-Modus
        # nicht nachträglich überschreibt.
        self._reset_discord_login_view()
        self.switch_view(PAGE_HOME)

    def logout_discord(self):
        old_user = self.discord_user if isinstance(self.discord_user, dict) else {}
        self._reset_discord_login_view()
        clear_discord_session()
        cached = discord_avatar_cache_path(old_user.get("id"))
        if cached is not None:
            try:
                cached.unlink(missing_ok=True)
            except OSError:
                pass
        self.discord_user = None
        self._discord_identity_mismatch = False
        if hasattr(self, "discord_worker"):
            self.discord_worker.clear_track()
        self._sync_discord_worker_enabled()
        self.update_discord_account_ui()
        self.switch_view(PAGE_DISCORD_LOGIN)

    def update_discord_status(self, is_playing=True):
        if not hasattr(self, "discord_worker"):
            return
        if (not self.settings.get("discord_rpc", True) or not self.discord_user
                or getattr(self, "_discord_identity_mismatch", False)):
            # Stumm, nicht angemeldet oder anderes Konto im Client: nichts anzeigen (und Altes entfernen)
            self.discord_worker.clear_track()
            return
        if self.current_index >= 0 and self.current_index < len(self.queue):
            track = self.queue[self.current_index]
            pos_ms = self.player.position()
            dur_ms = self.player.duration()
            self.discord_worker.update_track(track, is_playing=is_playing, position_ms=pos_ms, duration_ms=dur_ms)
        else:
            self.discord_worker.clear_track()

    # -------------------------------------------------------------------------
    # Navigation & Views
    # -------------------------------------------------------------------------
    def switch_view(self, index):
        self.content_stack.setCurrentIndex(index)
        self.update_nav_active(index)
        if index == PAGE_HOME:
            self.refresh_home_view()
        elif index == PAGE_QUEUE:
            self.refresh_queue_view()
        elif index == PAGE_FAVORITES:
            self.refresh_favs_view()
        elif index == PAGE_HISTORY:
            self.refresh_hist_view()

    def update_nav_active(self, current_page):
        if not hasattr(self, "nav_buttons"):
            return
        # Detail-Seiten gehören optisch zu ihrer Übersichtsseite
        parent_pages = {PAGE_PLAYLIST_DETAIL: PAGE_PLAYLISTS, PAGE_ALBUM_DETAIL: PAGE_ALBUMS}
        current_page = parent_pages.get(current_page, current_page)
        for page, btn in self.nav_buttons.items():
            if page == current_page:
                btn.setStyleSheet("background-color: #171b26; color: #f8fafc; border-color: #2b3345; font-weight: 700;")
            else:
                btn.setStyleSheet("")

    def update_badge_counts(self):
        self.btn_nav_queue.setText(f"  Warteschlange ({len(self.queue)})")
        self.btn_nav_favs.setText(f"  Favoriten ({len(self.favorites)})")
        if hasattr(self, "lbl_card_queue_sub"):
            self.lbl_card_queue_sub.setText(f"{len(self.queue)} Titel")
        if hasattr(self, "lbl_card_favs_sub"):
            self.lbl_card_favs_sub.setText(f"{len(self.favorites)} Favoriten")

    # -------------------------------------------------------------------------
    # Worker-Verwaltung (Lebensdauer & veraltete Ergebnisse)
    # -------------------------------------------------------------------------
    @staticmethod
    def _worker_running(worker):
        try:
            return worker is not None and worker.isRunning()
        except RuntimeError:
            return False

    def _retire_worker(self, attr):
        """Hält einen evtl. noch laufenden Worker am Leben, bis sein Thread beendet ist."""
        self._retired_workers = [w for w in self._retired_workers if self._worker_running(w)]
        old = getattr(self, attr, None)
        if old is not None and self._worker_running(old) and old not in self._retired_workers:
            self._retired_workers.append(old)

    def _invalidate_worker(self, attr):
        """Verwirft das Ergebnis eines laufenden Workers (z.B. nach dem Abmelden)."""
        self._retire_worker(attr)
        self._worker_tokens[attr] = self._worker_tokens.get(attr, 0) + 1
        setattr(self, attr, None)

    def _start_worker(self, attr, worker, on_result, on_error=None):
        """Startet `worker` als aktuellen Worker für `attr`.

        Ein noch laufender Vorgänger wird nicht abgebrochen (kein terminate()), sondern
        bis zu seinem Ende referenziert; seine Signale werden über die Anfrage-Nummer
        als veraltet erkannt und ignoriert.
        """
        self._retire_worker(attr)
        token = self._worker_tokens.get(attr, 0) + 1
        self._worker_tokens[attr] = token
        setattr(self, attr, worker)
        # Signale gehen an gebundene Methoden des Fensters und werden über self.sender()
        # zugeordnet. Lambdas/functools.partial als Slots für Signale aus anderen Threads
        # sind riskant: räumt der Garbage Collector den Worker ab, während noch ein Signal
        # in der Event-Queue liegt, ruft PyQt ein bereits freigegebenes Objekt auf (Absturz).
        routes = self._worker_route_map()
        for old in [w for w in routes if w is not worker and not self._worker_running(w)
                    and getattr(self, routes[w][0], None) is not w]:
            del routes[old]
        routes[worker] = (attr, token, on_result, on_error)
        worker.finished.connect(self._on_worker_result_signal)
        if on_error is not None:
            worker.error.connect(self._on_worker_error_signal)
        worker.start()

    def _worker_route_map(self):
        routes = self.__dict__.get("_worker_routes")
        if routes is None:
            routes = self._worker_routes = {}
        return routes

    def _on_worker_result_signal(self, *args):
        route = self._worker_route_map().get(self.sender())
        if route is not None:
            self._deliver_worker_signal(route[0], route[1], route[2], *args)

    def _on_worker_error_signal(self, *args):
        route = self._worker_route_map().get(self.sender())
        if route is not None and route[3] is not None:
            self._deliver_worker_signal(route[0], route[1], route[3], *args)

    def _deliver_worker_signal(self, attr, token, handler, *args):
        if self._worker_tokens.get(attr) != token:
            return  # Ergebnis einer überholten Anfrage
        handler(*args)

    def _on_google_view_error(self, label, message, auth_rejected=False):
        """Fehler beim Laden einer Google-Ansicht: abgelehnte Sitzung behandeln, sonst anzeigen."""
        if auth_rejected:
            self._suspend_google_session()
            return
        label.setText(f"Fehler: {message}")

    # -------------------------------------------------------------------------
    # Hilfsfunktionen für YouTube-Music-Daten (Felder können fehlen oder None sein)
    # -------------------------------------------------------------------------
    @staticmethod
    def _ytm_text(value, default=""):
        if value is None or value == "":
            return default
        return value if isinstance(value, str) else str(value)

    @staticmethod
    def _ytm_thumb_url(entry):
        thumbs = entry.get("thumbnails") if isinstance(entry, dict) else None
        if isinstance(thumbs, list) and thumbs and isinstance(thumbs[-1], dict):
            url = thumbs[-1].get("url")
            if isinstance(url, str):
                return url
        return ""

    @staticmethod
    def _ytm_artist_names(entry):
        artists = entry.get("artists") if isinstance(entry, dict) else None
        if not isinstance(artists, list):
            return ""
        names = [a.get("name") for a in artists if isinstance(a, dict)]
        return ", ".join(n for n in names if isinstance(n, str) and n)

    def _convert_ytm_tracks(self, raw_tracks, fallback_artist="Unbekannt"):
        tracks = []
        if not isinstance(raw_tracks, list):
            return tracks
        for t in raw_tracks:
            if not isinstance(t, dict):
                continue
            video_id = t.get("videoId")
            if not isinstance(video_id, str) or not video_id:
                continue
            track = normalize_track({
                "id": video_id,
                "title": t.get("title"),
                "uploader": self._ytm_artist_names(t) or fallback_artist,
                "duration": t.get("duration"),
                "thumbnail": self._ytm_thumb_url(t) or f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
            })
            if track is not None:
                tracks.append(track)
        return tracks

    def _clear_list(self, list_widget):
        """Leert eine Liste und bricht einen evtl. noch laufenden schrittweisen Aufbau ab."""
        list_widget._populate_gen = getattr(list_widget, "_populate_gen", 0) + 1
        list_widget.clear()

    # -------------------------------------------------------------------------
    # Google Playlists View
    # -------------------------------------------------------------------------
    def open_playlists_view(self):
        if not self.yt_instance:
            self.handle_google_auth()
            return

        self.switch_view(PAGE_PLAYLISTS)
        self._clear_list(self.list_playlists)
        self.playlists_data = []
        self.lbl_playlists_title.setText("LADE PLAYLISTS...")

        self._start_worker(
            "playlists_worker", PlaylistsWorker(self.yt_instance),
            self.on_playlists_loaded,
            lambda e, rejected=False: self._on_google_view_error(self.lbl_playlists_title, e, rejected)
        )

    def on_playlists_loaded(self, playlists):
        playlists = [p for p in (playlists if isinstance(playlists, list) else []) if isinstance(p, dict) and p.get("playlistId")]
        playlists = playlists[:LIBRARY_COLLECTION_LIMIT]
        self.playlists_data = playlists
        self.lbl_playlists_title.setText(f"MEINE GOOGLE PLAYLISTS ({len(playlists)})")

        rows = []
        for p in playlists:
            count = p.get("count")
            rows.append(({
                "id": self._ytm_text(p.get("playlistId")),
                "title": self._ytm_text(p.get("title"), "Unbenannte Playlist"),
                "uploader": f"{count} Titel" if count not in (None, "") else "Playlist",
                "duration": "PLAYLIST",
                "thumbnail": self._ytm_thumb_url(p)
            }, p))
        self._populate_collection(self.list_playlists, rows, "playlist", "Playlist öffnen", self.open_playlist_detail)

    def _populate_collection(self, list_widget, rows, kind, tooltip, opener):
        """Füllt eine Playlist-/Alben-Übersicht; `rows` sind Paare (Zeilendaten, Eintrag für `opener`).

        Wie populate_list: die billigen Einträge sofort, die Zeilen-Widgets blockweise.
        """
        gen = getattr(list_widget, "_populate_gen", 0) + 1
        list_widget._populate_gen = gen
        list_widget.clear()
        for _ in rows:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 56))
            list_widget.addItem(item)
        self._populate_collection_rows(list_widget, rows, kind, tooltip, opener, gen, 0)

    def _populate_collection_rows(self, list_widget, rows, kind, tooltip, opener, gen, start):
        try:
            if getattr(list_widget, "_populate_gen", None) != gen:
                return  # Liste wurde inzwischen neu befüllt oder geleert
            end = min(start + self.POPULATE_BATCH, len(rows))
            for i in range(start, end):
                item = list_widget.item(i)
                if item is None:
                    return
                track_repr, entry = rows[i]
                row = TrackRowWidget(track_repr, is_queue=False)
                row.play_btn.setToolTip(tooltip)
                row.play_btn.clicked.disconnect()
                row.play_btn.clicked.connect(lambda checked=False, e=entry: opener(e))
                row.queue_btn.hide()
                row.fav_btn.hide()

                list_widget.setItemWidget(item, row)
                self.request_thumbnail(track_repr, row, kind=kind)
        except RuntimeError:
            return  # Liste/Fenster wurde inzwischen zerstört

        if end < len(rows):
            QTimer.singleShot(
                0, lambda: self._populate_collection_rows(list_widget, rows, kind, tooltip, opener, gen, end))

    def on_playlist_item_clicked(self, item):
        row = self.list_playlists.row(item)
        if hasattr(self, "playlists_data") and 0 <= row < len(self.playlists_data):
            self.open_playlist_detail(self.playlists_data[row])

    def open_playlist_detail(self, playlist):
        if not self.yt_instance:
            self.handle_google_auth()
            return
        if not isinstance(playlist, dict):
            return

        self.switch_view(PAGE_PLAYLIST_DETAIL)
        pid = playlist.get("playlistId")
        title = self._ytm_text(playlist.get("title"), "Playlist")
        self._clear_list(self.list_pdetail)
        self.current_playlist_tracks = []
        if not pid:
            self._invalidate_worker("pdetail_worker")
            self.lbl_pdetail_title.setText(f"{title.upper()} (NICHT VERFÜGBAR)")
            return
        self.lbl_pdetail_title.setText(f"{title.upper()} (LADE TITEL...)")

        self._start_worker(
            "pdetail_worker", PlaylistTracksWorker(self.yt_instance, pid),
            self.on_playlist_detail_loaded,
            lambda e, rejected=False: self._on_google_view_error(self.lbl_pdetail_title, e, rejected)
        )

    def on_playlist_detail_loaded(self, data):
        if not isinstance(data, dict):
            data = {}
        title = self._ytm_text(data.get("title"), "Playlist")
        self.current_playlist_tracks = self._convert_ytm_tracks(data.get("tracks"))

        self.lbl_pdetail_title.setText(f"{title.upper()} ({len(self.current_playlist_tracks)} TITEL)")
        self.populate_list(self.list_pdetail, self.current_playlist_tracks, is_queue=False)

    def play_all_playlist_tracks(self):
        if hasattr(self, "current_playlist_tracks") and self.current_playlist_tracks:
            self._replace_queue_and_play(list(self.current_playlist_tracks))

    def on_pdetail_item_double_clicked(self, item):
        widget = self.list_pdetail.itemWidget(item)
        if widget:
            self.play_track_now(widget.track)

    # -------------------------------------------------------------------------
    # Google Alben View
    # -------------------------------------------------------------------------
    def open_albums_view(self):
        if not self.yt_instance:
            self.handle_google_auth()
            return

        self.switch_view(PAGE_ALBUMS)
        self._clear_list(self.list_albums)
        self.albums_data = []
        self.lbl_albums_title.setText("LADE ALBEN...")

        self._start_worker(
            "albums_worker", AlbumsWorker(self.yt_instance),
            self.on_albums_loaded,
            lambda e, rejected=False: self._on_google_view_error(self.lbl_albums_title, e, rejected)
        )

    def on_albums_loaded(self, albums):
        albums = [a for a in (albums if isinstance(albums, list) else []) if isinstance(a, dict) and a.get("browseId")]
        albums = albums[:LIBRARY_COLLECTION_LIMIT]
        self.albums_data = albums
        self.lbl_albums_title.setText(f"MEINE GOOGLE ALBEN ({len(albums)})")

        rows = [({
            "id": self._ytm_text(a.get("browseId")),
            "title": self._ytm_text(a.get("title"), "Unbekanntes Album"),
            "uploader": self._ytm_artist_names(a) or self._ytm_text(a.get("year")),
            "duration": "ALBUM",
            "thumbnail": self._ytm_thumb_url(a)
        }, a) for a in albums]
        self._populate_collection(self.list_albums, rows, "album", "Album öffnen", self.open_album_detail)

    def on_album_item_clicked(self, item):
        row = self.list_albums.row(item)
        if hasattr(self, "albums_data") and 0 <= row < len(self.albums_data):
            self.open_album_detail(self.albums_data[row])

    def open_album_detail(self, album):
        if not self.yt_instance:
            self.handle_google_auth()
            return
        if not isinstance(album, dict):
            return

        self.switch_view(PAGE_ALBUM_DETAIL)
        bid = album.get("browseId")
        title = self._ytm_text(album.get("title"), "Album")
        self._clear_list(self.list_adetail)
        self.current_album_tracks = []
        if not bid:
            self._invalidate_worker("adetail_worker")
            self.lbl_adetail_title.setText(f"{title.upper()} (NICHT VERFÜGBAR)")
            return
        self.lbl_adetail_title.setText(f"{title.upper()} (LADE TITEL...)")

        self._start_worker(
            "adetail_worker", AlbumTracksWorker(self.yt_instance, bid),
            self.on_album_detail_loaded,
            lambda e, rejected=False: self._on_google_view_error(self.lbl_adetail_title, e, rejected)
        )

    def on_album_detail_loaded(self, data):
        if not isinstance(data, dict):
            data = {}
        title = self._ytm_text(data.get("title"), "Album")
        artist = self._ytm_artist_names(data)
        self.current_album_tracks = self._convert_ytm_tracks(data.get("tracks"), fallback_artist=artist or "Unbekannt")

        heading = f"{title.upper()} - {artist}" if artist else title.upper()
        self.lbl_adetail_title.setText(f"{heading} ({len(self.current_album_tracks)} TITEL)")
        self.populate_list(self.list_adetail, self.current_album_tracks, is_queue=False)

    def play_all_album_tracks(self):
        if hasattr(self, "current_album_tracks") and self.current_album_tracks:
            self._replace_queue_and_play(list(self.current_album_tracks))

    def on_adetail_item_double_clicked(self, item):
        widget = self.list_adetail.itemWidget(item)
        if widget:
            self.play_track_now(widget.track)

    # -------------------------------------------------------------------------
    # Lieblingslieder View
    # -------------------------------------------------------------------------
    def open_liked_songs_view(self):
        if not self.yt_instance:
            self.handle_google_auth()
            return

        self.switch_view(PAGE_LIKED)
        self._clear_list(self.list_liked)
        self.current_liked_tracks = []
        self.lbl_liked_title.setText("LADE LIEBLINGSLIEDER...")

        self._start_worker(
            "liked_worker", LikedSongsWorker(self.yt_instance),
            self.on_liked_songs_loaded,
            lambda e, rejected=False: self._on_google_view_error(self.lbl_liked_title, e, rejected)
        )

    def on_liked_songs_loaded(self, tracks):
        self.current_liked_tracks = self._convert_ytm_tracks(tracks)

        self.lbl_liked_title.setText(f"LIEBLINGSLIEDER ({len(self.current_liked_tracks)} TITEL)")
        self.populate_list(self.list_liked, self.current_liked_tracks, is_queue=False)

    def play_all_liked_tracks(self):
        if hasattr(self, "current_liked_tracks") and self.current_liked_tracks:
            self._replace_queue_and_play(list(self.current_liked_tracks))

    def on_liked_item_double_clicked(self, item):
        widget = self.list_liked.itemWidget(item)
        if widget:
            self.play_track_now(widget.track)

    # -------------------------------------------------------------------------
    # Suche & Thumbnails
    # -------------------------------------------------------------------------
    def trigger_quick_search(self, q):
        self.search_input.setText(q)
        self.start_search()

    def start_search(self):
        q = self.search_input.text().strip()
        if not q:
            return

        self.switch_view(PAGE_SEARCH)
        self.lbl_search_header.setText(f"SUCHE NACH '{q.upper()}'...")
        self._clear_list(self.list_search)
        # Alte Treffer dürfen nach einer neuen (oder fehlgeschlagenen) Suche nicht mehr abspielbar sein
        self.search_results = []

        # Eine laufende Suche wird nicht hart beendet (terminate() kann den Interpreter
        # blockieren); ihr Ergebnis wird stattdessen als veraltet verworfen.
        self._start_worker(
            "search_worker", SearchWorker(q),
            self.on_search_finished,
            lambda err: self.lbl_search_header.setText(f"FEHLER: {err}")
        )

    def on_search_finished(self, results):
        results = self._sanitize_tracks(results, dedupe=False)
        self.search_results = results
        self.lbl_search_header.setText(f"SUCHERGEBNISSE ({len(results)})")
        self.populate_list(self.list_search, results, is_queue=False)

    def populate_list(self, list_widget, tracks, is_queue=False):
        tracks = [t for t in (tracks if isinstance(tracks, (list, tuple)) else []) if isinstance(t, dict)]
        gen = getattr(list_widget, "_populate_gen", 0) + 1
        list_widget._populate_gen = gen
        list_widget.clear()
        # Die (billigen) Einträge entstehen sofort, damit Zeilenzahl und Indizes stimmen;
        # die teuren Zeilen-Widgets folgen blockweise, damit große Listen die UI nicht einfrieren.
        for _ in tracks:
            item = QListWidgetItem()
            item.setSizeHint(QSize(0, 56))
            list_widget.addItem(item)
        self._populate_rows(list_widget, tracks, is_queue, gen, 0)

    def _populate_rows(self, list_widget, tracks, is_queue, gen, start):
        from PyQt6.QtCore import QTimer

        try:
            if getattr(list_widget, "_populate_gen", None) != gen:
                return  # Liste wurde inzwischen neu befüllt oder geleert
            current_id = None
            if 0 <= self.current_index < len(self.queue) and isinstance(self.queue[self.current_index], dict):
                current_id = self.queue[self.current_index].get("id")
            fav_ids = {f.get("id") for f in self.favorites if isinstance(f, dict) and isinstance(f.get("id"), str)}

            end = min(start + self.POPULATE_BATCH, len(tracks))
            for i in range(start, end):
                item = list_widget.item(i)
                if item is None:
                    return
                track = tracks[i]
                t_id = track.get("id")
                is_playing = t_id is not None and t_id == current_id
                is_fav = isinstance(t_id, str) and t_id in fav_ids

                row = TrackRowWidget(track, is_queue=is_queue, is_playing=is_playing, is_fav=is_fav)
                row.play_requested.connect(self.play_track_now)
                row.queue_requested.connect(self.add_to_queue)
                row.fav_requested.connect(self.toggle_favorite)
                row.remove_requested.connect(self.remove_from_queue)

                list_widget.setItemWidget(item, row)
                self.request_thumbnail(track, row)
        except RuntimeError:
            return  # Liste/Fenster wurde inzwischen zerstört

        if end < len(tracks):
            QTimer.singleShot(
                0, lambda lw=list_widget, tr=tracks, q=is_queue, g=gen, e=end: self._populate_rows(lw, tr, q, g, e))

    def request_thumbnail(self, track, row_widget, kind="track"):
        import weakref

        item_id = track.get("id") if isinstance(track, dict) else None
        if not isinstance(item_id, str) or not item_id:
            return
        # Schlüssel der Bilder im Speicher: Titel unter ihrer Video-ID (so findet sie auch
        # die Wiedergabeleiste), Playlists und Alben in einem eigenen Namensraum.
        t_id = item_id if kind == "track" else f"{kind}:{item_id}"
        if t_id in self.cached_pixmaps:
            # Als "zuletzt benutzt" markieren (LRU)
            pix = self.cached_pixmaps.pop(t_id)
            self.cached_pixmaps[t_id] = pix
            row_widget.set_thumbnail(pix)
            return

        waiters = self._thumb_waiters.get(t_id)
        if waiters is None:
            waiters = self._thumb_waiters[t_id] = weakref.WeakSet()
        waiters.add(row_widget)

        # Dasselbe Thumbnail nicht mehrfach parallel laden (Listen werden häufig neu aufgebaut)
        now = time.monotonic()
        last = self._thumb_requested_at.get(t_id)
        if last is not None and now - last < self.THUMB_RETRY_SECONDS:
            return
        if len(self._thumb_requested_at) > 5000:
            self._thumb_requested_at.clear()
        self._thumb_requested_at[t_id] = now

        # Nur Web-Adressen laden (keine file:// o.ä. aus manipulierten Daten)
        url = track.get("thumbnail")
        if not isinstance(url, str) or not url.lower().startswith(("https://", "http://")):
            url = None

        max_edge = self.THUMB_MAX_EDGE
        image_signal = self.thumb_image_signal

        def on_done(_item_id, bytes_data, tid=t_id):
            # Läuft im Pool-Thread: Dekodieren & Verkleinern blockiert so nicht die UI.
            # _decode_image prüft Format/Abmessungen und dekodiert direkt in Zielgröße.
            img = _decode_image(bytes_data, max_edge=max_edge)
            if img is None:
                return
            try:
                image_signal.emit(tid, img)
            except RuntimeError:
                pass  # Fenster wurde inzwischen geschlossen

        task = ThumbnailLoader(url, item_id, on_done, kind)
        self.thumb_pool.start(task)

    def on_thumb_loaded(self, t_id, bytes_data):
        img = _decode_image(bytes_data, max_edge=self.THUMB_MAX_EDGE)
        if img is not None:
            self._apply_thumbnail(t_id, img)

    def _apply_thumbnail(self, t_id, img):
        if img is None or img.isNull():
            return
        pix = QPixmap.fromImage(img)
        self.cached_pixmaps.pop(t_id, None)
        self.cached_pixmaps[t_id] = pix
        # Cache begrenzen: älteste (am längsten unbenutzte) Einträge verwerfen
        while len(self.cached_pixmaps) > self.THUMB_CACHE_MAX:
            self.cached_pixmaps.pop(next(iter(self.cached_pixmaps)))
        self._thumb_requested_at.pop(t_id, None)

        # Nur die Zeilen aktualisieren, die auf genau dieses Thumbnail warten
        waiters = self._thumb_waiters.pop(t_id, None)
        for widget in (list(waiters) if waiters else []):
            try:
                widget.set_thumbnail(pix)
            except RuntimeError:
                pass  # Zeile wurde inzwischen gelöscht

        if 0 <= self.current_index < len(self.queue):
            current = self.queue[self.current_index]
            if isinstance(current, dict) and current.get("id") == t_id:
                self.current_thumb.setPixmap(pix)

    # -------------------------------------------------------------------------
    # Playback & Audio-Streaming mit Caching
    # -------------------------------------------------------------------------
    def _current_track(self):
        if 0 <= self.current_index < len(self.queue):
            return self.queue[self.current_index]
        return None

    def _is_closing(self):
        return getattr(self, "_closing", False)

    def _shutdown_event(self):
        # Wird beim Schließen gesetzt und bricht laufende Prefetch-Downloads ab
        event = getattr(self, "_shutdown_evt", None)
        if event is None:
            event = self._shutdown_evt = threading.Event()
        return event

    def _invalidate_pending_skip(self):
        # Jeder Titelwechsel macht ein noch ausstehendes automatisches Überspringen ungültig
        self._play_generation = getattr(self, "_play_generation", 0) + 1
        return self._play_generation

    def _player_do(self, action, *args):
        """Ruft play/pause/stop/setSource/setPosition des Players auf, ohne dabei die GIL zu halten.

        Ein direkter Aufruf aus Python hält die GIL, während Qt im Player auf eine interne
        Sperre wartet. Hält diese Sperre gerade der Thread "QFFmpeg::AudioRenderer", der
        seinerseits (über sipQAudioOutput::disconnectNotify) auf die GIL wartet, friert die
        Oberfläche für immer ein. Beim Auslösen eines Signals gibt PyQt die GIL frei, und die
        Verbindung führt ohne Umweg über Python direkt in den Slot des Players.
        """
        player = self.player
        if player is self.__dict__.get("_wired_player"):
            signal = {"play": self._player_play, "pause": self._player_pause, "stop": self._player_stop,
                      "setSource": self._player_set_source, "setPosition": self._player_set_position}[action]
            signal.emit(*args)
        else:
            # Ersetzter Player (Tests)
            getattr(player, action)(*args)

    def _seek_to(self, position_ms):
        """Springt an eine Stelle des Titels - nie genau ans Ende (siehe SEEK_END_MARGIN_MS)."""
        duration = self.player.duration()
        position_ms = max(0, int(position_ms))
        if duration > 0:
            position_ms = min(position_ms, max(0, duration - SEEK_END_MARGIN_MS))
        self._player_do("setPosition", position_ms)
        # Discord zeigt die Restzeit: nach jedem Sprung neu melden
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._guarded(self.update_discord_status, is_playing=True)

    def _clear_discord_presence(self):
        # Ende der Warteschlange / Fehlschlag: nicht den letzten Titel als "Pausiert" stehen lassen
        if hasattr(self, "discord_worker"):
            self.discord_worker.clear_track()

    def _guarded(self, step, *args, **kwargs):
        """Führt Beiwerk aus (Anzeige, Verlauf, Discord); ein Fehler dort hält die Wiedergabe nie auf.

        Eine Ausnahme in einem Slot wird protokolliert und verworfen. Passierte das
        zwischen "Titel zu Ende" und "nächster Titel läuft", bliebe die Wiedergabe
        ohne jede Meldung stehen.
        """
        try:
            return step(*args, **kwargs)
        except Exception as e:
            name = getattr(step, "__name__", "Schritt")
            print(f"[YPlayer] {name} fehlgeschlagen: {e}", file=sys.stderr)
            log.warning("%s fehlgeschlagen: %s", name, log_exc(e), exc_info=log.isEnabledFor(logging.DEBUG))
            return None

    def _show_now_playing(self, track):
        track_id = track.get("id")
        self.current_title_lbl.setText(_text(track.get("title")))
        self.current_artist_lbl.setText(_text(track.get("uploader")))
        self.lbl_stream_status.setText("LÄDT CACHE...")

        if track_id in self.cached_pixmaps:
            self.current_thumb.setPixmap(self.cached_pixmaps[track_id])
        else:
            # Nicht das Cover des vorherigen Titels stehen lassen
            self.current_thumb.setPixmap(QPixmap())

        is_fav = any(f.get("id") == track_id for f in self.favorites)
        self.update_current_fav_ui(is_fav)

    def _note_track_selected(self, track):
        self.add_to_history(track)
        # Vor dem Cache-Pfad aktualisieren, damit die Markierung auch bei Cache-Treffern stimmt.
        # Nur wenn die Warteschlange sichtbar ist: der Neuaufbau kostet ein Widget pro Eintrag,
        # und switch_view() baut die Liste beim Öffnen der Seite ohnehin neu auf.
        if self.content_stack.currentIndex() == PAGE_QUEUE:
            self.refresh_queue_view()

    def play_track_now(self, track):
        track_id = track.get("id")
        if not is_valid_track_id(track_id):
            self.lbl_stream_status.setText("FEHLER: Ungültige Titel-ID")
            return

        for i, t in enumerate(self.queue):
            if t.get("id") == track_id:
                self.play_index(i)
                return

        insert_pos = self.current_index + 1 if self.current_index >= 0 else len(self.queue)
        self.queue.insert(insert_pos, dict(track))
        self.update_badge_counts()
        self.play_index(insert_pos)

    def play_index(self, index):
        if index < 0 or index >= len(self.queue):
            return

        self.current_index = index
        track = self.queue[index]
        track_id = track.get("id") if isinstance(track, dict) else None
        self._invalidate_pending_skip()
        automatic = getattr(self, "_automatic_play", None)
        if automatic != "retry":
            # Neue Auswahl (Nutzer, Titelende, Überspringen): Wiederholversuche beginnen von vorn
            self._track_attempts = 0
            self._network_wait_step = 0
        if automatic is None:
            # Der Nutzer hat selbst gewählt: frühere Fehlschläge zählen nicht mehr
            self._consecutive_failures = 0
            self._network_failures = 0
        log.debug("Titel gewählt: Index %d von %d, id=%s", index, len(self.queue), log_id(track_id))

        if not isinstance(track, dict):
            self._retire_download_worker()
            self._stop_player()
            self._handle_track_failure("Ungültiger Eintrag in der Warteschlange")
            return

        # Anzeige ist Beiwerk: ein Fehler dort darf den Start des Titels nicht verhindern
        self._guarded(self._show_now_playing, track)

        if not is_valid_track_id(track_id):
            self._retire_download_worker()
            self._stop_player()
            self._handle_track_failure("Ungültige Titel-ID")
            return

        self._guarded(self._note_track_selected, track)

        cached_file = get_cached_audio_path(track_id)
        if cached_file:
            self._retire_download_worker()
            self.on_audio_ready(track, cached_file)
            return

        if track_id in self._invalid_media_ids:
            # Die Datei dieses Titels war in dieser Sitzung schon einmal nicht abspielbar
            # (z.B. fehlender Codec): nicht in einer Schleife immer wieder herunterladen.
            self._retire_download_worker()
            self._stop_player()
            self._handle_track_failure("Audiodatei kann nicht abgespielt werden")
            return

        worker = self.download_worker
        if (worker is not None and worker.isRunning() and not worker.is_cancelled()
                and worker.track.get("id") == track_id):
            # Für genau diesen Titel läuft der Download bereits
            return

        self._retire_download_worker()
        # Alten Titel anhalten: sonst läuft er unter neuem Titelnamen weiter und sein
        # Ende würde den gerade ladenden Titel überspringen.
        self._stop_player()
        # Discord soll nicht weiter den vorherigen Titel als "läuft" anzeigen
        self._guarded(self.update_discord_status, is_playing=False)

        log.info("Titel wird geladen: id=%s", log_id(track_id))
        worker = AudioDownloadWorker(track)
        # Die Signale tragen eine beim Verbinden festgelegte Nummer. self.sender() taugt
        # nicht zur Zuordnung: es ist None, sobald der Worker bereits zerstört wurde.
        token = self._download_seq = getattr(self, "_download_seq", 0) + 1
        # Gebundene Methoden statt Lambdas/partial (siehe _start_worker): die Zuordnung
        # zur Download-Nummer erfolgt über self.sender().
        worker.ready.connect(self._on_download_ready_signal)
        worker.error.connect(self._on_download_error_signal)
        worker.finished.connect(self._on_download_finished_signal)
        self._download_refs[token] = worker
        self.download_worker = worker
        self._download_token = token
        worker.start()

    @property
    def _download_refs(self):
        # Nummer -> Worker, dessen "finished" noch nicht zugestellt wurde
        refs = self.__dict__.get("_download_refs_map")
        if refs is None:
            refs = self._download_refs_map = {}
        return refs

    @property
    def _invalid_media_ids(self):
        # Titel-IDs, deren Cache-Datei in dieser Sitzung nicht abspielbar war
        ids = self.__dict__.get("_invalid_media_id_set")
        if ids is None:
            ids = self._invalid_media_id_set = set()
        return ids

    def _retire_download_worker(self):
        """Löst den aktuellen Download-Worker ab, ohne den Thread hart zu beenden."""
        retired = getattr(self, "_retired_downloads", None)
        if retired is None:
            retired = self._retired_downloads = set()
        pending = set(self._download_refs.values())
        retired.difference_update([w for w in retired if w not in pending and w.isFinished()])

        worker = self.download_worker
        self.download_worker = None
        self._download_token = None
        if worker is None:
            return
        if worker.isRunning():
            # Kooperativ abbrechen (ein laufender QThread wird nie hart beendet)
            worker.cancel()
        if worker.isRunning() or worker in pending:
            # Referenz halten, bis der Thread fertig ist UND sein "finished" zugestellt wurde:
            # ein laufender QThread darf nicht zerstört werden, und bis dahin können noch
            # "ready"/"error" in der Event-Queue liegen.
            retired.add(worker)

    def _stop_player(self):
        self._playback_expected = False
        self._current_audio_path = None
        # Ein "Titelende", das der Player während des eigenen Stoppens meldet, ist keins
        self._ignore_media_end = True
        try:
            self._player_do("stop")
            self._player_do("setSource", QUrl())
        finally:
            self._ignore_media_end = False
        self.slider_progress.setValue(0)
        self.lbl_elapsed.setText(format_duration(0))
        self.lbl_total.setText(format_duration(0))

    def _is_current_download(self, token):
        # Ergebnisse abgelöster (veralteter) Worker ignorieren - auch wenn gerade gar
        # kein Download läuft (beide None dürfen nie als "gleich" gelten).
        current = getattr(self, "_download_token", None)
        if token is None or current is None or self.download_worker is None:
            return False
        return token == current

    def _download_signal_token(self):
        # Nummer des sendenden Workers; None, wenn er unbekannt oder bereits zerstört ist
        sender = self.sender()
        if sender is None:
            return None
        for token, worker in self._download_refs.items():
            if worker is sender:
                return token
        return None

    def _on_download_ready_signal(self, track, local_audio_path):
        self._on_download_ready(self._download_signal_token(), track, local_audio_path)

    def _on_download_error_signal(self, err):
        self._on_download_error(self._download_signal_token(), err)

    def _on_download_finished_signal(self):
        token = self._download_signal_token()
        if token is not None:
            self._on_download_finished(token)

    def _on_download_ready(self, token, track, local_audio_path):
        if not self._is_current_download(token):
            log.debug("Veraltetes Download-Ergebnis verworfen: id=%s", log_id(track.get("id")))
            return
        # Der Worker ist fertig, sein Thread läuft aber noch einen Augenblick: ablösen, damit
        # ein sofortiger neuer Versuch ihn nicht für einen laufenden Download hält.
        self._retire_download_worker()
        self.on_audio_ready(track, local_audio_path)

    def _on_download_error(self, token, err):
        if not self._is_current_download(token):
            log.debug("Veralteter Download-Fehler verworfen")
            return
        worker = self._download_refs.get(token)
        transient = bool(getattr(worker, "error_transient", False))
        self._retire_download_worker()
        self._handle_track_failure(err, transient=transient)

    def _on_download_finished(self, token):
        # "finished" ist das letzte Signal eines Workers: danach steht nichts mehr aus
        worker = self._download_refs.pop(token, None)
        if worker is None:
            return
        # Das Signal kommt unmittelbar vor dem tatsächlichen Thread-Ende
        if worker.isRunning() and not worker.wait(1000):
            return  # bleibt referenziert; wird beim nächsten Ablösen aufgeräumt
        retired = getattr(self, "_retired_downloads", None)
        if retired:
            retired.discard(worker)

    def _has_next_track(self):
        count = len(self.queue)
        if count == 0:
            return False
        if self.repeat_mode == "all":
            return True
        if self.is_shuffle and count > 1:
            return True
        return self.current_index + 1 < count

    def _handle_track_failure(self, message, transient=False):
        """Der aktuelle Titel lässt sich nicht (weiter) abspielen.

        Vorübergehende Fehler (Netzwerk) werden zuerst mit demselben Titel erneut
        versucht. Danach wird zum nächsten Titel gesprungen - außer es scheitern
        mehrere Titel in Folge am Netzwerk: dann wird mit wachsendem Abstand auf die
        Verbindung gewartet. Erst wenn auch das nichts bringt, hält die Wiedergabe an
        und sagt das in der Statuszeile ("ANGEHALTEN: ...").
        """
        if self._is_closing():
            return
        generation = getattr(self, "_play_generation", 0)
        if getattr(self, "_failed_generation", None) == generation:
            # Derselbe Fehlschlag wurde schon behandelt (z.B. Player-Fehler und "InvalidMedia")
            return
        self._failed_generation = generation
        self._playback_expected = False
        track_id = log_id((self._current_track() or {}).get("id"))
        self._guarded(self.btn_play_pause.setIcon, IconFactory.play("#090a0f", 22))
        # Es läuft nichts mehr: Discord soll den Titel weder als "spielt" noch als "Pausiert" zeigen
        self._guarded(self._clear_discord_presence)

        short = _short_error(message, limit=200)
        attempts = getattr(self, "_track_attempts", 0)
        if transient and self._current_track() is not None and attempts < len(DOWNLOAD_RETRY_DELAYS_MS):
            delay = DOWNLOAD_RETRY_DELAYS_MS[attempts]
            self._track_attempts = attempts + 1
            log.info("Laden fehlgeschlagen: id=%s: %s - neuer Versuch %d/%d in %d ms", track_id, short,
                     attempts + 1, len(DOWNLOAD_RETRY_DELAYS_MS), delay)
            self.lbl_stream_status.setText(
                f"NEUER VERSUCH {attempts + 1}/{len(DOWNLOAD_RETRY_DELAYS_MS)}: {_short_error(message, limit=60)}")
            self._schedule_retry(delay, generation)
            return

        waiting = getattr(self, "_network_wait_step", 0) > 0
        if not transient:
            self._network_failures = 0
        if not waiting:
            # Beim Warten auf die Verbindung scheitert immer wieder derselbe Titel: nur einmal zählen
            self._consecutive_failures = getattr(self, "_consecutive_failures", 0) + 1
            if transient:
                self._network_failures = getattr(self, "_network_failures", 0) + 1
        failures = getattr(self, "_consecutive_failures", 0)
        log.warning("Wiedergabe fehlgeschlagen: id=%s (%s, %d in Folge): %s", track_id,
                    "vorübergehend" if transient else "endgültig", failures, short)
        self.lbl_stream_status.setText(f"FEHLER: {_short_error(message, limit=80)}")

        if transient and getattr(self, "_network_failures", 0) >= MAX_CONSECUTIVE_FAILURES:
            # Schutz vor Dauerschleife (z.B. offline): nicht die ganze Warteschlange durchrasen,
            # sondern beim aktuellen Titel bleiben und es in wachsenden Abständen erneut versuchen.
            step = getattr(self, "_network_wait_step", 0)
            if step < len(NETWORK_WAIT_DELAYS_MS):
                delay = NETWORK_WAIT_DELAYS_MS[step]
                self._network_wait_step = step + 1
                log.warning("Mehrere Titel in Folge nicht ladbar: warte %d ms auf die Verbindung (Versuch %d/%d)",
                            delay, step + 1, len(NETWORK_WAIT_DELAYS_MS))
                self.lbl_stream_status.setText(
                    f"WARTET: Laden fehlgeschlagen – neuer Versuch in {max(1, round(delay / 1000))} s")
                self._schedule_retry(delay, generation)
            else:
                self._halt_playback("Laden mehrfach fehlgeschlagen – Verbindung prüfen, dann Play drücken")
            return

        if not self._has_next_track():
            log.info("Kein weiterer Titel nach dem Fehlschlag: Wiedergabe endet")
            return
        limit = min(len(self.queue), MAX_UNPLAYABLE_IN_A_ROW)
        if failures >= limit:
            # Jeder Titel der Warteschlange (bzw. sehr viele in Folge) ist gescheitert
            if failures >= len(self.queue):
                self._halt_playback("kein abspielbarer Titel in der Warteschlange")
            else:
                self._halt_playback(f"{failures} Titel in Folge nicht abspielbar")
            return
        log.info("Überspringe id=%s in %d ms", track_id, AUTO_SKIP_DELAY_MS)
        QTimer.singleShot(AUTO_SKIP_DELAY_MS, lambda: self._auto_skip_failed(generation))

    def _halt_playback(self, reason):
        """Die Wiedergabe kann nicht fortgesetzt werden: deutlich sagen statt still stehen."""
        log.warning("Wiedergabe angehalten: %s", reason)
        self._playback_expected = False
        self.lbl_stream_status.setText(f"ANGEHALTEN: {reason}")

    def _schedule_retry(self, delay_ms, generation):
        QTimer.singleShot(delay_ms, lambda: self._retry_current(generation))

    def _retry_current(self, generation):
        # Nur wenn inzwischen kein anderer Titel gewählt (oder alles gestoppt) wurde
        if self._is_closing() or generation != getattr(self, "_play_generation", 0):
            return
        if self._current_track() is None:
            return
        log.info("Neuer Ladeversuch: id=%s", log_id(self._current_track().get("id")))
        # play_index soll die Zähler dieses Titels nicht zurücksetzen
        self._play_automatically(self.play_index, self.current_index, kind="retry")

    def _play_automatically(self, step, *args, kind="advance"):
        """Titelwechsel ohne Zutun des Nutzers (Titelende, Überspringen, neuer Versuch)."""
        previous = getattr(self, "_automatic_play", None)
        self._automatic_play = kind
        try:
            step(*args)
        finally:
            self._automatic_play = previous

    def _auto_skip_failed(self, generation):
        # Nur überspringen, wenn inzwischen kein anderer Titel gewählt wurde
        if self._is_closing() or generation != getattr(self, "_play_generation", 0):
            return
        self._play_automatically(self.play_next)

    def on_audio_ready(self, track, local_audio_path):
        current = self._current_track()
        if self._is_closing() or current is None or current.get("id") != track.get("id"):
            # Verspätetes Ergebnis eines Titels, der nicht mehr der aktuelle ist
            return

        try:
            # Zeitstempel auffrischen, damit die Cache-Bereinigung (LRU) zuletzt Gespieltes behält
            os.utime(local_audio_path, None)
        except OSError:
            pass

        log.info("Wiedergabe gestartet: id=%s (%s)", log_id(track.get("id")),
                 os.path.splitext(local_audio_path)[1].lstrip(".") or "?")
        self._guarded(self.lbl_stream_status.setText, "SPIELT")
        generation = getattr(self, "_play_generation", 0)
        self._current_audio_path = local_audio_path
        # Meldet der Player beim Wechsel der Quelle noch ein "Titelende" des alten Titels, zählt es nicht
        self._ignore_media_end = True
        try:
            self._player_do("setSource", QUrl.fromLocalFile(local_audio_path))
        finally:
            self._ignore_media_end = False
        if getattr(self, "_failed_generation", None) == generation or generation != getattr(self, "_play_generation", 0):
            # Schon das Laden der Datei ist gescheitert (und wurde behandelt)
            return
        self._playback_expected = True
        self._stall_ticks = 0
        self._stall_recoveries = 0
        self._player_do("play")
        self._guarded(self.btn_play_pause.setIcon, IconFactory.pause("#090a0f", 22))

        # Vorladen und Aufräumen sind Beiwerk: ein Fehler dort darf den Start nie stören
        for background_step in (self.prefetch_next_track, self.start_cache_prune):
            try:
                background_step()
            except Exception as e:
                _eprint(f"[YPlayer] {background_step.__name__} fehlgeschlagen: {e}")
                log.warning("%s fehlgeschlagen: %s", background_step.__name__, log_exc(e))
        self._guarded(self.update_discord_status, is_playing=True)

    def _cancel_prefetch(self, keep_id=None):
        """Bricht einen laufenden Prefetch ab (außer er lädt gerade `keep_id`)."""
        previous = getattr(self, "_prefetch_state", None)
        if previous is None:
            return
        prev_id, prev_event = previous
        if keep_id is not None and prev_id == keep_id:
            return
        prev_event.set()
        self._prefetch_state = None

    def prefetch_next_track(self):
        count = len(self.queue)
        if self._is_closing():
            return
        current = self._current_track()
        current_id = current.get("id") if current else None
        # Bei Zufallswiedergabe ist der nächste Titel nicht vorhersagbar
        if current is None or count < 2 or self.is_shuffle:
            self._cancel_prefetch(keep_id=current_id)
            return
        next_index = self.current_index + 1
        if next_index >= count:
            if self.repeat_mode != "all":
                self._cancel_prefetch(keep_id=current_id)
                return
            next_index = 0

        next_id = self.queue[next_index].get("id")

        cancel_event = None
        previous = getattr(self, "_prefetch_state", None)
        if previous is not None:
            prev_id, prev_event = previous
            if prev_id == next_id:
                cancel_event = prev_event
            elif prev_id != current_id:
                # Nicht mehr benötigten Prefetch abbrechen (schnelles Durchschalten)
                prev_event.set()

        if not is_valid_track_id(next_id) or get_cached_audio_path(next_id):
            return
        if next_id in self._invalid_media_ids:
            return

        if cancel_event is None or cancel_event.is_set():
            cancel_event = threading.Event()
        self._prefetch_state = (next_id, cancel_event)
        shutdown_event = self._shutdown_event()
        task = PrefetchWorker(next_id, lambda: cancel_event.is_set() or shutdown_event.is_set())
        self.thread_pool.start(task)

    def start_cache_prune(self):
        """Begrenzt die Größe des Audio-Caches im Hintergrund."""
        try:
            max_bytes = float(self.settings.get("audio_cache_max_mb", AUDIO_CACHE_MAX_BYTES / (1024 * 1024)))
            max_bytes *= 1024 * 1024
        except (TypeError, ValueError, AttributeError, OverflowError):
            max_bytes = AUDIO_CACHE_MAX_BYTES
        # NaN/Infinity übersteht json.load, lässt sich aber nicht in Bytes umrechnen
        if not math.isfinite(max_bytes):
            max_bytes = AUDIO_CACHE_MAX_BYTES
        self.start_thumb_cache_prune()
        if max_bytes <= 0 or self._is_closing():
            return

        self.thread_pool.start(CachePruneWorker(int(max_bytes), self._protected_cache_ids(),
                                                self._protected_cache_ids))

    def _protected_cache_ids(self):
        """IDs, deren Cache-Dateien gerade nicht gelöscht werden dürfen (laufender und nächster Titel).

        Wird auch aus dem Bereinigungs-Thread aufgerufen (nur lesend), unmittelbar vor jedem Löschen.
        """
        protected = set()
        queue = self.queue
        count = len(queue)
        current = self.current_index
        next_index = current + 1
        if next_index >= count and self.repeat_mode == "all":
            next_index = 0
        for idx in (current, next_index):
            if 0 <= idx < count:
                try:
                    protected.add(queue[idx].get("id"))
                except (IndexError, AttributeError):
                    pass
        prefetch = getattr(self, "_prefetch_state", None)
        if prefetch is not None:
            # Den gerade vorgeladenen Titel nicht gleich wieder löschen
            protected.add(prefetch[0])
        path = getattr(self, "_current_audio_path", None)
        if isinstance(path, str):
            protected.add(os.path.basename(path).split(".", 1)[0])
        return protected

    def start_thumb_cache_prune(self):
        """Begrenzt den Thumbnail-Cache im Hintergrund (höchstens alle THUMB_PRUNE_INTERVAL Sekunden)."""
        if self._is_closing():
            return
        now = time.monotonic()
        last = getattr(self, "_thumb_prune_at", None)
        if last is not None and now - last < THUMB_PRUNE_INTERVAL:
            return
        self._thumb_prune_at = now
        self.thread_pool.start(ThumbCachePruneWorker())

    def toggle_play_pause(self):
        state = self.player.playbackState()
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self._playback_expected = False
            self._player_do("pause")
            self.btn_play_pause.setIcon(IconFactory.play("#090a0f", 22))
            self.lbl_stream_status.setText("PAUSIERT")
            log.debug("Pausiert (Nutzer)")
            self._guarded(self.update_discord_status, is_playing=False)
        elif self.player.source().isEmpty():
            # Noch nichts geladen (oder Ladefehler): aktuellen bzw. ersten Titel starten
            if self.queue:
                self.play_index(self.current_index if self._current_track() is not None else 0)
        else:
            self._playback_expected = True
            self._stall_ticks = 0
            self._stall_recoveries = 0
            self._player_do("play")
            self.btn_play_pause.setIcon(IconFactory.pause("#090a0f", 22))
            self.lbl_stream_status.setText("SPIELT")
            log.debug("Fortgesetzt (Nutzer)")
            self._guarded(self.update_discord_status, is_playing=True)

    def play_next(self):
        if not self.queue:
            return

        count = len(self.queue)
        if self.is_shuffle and count > 1:
            # Nie denselben Titel direkt noch einmal ziehen
            candidates = [i for i in range(count) if i != self.current_index]
            current = self._current_track()
            if current is not None:
                played = getattr(self, "_shuffle_history", None)
                if played is None:
                    played = self._shuffle_history = []
                played.append(current.get("id"))
                del played[:-200]
            self.play_index(random.choice(candidates))
            return

        if self.current_index + 1 < count:
            self.play_index(self.current_index + 1)
        elif self.repeat_mode == "all":
            self.play_index(0)
        elif self.player.playbackState() != QMediaPlayer.PlaybackState.PlayingState:
            self._playback_expected = False
            self.lbl_stream_status.setText("ENDE")

    def play_prev(self):
        if not self.queue:
            return

        if self.player.position() > 3000:
            self._seek_to(0)
            if (self.player.playbackState() == QMediaPlayer.PlaybackState.StoppedState
                    and not self.player.source().isEmpty() and self._current_track() is not None):
                # Nach dem Ende der Warteschlange: den letzten Titel wirklich neu starten
                self._playback_expected = True
                self._stall_ticks = 0
                self._player_do("play")
                self.lbl_stream_status.setText("SPIELT")
            return

        if self.is_shuffle:
            # Bei Zufallswiedergabe zum tatsächlich zuvor gespielten Titel zurück
            played = getattr(self, "_shuffle_history", [])
            while played:
                prev_id = played.pop()
                idx = next((i for i, t in enumerate(self.queue) if t.get("id") == prev_id), -1)
                if idx != -1 and idx != self.current_index:
                    self.play_index(idx)
                    return

        if self.current_index - 1 >= 0:
            self.play_index(self.current_index - 1)
        else:
            self.play_index(len(self.queue) - 1)

    def on_media_status_changed(self, status):
        log.debug("Medienstatus: %s (Position %s / Dauer %s ms)", getattr(status, "name", status),
                  self.player.position(), self.player.duration())
        if status in (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia):
            # Titel ist abspielbar: Fehlerzähler für das automatische Überspringen zurücksetzen
            self._consecutive_failures = 0
            self._network_failures = 0
            self._network_wait_step = 0
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            if self._current_track() is not None and not self.player.source().isEmpty():
                path = getattr(self, "_current_audio_path", None)
                if isinstance(path, str) and path and not os.path.exists(path):
                    # Die Datei wurde zwischen Cache-Prüfung und Start gelöscht (z.B. von der
                    # Cache-Bereinigung): das liegt nicht am Titel - einfach neu laden.
                    self._current_audio_path = None
                    self._handle_track_failure("Audiodatei fehlt im Cache", transient=True)
                    return
                if self._discard_unplayable_file():
                    # Erstes Mal: die Datei kann schlicht beschädigt sein - einmal neu laden
                    self._handle_track_failure("Audiodatei beschädigt – wird neu geladen", transient=True)
                else:
                    self._handle_track_failure("Audiodatei kann nicht abgespielt werden")
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            if getattr(self, "_ignore_media_end", False) or getattr(self, "_current_audio_path", None) is None \
                    or self._current_track() is None:
                # Kein eigenes Titelende: der Player wurde gerade von uns gestoppt/umgeschaltet
                log.debug("Titelende ignoriert (kein laufender Titel)")
                return
            self._on_track_ended()

    def _on_track_ended(self, reason="Titelende"):
        """Der aktuelle Titel ist zu Ende: wiederholen, weiterspringen oder aufhören.

        Bewusst ohne Vergleich von Position und Dauer: Dateien ohne Dauer im Kopf
        (duration() == 0) oder mit falscher Dauer enden sonst, ohne dass es weitergeht.
        """
        log.info("%s: id=%s (Position %s / Dauer %s ms, Wiederholen=%s, Zufall=%s)", reason,
                 log_id((self._current_track() or {}).get("id")), self.player.position(), self.player.duration(),
                 self.repeat_mode, bool(self.is_shuffle))
        try:
            if self.repeat_mode == "one":
                self._playback_expected = True
                self._stall_ticks = 0
                self._player_do("setPosition", 0)
                self._player_do("play")
                self._guarded(self.update_discord_status, is_playing=True)
            elif self._has_next_track():
                self._play_automatically(self.play_next)
            else:
                self._playback_expected = False
                self.lbl_stream_status.setText("ENDE")
                self._guarded(self._clear_discord_presence)
        except Exception as e:
            # Darf nie still enden: als Fehlschlag behandeln, damit es mit dem nächsten Titel weitergeht
            log.error("Titelwechsel fehlgeschlagen: %s", log_exc(e), exc_info=True)
            self._failed_generation = None
            self._handle_track_failure("Interner Fehler beim Titelwechsel")

    def on_player_error(self, error, error_string=""):
        if error == QMediaPlayer.Error.NoError:
            return
        # Nur protokollieren: "InvalidMedia" bzw. der Wächter sorgen dafür, dass es weitergeht
        log.warning("Player-Fehler: %s (%s); id=%s, Zustand=%s, Status=%s, Position %s ms",
                    getattr(error, "name", error), _short_error(error_string, limit=120),
                    log_id((self._current_track() or {}).get("id")),
                    getattr(self.player.playbackState(), "name", "?"),
                    getattr(self.player.mediaStatus(), "name", "?"), self.player.position())
        if getattr(self, "_playback_expected", False):
            generation = getattr(self, "_play_generation", 0)
            QTimer.singleShot(PLAYER_ERROR_GRACE_MS, lambda: self._after_player_error(generation))

    def _after_player_error(self, generation):
        """Spielt der Player nach einem Fehler nicht weiter, sofort eingreifen (nicht erst der Wächter)."""
        if (self._is_closing() or generation != getattr(self, "_play_generation", 0)
                or not getattr(self, "_playback_expected", False)
                or getattr(self, "_failed_generation", None) == generation):
            return
        state = self.player.playbackState()
        if state == QMediaPlayer.PlaybackState.StoppedState:
            self._stall_ticks = 0
            self._recover_stalled_playback(state, after_error=True)

    def on_audio_outputs_changed(self):
        """Ausgabegeräte haben sich geändert: fehlt unseres, auf das Standardgerät wechseln."""
        if self._is_closing():
            return
        try:
            current = self.audio_output.device()
            available = QMediaDevices.audioOutputs()
            default = QMediaDevices.defaultAudioOutput()
            log.info("Audio-Ausgabegeräte geändert: %d verfügbar", len(available))
            if default.isNull() or any(dev.id() == current.id() for dev in available):
                return
            log.warning("Aktuelles Ausgabegerät ist verschwunden: wechsle auf das Standardgerät")
            self.audio_output.setDevice(default)
        except Exception as e:
            log.warning("Wechsel des Ausgabegeräts fehlgeschlagen: %s", log_exc(e))

    # -------------------------------------------------------------------------
    # Wächter: Wiedergabe und Download müssen vorankommen
    # -------------------------------------------------------------------------
    def _watchdog_tick(self):
        if self._is_closing():
            return
        for check in (self._check_playback_progress, self._check_download_progress):
            try:
                check()
            except Exception as e:
                log.warning("%s fehlgeschlagen: %s", check.__name__, log_exc(e),
                            exc_info=log.isEnabledFor(logging.DEBUG))

    def _check_playback_progress(self):
        """Soll gespielt werden, muss sich die Position bewegen - sonst eingreifen."""
        state = self.player.playbackState()
        if (not getattr(self, "_playback_expected", False) or self.is_seeking
                or state == QMediaPlayer.PlaybackState.PausedState or self._current_track() is None):
            self._stall_ticks = 0
            return
        key = (getattr(self, "_play_generation", 0), self.player.position())
        if key != getattr(self, "_stall_key", None):
            self._stall_key = key
            self._stall_ticks = 0
            return
        self._stall_ticks = getattr(self, "_stall_ticks", 0) + 1
        if self._stall_ticks < PLAYBACK_STALL_TICKS:
            return
        self._stall_ticks = 0
        self._recover_stalled_playback(state)

    def _recover_stalled_playback(self, state, after_error=False):
        """Die Wiedergabe steht, obwohl sie laufen soll (kein Titelende gemeldet, Ausgabe weg, ...)."""
        position = self.player.position()
        duration = self.player.duration()
        path = getattr(self, "_current_audio_path", None)
        recoveries = self._stall_recoveries = getattr(self, "_stall_recoveries", 0) + 1
        log.warning("Wiedergabe steht: id=%s, Zustand=%s, Status=%s, Fehler=%s, Position %s / Dauer %s ms "
                    "(Eingriff %d)", log_id((self._current_track() or {}).get("id")),
                    getattr(state, "name", state), getattr(self.player.mediaStatus(), "name", "?"),
                    getattr(self.player.error(), "name", "?"), position, duration, recoveries)
        # Ohne Fehler gestoppt = der Titel ist durch; nach einem Fehler dagegen erst neu laden
        stopped = state != QMediaPlayer.PlaybackState.PlayingState and not after_error
        at_end = duration > 0 and position >= duration - 1500
        if recoveries == 1 and (stopped or at_end):
            # Der Titel ist faktisch zu Ende, nur das "Titelende" kam nie an
            self._on_track_ended(reason="Titelende (vom Wächter erkannt)")
            return
        if recoveries == 1 and isinstance(path, str) and os.path.exists(path):
            # Mitten im Titel stehen geblieben: einmal neu laden und an derselben Stelle fortsetzen
            self.lbl_stream_status.setText("SPIELT (NEU GESTARTET)")
            self._ignore_media_end = True
            try:
                self._player_do("stop")
                self._player_do("setSource", QUrl())
                self._guarded(self.audio_output.setDevice, QMediaDevices.defaultAudioOutput())
                self._player_do("setSource", QUrl.fromLocalFile(path))
            finally:
                self._ignore_media_end = False
            if position > 0:
                self._player_do("setPosition", position)
            self._player_do("play")
            return
        # Auch der zweite Anlauf steht: diesen Titel aufgeben und weiterspringen
        self._stop_player()
        self._handle_track_failure("Wiedergabe kommt nicht voran")

    def _check_download_progress(self):
        """Ein Download ohne jedes Lebenszeichen wird aufgegeben und der Titel übersprungen."""
        worker = self.download_worker
        if worker is None or not worker.isRunning():
            self._load_ticks = 0
            return
        track_id = worker.track.get("id")
        key = (getattr(self, "_download_token", None), download_activity(track_id))
        if key != getattr(self, "_load_key", None):
            self._load_key = key
            self._load_ticks = 0
            return
        self._load_ticks = getattr(self, "_load_ticks", 0) + 1
        if self._load_ticks < DOWNLOAD_STALL_TICKS:
            return
        self._load_ticks = 0
        log.warning("Download reagiert nicht: id=%s seit %d Takten ohne Fortschritt", log_id(track_id),
                    DOWNLOAD_STALL_TICKS)
        # Kooperativ abbrechen (der Thread endet, sobald yt-dlp zurückkehrt) und weitergehen
        self._retire_download_worker()
        self._handle_track_failure("Download reagiert nicht")

    def _discard_unplayable_file(self):
        """Entfernt die nicht abspielbare Cache-Datei des aktuellen Titels.

        Sonst bliebe sie für immer ein Cache-Treffer und der Titel dauerhaft defekt.
        Beim ersten Mal darf der Titel einmal neu geladen werden (Rückgabe True): die
        Datei kann beschädigt gewesen sein. Scheitert auch die neue Datei, wird die ID
        gemerkt, damit derselbe Titel in dieser Sitzung nicht in einer Schleife
        (löschen -> laden -> wieder ungültig) erneut heruntergeladen wird.
        """
        track = self._current_track()
        track_id = track.get("id") if isinstance(track, dict) else None
        path = getattr(self, "_current_audio_path", None)
        self._current_audio_path = None
        if not is_valid_track_id(track_id) or not isinstance(path, str) or not path:
            return False
        retried = self.__dict__.setdefault("_redownloaded_ids", set())
        may_retry = False
        try:
            file_path = Path(path).resolve()
            # Nur Dateien dieses Titels direkt im Audio-Cache löschen, nie etwas anderes
            if file_path.parent != CACHE_AUDIO.resolve() or not file_path.name.startswith(track_id + "."):
                return False
            if track_id in retried:
                self._invalid_media_ids.add(track_id)
            else:
                retried.add(track_id)
                may_retry = True
            # Quelle lösen, damit die Datei (v.a. unter Windows) nicht mehr gesperrt ist
            self._player_do("setSource", QUrl())
            file_path.unlink(missing_ok=True)
        except OSError as e:
            # Datei nicht löschbar (gesperrt): ein neuer Download brächte nichts
            log.warning("Defekte Cache-Datei nicht löschbar: id=%s: %s", log_id(track_id), log_exc(e))
            self._invalid_media_ids.add(track_id)
            return False
        log.info("Nicht abspielbare Cache-Datei entfernt: id=%s (%s)", log_id(track_id),
                 "wird einmal neu geladen" if may_retry else "Titel gilt in dieser Sitzung als defekt")
        return may_retry

    def on_playback_state_changed(self, state):
        log.debug("Wiedergabezustand: %s", getattr(state, "name", state))
        if state == QMediaPlayer.PlaybackState.PlayingState and getattr(self, "_playback_expected", False):
            # Erst jetzt steht die Dauer fest (Endzeit für Discord); gilt auch für jeden Neustart
            self._guarded(self.update_discord_status, is_playing=True)
        if state == QMediaPlayer.PlaybackState.PlayingState:
            self.btn_play_pause.setIcon(IconFactory.pause("#090a0f", 22))
        else:
            self.btn_play_pause.setIcon(IconFactory.play("#090a0f", 22))

    # -------------------------------------------------------------------------
    # Progress & Volume
    # -------------------------------------------------------------------------
    @staticmethod
    def _format_elapsed(pos_ms):
        # format_duration(0) bedeutet "unbekannt" (--:--); die Position 0 ist aber bekannt
        if not pos_ms:
            return "0:00"
        return format_duration(pos_ms / 1000.0)

    def on_position_changed(self, pos_ms):
        if not self.is_seeking:
            dur_ms = self.player.duration()
            if dur_ms > 0:
                val = max(0, min(1000, int((pos_ms / dur_ms) * 1000)))
            else:
                # Ohne bekannte Dauer (z.B. beim Laden) nicht auf dem alten Wert stehen bleiben
                val = 0
            self.slider_progress.setValue(val)
            self.lbl_elapsed.setText(self._format_elapsed(pos_ms))

    def on_duration_changed(self, dur_ms):
        self.lbl_total.setText(format_duration(dur_ms / 1000.0))
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self._guarded(self.update_discord_status, is_playing=True)

    def on_seek_moved(self, val):
        self.is_seeking = True
        dur_ms = self.player.duration()
        if dur_ms > 0:
            pos = int((val / 1000.0) * dur_ms)
            self.lbl_elapsed.setText(self._format_elapsed(pos))

    def on_seek_released(self):
        dur_ms = self.player.duration()
        if dur_ms > 0:
            target_ms = int((self.slider_progress.value() / 1000.0) * dur_ms)
            self._seek_to(target_ms)
        else:
            # Nichts geladen: Regler nicht auf der gezogenen Position hängen lassen
            self.slider_progress.setValue(0)
        self.is_seeking = False
        is_playing = (self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState)
        self.update_discord_status(is_playing=is_playing)

    def on_seek_action(self, action):
        """Klick in die Leiste oder Tastatur am Regler: dorthin springen (Ziehen läuft über sliderMoved)."""
        if action == QAbstractSlider.SliderAction.SliderMove.value or self.is_seeking:
            return
        # Der Regler übernimmt den neuen Wert erst nach diesem Signal
        QTimer.singleShot(0, self._seek_to_slider)

    def _seek_to_slider(self):
        if self.is_seeking or self._is_closing():
            return
        dur_ms = self.player.duration()
        if dur_ms > 0:
            self._seek_to(int((self.slider_progress.value() / 1000.0) * dur_ms))

    def seek_relative(self, delta_ms):
        dur_ms = self.player.duration()
        if dur_ms <= 0:
            return
        self._seek_to(self.player.position() + delta_ms)

    def on_volume_changed(self, val):
        self.audio_output.setVolume(val / 100.0)
        if val > 0 and self.audio_output.isMuted():
            # Lautstärke bewegen hebt die Stummschaltung auf (sonst bliebe es unhörbar)
            self.audio_output.setMuted(False)
        self.btn_mute.setIcon(IconFactory.volume(muted=(val == 0), color="#8e99ac", size=18))

    def toggle_mute(self):
        muted = not self.audio_output.isMuted()
        self.audio_output.setMuted(muted)
        # Bei Lautstärke 0 bleibt das Symbol auch nach dem Entstummen "stumm"
        show_muted = muted or self.slider_vol.value() == 0
        self.btn_mute.setIcon(IconFactory.volume(muted=show_muted, color="#8e99ac", size=18))

    # -------------------------------------------------------------------------
    # Shuffle & Repeat
    # -------------------------------------------------------------------------
    def toggle_shuffle(self):
        self.is_shuffle = not self.is_shuffle
        self._shuffle_history = []
        color = "#38bdf8" if self.is_shuffle else "#8e99ac"
        self.btn_shuffle.setIcon(IconFactory.shuffle(color, 18))
        self.btn_shuffle.setStyleSheet("border-color: #38bdf8; background-color: rgba(56, 189, 248, 0.12);" if self.is_shuffle else "")
        # Zufall an: laufenden Prefetch abbrechen; Zufall aus: Nachfolger wieder vorladen
        if not self.player.source().isEmpty():
            self.prefetch_next_track()

    def toggle_repeat(self):
        if self.repeat_mode == "off":
            self.repeat_mode = "all"
            self.btn_repeat.setIcon(IconFactory.repeat("#38bdf8", 18, one=False))
            self.btn_repeat.setStyleSheet("border-color: #38bdf8; background-color: rgba(56, 189, 248, 0.12);")
            self.btn_repeat.setToolTip("Wiederholen: Alle")
        elif self.repeat_mode == "all":
            self.repeat_mode = "one"
            self.btn_repeat.setIcon(IconFactory.repeat("#38bdf8", 18, one=True))
            self.btn_repeat.setStyleSheet("border-color: #38bdf8; background-color: rgba(56, 189, 248, 0.12);")
            self.btn_repeat.setToolTip("Wiederholen: 1 Titel")
        else:
            self.repeat_mode = "off"
            self.btn_repeat.setIcon(IconFactory.repeat("#8e99ac", 18, one=False))
            self.btn_repeat.setStyleSheet("")
            self.btn_repeat.setToolTip("Wiederholen: Aus")

    # -------------------------------------------------------------------------
    # Favoriten & Verlauf
    # -------------------------------------------------------------------------
    def update_current_fav_ui(self, is_fav):
        if is_fav:
            self.btn_fav_current.setIcon(IconFactory.heart(filled=True, color="#38bdf8", size=18))
            self.btn_fav_current.setStyleSheet("border-color: #38bdf8; background-color: rgba(56, 189, 248, 0.12);")
        else:
            self.btn_fav_current.setIcon(IconFactory.heart(filled=False, color="#8e99ac", size=18))
            self.btn_fav_current.setStyleSheet("")

    def toggle_current_favorite(self):
        if self.current_index >= 0 and self.current_index < len(self.queue):
            self.toggle_favorite(self.queue[self.current_index])

    def toggle_favorite(self, track):
        track_id = track.get("id")
        if not track_id:
            # Ohne ID lässt sich ein Favorit weder wiederfinden noch entfernen
            return

        existing = [f for f in self.favorites if f.get("id") == track_id]
        if existing:
            self.favorites = [f for f in self.favorites if f.get("id") != track_id]
        elif len(self.favorites) >= FAVORITES_MAX:
            self.lbl_stream_status.setText(f"FEHLER: Favoritenliste ist voll (max. {FAVORITES_MAX})")
            return
        else:
            self.favorites.insert(0, track)
        self._note_save_result(save_json(FAVORITES_FILE, self.favorites), "Favoriten")
        self.update_badge_counts()

        current = self._current_track()
        if current is not None and current.get("id") == track_id:
            self.update_current_fav_ui(not bool(existing))

        curr = self.content_stack.currentIndex()
        if curr == PAGE_FAVORITES:
            self.refresh_favs_view()
        elif curr == PAGE_SEARCH:
            self.populate_list(self.list_search, getattr(self, "search_results", []), is_queue=False)
        elif curr == PAGE_HOME:
            self.refresh_home_recent()
        else:
            # Übrige Listen (Playlist, Album, Verlauf ...) werden nicht neu aufgebaut:
            # dort das Herz der auslösenden Zeile direkt umschalten.
            row = self.sender()
            if isinstance(row, TrackRowWidget) and hasattr(row, "fav_btn"):
                row.update_fav_icon(not bool(existing))

    def _note_save_result(self, ok, what):
        """Meldet ein fehlgeschlagenes Speichern einmalig in der Statuszeile.

        Die Ursache schreibt save_json nach stderr; hier erfährt der Nutzer, dass seine
        Änderung den Neustart nicht überlebt - ohne Dialog und ohne Dauerschleife.
        """
        failed = self.__dict__.setdefault("_save_failures", set())
        if ok:
            failed.discard(what)
        elif what not in failed:
            failed.add(what)
            self.lbl_stream_status.setText(f"FEHLER: {what} nicht gespeichert")

    def add_to_history(self, track):
        track_id = track.get("id")
        if not track_id:
            return
        self.history = [h for h in self.history if isinstance(h, dict) and h.get("id") != track_id]
        self.history.insert(0, track)
        self.history = self.history[:HISTORY_MAX]
        self._note_save_result(save_json(HISTORY_FILE, self.history), "Verlauf")
        if self.content_stack.currentIndex() == PAGE_HOME:
            self.refresh_home_recent()

    # -------------------------------------------------------------------------
    # Queue Handhabung
    # -------------------------------------------------------------------------
    def add_to_queue(self, track):
        if not is_valid_track_id(track.get("id")):
            self.lbl_stream_status.setText("FEHLER: Ungültige Titel-ID")
            return
        # Kopie: derselbe Titel kann mehrfach eingereiht werden; jeder Eintrag bleibt für sich
        # (remove_from_queue findet den angeklickten Eintrag über die Objektidentität).
        self.queue.append(dict(track))
        self.update_badge_counts()
        if self.content_stack.currentIndex() == PAGE_QUEUE:
            self.refresh_queue_view()
        if self.current_index == -1:
            self.play_index(0)
        elif self.current_index == len(self.queue) - 2:
            # Der neue Titel ist jetzt der nächste: gleich vorladen
            self.prefetch_next_track()

    def remove_from_queue(self, track):
        # Zuerst genau das angeklickte Objekt suchen (Titel können doppelt in der Queue stehen)
        idx = next((i for i, t in enumerate(self.queue) if t is track), -1)
        if idx == -1:
            idx = next((i for i, t in enumerate(self.queue) if t.get("id") == track.get("id")), -1)
        if idx == -1:
            return

        was_current = (idx == self.current_index)
        self.queue.pop(idx)
        if idx < self.current_index:
            self.current_index -= 1
        self.update_badge_counts()

        if was_current:
            if idx < len(self.queue):
                # Der laufende Titel wurde entfernt: mit seinem Nachfolger weitermachen
                self.play_index(idx)
                return
            self._reset_now_playing()

        if self.content_stack.currentIndex() == PAGE_QUEUE:
            self.refresh_queue_view()

    def _reset_now_playing(self):
        """Stoppt die Wiedergabe und setzt die Player-Leiste in den Ausgangszustand."""
        self.current_index = -1
        self._invalidate_pending_skip()
        self._retire_download_worker()
        self._cancel_prefetch()
        self._stop_player()
        self.current_title_lbl.setText("Kein Titel ausgewählt")
        self.current_artist_lbl.setText("Bereit zum Abspielen")
        self.lbl_stream_status.setText("BEREIT")
        self.current_thumb.setPixmap(QPixmap())
        self.update_current_fav_ui(False)
        self.btn_play_pause.setIcon(IconFactory.play("#090a0f", 22))
        if hasattr(self, "discord_worker"):
            self.discord_worker.clear_track()

    def clear_queue(self):
        self.queue.clear()
        self._shuffle_history = []
        # Sonst liefe der alte Titel ohne Queue-Eintrag weiter und der nächste
        # hinzugefügte Titel würde ihn sofort abbrechen.
        self._reset_now_playing()
        self.update_badge_counts()
        if self.content_stack.currentIndex() == PAGE_QUEUE:
            self.refresh_queue_view()

    def _replace_queue_and_play(self, tracks):
        tracks = [t for t in tracks if isinstance(t, dict) and is_valid_track_id(t.get("id"))]
        if not tracks:
            return
        self.queue = tracks
        self._shuffle_history = []
        self.update_badge_counts()
        self.play_index(0)

    def play_all_search_results(self):
        if hasattr(self, "search_results") and self.search_results:
            self._replace_queue_and_play(self.search_results)

    def play_all_favorites(self):
        if self.favorites:
            self._replace_queue_and_play(self.favorites)

    def clear_history(self):
        self.history.clear()
        self._note_save_result(save_json(HISTORY_FILE, []), "Verlauf")
        self.refresh_hist_view()
        self.refresh_home_recent()

    def refresh_queue_view(self):
        self.populate_list(self.list_queue, self.queue, is_queue=True)

    def refresh_favs_view(self):
        self.populate_list(self.list_favs, self.favorites, is_queue=False)

    def refresh_hist_view(self):
        self.populate_list(self.list_hist, self.history, is_queue=False)

    def on_search_item_double_clicked(self, item):
        widget = self.list_search.itemWidget(item)
        if widget:
            self.play_track_now(widget.track)

    def on_queue_item_double_clicked(self, item):
        row = self.list_queue.row(item)
        if row >= 0:
            self.play_index(row)

    def on_fav_item_double_clicked(self, item):
        widget = self.list_favs.itemWidget(item)
        if widget:
            self.play_track_now(widget.track)

    def on_hist_item_double_clicked(self, item):
        widget = self.list_hist.itemWidget(item)
        if widget:
            self.play_track_now(widget.track)

    def closeEvent(self, event):
        self._closing = True
        self._shutdown_event().set()
        if self.exit_watchdog_enabled:
            # Letzte Sicherung: hängt das Beenden (Thread, Multimedia-Backend), endet der Prozess trotzdem
            arm_exit_watchdog()
        log.info("Fenster wird geschlossen")

        try:
            watchdog = getattr(self, "_watchdog_timer", None)
            if watchdog is not None:
                watchdog.stop()
            # Player vollständig abbauen, solange die Ereignisschleife noch läuft (ohne GIL, siehe _player_do)
            self._player_do("stop")
            self._player_do("setSource", QUrl())
        except Exception:
            pass

        # Laufende Downloads kooperativ abbrechen, wartende Pool-Aufgaben verwerfen
        threads = set(getattr(self, "_retired_downloads", ()))
        threads.update(getattr(self, "_retired_workers", ()))
        threads.update(v for v in vars(self).values() if isinstance(v, QThread))
        for thread in threads:
            if hasattr(thread, "cancel"):
                thread.cancel()
        pools = [pool for pool in (self.thread_pool, getattr(self, "thumb_pool", None)) if pool is not None]
        for pool in pools:
            pool.clear()

        if hasattr(self, "discord_worker"):
            self.discord_worker.stop()

        # Allen Threads gemeinsam höchstens ein paar Sekunden zum Beenden geben
        deadline = time.monotonic() + 3.0
        for thread in threads:
            if not thread.isRunning():
                continue
            remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
            if not thread.wait(remaining_ms):
                # Hängt z.B. noch im Netzwerk: Referenz behalten statt hart zu beenden,
                # sonst "QThread: Destroyed while thread is still running".
                _ORPHANED_THREADS.add(thread)
        for pool in pools:
            remaining_ms = max(0, int((deadline - time.monotonic()) * 1000))
            if not pool.waitForDone(remaining_ms):
                _ORPHANED_THREADS.add(pool)

        event.accept()


# -----------------------------------------------------------------------------
# Main Entry Point
# -----------------------------------------------------------------------------
def main():
    # Nur als echter Einstiegspunkt (YPlayer.py oder ein Starter ist das Hauptskript) gehört der
    # Prozess der Anwendung. Ruft ein fremder Prozess main() auf, endet sie wie jede Funktion mit
    # SystemExit - ohne Beenden-Wächter und ohne os._exit.
    own_process = _is_app_entry_point()
    _PROCESS_OWNER["owned"] = own_process
    try:
        _run_app(own_process)
    except SystemExit:
        if not own_process:
            disarm_exit_watchdog()
        raise
    except BaseException:
        # Die Anwendung endet nicht auf dem vorgesehenen Weg: kein Wächter darf weiterlaufen
        disarm_exit_watchdog()
        raise
    finally:
        if not own_process:
            _PROCESS_OWNER["owned"] = False


def _run_app(own_process):
    _leave_untrusted_cwd()
    # Diagnoseprotokoll zuerst: auch ein Fehler beim Aufbau der Oberfläche soll darin landen
    debug = debug_logging_requested()
    setup_logging(debug=debug, qt_messages=True)
    log_startup_info(debug)
    # Reste eines abgestürzten Laufs entfernen (Kopien von Browser-Cookie-Datenbanken)
    try:
        if sweep_browser_tmp():
            log.info("Liegen gebliebene Arbeitskopien von Browser-Cookies entfernt")
    except Exception as e:
        log.debug("Aufräumen von %s fehlgeschlagen: %s", BROWSER_TMP_DIR.name, log_exc(e))

    if sys.platform.startswith("linux"):
        os.environ.setdefault("QT_QPA_PLATFORM", "wayland;xcb")
    elif sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("YPlayer.Music.Player.1.0")
        except Exception as e:
            log.debug("AppUserModelID konnte nicht gesetzt werden: %s", log_exc(e))

    # Der eigene Schalter --debug ist kein Qt-Argument
    app = QApplication([arg for i, arg in enumerate(sys.argv) if i == 0 or arg != LOG_DEBUG_FLAG])
    app.setApplicationName("YPlayer")

    # Set Window Icon
    icon_path = find_app_icon()
    if icon_path:
        app.setWindowIcon(QIcon(icon_path))

    font = QFont("Plus Jakarta Sans", 10)
    app.setFont(font)

    window = YPlayerWindow()
    window.exit_watchdog_enabled = own_process
    window.show()
    if STARTUP_WARNINGS:
        message_warning(
            window,
            "YPlayer",
            "Einige Daten können nicht gespeichert werden:\n\n" + "\n".join(STARTUP_WARNINGS)
        )
    log.info("Oberfläche bereit (Qt-Plattform: %s)", getattr(app, "platformName", lambda: "?")())
    exit_code = app.exec()
    log.info("YPlayer wird beendet (Rückgabewert %s)", exit_code)
    orphaned = len(_ORPHANED_THREADS)
    hard_exit = bool(orphaned) and own_process
    if orphaned and hard_exit:
        log.warning("%d Hintergrund-Threads hängen noch: Prozess wird sofort beendet", orphaned)
    elif orphaned:
        log.warning("%d Hintergrund-Threads hängen noch (fremder Prozess: kein hartes Beenden)", orphaned)
    shutdown_logging()
    if hard_exit:
        # Sonst wartet der Interpreter beim Beenden auf die hängenden Threads (z.B. im Netzwerk)
        for stream in (sys.stdout, sys.stderr):
            try:
                if stream is not None:
                    stream.flush()
            except (OSError, ValueError):
                pass
        os._exit(_hard_exit_code(exit_code))
    sys.exit(exit_code)


def _hard_exit_code(exit_code):
    """Rückgabewert für das sofortige Beenden: der der Ereignisschleife, sonst ein Fehlerwert.

    Die Oberfläche ist an dieser Stelle regulär geschlossen und alles gespeichert; hängende
    Netzwerk-Threads sind dann kein Fehler (Status 0 bleibt 0, sonst meldeten die Starter bei
    jedem Schließen während eines Downloads einen Absturz). Ein unbrauchbarer Rückgabewert
    aber wird nie zu 0.
    """
    if isinstance(exit_code, int) and not isinstance(exit_code, bool) and 0 <= exit_code <= 255:
        return exit_code
    return EXIT_CODE_EMERGENCY


if __name__ == "__main__":
    main()
