"""Gemeinsame Test-Infrastruktur.

YPlayer.py legt beim Import Verzeichnisse im Home an und startet sich ggf. im
eigenen Venv neu. Deshalb wird hier *vor* dem Import ein temporäres Home gesetzt
und Qt auf die Offscreen-Plattform umgestellt.
"""
import atexit
import faulthandler
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import threading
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


_APP_MODULE = None


# -----------------------------------------------------------------------------
# Schutz vor einem stillen Ende des Testlaufs
#
# Code unter Test darf den pytest-Prozess nie beenden. Ein `os._exit(0)` mitten im Lauf sähe
# sonst wie ein grüner Lauf aus, obwohl ein Teil der Tests nie gelaufen ist. Drei Sicherungen:
#   1. os._exit, ein faulthandler-Wächter mit exit=True und sys.exit aus einem Nebenthread
#      lassen den laufenden Test scheitern (statt den Prozess zu beenden).
#   2. Am Ende der Sitzung muss die Zahl der gelaufenen Tests der Zahl der gesammelten
#      entsprechen - sonst endet pytest mit einem Fehlerstatus.
#   3. Endet der Prozess, ohne dass die Sitzung abgeschlossen wurde, macht ein atexit-Haken
#      daraus einen Fehlerstatus; zusätzlich schreibt die Sitzung einen Laufbericht
#      (YPLAYER_TEST_RUN_FILE), den tools/check_test_run.py von außen prüft - das fängt auch
#      ein Ende, das kein Python-Code mehr bemerkt.
# -----------------------------------------------------------------------------
class ProcessExitAttempt(BaseException):
    """Code unter Test wollte den Testprozess beenden.

    BaseException, damit kein `except Exception` im Anwendungscode den Versuch verschluckt.
    """


EXIT_STATUS_INCOMPLETE_RUN = 70
_SESSION_PID = os.getpid()
_REAL_OS_EXIT = os._exit
_REAL_SYS_EXIT = sys.exit
_REAL_DUMP_TRACEBACK_LATER = faulthandler.dump_traceback_later
_EXIT_ATTEMPTS: list[str] = []
_RUN = {"started": False, "finished": False, "collected": None, "ran": 0, "nodeid": None}
# Nicht an Kindprozesse vererben: ein dort gestartetes pytest überschriebe sonst den Bericht.
_RUN_FILE = os.environ.pop("YPLAYER_TEST_RUN_FILE", None)


def _note_exit_attempt(what):
    where = "Hauptthread" if threading.current_thread() is threading.main_thread() else "Nebenthread"
    message = f"{what} ({where}, Test: {_RUN['nodeid']})"
    _EXIT_ATTEMPTS.append(message)
    return message


def _guarded_os_exit(status=0, *args, **kwargs):
    if os.getpid() != _SESSION_PID:          # Kindprozess nach fork(): der darf sich beenden
        _REAL_OS_EXIT(status, *args, **kwargs)
    raise ProcessExitAttempt(_note_exit_attempt(f"os._exit({status!r})"))


def _guarded_dump_traceback_later(timeout, repeat=False, file=None, exit=False):
    if exit:
        raise ProcessExitAttempt(_note_exit_attempt(
            f"faulthandler.dump_traceback_later({timeout!r}, exit=True)"))
    kwargs = {} if file is None else {"file": file}
    return _REAL_DUMP_TRACEBACK_LATER(timeout, repeat=repeat, **kwargs)


def _guarded_sys_exit(*args):
    if threading.current_thread() is not threading.main_thread() and os.getpid() == _SESSION_PID:
        # SystemExit beendet einen Nebenthread lautlos: merken, der Test scheitert beim Abbau
        _note_exit_attempt(f"sys.exit({', '.join(repr(a) for a in args)})")
    _REAL_SYS_EXIT(*args)


os._exit = _guarded_os_exit
faulthandler.dump_traceback_later = _guarded_dump_traceback_later
sys.exit = _guarded_sys_exit


def _write_run_file(state, exitstatus=None):
    if not _RUN_FILE:
        return
    report = {"state": state, "collected": _RUN["collected"], "ran": _RUN["ran"], "exitstatus": exitstatus}
    tmp = _RUN_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(report, handle)
    os.replace(tmp, _RUN_FILE)


def _is_xdist_worker(config):
    return hasattr(config, "workerinput")


def _is_distributed(config):
    """pytest-xdist: der steuernde Prozess sammelt nicht selbst - dort ist kein Zählvergleich möglich."""
    return _is_xdist_worker(config) or config.pluginmanager.hasplugin("dsession")


def pytest_sessionstart(session):
    _RUN.update(started=True, finished=False, collected=None, ran=0)
    if not _is_xdist_worker(session.config):
        _write_run_file("started")


def pytest_collection_finish(session):
    _RUN["collected"] = len(session.items)
    if not _is_xdist_worker(session.config):
        _write_run_file("running")


def pytest_runtest_logstart(nodeid, location):
    _RUN["nodeid"] = nodeid


def pytest_runtest_logfinish(nodeid, location):
    _RUN["ran"] += 1
    _RUN["nodeid"] = None


