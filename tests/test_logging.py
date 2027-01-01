"""Diagnoseprotokoll: Schwärzung, Dateirechte, Rotation, Fehlertoleranz, Ausnahme-Hooks.

Alle "Geheimnisse" in dieser Datei sind erfunden, haben aber die Form echter Werte
(Google-Cookies, SAPISIDHASH, signierte googlevideo-URLs, Discord-Token).
"""
import logging
import os
import stat
import sys
import threading
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
POSIX = os.name == "posix"

SID = "g.a000pQhJ3vXk9Lw2ZrT8mN4bVc6YdF1sGa7HeKu5JoPi0QxWzEtRyUiOpAsDfGhJkLzXcVbNm1234567890ACgYKAbcSARMSFQHGX2Mi"
HSID = "AbCdEfGhIjKlMnOpQ"
SAPISID = "kX9vB2nM4cQ7wE1r/AzY8uT3iO6pL5sDfG"
PSID3 = "g.a000pQhJ3vXk9Lw2ZrT8mN4bVc6YdF1sGa7HeKu5JoPi0QxWzEtRyUiOp"
LOGIN_INFO = "AFmmF2swRQIhAKx7vB2nM4cQ7wE1rAzY8uT3iO6pL5sDfGhJkLzXcVbN:QUQ3MjNmeTZ4dkIybk00Y1E3d0Uxcg=="
COOKIE_HEADER = (
    f"SID={SID}; HSID={HSID}; SSID=A1b2C3d4E5f6G7h8I; APISID=zY8uT3iO6pL5sDfG/AkX9vB2nM4cQ7wE1r; "
    f"SAPISID={SAPISID}; __Secure-1PAPISID={SAPISID}; __Secure-3PAPISID={SAPISID}; __Secure-3PSID={PSID3}; "
    f"LOGIN_INFO={LOGIN_INFO}; PREF=f6=40000000&tz=Europe.Berlin; YSC=dQw4abcXYZ1; VISITOR_INFO1_LIVE=aB3dE5gH7jK"
)
COOKIE_SECRETS = [SID, HSID, "A1b2C3d4E5f6G7h8I", "zY8uT3iO6pL5sDfG", "AkX9vB2nM4cQ7wE1r", SAPISID, "kX9vB2nM4cQ7wE1r",
                  "AzY8uT3iO6pL5sDfG", PSID3, LOGIN_INFO, "AFmmF2sw", "QUQ3MjNm", "Europe.Berlin", "dQw4abcXYZ1",
                  "aB3dE5gH7jK"]
SAPISIDHASH = "1767139200_4f3c2b1a0e9d8c7b6a5f4e3d2c1b0a9f8e7d6c5b"
SIG = "AJfQdSswRQIgK7vB2nM4cQ7wE1rAzY8uT3iO6pL5sDfGhJkLzXcVbNkCIQDx9vB2nM4cQ7wE1rAzY8uT3iO6pL5sDfGhJkLzXcVbNg%3D%3D"
SIGNED_URL = (
    "https://rr3---sn-4g5e6nsk.googlevideo.com/videoplayback?expire=1767160800&ei=aB3dE5gH7jK9lMnOpQ"
    "&ip=203.0.113.77&id=o-AKx7vB2nM4cQ7wE1rAzY8uT3iO6pL5sDfGhJkLzXcVbN&itag=251&source=youtube"
    f"&sparams=expire%2Cei%2Cip%2Cid&sig={SIG}&lsig=AHlkHjAwRQIhAPx7vB2n"
)
DISCORD_TOKEN = "MTQ3NDcwMzI3MTk1OTQ2NTk5NA.GaBcDe.kX9vB2nM4cQ7wE1rAzY8uT3iO6pL5sDfGhJkLz"
NONCE = "3f2b8c1e-9a4d-4e7f-b6a5-0c1d2e3f4a5b"
OPAQUE = "Zx9vB2nM4cQ7wE1rAzY8uT3iO6pL5sDf"


def _home():
    return os.path.expanduser("~")


