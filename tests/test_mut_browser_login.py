"""Lückenschluss nach Mutationstests: Browserwahl, Profilpfade, Fehlerklassen, Abbruch der Google-Anmeldung."""
import http.cookiejar
import os
import threading
import time

import pytest

SECRET = "streng-geheimer-cookie-wert"


def cookie(name="__Secure-3PAPISID", value=SECRET, domain=".youtube.com", expires=None):
    return http.cookiejar.Cookie(
        0, name, value, None, False, domain, True, domain.startswith("."), "/", True,
        True, expires, False, None, None, {},
    )


class Recorder:
    """Ersatz für yt_dlp.cookies.extract_cookies_from_browser."""

    def __init__(self, result=()):
        self.calls = []
        self.result = result

    def __call__(self, browser, profile=None, logger=None, **kwargs):
        self.calls.append((browser, profile))
        result = self.result(profile, logger) if callable(self.result) else self.result
        if isinstance(result, BaseException):
            raise result
        return list(result)


@pytest.fixture
def extract(yp, monkeypatch, tmp_path):
    fake = Recorder()
    monkeypatch.setattr(yp, "extract_cookies_from_browser", fake)
    monkeypatch.setattr(yp, "SESSION_FILE", tmp_path / "google_session.json")
    monkeypatch.setattr(yp, "_librewolf_roots", lambda: [str(tmp_path / "kein-librewolf")])
    return fake


# ----------------------------------------------------------------------------
# Einstellungen und Reihenfolge
# ----------------------------------------------------------------------------
def test_profile_with_delete_character_is_rejected(yp):
    assert yp.sanitize_google_browser_profile("Profil\x7f1") == ""
    assert yp.sanitize_google_browser_profile("Pro\x1ffil") == ""
    assert yp.sanitize_google_browser_profile("Profil 1 (Arbeit) ü") == "Profil 1 (Arbeit) ü"


def test_profile_length_limit_is_inclusive(yp):
    assert yp.GOOGLE_BROWSER_PROFILE_MAX_LEN == 1024
    assert yp.sanitize_google_browser_profile("x" * 1024) == "x" * 1024
    assert yp.sanitize_google_browser_profile("x" * 1025) == ""


@pytest.mark.parametrize("platform,expected", [
    ("linux", ["firefox", "librewolf", "chrome", "chromium", "brave", "edge", "vivaldi", "opera", "whale"]),
    ("darwin", ["firefox", "librewolf", "chrome", "chromium", "brave", "edge", "vivaldi", "opera", "whale"]),
    ("win32", ["firefox", "librewolf", "edge", "chrome", "brave", "vivaldi", "opera", "chromium", "whale"]),
])
def test_auto_order_is_exact_per_platform(yp, monkeypatch, platform, expected):
    monkeypatch.setattr(yp.sys, "platform", platform)
    assert yp.google_browser_order("auto") == expected
    assert yp.google_browser_order("auto", preferred="opera") == ["opera"] + [b for b in expected if b != "opera"]
    assert yp.google_browser_order("auto", preferred="unbekannt") == expected


def test_firefox_family_is_exactly_firefox_and_librewolf(yp):
    assert yp.GOOGLE_BROWSER_FIREFOX_BASED == frozenset({"firefox", "librewolf"})
    assert yp.GOOGLE_SESSION_COOKIE == "__Secure-3PAPISID"


