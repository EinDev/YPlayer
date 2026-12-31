"""Gemeinsame Test-Infrastruktur.

YPlayer.py legt beim Import Verzeichnisse im Home an und startet sich ggf. im
eigenen Venv neu. Deshalb wird hier *vor* dem Import ein temporäres Home gesetzt
und Qt auf die Offscreen-Plattform umgestellt.
"""
import atexit
import importlib.util
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

_TMP_HOME = tempfile.mkdtemp(prefix="yplayer-test-home-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ["APPDATA"] = os.path.join(_TMP_HOME, "AppData", "Roaming")
os.environ["LOCALAPPDATA"] = os.path.join(_TMP_HOME, "AppData", "Local")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Orte, an denen ein echtes Discord des Entwicklers seinen IPC-Socket ablegt. Sie werden
# gemerkt, *bevor* die Umgebung umgebogen wird, damit kein Test sie je anspricht.
_REAL_DISCORD_DIRS = {"/tmp"}
for _var in ("TMPDIR", "TMP", "TEMP"):
    if os.environ.get(_var):
        _REAL_DISCORD_DIRS.add(os.path.normpath(os.environ[_var]))
_REAL_RUNTIME_DIRS = {os.path.normpath(d) for d in (
    os.environ.get("XDG_RUNTIME_DIR"),
    f"/run/user/{os.getuid()}" if hasattr(os, "getuid") else None,
) if d}

_TMP_RUNTIME = os.path.join(_TMP_HOME, "xdg-runtime")
os.mkdir(_TMP_RUNTIME, 0o700)
os.environ["XDG_RUNTIME_DIR"] = _TMP_RUNTIME

# Das temporäre Home am Ende der Sitzung wieder entfernen. Fehler werden ignoriert
# (unter Windows können Dateien noch gesperrt sein).
atexit.register(shutil.rmtree, _TMP_HOME, ignore_errors=True)

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_app_module():
    spec = importlib.util.spec_from_file_location("YPlayer", REPO_ROOT / "YPlayer.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["YPlayer"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def yp():
    """Das geladene YPlayer-Modul (mit isoliertem Home-Verzeichnis)."""
    return _load_app_module()


@pytest.fixture(scope="session")
def qapp(yp):
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def _is_real_discord_endpoint(path):
    path = str(path)
    if path.startswith("\\\\.\\pipe\\"):
        return True
    parent = os.path.normpath(os.path.dirname(path))
    if parent in _REAL_DISCORD_DIRS:
        return True
    return any(parent == d or parent.startswith(d + os.sep) for d in _REAL_RUNTIME_DIRS)


@pytest.fixture(autouse=True)
def _no_real_discord(yp, monkeypatch):
    """Kein Test darf ein echtes, laufendes Discord ansprechen.

    Die Socket-Suche liefert nur noch Endpunkte in testeigenen Verzeichnissen. Tests,
    die die Suche selbst ersetzen (monkeypatch), überschreiben diesen Filter einfach.
    """
    real_find = yp.find_discord_sockets

    def find_test_sockets_only():
        return [p for p in real_find() if not _is_real_discord_endpoint(p)]

    monkeypatch.setattr(yp, "find_discord_sockets", find_test_sockets_only)


@pytest.fixture(autouse=True)
def _no_blocking_dialogs(yp, monkeypatch):
    """Ein nicht abgefangener modaler Dialog soll den Test scheitern lassen, statt ihn aufzuhängen.

    Tests, die Dialoge erwarten, ersetzen yp.message_information / message_warning /
    message_question (oder gezielt QMessageBox.exec).
    """
    def unexpected_dialog(box):
        raise AssertionError(f"Unerwarteter modaler Dialog: {box.windowTitle()!r}: {box.text()!r}")

    monkeypatch.setattr(yp.QMessageBox, "exec", unexpected_dialog)


@pytest.fixture(autouse=True)
def _fresh_thumb_budget(yp):
    """Die Zähler des Thumbnail-Caches gelten je Programmlauf - hier je Test."""
    yp._THUMB_BUDGET.reset()
    yield
    yp._THUMB_BUDGET.reset()


def close_window(win):
    """Schließt ein Testfenster genau einmal (Tests schließen es teils schon selbst)."""
    if not getattr(win, "_closing", False):
        win.close()
    win.thread_pool.waitForDone(5000)


@pytest.fixture
def window(yp, qapp):
    """Ein frisches Hauptfenster; Discord-Hintergrundthread wird danach gestoppt."""
    win = yp.YPlayerWindow()
    yield win
    close_window(win)


@pytest.fixture(autouse=True)
def _no_leaked_logging(yp):
    """Kein Test hinterlässt Protokoll-Handler, Ausnahme-Hooks oder gepufferte Meldungen."""
    yield
    yp.shutdown_logging()
    yp._EARLY_LOG.records.clear()


@pytest.fixture(autouse=True)
def _no_leaked_cookie_readers(yp):
    """Verlassene Browser-Lesevorgänge eines Tests sperren keinen späteren Test ("busy")."""
    yield
    with yp._cookie_tmp_lock:
        yp._cookie_abandoned.clear()