REDACTION_CASES = [
    # (Bezeichnung, Text, darf nicht vorkommen, muss vorkommen)
    ("cookie-kopfzeile", f"Cookie: {COOKIE_HEADER}", COOKIE_SECRETS, ["Cookie:"]),
    ("cookie-ohne-schluesselwort", f"Anfrage abgelehnt für {COOKIE_HEADER}", COOKIE_SECRETS, ["Anfrage abgelehnt"]),
    ("einzelnes-cookie", f"ungültiger Wert SAPISID={SAPISID} im Profil", [SAPISID, "kX9vB2nM"], ["SAPISID=", "im Profil"]),
    ("set-cookie", f"Set-Cookie: SIDCC={SID}; Domain=.youtube.com; Secure", [SID], ["Set-Cookie:"]),
    ("header-dict-repr",
     repr({"cookie": COOKIE_HEADER, "authorization": f"SAPISIDHASH {SAPISIDHASH}", "x-goog-authuser": "0"}),
     COOKIE_SECRETS + [SAPISIDHASH, "1767139200"], ["x-goog-authuser"]),
    ("header-json", '{"cookie": "%s", "authorization": "SAPISIDHASH %s", "origin": "https://music.youtube.com"}'
     % (COOKIE_HEADER, SAPISIDHASH), COOKIE_SECRETS + [SAPISIDHASH], ["https://music.youtube.com"]),
    ("authorization-zeile", f"Authorization: SAPISIDHASH {SAPISIDHASH}", [SAPISIDHASH, "1767139200"], ["Authorization:"]),
    ("authorization-klein", f"authorization=SAPISIDHASH {SAPISIDHASH}", [SAPISIDHASH], []),
    ("sapisidhash-frei", f"Server lehnt SAPISIDHASH {SAPISIDHASH} ab", [SAPISIDHASH], ["Server lehnt", "ab"]),
    ("sapisid1phash", f"SAPISID1PHASH {SAPISIDHASH}", [SAPISIDHASH], []),
    ("bearer", "HTTP 401 für Bearer ya29.a0AfH6SMBx7vB2nM4cQ7wE1rAzY8uT3iO6pL5", ["ya29", "a0AfH6SMBx7vB2nM4cQ7wE1rAzY8uT3iO6pL5"],
     ["HTTP 401"]),
    ("signierte-url", f"ERROR: unable to download video data: HTTP Error 403: Forbidden ({SIGNED_URL})",
     [SIG, "AJfQdSsw", "203.0.113.77", "expire=", "o-AKx7vB2n", "AHlkHjAw", "videoplayback"],
     ["HTTP Error 403", "googlevideo.com"]),
    ("watch-url", "Fehler bei https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf&si=AbCdEf123456",
     ["PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf", "AbCdEf123456", "list="], ["https://www.youtube.com/watch?v=dQw4w9WgXcQ"]),
    ("url-mit-zugangsdaten", "Proxy http://alice:Geheim123@proxy.example.org:3128/pfad?x=1 antwortet nicht",
     ["alice", "Geheim123", "x=1"], ["http://proxy.example.org:3128/pfad", "antwortet nicht"]),
    ("url-token", "GET https://example.org/api/v1/items?access_token=abc123&page=2#frag fehlgeschlagen",
     ["abc123", "page=2", "frag"], ["https://example.org/api/v1/items", "fehlgeschlagen"]),
    ("discord-token", f"Antwort enthält {DISCORD_TOKEN} im Feld", [DISCORD_TOKEN, "MTQ3NDcw", "GaBcDe"], ["im Feld"]),
    ("discord-nonce", '{"cmd": "SET_ACTIVITY", "nonce": "%s", "evt": "ERROR"}' % NONCE, [NONCE, "3f2b8c1e"],
     ["SET_ACTIVITY", "ERROR"]),
    ("nonce-frei", f"Antwort passt nicht zu {NONCE}", [NONCE], ["Antwort passt nicht"]),
    ("access-token", "access_token=kurz1 refresh_token: 'auchkurz' client_secret=\"abc\"", ["kurz1", "auchkurz", "abc"],
     ["access_token=", "refresh_token"]),
    ("passwort", "password=hunter2, weiter", ["hunter2"], ["weiter"]),
    ("langes-token", f"Schlüssel {OPAQUE} abgelehnt", [OPAQUE], ["Schlüssel", "abgelehnt"]),
    ("hex", "Prüfsumme 9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08", ["9f86d081884c7d65"], ["Prüfsumme"]),
    ("base64", "Blob dGhpcyBpcyBhIHNlY3JldCBzZXNzaW9uIGNvb2tpZSB2YWx1ZSAxMjM0NQ== Ende", ["dGhpcyBpcyBh", "MjM0NQ"],
     ["Blob", "Ende"]),
    ("email", "Konto max.mustermann@example.org nicht gefunden", ["max.mustermann", "example.org"], ["nicht gefunden"]),
    ("ansi", "\x1b[0;31mERROR:\x1b[0m [youtube] dQw4w9WgXcQ: Video unavailable", ["\x1b"],
     ["ERROR: [youtube] dQw4w9WgXcQ: Video unavailable"]),
]


@pytest.mark.parametrize("text, forbidden, required", [c[1:] for c in REDACTION_CASES], ids=[c[0] for c in REDACTION_CASES])
def test_redaction_removes_every_secret_shape(yp, text, forbidden, required):
    result = yp.redact_log_text(text)
    for secret in forbidden:
        assert secret not in result, f"{secret!r} blieb stehen in: {result}"
    for needed in required:
        assert needed in result, f"{needed!r} fehlt in: {result}"
    # Erneutes Schwärzen ändert nichts mehr
    assert yp.redact_log_text(result) == result


@pytest.mark.parametrize("text", [
    "Download fertig: id=dQw4w9WgXcQ, 3412 kB in 2.1 s (webm)",
    "System: Linux-6.8.0-45-generic-x86_64-with-glibc2.39, Python 3.11.9 (x86_64)",
    "System: Windows-10-10.0.19045-SP0, Python 3.14.0 (AMD64)",
    "Bibliotheken: PyQt 6.7.1, Qt 6.7.2, yt-dlp 2025.10.22, ytmusicapi 1.10.2",
    "Sitzungsablage: keyring (Vorgabe YPLAYER_SESSION_STORE=auto)",
    "Discord-IPC verbunden (discord-ipc-0)",
    "DPAPI-Aufruf fehlgeschlagen (Fehlercode 5)",
    "Keine YouTube-Cookies in Firefox gefunden.",
    "ERROR: [youtube] dQw4w9WgXcQ: Sign in to confirm you're not a bot",
    "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
    "Fehler beim Laden von favorites.json: PermissionError: [Errno 13] Permission denied",
])
def test_redaction_keeps_diagnostic_text(yp, text):
    assert yp.redact_log_text(text) == text


