"""Der Testprozess (und jeder andere fremde Prozess) darf nie von YPlayer beendet werden.

Hintergrund: main() beendete den Prozess mit os._exit(Rückgabewert), sobald irgendein
Fensterschluss zuvor einen hängenden Thread in _ORPHANED_THREADS hinterlassen hatte. Unter
pytest endete der Lauf dadurch mitten in der Suite lautlos mit Status 0.

Geprüft werden beide Seiten: die Anwendung (hartes Beenden und Beenden-Wächter nur im eigenen
Prozess) und die Test-Infrastruktur (tests/conftest.py, tools/check_test_run.py).
"""
import faulthandler
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Anwendung: main()
# ---------------------------------------------------------------------------
class _App:
    exit_code: object = 0

    def __init__(self, argv):
        pass

    def setApplicationName(self, name):
        pass

    def setWindowIcon(self, icon):
        pass

    def setFont(self, font):
        pass

    def exec(self):
        return self.exit_code


class _HardExit(BaseException):
    pass


@pytest.fixture
def main_env(yp, qapp, monkeypatch):
    """main() mit Attrappen für Anwendung und Fenster; os._exit wird aufgezeichnet."""
    seen = {"hard_exits": [], "windows": []}

    class FakeWindow:
        exit_watchdog_enabled = False

        def __init__(self):
            seen["windows"].append(self)

        def show(self):
            seen["owned_while_running"] = yp.process_is_owned()

    class FakeApp(_App):
        pass

    def hard_exit(code):
        seen["hard_exits"].append(code)
        raise _HardExit(code)

    monkeypatch.setattr(yp, "QApplication", FakeApp)
    monkeypatch.setattr(yp, "YPlayerWindow", FakeWindow)
    monkeypatch.setattr(yp, "STARTUP_WARNINGS", [])
    monkeypatch.setattr(yp.os, "_exit", hard_exit)
    monkeypatch.setattr(yp, "_ORPHANED_THREADS", set())
    monkeypatch.setitem(yp._PROCESS_OWNER, "owned", False)
    seen["app"] = FakeApp
    return seen


@pytest.mark.parametrize("orphans", [0, 1, 3])
@pytest.mark.parametrize("exit_code", [0, 7])
def test_main_never_hard_exits_a_foreign_process(yp, main_env, orphans, exit_code):
    """pytest ist nicht der Einstiegspunkt: auch mit hängenden Threads endet main() per SystemExit."""
    assert yp._is_app_entry_point() is False
    yp._ORPHANED_THREADS.update(object() for _ in range(orphans))
    main_env["app"].exit_code = exit_code
    with pytest.raises(SystemExit) as exc:
        yp.main()
    assert exc.value.code == exit_code
    assert main_env["hard_exits"] == []
    (window,) = main_env["windows"]
    assert window.exit_watchdog_enabled is False
    assert main_env["owned_while_running"] is False
    assert yp.process_is_owned() is False


@pytest.mark.parametrize("exit_code,expected", [
    (0, 0), (7, 7), (255, 255),
    # Kein verwertbarer Rückgabewert: nie 0
    (None, 70), (True, 70), (-1, 70), (256, 70), ("0", 70), (0.0, 70),
])
def test_entry_point_with_hanging_threads_exits_immediately(yp, main_env, monkeypatch, exit_code, expected):
    monkeypatch.setattr(yp, "_is_app_entry_point", lambda: True)
    yp._ORPHANED_THREADS.add(object())
    main_env["app"].exit_code = exit_code
    with pytest.raises(_HardExit):
        yp.main()
    assert main_env["hard_exits"] == [expected]
    assert yp.EXIT_CODE_EMERGENCY == 70
    (window,) = main_env["windows"]
    assert window.exit_watchdog_enabled is True
    assert main_env["owned_while_running"] is True


def test_entry_point_without_hanging_threads_ends_with_systemexit(yp, main_env, monkeypatch):
    monkeypatch.setattr(yp, "_is_app_entry_point", lambda: True)
    main_env["app"].exit_code = 3
    with pytest.raises(SystemExit) as exc:
        yp.main()
    assert exc.value.code == 3
    assert main_env["hard_exits"] == []
    assert main_env["windows"][0].exit_watchdog_enabled is True
    # Der Prozess gehört der Anwendung bis zu seinem Ende: der Wächter bleibt scharf
    assert yp.process_is_owned() is True


