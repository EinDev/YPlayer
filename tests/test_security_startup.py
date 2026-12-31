"""Sicherheitsprüfung des Programmstarts: Protokolldatei als FIFO."""
import os
import threading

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