def test_redaction_shortens_home_directory(yp):
    home = _home()
    text = f"Fehler beim Öffnen von {os.path.join(home, '.local', 'share', 'yplayer', 'settings.json')}"
    result = yp.redact_log_text(text)
    assert home not in result
    assert "~" + os.sep + ".local" in result
    # Ein Verzeichnis, das nur mit demselben Text beginnt, ist nicht das Home
    other = home + "x/datei"
    # Liegt das Test-Home unter C:\\Users\\<Name> (Windows), greift zusätzlich die Regel für Benutzernamen
    expected = yp._LOG_WINDOWS_HOME_RE.sub(r"\1[Benutzer]", yp._LOG_POSIX_HOME_RE.sub(r"\1[Benutzer]", other))
    assert yp.redact_log_text(other) == expected and not yp.redact_log_text(other).startswith("~")
    assert yp.redact_log_text(f"Interpreter: {home}") == "Interpreter: ~"


def test_redaction_accepts_non_strings_and_empty_text(yp):
    assert yp.redact_log_text("") == ""
    assert yp.redact_log_text(None) == "None"
    assert yp.redact_log_text(42) == "42"


@pytest.mark.parametrize("filler", ["a", "a1B", "x=1; ", "a.b@", "/Ab1", "sid", "%3D", "https://a/b?c=", "'", "A1b2-"])
def test_redaction_stays_fast_and_bounded_on_huge_input(yp, filler):
    import time

    text = filler * (200_000 // len(filler))
    started = time.perf_counter()
    result = yp.redact_log_text(text)
    assert time.perf_counter() - started < 2.0
    assert len(result) <= yp.LOG_TEXT_MAX_LEN * 4        # Schwärzen kann kurze Werte verlängern


def test_log_exc_is_single_line_bounded_and_hides_given_text(yp):
    query = "Mein geheimer Lieblingssong"
    exc = RuntimeError(f"[youtube:search] {query.upper()}: Unable to download API page\n({SIGNED_URL})")
    text = yp.log_exc(exc, hide=(query,))
    assert text.startswith("RuntimeError: ")
    assert "\n" not in text
    assert "geheimer" not in text.lower()
    assert SIG not in text and "expire=" not in text
    assert len(yp.log_exc(ValueError("wort " * 1000))) <= yp.LOG_EXC_MAX_LEN + len("ValueError: ")
    assert yp.log_exc(KeyError()) == "KeyError"


def test_log_id_only_passes_video_ids(yp):
    assert yp.log_id("dQw4w9WgXcQ") == "dQw4w9WgXcQ"
    for bad in ("Ein Songtitel", None, 5, "dQw4w9WgXcQ; rm -rf", ""):
        assert "ungültig" in yp.log_id(bad)


# -----------------------------------------------------------------------------
# Einrichtung der Datei
# -----------------------------------------------------------------------------
def _handlers(yp):
    """Handler von YPlayer selbst (pytest hängt eigene Mitschnitt-Handler an den Logger)."""
    return [h for h in yp.log.handlers if not type(h).__module__.startswith("_pytest")]


def _log_text(yp):
    return yp.LOG_FILE.read_text(encoding="utf-8")


@pytest.fixture
def log_file(yp):
    """Frische Protokolldatei im isolierten Datenverzeichnis."""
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


def test_nothing_is_set_up_at_import_time(yp):
    # Nur der Zwischenspeicher hängt am Logger; es gibt keine Datei-Handler.
    assert _handlers(yp) == [yp._EARLY_LOG]
    assert yp.log.propagate is False
    assert sys.excepthook is not yp._log_uncaught_exception
    assert threading.excepthook is not yp._log_uncaught_thread_exception


def test_log_file_lives_in_isolated_data_dir_and_is_private(yp, log_file):
    home = os.path.realpath(_home())
    assert os.path.realpath(log_file).startswith(home + os.sep)
    assert "yplayer-test-home-" in home, "Tests dürfen nie im echten Home schreiben"
    assert log_file.parent == yp.DATA_DIR and log_file.name == "yplayer.log"

    assert yp.setup_logging() == log_file
    yp.log.info("erste Zeile")
    assert "erste Zeile" in _log_text(yp)
    if POSIX:
        assert stat.S_IMODE(log_file.stat().st_mode) == 0o600
        assert stat.S_IMODE(yp.DATA_DIR.stat().st_mode) == 0o700


@pytest.mark.skipif(not POSIX, reason="Dateirechte gibt es nur unter POSIX")
def test_existing_world_readable_log_is_tightened(yp, log_file):
    log_file.write_text("alt\n", encoding="utf-8")
    os.chmod(log_file, 0o644)
    assert yp.setup_logging() == log_file
    yp.log.info("neu")
    assert stat.S_IMODE(log_file.stat().st_mode) == 0o600
    assert _log_text(yp).startswith("alt\n")        # es wird angehängt, nicht überschrieben


def test_rotation_configuration(yp, log_file):
    yp.setup_logging()
    handler = next(h for h in yp.log.handlers if isinstance(h, logging.handlers.RotatingFileHandler))
    assert isinstance(handler, yp.PrivateRotatingFileHandler)
    assert handler.maxBytes == yp.LOG_MAX_BYTES == 1024 * 1024
    assert handler.backupCount == yp.LOG_BACKUP_COUNT == 3
    assert handler.encoding == "utf-8"
    assert handler.level == logging.INFO


def test_rotation_keeps_backups_private_and_bounded(yp, log_file, monkeypatch):
    monkeypatch.setattr(yp, "LOG_MAX_BYTES", 2000)
    monkeypatch.setattr(yp, "LOG_BACKUP_COUNT", 2)
    yp.setup_logging()
    for i in range(400):
        yp.log.info("Zeile %04d mit etwas Fülltext, damit die Datei wächst", i)
    files = sorted(p.name for p in log_file.parent.glob("yplayer.log*"))
    assert files == ["yplayer.log", "yplayer.log.1", "yplayer.log.2"]
    for name in files:
        path = log_file.parent / name
        assert path.stat().st_size <= 2000 + 200
        if POSIX:
            assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert "Zeile 0399" in _log_text(yp)


def test_default_level_is_info_and_nothing_goes_to_stderr(yp, log_file, capsys):
    yp.setup_logging()
    yp.log.debug("nur mit debug sichtbar")
    yp.log.info("immer sichtbar")
    yp.log.error("ein Fehler")
    text = _log_text(yp)
    assert "nur mit debug sichtbar" not in text
    assert "immer sichtbar" in text and "ein Fehler" in text
    assert " INFO " in text and " ERROR " in text
    captured = capsys.readouterr()
    assert captured.err == "" and captured.out == ""


def test_debug_mode_logs_debug_and_mirrors_to_stderr(yp, log_file, capsys):
    yp.setup_logging(debug=True)
    yp.log.debug("Detail mit Cookie: %s", COOKIE_HEADER)
    assert "Detail mit" in _log_text(yp)
    err = capsys.readouterr().err
    assert "Detail mit" in err
    assert SAPISID not in err and SID not in err


@pytest.mark.parametrize("argv, environ, expected", [
    (["YPlayer.py"], {}, False),
    (["YPlayer.py", "--debug"], {}, True),
    (["--debug"], {}, False),                           # argv[0] ist der Programmname
    (["YPlayer.py", "--debugger"], {}, False),
    (["YPlayer.py"], {"YPLAYER_DEBUG": "1"}, True),
    (["YPlayer.py"], {"YPLAYER_DEBUG": " TRUE "}, True),
    (["YPlayer.py"], {"YPLAYER_DEBUG": "on"}, True),
    (["YPlayer.py"], {"YPLAYER_DEBUG": "0"}, False),
    (["YPlayer.py"], {"YPLAYER_DEBUG": ""}, False),
])
def test_debug_switch(yp, argv, environ, expected):
    assert yp.debug_logging_requested(argv, environ) is expected


def test_windows_launcher_debug_mode_enables_debug_logging():
    # Der Debug-Starter setzt YPLAYER_DEBUG=1 (ausführliches Protokoll) und ruft YPlayer.bat auf,
    # das die Variable unverändert an Python weitergibt.
    debug = (REPO_ROOT / "YPlayer-debug.bat").read_bytes().decode("ascii")
    assert debug.index('set "YPLAYER_DEBUG=1"\r\n') < debug.index("call YPlayer.bat")
    main = (REPO_ROOT / "YPlayer.bat").read_bytes().decode("ascii")
    # Der normale Start setzt die Variable nicht und löscht sie auch nicht
    assert 'set "YPLAYER_DEBUG' not in main


# -----------------------------------------------------------------------------
# Fehlertoleranz: das Protokoll darf die App nie stören
# -----------------------------------------------------------------------------
def test_setup_survives_missing_directory(yp, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(yp, "LOG_FILE", tmp_path / "gibt" / "es" / "nicht" / "yplayer.log")
    assert yp.setup_logging() is None
    yp.log.error("geht ins Leere")
    yp.log.critical("auch das", exc_info=(ValueError, ValueError("x"), None))
    assert not (tmp_path / "gibt").exists()
    # Kein Rückfall auf logging.lastResort (stderr)
    assert capsys.readouterr().err == ""


def test_setup_survives_directory_in_place_of_file(yp, log_file):
    log_file.mkdir()
    assert yp.setup_logging() is None
    yp.log.warning("kein Absturz")
    assert log_file.is_dir()


@pytest.mark.skipif(not hasattr(os, "symlink") or not POSIX, reason="Symlinks unter POSIX")
def test_planted_symlink_is_never_followed(yp, log_file, tmp_path):
    victim = tmp_path / "fremde-datei.txt"
    victim.write_text("unverändert", encoding="utf-8")
    os.chmod(victim, 0o644)
    os.symlink(victim, log_file)

    assert yp.setup_logging() is None
    yp.log.error("darf nicht in der fremden Datei landen")
    assert victim.read_text(encoding="utf-8") == "unverändert"
    assert stat.S_IMODE(victim.stat().st_mode) == 0o644
    assert log_file.is_symlink()


@pytest.mark.skipif(not POSIX, reason="O_NOFOLLOW gibt es nur unter POSIX")
def test_symlink_swapped_in_after_check_is_not_followed(yp, log_file, tmp_path, monkeypatch):
    """Auch wenn der Link erst nach der Vorabprüfung entsteht, öffnet O_NOFOLLOW ihn nicht."""
    victim = tmp_path / "opfer.txt"
    victim.write_text("unverändert", encoding="utf-8")
    os.symlink(victim, log_file)
    monkeypatch.setattr(yp.os.path, "islink", lambda path: False)
    assert yp.setup_logging() is None
    assert victim.read_text(encoding="utf-8") == "unverändert"


@pytest.mark.skipif(not POSIX, reason="Hardlinks/Eigentümer nur unter POSIX geprüft")
def test_hardlinked_log_is_refused(yp, log_file, tmp_path):
    other = yp.DATA_DIR / "andere-datei.txt"
    other.write_text("unverändert", encoding="utf-8")
    try:
        os.link(other, log_file)
        assert yp.setup_logging() is None
        yp.log.error("nicht schreiben")
        assert other.read_text(encoding="utf-8") == "unverändert"
    finally:
        other.unlink()


def test_write_errors_are_swallowed(yp, log_file, capsys):
    yp.setup_logging()
    handler = next(h for h in yp.log.handlers if isinstance(h, yp.PrivateRotatingFileHandler))

    class BrokenStream:
        def write(self, text):
            raise OSError(28, "No space left on device")

        def flush(self):
            pass

        def close(self):
            pass

        def tell(self):
            return 0

    real_stream, handler.stream = handler.stream, BrokenStream()
    try:
        yp.log.error("Platte voll")        # darf weder werfen noch etwas ausgeben
    finally:
        handler.stream = real_stream
    assert capsys.readouterr().err == ""


def test_broken_log_arguments_do_not_raise(yp, log_file):
    yp.setup_logging()
    too_few = ("eins",)
    yp.log.info("zu wenige Argumente %s %s", *too_few)
    yp.log.info("nach dem kaputten Aufruf")
    assert "nach dem kaputten Aufruf" in _log_text(yp)


def test_setup_twice_does_not_duplicate_lines(yp, log_file):
    yp.setup_logging()
    yp.setup_logging()
    yp.log.info("nur einmal")
    assert _log_text(yp).count("nur einmal") == 1
    assert len(_handlers(yp)) == 1


def test_shutdown_restores_hooks_and_handlers(yp, log_file):
    sys_hook, thread_hook = sys.excepthook, threading.excepthook
    yp.setup_logging()
    assert sys.excepthook is yp._log_uncaught_exception
    assert threading.excepthook is yp._log_uncaught_thread_exception
    yp.shutdown_logging()
    yp.shutdown_logging()       # mehrfach aufrufbar
    assert sys.excepthook is sys_hook and threading.excepthook is thread_hook
    assert _handlers(yp) == [yp._EARLY_LOG]
    yp.log.info("nach dem Abbau")
    assert "nach dem Abbau" not in _log_text(yp)


def test_handlers_do_not_leak_between_tests_part_one(yp, log_file):
    yp.setup_logging(debug=True)
    assert len(_handlers(yp)) == 2


def test_handlers_do_not_leak_between_tests_part_two(yp):
    # Die autouse-Fixture in conftest.py hat nach dem vorigen Test aufgeräumt.
    assert _handlers(yp) == [yp._EARLY_LOG]
    assert yp._EARLY_LOG.records == []


# -----------------------------------------------------------------------------
# Frühe Meldungen, Filter am echten Logger
# -----------------------------------------------------------------------------
def test_early_messages_are_replayed_redacted(yp, log_file):
    yp.log.warning("früh: Venv unter %s", os.path.join(_home(), ".local", "share", "yplayer", "venv"))
    yp.log.debug("frühes Detail")
    assert not log_file.exists()
    yp.setup_logging()
    text = _log_text(yp)
    assert "früh: Venv unter ~" in text
    assert _home() not in text
    assert "frühes Detail" not in text      # Stufe INFO
    assert yp._EARLY_LOG.records == []


def test_early_buffer_is_bounded(yp):
    for i in range(yp._EARLY_LOG.CAPACITY + 50):
        yp.log.info("Meldung %d", i)
    assert len(yp._EARLY_LOG.records) == yp._EARLY_LOG.CAPACITY


def test_filter_redacts_arguments_and_tracebacks(yp, log_file):
    yp.setup_logging(debug=False)
    headers = {"cookie": COOKIE_HEADER, "authorization": f"SAPISIDHASH {SAPISIDHASH}"}
    yp.log.error("Sitzung defekt: %s", headers)
    try:
        raise RuntimeError(f"HTTP Error 403 bei {SIGNED_URL} mit Cookie: {COOKIE_HEADER}")
    except RuntimeError:
        yp.log.exception("Download kaputt")
    yp.log.error("mit Stack", stack_info=True)
    text = _log_text(yp)
    for secret in COOKIE_SECRETS + [SAPISIDHASH, SIG, "expire=", "203.0.113.77"]:
        assert secret not in text, secret
    assert "Sitzung defekt" in text and "Traceback (most recent call last)" in text
    assert "RuntimeError: HTTP Error 403" in text
    assert "Stack (most recent call last)" in text


def test_filter_drops_exception_object_and_neutralises_newlines(yp):
    record = logging.LogRecord("yplayer", logging.ERROR, __file__, 1, "Zeile 1\n2026-01-01 00:00:00 INFO gefälscht\r%s",
                               ("x",), (ValueError, ValueError(f"SAPISID={SAPISID}"), None))
    assert yp.RedactingFilter().filter(record) is True
    assert record.exc_info is None and record.args is None
    assert "\n" not in record.msg and "\r" not in record.msg
    assert SAPISID not in record.exc_text and "ValueError" in record.exc_text


# -----------------------------------------------------------------------------
# Unbehandelte Ausnahmen
# -----------------------------------------------------------------------------
def test_excepthook_logs_traceback_and_calls_previous_hook(yp, log_file, monkeypatch):
    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: seen.append(args))
    yp.setup_logging()
    try:
        raise ZeroDivisionError(f"geteilt durch null, Cookie: {COOKIE_HEADER}")
    except ZeroDivisionError:
        exc_info = sys.exc_info()
    sys.excepthook(*exc_info)

    text = _log_text(yp)
    assert "CRITICAL" in text and "Unbehandelte Ausnahme" in text
    assert "Traceback (most recent call last)" in text and "ZeroDivisionError" in text
    assert "test_excepthook_logs_traceback_and_calls_previous_hook" in text
    assert SAPISID not in text and SID not in text
    assert len(seen) == 1 and seen[0][0] is ZeroDivisionError


def test_excepthook_ignores_keyboard_interrupt(yp, log_file, monkeypatch):
    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: seen.append(args))
    yp.setup_logging()
    sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
    assert "Unbehandelte Ausnahme" not in _log_text(yp)
    assert len(seen) == 1


