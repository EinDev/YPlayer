"""Lückenschluss nach Mutationstests: Schwärzung im Diagnoseprotokoll und private Protokolldatei."""
import logging
import os
import sys
import threading

import pytest

POSIX = os.name == "posix"
VID = "dQw4w9WgXcQ"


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


def _log_text(yp):
    return yp.LOG_FILE.read_text(encoding="utf-8")


# ----------------------------------------------------------------------------
# Grenzwerte
# ----------------------------------------------------------------------------
def test_log_limits_are_pinned(yp):
    # Eine versehentlich verzehnfachte Grenze fiele sonst keinem Test auf
    assert yp.LOG_EXC_MAX_LEN == 200
    assert yp.LOG_EXC_INPUT_MAX_LEN == 2000
    assert yp.LOG_CHUNK_LEN == 4096
    assert yp.LOG_TOKEN_MAX_LEN == 1024
    assert yp.QT_LOG_MESSAGE_MAX_LEN == 500
    assert yp.LOG_TEXT_MAX_LEN == 20000
    assert yp.LOG_TRUNCATED == " … [gekürzt]" and yp.LOG_TRACEBACK_PREFIX == "  | "
    assert yp.QT_LOG_MAX_MESSAGES == 200
    assert yp.LOG_MAX_UNCAUGHT == 25
    assert yp.LOG_MAX_BYTES == 1024 * 1024
    assert yp.LOG_BACKUP_COUNT == 3


# ----------------------------------------------------------------------------
# URLs
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    # Satzzeichen hinter der URL gehören nicht zur URL und bleiben stehen
    ("siehe https://example.com/pfad?token=abc.", "siehe https://example.com/pfad?…."),
    ("(https://example.com/a?x=1).", "(https://example.com/a?…)."),
    ("x https://example.com/a/b, y", "x https://example.com/a/b, y"),
    ("Ende: https://example.com/a/b?x=1;", "Ende: https://example.com/a/b?…;"),
    # Die Video-ID bleibt nur bei YouTube-Hosts erhalten
    (f"https://music.youtube.com/watch?v={VID}&list=1", f"https://music.youtube.com/watch?v={VID}"),
    (f"https://youtu.be/x?v={VID}&t=1", f"https://youtu.be/x?v={VID}"),
    (f"https://evil.example/?v={VID}", "https://evil.example/?…"),
    (f"https://youtu.be.evil.example/?v={VID}", "https://youtu.be.evil.example/?…"),
    (f"https://notyoutube.com/watch?v={VID}", "https://notyoutube.com/watch?…"),
])
def test_url_redaction_exact_result(yp, text, expected):
    assert yp.redact_log_text(text) == expected


def test_cookie_run_keeps_names_and_redacts_values(yp):
    assert yp.redact_log_text("SID=abc; HSID=def") == "SID=[geschwärzt]; HSID=[geschwärzt]"
    # In der Folge bleibt nur stehen, was erkennbar kein Geheimnis ist (kurzes Wort, kleine Zahl)
    assert yp.redact_log_text("Fehler: SID=abc; HSID=def; X=1 Ende") == (
        "Fehler: SID=[geschwärzt]; HSID=[geschwärzt]; X=1 Ende")
    assert yp.redact_log_text("Fehler: SID=abc; HSID=def; X=Geheim1 Ende") == (
        "Fehler: SID=[geschwärzt]; HSID=[geschwärzt]; X=[geschwärzt] Ende")
    assert yp.redact_log_text("Fehler: SID=1; HSID=abc Ende") == "Fehler: SID=[geschwärzt]; HSID=[geschwärzt] Ende"


# ----------------------------------------------------------------------------
# Home-Verzeichnis
# ----------------------------------------------------------------------------
def test_redaction_works_when_home_cannot_be_determined(yp, monkeypatch):
    def broken(path):
        raise RuntimeError("kein Home")

    monkeypatch.setattr(yp.os.path, "expanduser", broken)
    assert yp._log_home_dirs() == []
    assert yp.redact_log_text("Datei /srv/musik/a.txt fehlt") == "Datei /srv/musik/a.txt fehlt"


def _forget_log_home(yp, monkeypatch):
    """Das fertige Home-Muster gilt je Home-Verzeichnis; hier wird es für den Test neu gebildet
    (und danach samt dem zugehörigen Home zurückgesetzt)."""
    monkeypatch.setattr(yp._LogHome, "home", None)
    monkeypatch.setattr(yp._LogHome, "pattern", None)


