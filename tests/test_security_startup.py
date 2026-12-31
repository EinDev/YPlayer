"""Sicherheitsprüfung des Programmstarts: Protokolldatei als FIFO, Interpreter-Schalter beim Venv-Wechsel."""
import os
import sys
import threading
import types

import pytest

POSIX = os.name == "posix"


@pytest.fixture
def log_file(yp):
    def cleanup():
        yp.shutdown_logging()
        for path in yp.LOG_FILE.parent.glob(yp.LOG_FILE.name + "*"):
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()

    cleanup()
    yield yp.LOG_FILE
    cleanup()


def _log_text(yp):
    return yp.LOG_FILE.read_text(encoding="utf-8")


# -----------------------------------------------------------------------------
# Befund 8: Protokolldatei ist eine FIFO
# -----------------------------------------------------------------------------
@pytest.mark.skipif(not POSIX or not hasattr(os, "mkfifo"), reason="FIFOs gibt es nur unter POSIX")
@pytest.mark.parametrize("with_reader", [False, True])
def test_fifo_in_place_of_log_does_not_block_startup(yp, log_file, with_reader):
    os.mkfifo(log_file)
    reader = os.open(log_file, os.O_RDONLY | os.O_NONBLOCK) if with_reader else None
    result = {}
    thread = threading.Thread(target=lambda: result.setdefault("path", yp.setup_logging()), daemon=True)
    try:
        thread.start()
        thread.join(5)
        assert not thread.is_alive(), "setup_logging() hängt an der FIFO"
        assert result == {"path": None}
        yp.log.warning("läuft ohne Datei weiter")
    finally:
        if reader is not None:
            os.close(reader)
        if thread.is_alive():                       # alte Fassung: den hängenden Thread lösen
            os.close(os.open(log_file, os.O_RDONLY | os.O_NONBLOCK))
        yp.shutdown_logging()
        os.unlink(log_file)


@pytest.mark.skipif(not POSIX, reason="O_NONBLOCK gibt es nur unter POSIX")
def test_log_file_descriptor_is_blocking_again(yp, log_file):
    yp.setup_logging()
    handler = next(h for h in yp.log.handlers if isinstance(h, yp.PrivateRotatingFileHandler))
    assert os.get_blocking(handler.stream.fileno()) is True
    yp.log.warning("geschrieben")
    assert "geschrieben" in _log_text(yp)


# -----------------------------------------------------------------------------
# Befund 9: Interpreter-Schalter beim Wechsel ins Venv
# -----------------------------------------------------------------------------
def _flags(**values):
    base = dict(isolated=0, ignore_environment=0, no_user_site=0, safe_path=False, dont_write_bytecode=0, optimize=0)
    base.update(values)
    return types.SimpleNamespace(**base)


@pytest.mark.parametrize("flags, expected", [
    (_flags(), []),
    (_flags(isolated=1, ignore_environment=1, no_user_site=1, safe_path=True), ["-I"]),
    (_flags(ignore_environment=1), ["-E"]),
    (_flags(no_user_site=1, safe_path=True), ["-s", "-P"]),
    (_flags(ignore_environment=1, no_user_site=1, dont_write_bytecode=1, optimize=2), ["-E", "-s", "-B", "-OO"]),
    (_flags(optimize=9), ["-OO"]),
    (types.SimpleNamespace(), []),
])
def test_interpreter_flags_selection(yp, flags, expected):
    assert yp._interpreter_flags(flags) == expected


def test_reexec_passes_interpreter_flags_through(yp, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(yp, "_venv_python_for_reexec", lambda: "/venv/bin/python3")
    monkeypatch.setattr(yp, "_venv_is_trustworthy", lambda path: True)
    monkeypatch.setattr(yp, "_interpreter_flags", lambda: ["-I"])
    monkeypatch.setattr(yp.os, "execv", lambda path, argv: calls.append((path, argv)))
    monkeypatch.setattr(sys, "argv", ["YPlayer.py", "--debug"])
    monkeypatch.delenv(yp._VENV_REEXEC_GUARD, raising=False)
    yp._reexec_in_venv()
    monkeypatch.delenv(yp._VENV_REEXEC_GUARD, raising=False)
    assert calls == [("/venv/bin/python3", ["/venv/bin/python3", "-I", "YPlayer.py", "--debug"])]


def test_failed_reexec_prints_no_path(yp, monkeypatch, capsys):
    def failing(path, argv):
        raise OSError(8, "Exec format error", "/home/fremder/.local/share/yplayer/venv/bin/python3")

    monkeypatch.setattr(yp, "_venv_python_for_reexec", lambda: "/home/fremder/venv/bin/python3")
    monkeypatch.setattr(yp, "_venv_is_trustworthy", lambda path: True)
    monkeypatch.setattr(yp.os, "execv", failing)
    monkeypatch.delenv(yp._VENV_REEXEC_GUARD, raising=False)
    yp._reexec_in_venv()
    err = capsys.readouterr().err
    assert "Wechsel in das Venv fehlgeschlagen: OSError (errno 8)" in err and "fremder" not in err
    assert yp._VENV_REEXEC_GUARD not in os.environ