def test_repeated_uncaught_exceptions_are_capped(yp, log_file, monkeypatch):
    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: seen.append(args))
    monkeypatch.setattr(yp, "LOG_MAX_UNCAUGHT", 3)
    yp.setup_logging()
    for i in range(10):
        sys.excepthook(ValueError, ValueError(f"Fehler im Timer {i}"), None)
    text = _log_text(yp)
    assert text.count("Unbehandelte Ausnahme\n") == 3
    assert text.count("nicht mehr protokolliert") == 1
    assert len(seen) == 10                  # der vorige Hook läuft immer


def test_thread_excepthook_logs_traceback(yp, log_file, monkeypatch):
    seen = []
    monkeypatch.setattr(threading, "excepthook", seen.append)
    yp.setup_logging()

    def boom():
        raise LookupError(f"im Thread, token={OPAQUE}")

    thread = threading.Thread(target=boom, name="yplayer-test-thread")
    thread.start()
    thread.join(5)

    text = _log_text(yp)
    assert "Unbehandelte Ausnahme im Thread yplayer-test-thread" in text
    assert "LookupError" in text and "Traceback (most recent call last)" in text
    assert OPAQUE not in text
    assert len(seen) == 1 and seen[0].exc_type is LookupError


def test_excepthook_survives_broken_logging(yp, log_file, monkeypatch):
    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: seen.append(args))
    yp.setup_logging()

    def broken(*args, **kwargs):
        raise RuntimeError("Protokoll kaputt")

    monkeypatch.setattr(yp.log, "critical", broken)
    sys.excepthook(ValueError, ValueError("x"), None)
    assert len(seen) == 1