def test_ownership_is_decided_by_the_entry_point_check_alone(yp, main_env, monkeypatch):
    """Eine von außen gesetzte Marke zählt nicht: main() entscheidet bei jedem Aufruf neu."""
    monkeypatch.setitem(yp._PROCESS_OWNER, "owned", True)
    yp._ORPHANED_THREADS.add(object())
    with pytest.raises(SystemExit):
        yp.main()
    assert main_env["hard_exits"] == []
    assert main_env["owned_while_running"] is False


@pytest.mark.parametrize("own_process", [True, False])
def test_main_disarms_the_watchdog_when_it_fails(yp, main_env, monkeypatch, own_process):
    """Endet main() mit einem Fehler statt auf dem vorgesehenen Weg, läuft kein Wächter weiter."""
    monkeypatch.setattr(yp, "_is_app_entry_point", lambda: own_process)
    cancelled = []
    monkeypatch.setattr(yp.faulthandler, "cancel_dump_traceback_later", lambda: cancelled.append(True))

    def broken(self):
        raise RuntimeError("Ereignisschleife kaputt")

    monkeypatch.setattr(main_env["app"], "exec", broken)
    with pytest.raises(RuntimeError):
        yp.main()
    assert cancelled == [True]
    assert main_env["hard_exits"] == []


def test_foreign_main_disarms_the_watchdog_on_its_regular_exit(yp, main_env, monkeypatch):
    cancelled = []
    monkeypatch.setattr(yp.faulthandler, "cancel_dump_traceback_later", lambda: cancelled.append(True))
    with pytest.raises(SystemExit):
        yp.main()
    assert cancelled == [True]


# ---------------------------------------------------------------------------
# Anwendung: Beenden-Wächter
# ---------------------------------------------------------------------------
@pytest.fixture
def armed(yp, monkeypatch, tmp_path):
    calls = {"armed": [], "cancelled": 0}
    monkeypatch.setattr(yp, "LOG_FILE", tmp_path / "yplayer.log")
    monkeypatch.setattr(yp, "_EXIT_WATCHDOG_FILES", [])

    def arm(timeout, repeat=False, file=None, exit=False):
        calls["armed"].append((timeout, exit, file))

    def cancel():
        calls["cancelled"] += 1

    monkeypatch.setattr(yp.faulthandler, "dump_traceback_later", arm)
    monkeypatch.setattr(yp.faulthandler, "cancel_dump_traceback_later", cancel)
    return calls


def test_watchdog_refuses_to_arm_in_a_foreign_process(yp, armed):
    assert yp.process_is_owned() is False
    assert yp.arm_exit_watchdog() is False
    assert armed["armed"] == [] and yp._EXIT_WATCHDOG_FILES == []
    assert not (yp.LOG_FILE).exists()           # nicht einmal die Protokolldatei wird geöffnet


@pytest.mark.parametrize("marker", [1, "yes", object(), None, False])
def test_only_the_exact_marker_counts_as_ownership(yp, armed, monkeypatch, marker):
    monkeypatch.setitem(yp._PROCESS_OWNER, "owned", marker)
    assert yp.process_is_owned() is False
    assert yp.arm_exit_watchdog() is False
    assert armed["armed"] == []


def test_close_with_enabled_watchdog_arms_nothing_in_a_foreign_process(yp, window, armed):
    """Selbst ein Fenster mit eingeschaltetem Wächter kann einen fremden Prozess nicht beenden."""
    window.exit_watchdog_enabled = True
    window.close()
    assert armed["armed"] == []


def test_owned_process_arms_and_disarm_closes_the_stream(yp, armed, monkeypatch):
    monkeypatch.setitem(yp._PROCESS_OWNER, "owned", True)
    assert yp.arm_exit_watchdog() is True
    ((timeout, exits, stream),) = armed["armed"]
    assert (timeout, exits) == (yp.EXIT_WATCHDOG_SECONDS, True)
    assert stream.name == str(yp.LOG_FILE) and not stream.closed
    yp.disarm_exit_watchdog()
    assert armed["cancelled"] == 1
    assert stream.closed and yp._EXIT_WATCHDOG_FILES == []
    yp.disarm_exit_watchdog()                   # mehrfach gefahrlos
    assert armed["cancelled"] == 2