@pytest.mark.parametrize("home,text,expected", [
    ("/abc", "Datei /abc/x.txt und /abcd/y", "Datei ~/x.txt und /abcd/y"),      # 4 Zeichen: wird gekürzt
    # das Home endet an einer Namensgrenze: ein längerer Nachbarname ist ein anderer Ordner
    ("/abc", "/abc /abc-d /abc_d /abc.d /abc/ /abc: /abc,", "~ /abc-d /abc_d /abc.d ~/ ~: ~,"),
    ("/home/erika", "in /home/erika.alt/musik und /home/erika/x", "in /home/[Benutzer]/musik und ~/x"),
    ("/ab", "Datei /ab/x.txt", "Datei /ab/x.txt"),                              # zu kurz: bliebe kaum ein Pfad heil
    ("/", "Datei /etc/hosts", "Datei /etc/hosts"),
    ("/home/erika/", "in /home/erika/musik", "in ~/musik"),
])
def test_only_sufficiently_long_home_directories_are_shortened(yp, monkeypatch, home, text, expected):
    monkeypatch.setattr(yp.os.path, "expanduser", lambda path: home)
    monkeypatch.setattr(yp.os.path, "realpath", lambda path, *a, **k: path)
    _forget_log_home(yp, monkeypatch)
    assert yp.redact_log_text(text) == expected


# ----------------------------------------------------------------------------
# Längenbegrenzung
# ----------------------------------------------------------------------------
def test_long_text_is_cut_at_exactly_the_limit(yp):
    unit = "ab "
    exact = (unit * 7000)[:yp.LOG_TEXT_MAX_LEN]
    assert yp.redact_log_text(exact) == exact                       # genau am Limit: ungekürzt
    # Darüber: das angeschnittene Wort fällt ganz weg, und samt Marke bleibt es bei genau LOG_TEXT_MAX_LEN
    room = yp.LOG_TEXT_MAX_LEN - len(" … [gekürzt]")
    cut = exact[:room] + " … [gekürzt]"
    assert len(cut) == yp.LOG_TEXT_MAX_LEN
    assert yp.redact_log_text(exact + "c") == cut
    assert yp.redact_log_text(unit * 7000) == cut


def test_cut_drops_the_word_at_the_limit_instead_of_splitting_it(yp):
    # Ein an der Grenze zerschnittenes Token erkennte keine Regel mehr: es entfällt ganz
    limit = yp.LOG_TEXT_MAX_LEN
    assert yp.redact_log_text("kurz " + "x" * limit) == "kurz … [gekürzt]"
    assert yp.redact_log_text("x" * (limit + 1)) == "[geschwärzt] … [gekürzt]"
    head = "wort " * 3
    filler = "y" * (limit - len(head))
    assert yp._log_precut(head + filler, limit) == (head + filler, False)           # genau am Limit
    assert yp._log_precut(head + filler + "z", limit) == (head.rstrip(), True)      # ein Zeichen darüber
    assert yp._log_precut(head + filler[:-1] + " z", limit) == (head + filler[:-1], True)   # Leerraum genau an der Grenze


def test_log_exc_is_cut_to_exactly_the_limit_with_ellipsis(yp):
    text = yp.log_exc(ValueError("wo " * 300))
    body = text[len("ValueError: "):]
    assert len(body) == 200 and body.endswith("…")
    assert body[:-1] == ("wo " * 300).strip()[:199]
    # Der Auszug ist samt "…" höchstens LOG_EXC_MAX_LEN lang: 199 Zeichen bleiben ganz, 200 werden gekürzt
    fits = "x " * 98 + "yzw"        # genau 199 Zeichen
    assert len(fits) == 199 and yp.log_exc(ValueError(fits)) == "ValueError: " + fits
    over = "x " * 99 + "yz"         # genau 200 Zeichen
    assert len(over) == 200 and yp.log_exc(ValueError(over)) == "ValueError: " + over[:199] + "…"


def test_log_exc_hide_ignores_non_strings_and_single_characters(yp):
    result = yp.log_exc(ValueError("foo ab bar x"), hide=(None, 5, "x", " ", "ab"))
    assert result == "ValueError: foo […] bar x"
    assert yp.log_exc(ValueError("Suche nach ÄB fehlgeschlagen"), hide=(" äb ",)) == "ValueError: Suche nach […] fehlgeschlagen"