# -----------------------------------------------------------------------------
# Qt-Meldungen
# -----------------------------------------------------------------------------
def test_qt_messages_are_logged_capped_and_still_printed(yp, log_file, capsys, monkeypatch):
    from PyQt6.QtCore import QtMsgType

    monkeypatch.setattr(yp, "QT_LOG_MAX_MESSAGES", 3)
    yp.setup_logging()
    yp._log_state["qt_count"] = 0
    yp._qt_message_to_log(QtMsgType.QtWarningMsg, None, f"qt.multimedia: Fehler bei {SIGNED_URL}")
    yp._qt_message_to_log(QtMsgType.QtDebugMsg, None, "nur Debug")
    for i in range(5):
        yp._qt_message_to_log(QtMsgType.QtCriticalMsg, None, f"kritisch {i}")
    text = _log_text(yp)
    assert "WARNING" in text and "Qt [default]: qt.multimedia: Fehler bei https://" in text
    assert SIG not in text
    assert "nur Debug" not in text
    assert "kritisch 0" in text and "kritisch 1" not in text
    assert text.count("nicht mehr protokolliert") == 1
    # stderr bleibt wie ohne eigenen Handler
    assert "kritisch 4" in capsys.readouterr().err


def test_qt_message_handler_is_installed_and_removed(yp, log_file, monkeypatch):
    calls = []
    monkeypatch.setattr(yp, "qInstallMessageHandler", calls.append)
    yp.setup_logging(qt_messages=True)
    assert calls == [yp._qt_message_to_log]
    yp.shutdown_logging()
    assert calls == [yp._qt_message_to_log, None]
    yp.setup_logging()                  # ohne qt_messages: kein Handler
    yp.shutdown_logging()
    assert len(calls) == 2