def _run_was_cut_short(session):
    """Der Lauf wurde absichtlich beendet (-x/--maxfail, Strg+C, --collect-only, interner Fehler)."""
    config = session.config
    return bool(
        session.shouldstop or session.shouldfail
        or config.getoption("collectonly", False)
        or session.exitstatus in (pytest.ExitCode.INTERRUPTED, pytest.ExitCode.INTERNAL_ERROR,
                                  pytest.ExitCode.USAGE_ERROR)
    )


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session, exitstatus):
    _RUN["finished"] = True
    if _is_xdist_worker(session.config):
        return
    problems = []
    collected, ran = _RUN["collected"], _RUN["ran"]
    if (collected is not None and ran != collected and not _run_was_cut_short(session)
            and not _is_distributed(session.config)):
        problems.append(f"{ran} von {collected} gesammelten Tests sind gelaufen")
    if _EXIT_ATTEMPTS:
        problems.append("nicht gemeldete Versuche, den Prozess zu beenden: " + "; ".join(_EXIT_ATTEMPTS))
    if problems:
        sys.__stderr__.write("\nFEHLER: unvollständiger Testlauf - " + " / ".join(problems) + "\n")
        sys.__stderr__.flush()
        if int(session.exitstatus) == 0:
            session.exitstatus = EXIT_STATUS_INCOMPLETE_RUN
    _write_run_file("finished", int(session.exitstatus))


def _fail_unfinished_session():
    """atexit: der Prozess endet, obwohl die Sitzung nie abgeschlossen wurde."""
    if os.getpid() != _SESSION_PID or not _RUN["started"] or _RUN["finished"]:
        return
    try:
        sys.__stderr__.write(
            f"\nFEHLER: Testprozess endet vorzeitig (Test: {_RUN['nodeid']}, "
            f"{_RUN['ran']} von {_RUN['collected']} Tests gelaufen)\n")
        sys.__stderr__.flush()
    finally:
        _REAL_OS_EXIT(EXIT_STATUS_INCOMPLETE_RUN)


atexit.register(_fail_unfinished_session)


@pytest.fixture
def exit_guard():
    """Dieses Modul - für Tests, die den Schutz selbst prüfen (tests/test_process_exit.py)."""
    return sys.modules[__name__]


@pytest.fixture(autouse=True)
def _no_process_exit():
    """Kein Test (und kein von ihm gestarteter Thread) beendet den pytest-Prozess.

    Ein Versuch im Hauptthread wirft sofort ProcessExitAttempt. Hat Anwendungscode die Ausnahme
    abgefangen oder lief der Versuch in einem Nebenthread, scheitert der Test hier beim Abbau.
    Tests, die das Beenden selbst prüfen, ersetzen yp.os._exit bzw. faulthandler gezielt.
    """
    del _EXIT_ATTEMPTS[:]
    yield
    attempts = list(_EXIT_ATTEMPTS)
    del _EXIT_ATTEMPTS[:]
    if attempts:
        pytest.fail("Code unter Test wollte den Testprozess beenden: " + "; ".join(attempts), pytrace=False)


def _load_app_module():
    """Lädt YPlayer.py genau einmal je Testlauf.

    Manche Testdateien brauchen das Modul schon beim Einsammeln (Parametrisierung über
    yp.SKINS). Ein zweites Laden hinge u. a. einen zweiten Zwischenspeicher an den
    Logger "yplayer" - es gäbe dann zwei Fassungen des Moduls mit geteiltem Zustand.
    """
    global _APP_MODULE
    if _APP_MODULE is None:
        spec = importlib.util.spec_from_file_location("YPlayer", REPO_ROOT / "YPlayer.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules["YPlayer"] = module
        spec.loader.exec_module(module)
        _APP_MODULE = module
    return _APP_MODULE


@pytest.fixture(scope="session")
def yp():
    """Das geladene YPlayer-Modul (mit isoliertem Home-Verzeichnis)."""
    return _load_app_module()


@pytest.fixture(autouse=True)
def _caplog_sees_yplayer_logger(request, yp):
    """Lässt caplog auch das Logger "yplayer" sehen (propagate=False).

    Neuere pytest-Versionen hängen den Handler selbst an; mit der Untergrenze aus
    requirements-dev.txt (9.0.3) sieht caplog sonst keine einzige Meldung von YPlayer.
    """
    if "caplog" not in request.fixturenames:
        yield
        return
    handler = request.getfixturevalue("caplog").handler
    yp.log.addHandler(handler)        # doppeltes Anhängen desselben Handlers ist wirkungslos
    try:
        yield
    finally:
        yp.log.removeHandler(handler)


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
def _no_fake_orphans(yp):
    """Attrappen, die ein Test als "hängenden Thread" hinterlässt, bleiben nicht für spätere Tests liegen.

    Echte, noch laufende Threads und Pools bleiben vermerkt: die Referenz hält sie am Leben.
    """
    yield
    from PyQt6.QtCore import QThread, QThreadPool

    for obj in list(yp._ORPHANED_THREADS):
        if not isinstance(obj, (QThread, QThreadPool)):
            yp._ORPHANED_THREADS.discard(obj)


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