# ----------------------------------------------------------------------------
# Filter
# ----------------------------------------------------------------------------
def test_filter_redacts_stack_info(yp):
    record = logging.LogRecord("yplayer", logging.WARNING, __file__, 1, "Meldung", None, None)
    record.stack_info = "Stack (most recent call last):\n  headers = 'SID=abc123; HSID=def456'"
    assert yp.RedactingFilter().filter(record) is True
    # geschwärzt, und jede Zeile trägt das Präfix, das sie von einer echten Protokollzeile unterscheidet
    assert record.stack_info == (
        "  | Stack (most recent call last):\n  |   headers = 'SID=[geschwärzt]; HSID=[geschwärzt]'")


# ----------------------------------------------------------------------------
# Datei-Handler
# ----------------------------------------------------------------------------
@pytest.mark.skipif(not POSIX or not hasattr(os, "mkfifo"), reason="FIFOs gibt es nur unter POSIX")
def test_log_handler_refuses_anything_but_a_regular_file(yp, tmp_path):
    fifo = tmp_path / "yplayer.log"
    os.mkfifo(fifo)
    # Leser öffnen, damit das Öffnen zum Schreiben nicht blockiert
    reader = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
    try:
        with pytest.raises(OSError, match="keine normale Datei"):
            yp.PrivateRotatingFileHandler(str(fifo), maxBytes=1000, backupCount=1, encoding="utf-8")
    finally:
        os.close(reader)


def test_early_info_messages_are_replayed_at_info_level(yp, log_file):
    yp.log.info("frühe Info-Meldung")
    yp.log.debug("frühes Detail")
    yp.setup_logging()
    text = _log_text(yp)
    assert "frühe Info-Meldung" in text and "frühes Detail" not in text


def test_no_file_problem_is_reported_when_the_log_file_works(yp, log_file):
    assert yp.setup_logging() == log_file
    yp.log.info("läuft")
    text = _log_text(yp)
    assert "läuft" in text and "Protokolldatei nicht nutzbar" not in text


def test_file_problem_is_reported_on_stderr_in_debug_mode(yp, log_file, capsys):
    log_file.mkdir()
    assert yp.setup_logging(debug=True) is None
    assert "Protokolldatei nicht nutzbar" in capsys.readouterr().err


def test_setup_registers_shutdown_at_exit_exactly_once(yp, log_file, monkeypatch):
    registered = []
    monkeypatch.setitem(yp._log_state, "atexit", False)
    monkeypatch.setattr(yp.atexit, "register", lambda func, *a, **k: registered.append(func))
    yp.setup_logging()
    yp.setup_logging()
    assert registered == [yp.shutdown_logging]


def test_shutdown_restores_custom_hooks_that_were_active_before(yp, log_file, monkeypatch):
    def my_sys_hook(*args):
        pass

    def my_thread_hook(args):
        pass

    monkeypatch.setattr(sys, "excepthook", my_sys_hook)
    monkeypatch.setattr(threading, "excepthook", my_thread_hook)
    yp.setup_logging()
    assert sys.excepthook is yp._log_uncaught_exception
    yp.shutdown_logging()
    assert sys.excepthook is my_sys_hook
    assert threading.excepthook is my_thread_hook


def test_after_shutdown_the_early_buffer_collects_debug_messages_again(yp, log_file):
    yp.setup_logging(debug=False)       # Stufe INFO am Logger
    yp.shutdown_logging()
    yp.log.debug("Detail nach dem Abbau")
    assert [r.getMessage() for r in yp._EARLY_LOG.records] == ["Detail nach dem Abbau"]


# ----------------------------------------------------------------------------
# Zweite Runde
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    (f"https://www.youtube.com:443/watch?v={VID}&list=1", f"https://www.youtube.com:443/watch?v={VID}"),
    ("https://rr1.googlevideo.com:443/videoplayback/sig/AbC/id/1?x=1", "https://rr1.googlevideo.com:443/…"),
    # Der Servername eines Medien-Hosts sieht für das Sprachmodell wie ein Zufallswert aus; Domain und Port bleiben
    ("https://rr1---sn-abc.googlevideo.com:443/videoplayback/sig/AbC/id/1?x=1",
     "https://[geschwärzt].googlevideo.com:443/…"),
    ("https://googlevideo.com/videoplayback/sig/AbC", "https://googlevideo.com/…"),
    ("https://notgooglevideo.com/videoplayback/sig?x=1", "https://notgooglevideo.com/videoplayback/sig?…"),
])
def test_url_redaction_recognises_hosts_with_port_and_bare_media_host(yp, text, expected):
    assert yp.redact_log_text(text) == expected