def test_disarm_never_closes_stderr(yp, armed, monkeypatch, tmp_path):
    monkeypatch.setitem(yp._PROCESS_OWNER, "owned", True)
    monkeypatch.setattr(yp, "LOG_FILE", tmp_path / "fehlt" / "yplayer.log")     # nicht zu öffnen
    stderr = open(tmp_path / "stderr.txt", "w", encoding="utf-8")  # noqa: SIM115
    try:
        monkeypatch.setattr(yp.sys, "stderr", stderr)
        assert yp.arm_exit_watchdog() is True
        assert armed["armed"][0][2] is stderr
        yp.disarm_exit_watchdog()
        assert not stderr.closed
    finally:
        stderr.close()


def test_failed_arming_leaves_no_open_stream(yp, armed, monkeypatch):
    monkeypatch.setitem(yp._PROCESS_OWNER, "owned", True)
    streams = []

    def refuse(timeout, repeat=False, file=None, exit=False):
        streams.append(file)
        raise RuntimeError("kein Wächter möglich")

    monkeypatch.setattr(yp.faulthandler, "dump_traceback_later", refuse)
    assert yp.arm_exit_watchdog() is False
    assert streams[0].closed and yp._EXIT_WATCHDOG_FILES == []


def test_real_watchdog_exits_with_a_failure_status(tmp_path):
    """Der echte faulthandler-Wächter beendet einen (Kind-)Prozess mit Status 1, nie 0."""
    proc = subprocess.run(
        [sys.executable, "-c",
         "import faulthandler, time; faulthandler.dump_traceback_later(0.2, exit=True); time.sleep(30)"],
        capture_output=True, text=True, timeout=60, cwd=tmp_path,
    )
    assert proc.returncode == 1
    assert "Timeout" in proc.stderr


# ---------------------------------------------------------------------------
# Test-Infrastruktur: der Schutz in tests/conftest.py
# ---------------------------------------------------------------------------
def test_os_exit_is_turned_into_a_failure(exit_guard):
    assert os._exit is exit_guard._guarded_os_exit
    with pytest.raises(exit_guard.ProcessExitAttempt, match=r"os\._exit\(0\) \(Hauptthread"):
        os._exit(0)
    assert issubclass(exit_guard.ProcessExitAttempt, BaseException)
    assert not issubclass(exit_guard.ProcessExitAttempt, Exception)     # kein except Exception schluckt es
    (attempt,) = exit_guard._EXIT_ATTEMPTS
    assert "test_os_exit_is_turned_into_a_failure" in attempt
    del exit_guard._EXIT_ATTEMPTS[:]            # sonst scheitert dieser Test beim Abbau - siehe unten


def test_exit_watchdog_timer_is_turned_into_a_failure(exit_guard):
    assert faulthandler.dump_traceback_later is exit_guard._guarded_dump_traceback_later
    with pytest.raises(exit_guard.ProcessExitAttempt, match="exit=True"):
        faulthandler.dump_traceback_later(3600, exit=True)
    assert len(exit_guard._EXIT_ATTEMPTS) == 1
    del exit_guard._EXIT_ATTEMPTS[:]
    # Ohne exit=True (so nutzt es pytest selbst) bleibt die Funktion nutzbar
    faulthandler.dump_traceback_later(3600)
    faulthandler.cancel_dump_traceback_later()
    assert exit_guard._EXIT_ATTEMPTS == []


def test_sys_exit_in_a_worker_thread_is_recorded(exit_guard):
    def worker():
        try:
            sys.exit(0)
        except SystemExit:
            pass

    thread = threading.Thread(target=worker)
    thread.start()
    thread.join(10)
    (attempt,) = exit_guard._EXIT_ATTEMPTS
    assert attempt.startswith("sys.exit(0) (Nebenthread")
    del exit_guard._EXIT_ATTEMPTS[:]
    # Im Hauptthread bleibt sys.exit ein gewöhnliches SystemExit
    with pytest.raises(SystemExit) as exc:
        sys.exit(5)
    assert exc.value.code == 5 and exit_guard._EXIT_ATTEMPTS == []