def test_qt_message_handler_never_raises(yp, monkeypatch, caplog):
    from PyQt6.QtCore import QtMsgType

    class Unprintable:
        def __str__(self):
            raise RuntimeError("kein Text")

    class BrokenStream:
        def __init__(self):
            self.attempts = 0

        def write(self, text):
            self.attempts += 1
            raise OSError("Konsole weg")

    class BrokenContext:
        @property
        def category(self):
            raise RuntimeError("Kontext weg")

    def logged():
        found = [(r.levelno, r.getMessage()) for r in caplog.records if r.getMessage().startswith("Qt")]
        caplog.clear()
        return found

    monkeypatch.setitem(yp._log_state, "qt_count", 0)
    caplog.set_level(logging.DEBUG, logger="yplayer")

    # Ohne stderr (pythonw.exe), mit unbekanntem Typ und Kontext ohne Kategorie: trotzdem protokolliert
    monkeypatch.setattr(sys, "stderr", None)
    assert yp._qt_message_to_log(object(), object(), "irgendwas") is None
    assert logged() == [(logging.WARNING, "Qt [default]: irgendwas")]
    assert yp._log_state["qt_count"] == 1

    # Eine Konsole, die nicht mehr schreibbar ist, verhindert das Protokollieren nicht
    stream = BrokenStream()
    monkeypatch.setattr(sys, "stderr", stream)
    yp._qt_message_to_log(QtMsgType.QtCriticalMsg, None, "Gerät fehlt")
    assert stream.attempts == 1
    assert logged() == [(logging.ERROR, "Qt [default]: Gerät fehlt")]
    assert yp._log_state["qt_count"] == 2

    # Fehler im Handler selbst bleiben im Handler: Qt ruft ihn aus beliebigen Threads
    yp._qt_message_to_log(QtMsgType.QtWarningMsg, None, Unprintable())
    yp._qt_message_to_log(QtMsgType.QtWarningMsg, BrokenContext(), "mit kaputtem Kontext")
    assert logged() == []

    def broken_log(*args, **kwargs):
        raise RuntimeError("Protokoll kaputt")

    monkeypatch.setattr(yp.log, "log", broken_log)
    before = stream.attempts
    yp._qt_message_to_log(QtMsgType.QtWarningMsg, None, "Protokoll kaputt, Konsole auch")
    assert stream.attempts == before + 1        # bis zum Protokollieren lief alles wie sonst