# ----------------------------------------------------------------------------
# Profilname gegen Profilpfad
# ----------------------------------------------------------------------------
def test_profile_path_is_expanded_but_profile_name_is_passed_verbatim(yp, extract, monkeypatch):
    monkeypatch.setenv("YP_TEST_PROFIL", "ersetzt")
    home = os.path.expanduser("~")
    # Ein Profil-PFAD gilt nur, wenn der Ordner existiert und die Cookie-Datenbank direkt enthält
    # (oder unter einem bekannten Profilordner des Browsers liegt)
    folder = os.path.join(home, "profile", "ersetzt")
    os.makedirs(folder, exist_ok=True)
    database = os.path.join(folder, "cookies.sqlite")
    with open(database, "wb"):
        pass
    monkeypatch.setattr(yp, "_browser_profile_roots", lambda browser: [])
    log = object()
    try:
        yp._extract_browser_jar("firefox", os.path.join("~", "profile", "$YP_TEST_PROFIL"), log)
        yp._extract_browser_jar("chrome", "$YP_TEST_PROFIL", log)       # Name, kein Pfad
        yp._extract_browser_jar("chrome", "~", log)
        yp._extract_browser_jar("chrome", "", log)
        assert extract.calls == [
            ("firefox", os.path.realpath(folder)),
            ("chrome", "$YP_TEST_PROFIL"),
            ("chrome", "~"),
            ("chrome", None),
        ]
        # dieselbe Datei ist für Chromium keine Cookie-Datenbank, und ohne sie ist der Ordner beliebig
        with pytest.raises(yp._BrowserCookieError) as refused:
            yp._extract_browser_jar("chrome", os.path.join("~", "profile", "$YP_TEST_PROFIL"), log)
        assert refused.value.code == "profile"
        os.unlink(database)
        with pytest.raises(yp._BrowserCookieError) as refused:
            yp._extract_browser_jar("firefox", os.path.join("~", "profile", "$YP_TEST_PROFIL"), log)
        assert refused.value.code == "profile"
        assert len(extract.calls) == 4
    finally:
        import shutil
        shutil.rmtree(os.path.join(home, "profile"), ignore_errors=True)


def test_is_profile_path(yp):
    assert yp._is_profile_path(os.path.join("a", "b")) is True
    assert yp._is_profile_path("Profile 1") is False
    assert yp._is_profile_path("") is False


def test_librewolf_profile_name_is_resolved_below_the_librewolf_root(yp, extract, monkeypatch, tmp_path):
    root = tmp_path / "librewolf"
    (root / "abcd.default").mkdir(parents=True)
    monkeypatch.setattr(yp, "_librewolf_roots", lambda: [str(tmp_path / "fehlt"), str(root)])
    monkeypatch.chdir(tmp_path)
    log = object()
    yp._extract_browser_jar("librewolf", "abcd.default", log)
    yp._extract_browser_jar("librewolf", "", log)
    yp._extract_browser_jar("librewolf", str(root / "abcd.default"), log)
    assert extract.calls == [
        ("firefox", str(root / "abcd.default")),
        ("firefox", str(root)),
        ("firefox", str(root / "abcd.default")),
    ]
    with pytest.raises(FileNotFoundError):
        yp._extract_browser_jar("librewolf", "gibt-es-nicht", log)


# ----------------------------------------------------------------------------
# Fehlerklassen
# ----------------------------------------------------------------------------
def test_classify_passes_through_own_error_codes(yp):
    assert yp._classify_cookie_exception(yp._BrowserCookieError("timeout")) == "timeout"
    assert yp._classify_cookie_exception(yp._BrowserCookieError("decrypt", "X")) == "decrypt"


@pytest.mark.parametrize("module", ["secretstorage.exceptions", "jeepney.wrappers", "dbus.exceptions", "dbus"])
def test_classify_keyring_library_errors(yp, module):
    exc_type = type("LockedException", (Exception,), {"__module__": module})
    assert yp._classify_cookie_exception(exc_type("locked collection")) == "keyring"


def test_classify_unrelated_module_is_generic_error(yp):
    exc_type = type("Boom", (Exception,), {"__module__": "dbusx.fake"})
    assert yp._classify_cookie_exception(exc_type("x")) == "error"