def test_os_exit_in_a_worker_thread_is_recorded(exit_guard):
    thread = threading.Thread(target=os._exit, args=(0,))
    seen = []
    previous = threading.excepthook
    threading.excepthook = lambda args: seen.append(args.exc_type)
    try:
        thread.start()
        thread.join(10)
    finally:
        threading.excepthook = previous
    assert seen == [exit_guard.ProcessExitAttempt]
    (attempt,) = exit_guard._EXIT_ATTEMPTS
    assert attempt.startswith("os._exit(0) (Nebenthread")
    del exit_guard._EXIT_ATTEMPTS[:]


# --- ganze Läufe in einem Kindprozess ---------------------------------------
@pytest.fixture(scope="module")
def sandbox(tmp_path_factory):
    """Eine Kopie von Anwendung und Test-Infrastruktur, in der Probeläufe scheitern dürfen."""
    root = tmp_path_factory.mktemp("probelauf")
    (root / "tests").mkdir()
    (root / "tools").mkdir()
    for name in ("YPlayer.py", "conftest.py", "tests/conftest.py", "tools/check_test_run.py"):
        shutil.copy(REPO_ROOT / name, root / name)
    # Eigene Konfiguration: keine pytest.ini/pyproject.toml weiter oben im Dateisystem mischt sich ein
    (root / "pytest.ini").write_text("[pytest]\n", encoding="utf-8")
    return root


def _probe_run(sandbox, name, source, *args):
    """Lässt pytest in der Kopie laufen; liefert (Prozess, Laufbericht oder None, Prüfschritt)."""
    test_file = sandbox / "tests" / f"test_{name}.py"
    test_file.write_text(source, encoding="utf-8")
    run_file = sandbox / f"{name}.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST", "YPLAYER"))}
    env.update(YPLAYER_TEST_RUN_FILE=str(run_file), QT_QPA_PLATFORM="offscreen")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "no:randomly",
         "--rootdir", str(sandbox), str(test_file), *args],
        capture_output=True, text=True, env=env, cwd=sandbox, timeout=300,
    )
    report = json.loads(run_file.read_text(encoding="utf-8")) if run_file.exists() else None
    check = subprocess.run(
        [sys.executable, str(sandbox / "tools" / "check_test_run.py"), str(run_file)],
        capture_output=True, text=True, cwd=sandbox, timeout=60,
    )
    test_file.unlink()
    return proc, report, check


def test_complete_run_is_reported_as_complete(sandbox):
    proc, report, check = _probe_run(sandbox, "gut", "def test_a(yp):\n    pass\n\ndef test_b():\n    pass\n")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "2 passed" in proc.stdout
    assert report == {"state": "finished", "collected": 2, "ran": 2, "exitstatus": 0}
    assert check.returncode == 0
    assert check.stdout.strip() == "Testlauf vollständig: 2 von 2 Tests gelaufen."


def test_os_exit_in_a_test_fails_that_test_and_the_run_goes_on(sandbox):
    source = (
        "import os\n\n"
        "def test_a_exits():\n    os._exit(0)\n\n"
        "def test_b_swallows(yp):\n"
        "    try:\n        os._exit(0)\n    except BaseException:\n        pass\n\n"
        "def test_c_still_runs():\n    pass\n"
    )
    proc, report, check = _probe_run(sandbox, "exit", source)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    # a scheitert beim Aufruf und beim Abbau, b (Ausnahme verschluckt) beim Abbau, c läuft
    assert "1 failed, 2 passed, 2 errors" in proc.stdout
    assert "ProcessExitAttempt: os._exit(0)" in proc.stdout
    assert "Code unter Test wollte den Testprozess beenden" in proc.stdout
    assert report == {"state": "finished", "collected": 3, "ran": 3, "exitstatus": 1}
    assert check.returncode == 1 and "Status 1" in check.stderr