def test_home_reached_through_a_symlink_is_shortened_in_both_spellings(yp, monkeypatch):
    monkeypatch.setattr(yp.os.path, "expanduser", lambda path: "/home/link")
    monkeypatch.setattr(yp.os.path, "realpath", lambda path, *a, **k: "/mnt/daten/erika")
    _forget_log_home(yp, monkeypatch)
    assert yp.redact_log_text("a /home/link/x b /mnt/daten/erika/y") == "a ~/x b ~/y"


def test_longer_home_spelling_wins_over_its_own_prefix(yp, monkeypatch):
    # sonst bliebe vom aufgelösten Pfad der Benutzername stehen ("~/benutzer/erika/x")
    monkeypatch.setattr(yp.os.path, "expanduser", lambda path: "/daten")
    monkeypatch.setattr(yp.os.path, "realpath", lambda path, *a, **k: "/daten/benutzer/erika")
    _forget_log_home(yp, monkeypatch)
    assert yp.redact_log_text("Datei /daten/benutzer/erika/x.log") == "Datei ~/x.log"


@pytest.mark.parametrize("platform,expected", [
    ("win32", "Datei ~\\x.log"), ("linux", "Datei d:\\daten\\ERIKA\\x.log"),
])
def test_home_is_matched_case_insensitively_only_on_windows(yp, monkeypatch, platform, expected):
    # Home außerhalb von "\\Users\\": dort greift nur das Muster des eigenen Home-Verzeichnisses
    monkeypatch.setattr(yp.os.path, "expanduser", lambda path: "D:\\Daten\\Erika")
    monkeypatch.setattr(yp.os.path, "realpath", lambda path, *a, **k: path)
    monkeypatch.setattr(yp.sys, "platform", platform)
    _forget_log_home(yp, monkeypatch)
    assert yp.redact_log_text("Datei d:\\daten\\ERIKA\\x.log") == expected
    assert yp.redact_log_text("Datei D:\\Daten\\Erika\\x.log") == "Datei ~\\x.log"


@pytest.mark.parametrize("platform,expected", [
    ("win32", "Datei ~\\x.log"),
    # anders geschrieben ist es nicht das eigene Home - der Benutzername unter \\Users\\ fällt trotzdem
    ("linux", "Datei c:\\users\\[Benutzer]\\x.log"),
])
def test_windows_user_folder_in_other_spelling(yp, monkeypatch, platform, expected):
    monkeypatch.setattr(yp.os.path, "expanduser", lambda path: "C:\\Users\\Erika")
    monkeypatch.setattr(yp.os.path, "realpath", lambda path, *a, **k: path)
    monkeypatch.setattr(yp.sys, "platform", platform)
    _forget_log_home(yp, monkeypatch)
    assert yp.redact_log_text("Datei c:\\users\\ERIKA\\x.log") == expected


def test_filter_survives_an_unformattable_traceback(yp, monkeypatch):
    record = logging.LogRecord("yplayer", logging.ERROR, __file__, 1, "kaputt", None, None)
    record.exc_info = (ValueError, ValueError("geheim"), None)

    def broken(exc_info):
        raise RuntimeError("Formatierung kaputt")

    def broken_marked(exc_type, exc, tb):
        raise RuntimeError("Markierung kaputt")

    # Scheitert nur der eigene (markierte) Traceback, liefert der Formatierer von logging den Text
    monkeypatch.setattr(yp, "_format_exception_marked", broken_marked)
    assert yp.RedactingFilter().filter(record) is True
    assert record.exc_text == "  | ValueError: geheim" and record.exc_info is None
    # Scheitern beide, steht dort ein fester Text - der log-Aufruf selbst scheitert nie
    record = logging.LogRecord("yplayer", logging.ERROR, __file__, 1, "kaputt", None, None)
    record.exc_info = (ValueError, ValueError("geheim"), None)
    monkeypatch.setattr(yp.RedactingFilter._formatter, "formatException", broken)
    assert yp.RedactingFilter().filter(record) is True
    assert record.exc_text == "  | Traceback nicht darstellbar" and record.exc_info is None