@pytest.mark.parametrize("hint", [
    "could not be decrypted", "cannot decrypt", "failed to decrypt", "secretstorage not available",
    "kwallet-query", "failed to read from keyring", "no encrypted key", "could not find local state",
    "invalid key", "unknown cookie version",
])
def test_every_decrypt_hint_from_yt_dlp_is_recognised(yp, extract, hint):
    def jar(profile, logger):
        logger.warning(f"Chrome: {hint.upper()} (v11)")
        return [cookie("PREF", "x")]

    extract.result = jar
    with pytest.raises(yp._BrowserCookieError) as exc:
        yp._read_browser_cookies("chrome")
    assert exc.value.code == "decrypt"
    # Firefox verschlüsselt nicht: dort heißt dasselbe schlicht "nicht angemeldet"
    with pytest.raises(yp._BrowserCookieError) as exc:
        yp._read_browser_cookies("firefox")
    assert exc.value.code == "not_logged_in"


def test_unrelated_notes_do_not_count_as_decrypt_problem(yp, extract):
    def jar(profile, logger):
        logger.info("Extracting cookies from chrome")
        logger.warning("Extracted 12 cookies from chrome")
        return [cookie("PREF", "x")]

    extract.result = jar
    with pytest.raises(yp._BrowserCookieError) as exc:
        yp._read_browser_cookies("chrome")
    assert exc.value.code == "not_logged_in"


# ----------------------------------------------------------------------------
# Zeitlimit
# ----------------------------------------------------------------------------
def test_zero_timeout_gives_up_immediately(yp, extract):
    release = threading.Event()
    extract.result = lambda profile, logger: release.wait(5) and []
    start = time.monotonic()
    try:
        with pytest.raises(yp._BrowserCookieError) as exc:
            yp._read_browser_cookies("chrome", timeout=0)
        assert exc.value.code == "timeout"
        with pytest.raises(yp._BrowserCookieError):
            yp._read_browser_cookies("chrome", timeout=-5)
        assert time.monotonic() - start < 0.8
    finally:
        release.set()


def test_slow_browser_within_the_timeout_is_awaited(yp, extract):
    def jar(profile, logger):
        time.sleep(0.3)
        return [cookie()]

    extract.result = jar
    cookies = yp._read_browser_cookies("firefox", timeout=1.05)
    assert [c.name for c in cookies] == ["__Secure-3PAPISID"]


# ----------------------------------------------------------------------------
# Zusammenfassung und Abbruch
# ----------------------------------------------------------------------------
def test_auto_failure_summary_lists_at_most_three_specific_reasons(yp):
    failures = [
        ("firefox", "not_found", ""), ("chrome", "locked", ""), ("brave", "keyring", ""),
        ("edge", "not_logged_in", ""), ("vivaldi", "timeout", ""), ("opera", "no_access", ""),
    ]
    lines = yp._describe_auto_failure(failures).split("\n")
    assert lines == [
        "In keinem Browser wurde eine YouTube-Anmeldung gefunden.",
        yp.describe_browser_failure("chrome", "locked"),
        yp.describe_browser_failure("brave", "keyring"),
        yp.describe_browser_failure("vivaldi", "timeout"),
        "Nicht bei YouTube angemeldet: Edge.",
    ]


def test_auto_failure_summary_without_specific_reason_gives_the_general_hint(yp):
    lines = yp._describe_auto_failure([("firefox", "not_found", ""), ("chrome", "not_logged_in", "")]).split("\n")
    assert len(lines) == 3
    assert lines[1] == "Nicht bei YouTube angemeldet: Chrome."
    assert lines[2].startswith("In Firefox oder einem anderen unterstützten Browser")


def test_cancel_before_start_tries_no_browser(yp, monkeypatch):
    calls = []
    monkeypatch.setattr(yp, "_read_browser_cookies", lambda *a, **k: calls.append(a) or [cookie()])
    cancel = threading.Event()
    cancel.set()
    assert yp.find_youtube_cookies("auto", cancel=cancel) == (None, None, "Anmeldung abgebrochen.")
    assert calls == []