def test_the_original_defect_cannot_end_the_run_silently(sandbox):
    """Genau der Fehler von damals: hängender Thread vermerkt, dann main() - der Lauf geht weiter."""
    source = (
        "import pytest\n\n"
        "class App:\n"
        "    def __init__(self, argv): pass\n"
        "    def setApplicationName(self, name): pass\n"
        "    def setWindowIcon(self, icon): pass\n"
        "    def setFont(self, font): pass\n"
        "    def exec(self): return 0\n\n"
        "class Window:\n"
        "    def show(self): pass\n\n"
        "def test_a_main_with_orphans(yp, qapp, monkeypatch):\n"
        "    monkeypatch.setattr(yp, 'QApplication', App)\n"
        "    monkeypatch.setattr(yp, 'YPlayerWindow', Window)\n"
        "    monkeypatch.setattr(yp, 'STARTUP_WARNINGS', [])\n"
        "    yp._ORPHANED_THREADS.add(object())\n"
        "    with pytest.raises(SystemExit) as exc:\n"
        "        yp.main()\n"
        "    assert exc.value.code == 0\n\n"
        "def test_b_runs_afterwards():\n    pass\n"
    )
    proc, report, check = _probe_run(sandbox, "waisen", source)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "2 passed" in proc.stdout
    assert report == {"state": "finished", "collected": 2, "ran": 2, "exitstatus": 0}
    assert check.returncode == 0


def test_silent_death_with_status_zero_is_caught_from_outside(sandbox):
    """Ein Ende, das der Schutz im Prozess nicht sieht (C-Ebene), verrät der Laufbericht."""
    source = (
        "import os, sys\n\n"
        "def test_a():\n    pass\n\n"
        "def test_b_dies():\n"
        "    sys.stdout.flush()\n"
        "    real = sys.modules['nt' if os.name == 'nt' else 'posix']._exit\n"
        "    real(0)\n\n"
        "def test_c_never_runs():\n    pass\n"
    )
    proc, report, check = _probe_run(sandbox, "tot", source)
    assert proc.returncode == 0                 # sieht aus wie ein grüner Lauf ...
    assert "passed" not in proc.stdout          # ... hat aber nie eine Zusammenfassung gedruckt
    # Der Bericht wird nach dem Sammeln und am Sitzungsende geschrieben, nicht je Test
    assert report == {"state": "running", "collected": 3, "ran": 0, "exitstatus": None}
    assert check.returncode == 1
    assert "nicht abgeschlossen" in check.stderr and "nur 0 von 3" in check.stderr


def test_process_end_before_session_end_becomes_a_failure_status(sandbox):
    """sys.exit an pytest vorbei (hier: aus einem Hook heraus) endet nicht mit Status 0."""
    plugin = sandbox / "ausstieg_plugin.py"
    plugin.write_text(
        "import pytest, sys\n\n"
        "@pytest.hookimpl(tryfirst=True)\n"
        "def pytest_sessionfinish(session):\n"
        "    sys.stdout.flush()\n"
        "    raise SystemExit(0)\n",
        encoding="utf-8",
    )
    proc, report, check = _probe_run(sandbox, "haken", "def test_a():\n    pass\n", "-p", "ausstieg_plugin")
    assert proc.returncode == 70, proc.stdout + proc.stderr
    assert "FEHLER: Testprozess endet vorzeitig (Test: None, 1 von 1 Tests gelaufen)" in proc.stderr
    assert report == {"state": "running", "collected": 1, "ran": 0, "exitstatus": None}
    assert check.returncode == 1


def test_skipped_tests_of_the_collection_fail_the_session(sandbox):
    """Läuft nur ein Teil der gesammelten Tests, endet die Sitzung nicht mit Status 0."""
    plugin = sandbox / "halbe_plugin.py"
    plugin.write_text(
        "import pytest\n\n"
        "@pytest.hookimpl(tryfirst=True)\n"
        "def pytest_runtestloop(session):\n"
        "    item = session.items[0]\n"
        "    item.config.hook.pytest_runtest_protocol(item=item, nextitem=None)\n"
        "    return True\n",
        encoding="utf-8",
    )
    source = "def test_a():\n    pass\n\ndef test_b():\n    pass\n\ndef test_c():\n    pass\n"
    proc, report, check = _probe_run(sandbox, "halb", source, "-p", "halbe_plugin")
    assert proc.returncode == 70, proc.stdout + proc.stderr
    assert "FEHLER: unvollständiger Testlauf - 1 von 3 gesammelten Tests sind gelaufen" in proc.stderr
    assert report == {"state": "finished", "collected": 3, "ran": 1, "exitstatus": 70}
    assert check.returncode == 1 and "nur 1 von 3" in check.stderr