@pytest.mark.skipif(not POSIX, reason="Symlinks unter POSIX")
def test_symlink_is_refused_even_without_o_nofollow(yp, tmp_path, monkeypatch):
    # Plattformen ohne O_NOFOLLOW (Windows) haben nur die vorgelagerte Prüfung
    victim = tmp_path / "fremd.txt"
    victim.write_text("unberührt")
    link = tmp_path / "yplayer.log"
    link.symlink_to(victim)
    monkeypatch.delattr(os, "O_NOFOLLOW")
    with pytest.raises(OSError, match="Symlink"):
        yp.PrivateRotatingFileHandler(str(link), maxBytes=1000, backupCount=1, encoding="utf-8")
    assert victim.read_text() == "unberührt"


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="zählt offene Deskriptoren über /proc")
def test_refused_or_closed_log_file_leaks_no_descriptor(yp, log_file, tmp_path, monkeypatch):
    def open_fds():
        return len(os.listdir("/proc/self/fd"))

    before = open_fds()
    yp.setup_logging()
    yp.log.info("offen")
    assert open_fds() == before + 1
    yp.shutdown_logging()
    assert open_fds() == before

    foreign = tmp_path / "yplayer.log"
    foreign.write_text("x")
    real = os.geteuid()
    with monkeypatch.context() as m:
        m.setattr(yp.os, "geteuid", lambda: real + 1)
        with pytest.raises(OSError):
            yp.PrivateRotatingFileHandler(str(foreign), maxBytes=1000, backupCount=1, encoding="utf-8")
    assert open_fds() == before


def test_uncaught_notice_appears_exactly_after_the_budget_is_used_up(yp, log_file, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", lambda *args: None)
    monkeypatch.setattr(yp, "LOG_MAX_UNCAUGHT", 3)
    yp.setup_logging()
    for i in range(3):
        sys.excepthook(ValueError, ValueError(f"Fehler {i}"), None)
    text = _log_text(yp)
    assert text.count("Unbehandelte Ausnahme\n") == 3 and "nicht mehr protokolliert" not in text
    sys.excepthook(ValueError, ValueError("Fehler 3"), None)
    text = _log_text(yp)
    assert text.count("Unbehandelte Ausnahme\n") == 3 and text.count("nicht mehr protokolliert") == 1


def test_excepthook_logs_other_base_exceptions_but_not_keyboard_interrupt(yp, log_file, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", lambda *args: None)
    yp.setup_logging()
    sys.excepthook(BaseException, BaseException("ganz unten"), None)
    assert _log_text(yp).count("Unbehandelte Ausnahme\n") == 1
    sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
    assert _log_text(yp).count("Unbehandelte Ausnahme\n") == 1


def test_thread_hook_ignores_system_exit_and_still_calls_the_previous_hook(yp, log_file, monkeypatch):
    import types
    seen = []
    monkeypatch.setattr(threading, "excepthook", seen.append)
    yp.setup_logging()
    args = types.SimpleNamespace(exc_type=SystemExit, exc_value=SystemExit(0), exc_traceback=None,
                                 thread=threading.current_thread())
    threading.excepthook(args)
    assert seen == [args]
    assert "Unbehandelte Ausnahme" not in _log_text(yp)
    assert yp._log_state["uncaught"] == 0          # zählt nicht gegen das Budget


def test_without_any_log_target_nothing_falls_through_to_stderr(yp, log_file, capsys):
    log_file.mkdir()                    # Datei nicht nutzbar, kein --debug
    assert yp.setup_logging(debug=False) is None
    yp.log.warning("darf nirgends erscheinen")
    yp.log.error("auch das nicht")
    assert capsys.readouterr().err == ""


def test_early_records_created_before_the_logger_filter_are_redacted_on_replay(yp, log_file):
    # Meldungen aus der Importphase entstehen, bevor der Filter am Logger hängt
    home = os.path.expanduser("~")
    raw = logging.LogRecord("yplayer", logging.WARNING, __file__, 1, "Venv unter %s, SID=%s",
                            (os.path.join(home, "venv"), "abc123"), None)
    yp._EARLY_LOG.records.append(raw)
    yp.setup_logging()
    text = _log_text(yp)
    assert "Venv unter ~" in text and home not in text and "abc123" not in text


def test_qt_message_budget_starts_fresh_with_every_setup(yp, log_file, monkeypatch):
    from PyQt6.QtCore import QtMsgType

    monkeypatch.setattr(yp, "QT_LOG_MAX_MESSAGES", 2)
    monkeypatch.setitem(yp._log_state, "qt_count", 500)        # aus einem früheren Lauf
    yp.setup_logging(qt_messages=True)
    for i in range(4):
        yp._qt_message_to_log(QtMsgType.QtWarningMsg, None, f"Meldung {i}")
    text = _log_text(yp)
    assert "Meldung 0" in text and "Meldung 1" in text and "Meldung 2" not in text
    assert text.count("nicht mehr protokolliert") == 1


def test_logger_always_has_a_handler_so_nothing_reaches_the_last_resort(yp, log_file):
    log_file.mkdir()
    yp.setup_logging(debug=False)
    assert [h for h in yp.log.handlers if type(h) is logging.NullHandler]