# -----------------------------------------------------------------------------
# Protokollierte Stellen im Programm
# -----------------------------------------------------------------------------
def test_main_sets_up_log_with_version_info_and_strips_debug_flag(yp, qapp, log_file, monkeypatch, capsys):
    seen = {}

    class FakeApp:
        def __init__(self, argv):
            seen["argv"] = list(argv)

        def setApplicationName(self, name):
            pass

        def setWindowIcon(self, icon):
            pass

        def setFont(self, font):
            pass

        def platformName(self):
            return "offscreen"

        def exec(self):
            seen["hook_active"] = sys.excepthook is yp._log_uncaught_exception
            return 0

    class FakeWindow:
        def show(self):
            pass

    monkeypatch.setattr(yp, "QApplication", FakeApp)
    monkeypatch.setattr(yp, "YPlayerWindow", FakeWindow)
    monkeypatch.setattr(yp, "STARTUP_WARNINGS", [])
    monkeypatch.setattr(yp, "qInstallMessageHandler", lambda handler: None)
    monkeypatch.setattr(sys, "argv", ["YPlayer.py", "--debug", "-style", "fusion"])
    monkeypatch.delenv("YPLAYER_DEBUG", raising=False)
    with pytest.raises(SystemExit) as exc:
        yp.main()
    assert exc.value.code == 0
    assert seen["argv"] == ["YPlayer.py", "-style", "fusion"]
    assert seen["hook_active"] is True
    assert sys.excepthook is not yp._log_uncaught_exception      # main räumt auf

    text = _log_text(yp)
    import platform
    from PyQt6.QtCore import PYQT_VERSION_STR, QT_VERSION_STR
    assert "YPlayer startet (Protokollstufe DEBUG" in text
    assert f"Python {platform.python_version()}" in text
    assert f"PyQt {PYQT_VERSION_STR}, Qt {QT_VERSION_STR}" in text
    assert f"yt-dlp {yp.yt_dlp.version.__version__}" in text
    assert "ytmusicapi " in text
    assert "Sitzungsablage: file" in text
    assert "Qt-Plattform: offscreen" in text
    assert "YPlayer wird beendet (Rückgabewert 0)" in text
    assert "Datenverzeichnis: ~" in text and _home() not in text
    assert "YPlayer startet" in capsys.readouterr().err         # --debug spiegelt nach stderr


def test_download_failure_is_logged_with_id_and_without_signature(yp, log_file, monkeypatch):
    class FailingYDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def download(self, urls):
            raise yp.yt_dlp.utils.DownloadError(f"ERROR: [youtube] dQw4w9WgXcQ: HTTP Error 403: Forbidden ({SIGNED_URL})")

    monkeypatch.setattr(yp.yt_dlp, "YoutubeDL", FailingYDL)
    monkeypatch.setattr(yp, "get_cached_audio_path", lambda track_id, min_size=1: None)
    yp.setup_logging()
    with pytest.raises(yp.yt_dlp.utils.DownloadError):
        yp.download_audio_to_cache("dQw4w9WgXcQ")
    text = _log_text(yp)
    assert "Download gestartet: id=dQw4w9WgXcQ (yt-dlp " in text
    assert "Download fehlgeschlagen: id=dQw4w9WgXcQ" in text and "HTTP Error 403" in text
    assert "DownloadError" in text
    assert SIG not in text and "expire=" not in text and "203.0.113.77" not in text
    assert "Traceback" not in text          # nur mit --debug