def test_cancel_during_a_browser_stops_the_search(yp, monkeypatch):
    calls = []

    def read(browser, *args, **kwargs):
        calls.append(browser)
        raise yp._BrowserCookieError("cancelled")

    monkeypatch.setattr(yp, "_read_browser_cookies", read)
    assert yp.find_youtube_cookies("auto") == (None, None, "Anmeldung abgebrochen.")
    assert calls == ["firefox"]


def test_login_reports_when_the_session_cannot_be_saved(yp, extract, monkeypatch):
    class FakeYTMusic:
        def __init__(self, auth=None):
            self.auth = auth

    extract.result = [cookie(), cookie("SID", "sid")]
    monkeypatch.setattr(yp, "YTMusic", FakeYTMusic)
    monkeypatch.setattr(yp, "save_google_session", lambda headers, timeout=None: False)
    assert yp.login_with_browser_cookies("firefox") == (None, "Google-Sitzung konnte nicht gespeichert werden.", "")


# ----------------------------------------------------------------------------
# Zweite Runde
# ----------------------------------------------------------------------------
def test_decrypt_hints_are_pinned(yp):
    assert yp._COOKIE_DECRYPT_HINTS == (
        "could not be decrypted", "cannot decrypt", "failed to decrypt", "secretstorage not available",
        "kwallet-query", "failed to read from keyring", "no encrypted key", "could not find local state",
        "invalid key", "unknown cookie version",
    )


@pytest.mark.parametrize("exc,expected", [
    (ValueError("unknown browser: netscape"), "unsupported"),
    (ValueError("unsupported platform"), "unsupported"),
    (ValueError("etwas anderes"), "error"),
    (RuntimeError("unsupported platform"), "error"),
    (RuntimeError("unknown browser"), "error"),
])
def test_classify_unsupported_needs_a_value_error_with_matching_text(yp, exc, expected):
    assert yp._classify_cookie_exception(exc) == expected


def test_cancel_while_a_browser_hangs_is_noticed_quickly(yp, extract):
    release = threading.Event()
    extract.result = lambda profile, logger: release.wait(10) and []
    cancel = threading.Event()
    timer = threading.Timer(0.1, cancel.set)
    timer.start()
    start = time.monotonic()
    try:
        with pytest.raises(yp._BrowserCookieError) as exc:
            yp._read_browser_cookies("chrome", timeout=30, cancel=cancel)
        assert exc.value.code == "cancelled"
        assert time.monotonic() - start < 0.7
    finally:
        timer.join()
        release.set()


def test_login_with_an_empty_session_cookie_counts_as_not_logged_in(yp, extract, monkeypatch):
    saved = []
    extract.result = [cookie(value=""), cookie("SID", "sid")]
    monkeypatch.setattr(yp, "YTMusic", lambda auth=None: saved.append(auth))
    monkeypatch.setattr(yp, "save_google_session", lambda headers, timeout=None: saved.append(headers) or True)
    assert yp.login_with_browser_cookies("firefox") == (
        None, yp.describe_browser_failure("firefox", "not_logged_in"), "")
    assert saved == []


def test_no_saved_session_is_not_an_error(yp, extract, capsys):
    assert yp.build_ytmusic_from_saved() is None
    assert capsys.readouterr().err == ""


def test_broken_saved_session_is_reported_on_stderr(yp, extract, monkeypatch, capsys):
    def broken(auth=None):
        raise RuntimeError("Sitzung abgelaufen")

    assert yp.save_json(yp.SESSION_FILE, {"cookie": "__Secure-3PAPISID=abc; SID=1"})
    monkeypatch.setattr(yp, "YTMusic", broken)
    assert yp.build_ytmusic_from_saved() is None
    assert capsys.readouterr().err == (
        "[YPlayer] Gespeicherte Google-Sitzung konnte nicht geladen werden: RuntimeError: Sitzung abgelaufen\n")