@pytest.mark.parametrize("args,status,expected", [
    (("-x",), 1, {"state": "finished", "collected": 3, "ran": 1, "exitstatus": 1}),
    (("--collect-only",), 0, {"state": "finished", "collected": 3, "ran": 0, "exitstatus": 0}),
    (("-k", "test_b"), 0, {"state": "finished", "collected": 1, "ran": 1, "exitstatus": 0}),
])
def test_deliberately_shortened_runs_keep_their_own_status(sandbox, args, status, expected):
    """-x, --collect-only und -k sind kein unvollständiger Lauf im Sinne des Schutzes."""
    source = "def test_a():\n    assert False\n\ndef test_b():\n    pass\n\ndef test_c():\n    pass\n"
    proc, report, check = _probe_run(sandbox, "kurz", source, *args)
    assert proc.returncode == status, proc.stdout + proc.stderr
    assert "unvollständiger Testlauf" not in proc.stderr
    assert report == expected
    # Der Prüfschritt von außen verlangt dagegen immer einen vollen, grünen Lauf
    assert check.returncode == (0 if args == ("-k", "test_b") else 1)


def test_run_file_variable_is_not_inherited_by_child_processes():
    assert "YPLAYER_TEST_RUN_FILE" not in os.environ


# ---------------------------------------------------------------------------
# tools/check_test_run.py
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def checker():
    import importlib.util
    spec = importlib.util.spec_from_file_location("check_test_run", REPO_ROOT / "tools" / "check_test_run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("report,fragments", [
    ({"state": "finished", "collected": 10, "ran": 10, "exitstatus": 0}, []),
    ({"state": "running", "collected": 10, "ran": 10, "exitstatus": None}, ["nicht abgeschlossen"]),
    ({"state": "started", "collected": None, "ran": 0, "exitstatus": None},
     ["nicht abgeschlossen", "Testzahlen fehlen"]),
    ({"state": "finished", "collected": 10, "ran": 9, "exitstatus": 0}, ["nur 9 von 10"]),
    ({"state": "finished", "collected": 10, "ran": 11, "exitstatus": 0}, ["nur 11 von 10"]),
    ({"state": "finished", "collected": 0, "ran": 0, "exitstatus": 0}, ["kein einziger Test"]),
    ({"state": "finished", "collected": 10, "ran": 10, "exitstatus": 1}, ["Status 1"]),
    ({"state": "finished", "collected": 10, "ran": 10}, ["Status None"]),
    ({"state": "finished", "collected": True, "ran": True, "exitstatus": 0}, ["Testzahlen fehlen"]),
    ({"state": "finished", "collected": "10", "ran": "10", "exitstatus": 0}, ["Testzahlen fehlen"]),
    ({}, ["nicht abgeschlossen", "Testzahlen fehlen"]),
    ([], ["kein JSON-Objekt"]),
    (None, ["kein JSON-Objekt"]),
])
def test_checker_verdicts(checker, report, fragments):
    problems = checker.check(report)
    assert len(problems) == len(fragments), problems
    for problem, fragment in zip(problems, fragments, strict=True):
        assert fragment in problem


@pytest.mark.parametrize("content", [None, "", "{", "kein json"])
def test_checker_fails_for_missing_or_unreadable_report(checker, tmp_path, capsys, content):
    path = tmp_path / "bericht.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    assert checker.main([str(path)]) == 1
    assert "nicht lesbar" in capsys.readouterr().err


def test_checker_needs_exactly_one_argument(checker):
    for argv in ([], ["a", "b"]):
        with pytest.raises(SystemExit) as exc:
            checker.main(argv)
        assert "check_test_run.py <datei>" in str(exc.value.code)