def test_download_success_and_rejection_are_logged(yp, log_file, monkeypatch, tmp_path):
    audio = tmp_path / "dQw4w9WgXcQ.webm"
    audio.write_bytes(b"x" * 4096)
    state = {"calls": 0}

    def fake_cached(track_id, min_size=1):
        state["calls"] += 1
        return str(audio) if state["calls"] > 2 else None

    class OkYDL:
        def __init__(self, opts):
            self.opts = opts

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def download(self, urls):
            if state.get("live"):
                self.opts["match_filter"]({"is_live": True, "title": "Geheimer Livestream-Titel"})

    monkeypatch.setattr(yp.yt_dlp, "YoutubeDL", OkYDL)
    monkeypatch.setattr(yp, "get_cached_audio_path", fake_cached)
    yp.setup_logging()
    assert yp.download_audio_to_cache("dQw4w9WgXcQ") == str(audio)
    text = _log_text(yp)
    assert "Download fertig: id=dQw4w9WgXcQ, 4 kB in " in text and "(webm)" in text

    state.update(calls=0, live=True)
    with pytest.raises(yp.DownloadRejected):
        yp.download_audio_to_cache("dQw4w9WgXcQ")
    text = _log_text(yp)
    assert "Download abgelehnt: id=dQw4w9WgXcQ: Livestreams" in text
    assert "Geheimer" not in text


def test_search_failure_log_never_contains_the_query(yp, qapp, log_file, monkeypatch):
    query = "peinlicher Schlagertitel 1987"
    worker = yp.SearchWorker(query)

    def failing_search():
        raise RuntimeError(f"[youtube:search] {query}: Unable to download API page")

    monkeypatch.setattr(worker, "_search", failing_search)
    errors = []
    worker.error.connect(errors.append)
    yp.setup_logging(debug=True)
    worker.run()
    text = _log_text(yp)
    # Nur Typ und feste Einordnung - vom Fehlertext der Bibliothek gelangt nichts ins Protokoll
    assert "SearchWorker fehlgeschlagen: RuntimeError (Seite nicht abrufbar)" in text
    assert "Unable to download API page" not in text
    assert "peinlich" not in text and "Schlager" not in text
    assert len(errors) == 1


def test_library_worker_failure_is_logged_with_traceback_only_in_debug(yp, qapp, log_file):
    class ExpiredYT:
        def get_library_playlists(self, limit=None):
            raise RuntimeError("Server returned HTTP 401: Unauthorized.")

    yp.setup_logging()
    yp.PlaylistsWorker(ExpiredYT()).run()
    text = _log_text(yp)
    assert "PlaylistsWorker fehlgeschlagen: RuntimeError: Server returned HTTP 401: Unauthorized." in text
    assert "Traceback" not in text

    yp.setup_logging(debug=True)
    yp.PlaylistsWorker(ExpiredYT()).run()
    assert "Traceback (most recent call last)" in _log_text(yp)


def test_session_store_logging_names_store_but_never_content(yp, log_file):
    yp.setup_logging(debug=True)
    headers = {"cookie": COOKIE_HEADER, "authorization": f"SAPISIDHASH {SAPISIDHASH}"}
    try:
        assert yp.save_google_session(headers) is True
        assert yp.load_google_session() == headers
        assert yp.clear_google_session_storage() is True
    finally:
        yp.clear_google_session_storage()
    text = _log_text(yp)
    assert "Google-Sitzung gespeichert (Ablage: file)" in text
    assert "Google-Sitzung geladen (Ablage: file)" in text
    assert "Google-Sitzung entfernt" in text
    for secret in COOKIE_SECRETS + [SAPISIDHASH]:
        assert secret not in text


def test_google_login_failure_is_logged_without_cookie_values(yp, log_file, monkeypatch):
    def failing_extract(*args, **kwargs):
        raise RuntimeError(f"could not decrypt cookie database; last header was Cookie: {COOKIE_HEADER}")

    monkeypatch.setattr(yp, "extract_cookies_from_browser", failing_extract)
    yp.setup_logging()
    yt, err = yp.build_ytmusic_from_cookies()
    assert yt is None and err
    text = _log_text(yp)
    # Der Fehlertext von yt-dlp wird gar nicht erst übernommen, nur die Einordnung
    assert "Google-Anmeldung: keine nutzbare YouTube-Sitzung im Browser gefunden" in text
    assert "could not decrypt" not in text
    for secret in COOKIE_SECRETS:
        assert secret not in text


def test_cache_prune_logs_counts_not_names(yp, log_file, monkeypatch, tmp_path):
    cache = tmp_path / "audio"
    cache.mkdir()
    for i in range(3):
        (cache / f"aaaaaaaaaa{i}.webm").write_bytes(b"x" * 1000)
    monkeypatch.setattr(yp, "CACHE_AUDIO", cache)
    yp.setup_logging()
    removed = yp.prune_audio_cache(max_bytes=1500)
    assert len(removed) == 2
    text = _log_text(yp)
    assert "Audio-Cache bereinigt: 2 Dateien entfernt" in text
    assert "aaaaaaaaaa" not in text


def test_discord_connection_events_are_logged_without_user_data(yp, qapp, log_file):
    class FakeConn:
        path = "/run/user/1000/discord-ipc-0"

        def close(self):
            pass

    yp.setup_logging()
    worker = yp.DiscordRPCWorker()
    worker._on_ready(FakeConn(), {"id": "123456789012345678", "username": "geheimer_nutzer", "global_name": "Geheim"})
    worker._disconnect()
    text = _log_text(yp)
    assert "Discord-IPC verbunden (discord-ipc-0)" in text
    assert "Discord-IPC getrennt" in text
    assert "geheimer_nutzer" not in text and "123456789012345678" not in text
