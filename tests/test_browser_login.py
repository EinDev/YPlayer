"""Google-Anmeldung über Browser-Cookies: Browserwahl, Fehlermeldungen, Filter, Zeitlimit.

yt-dlps Cookie-Leser ist durchgehend ersetzt: kein echtes Browserprofil, kein
Netzwerk, kein Schlüsselbund.
"""
import http.cookiejar
import json
import sqlite3
import threading
import time
import types

import pytest
from yt_dlp.utils import DownloadError

SECRET = "streng-geheimer-cookie-wert"
CHROMIUM_EPOCH_OFFSET = 11644473600


def cookie(name="__Secure-3PAPISID", value=SECRET, domain=".youtube.com", expires=None):
    return http.cookiejar.Cookie(
        0, name, value, None, False, domain, True, domain.startswith("."), "/", True,
        True, expires, False, None, None, {},
    )


class FakeYTMusic:
    fail = False

    def __init__(self, auth=None):
        if type(self).fail:
            raise RuntimeError("ungültige Sitzung")
        self.auth = auth


class Browsers:
    """Ersatz für yt_dlp.cookies.extract_cookies_from_browser."""

    def __init__(self):
        self.jars = {}          # Browser -> Cookies | Exception | callable(profile, logger)
        self.calls = []

    def __call__(self, browser, profile=None, logger=None, **kwargs):
        self.calls.append((browser, profile))
        result = self.jars.get(browser, FileNotFoundError(f"could not find {browser} cookies database"))
        if callable(result):
            result = result(profile, logger)
        if isinstance(result, BaseException):
            raise result
        return list(result)

    @property
    def tried(self):
        return [name for name, _profile in self.calls]


@pytest.fixture
def browsers(yp, monkeypatch, tmp_path):
    fake = Browsers()
    monkeypatch.setattr(yp, "extract_cookies_from_browser", fake)
    monkeypatch.setattr(yp, "SESSION_FILE", tmp_path / "google_session.json")
    monkeypatch.setattr(yp, "YTMusic", FakeYTMusic)
    monkeypatch.setattr(yp, "_librewolf_roots", lambda: [str(tmp_path / "kein-librewolf")])
    # Unter Windows kommt Edge vor Chrome; die Tests gehen von der Linux-Reihenfolge aus
    monkeypatch.setattr(yp.sys, "platform", "linux")
    FakeYTMusic.fail = False
    return fake


# ---------------------------------------------------------------------------
# Einstellungen
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("value,expected", [
    ("firefox", "firefox"), ("Chrome", "chrome"), (" edge ", "edge"), ("brave", "brave"),
    ("vivaldi", "vivaldi"), ("opera", "opera"), ("chromium", "chromium"), ("librewolf", "librewolf"),
    ("auto", "auto"), ("safari", "auto"), ("netscape", "auto"), ("", "auto"), (None, "auto"),
    (3, "auto"), (["firefox"], "auto"), ("firefox; rm -rf", "auto"),
])
def test_sanitize_google_browser(yp, value, expected):
    assert yp.sanitize_google_browser(value) == expected


@pytest.mark.parametrize("value,expected", [
    ("Profile 1", "Profile 1"), ("  Default ", "Default"), ("~/.librewolf", "~/.librewolf"),
    (None, ""), (7, ""), ("a\nb", ""), ("a\x00b", ""), ("x" * 2000, ""),
])
def test_sanitize_google_browser_profile(yp, value, expected):
    assert yp.sanitize_google_browser_profile(value) == expected


def test_settings_sanitise_browser_keys(yp):
    fn = yp.YPlayerWindow._sanitize_settings
    cleaned = fn({"google_browser": "internet-explorer", "google_browser_last": 5,
                  "google_browser_profile": ["x"]})
    assert cleaned["google_browser"] == "auto"
    assert cleaned["google_browser_last"] == "auto"
    assert cleaned["google_browser_profile"] == ""
    kept = fn({"google_browser": "CHROME", "google_browser_last": "edge", "google_browser_profile": "Profile 2"})
    assert (kept["google_browser"], kept["google_browser_last"], kept["google_browser_profile"]) == (
        "chrome", "edge", "Profile 2")
    # Fehlende Schlüssel bleiben weg (gleichbedeutend mit "auto")
    assert "google_browser" not in fn({})


# ---------------------------------------------------------------------------
# Reihenfolge
# ---------------------------------------------------------------------------
def test_order_specific_browser_is_only_that_browser(yp):
    assert yp.google_browser_order("brave") == ["brave"]
    assert yp.google_browser_order("brave", preferred="firefox") == ["brave"]


def test_order_auto_starts_with_firefox_and_covers_all_browsers(yp):
    order = yp.google_browser_order("auto")
    assert order[0] == "firefox"
    assert sorted(order) == sorted(yp.GOOGLE_BROWSERS)
    assert yp.google_browser_order("unbekannt") == order


def test_order_auto_prefers_last_working_browser(yp):
    order = yp.google_browser_order("auto", preferred="edge")
    assert order[:2] == ["edge", "firefox"]
    assert sorted(order) == sorted(yp.GOOGLE_BROWSERS)
    assert yp.google_browser_order("auto", preferred="quatsch")[0] == "firefox"


def test_order_auto_on_windows_tries_edge_before_chrome(yp, monkeypatch):
    monkeypatch.setattr(yp.sys, "platform", "win32")
    order = yp.google_browser_order("auto")
    assert order[0] == "firefox"
    assert order.index("edge") < order.index("chrome")


def test_every_offered_browser_is_known_to_ytdlp(yp):
    from yt_dlp.cookies import SUPPORTED_BROWSERS
    assert set(yp.GOOGLE_BROWSERS) - {"librewolf"} <= set(SUPPORTED_BROWSERS)


# ---------------------------------------------------------------------------
# Auswahl in "auto"
# ---------------------------------------------------------------------------
def test_auto_uses_first_logged_in_browser_not_first_existing(yp, browsers):
    browsers.jars = {
        "firefox": [cookie("PREF", "x")],                       # vorhanden, aber abgemeldet
        "chrome": [cookie(), cookie("SID", "sid")],
        "edge": [cookie(value="anderer")],
    }
    yt, err, used = yp.login_with_browser_cookies()
    assert err is None and isinstance(yt, FakeYTMusic) and used == "chrome"
    assert browsers.tried == ["firefox", "chrome"]              # nach dem Treffer ist Schluss
    assert yt.auth["cookie"] == f"__Secure-3PAPISID={SECRET}; SID=sid"


def test_auto_falls_through_failures(yp, browsers):
    browsers.jars = {
        "firefox": FileNotFoundError("nix"),
        "chrome": DownloadError("Could not copy Chrome cookie database. See  https://github.com/yt-dlp/yt-dlp/issues/7271  for more info"),
        "chromium": sqlite3.OperationalError("database is locked"),
        "brave": [cookie()],
    }
    yt, err, used = yp.login_with_browser_cookies()
    assert err is None and used == "brave"
    assert browsers.tried == ["firefox", "chrome", "chromium", "brave"]


def test_auto_tries_remembered_browser_first(yp, browsers):
    browsers.jars = {"firefox": [cookie(value="ff")], "vivaldi": [cookie(value="vv")]}
    yt, err, used = yp.login_with_browser_cookies(preferred="vivaldi")
    assert used == "vivaldi" and browsers.tried == ["vivaldi"]
    assert "vv" in yt.auth["cookie"]


def test_specific_browser_does_not_fall_back(yp, browsers):
    browsers.jars = {"firefox": [cookie()], "chrome": [cookie("PREF", "x")]}
    yt, err, used = yp.login_with_browser_cookies("chrome")
    assert yt is None and used == ""
    assert browsers.tried == ["chrome"]
    assert err == yp.describe_browser_failure("chrome", "not_logged_in")


def test_profile_is_passed_for_specific_browser_only(yp, browsers):
    browsers.jars = {"chrome": [cookie()], "firefox": [cookie()]}
    yp.login_with_browser_cookies("chrome", profile="Profile 2")
    assert browsers.calls == [("chrome", "Profile 2")]
    browsers.calls.clear()
    yp.login_with_browser_cookies("auto", profile="Profile 2")
    assert browsers.calls == [("firefox", None)]


def test_librewolf_is_read_as_firefox_profile_path(yp, browsers, monkeypatch, tmp_path):
    root = tmp_path / "librewolf"
    root.mkdir()
    monkeypatch.setattr(yp, "_librewolf_roots", lambda: [str(tmp_path / "fehlt"), str(root)])
    browsers.jars = {"firefox": lambda profile, logger: [cookie()] if profile == str(root) else []}
    yt, err, used = yp.login_with_browser_cookies("librewolf")
    assert err is None and used == "librewolf"
    assert browsers.calls == [("firefox", str(root))]


def test_librewolf_without_profile_dir_is_not_found(yp, browsers):
    yt, err, used = yp.login_with_browser_cookies("librewolf")
    assert yt is None and browsers.calls == []
    assert err == yp.describe_browser_failure("librewolf", "not_found")


def test_auto_summary_when_nothing_is_installed(yp, browsers):
    yt, err, used = yp.login_with_browser_cookies()
    assert yt is None and used == ""
    assert err.splitlines()[0] == "In keinem Browser wurde eine YouTube-Anmeldung gefunden."
    assert "auf youtube.com anmelden" in err
    assert "kein Profil" not in err                 # neun "nicht gefunden"-Zeilen helfen niemandem
    assert len(browsers.tried) == len(yp.GOOGLE_BROWSERS) - 1   # LibreWolf: Ordner fehlt, yt-dlp nicht gefragt


def test_auto_summary_names_actionable_problems(yp, browsers):
    browsers.jars = {
        "firefox": [cookie("PREF", "x")],
        "chrome": DownloadError("Could not copy Chrome cookie database. See  https://github.com/yt-dlp/yt-dlp/issues/7271  for more info"),
    }
    yt, err, used = yp.login_with_browser_cookies()
    assert yt is None
    assert "Chrome muss vollständig geschlossen sein" in err
    assert "Nicht bei YouTube angemeldet: Firefox." in err
    assert "issues/7271" not in err


# ---------------------------------------------------------------------------
# Fehlermeldungen je Ursache
# ---------------------------------------------------------------------------
class SecretStorageLocked(Exception):
    pass


SecretStorageLocked.__module__ = "secretstorage.exceptions"


@pytest.mark.parametrize("failure,platform,code,snippet", [
    (FileNotFoundError("could not find edge cookies database"), "linux", "not_found", "Edge: kein Profil gefunden"),
    (DownloadError("Could not copy Chrome cookie database. See  https://github.com/yt-dlp/yt-dlp/issues/7271  for more info"),
     "win32", "locked", "Edge muss vollständig geschlossen sein"),
    (PermissionError(13, "Permission denied"), "win32", "locked", "Edge muss vollständig geschlossen sein"),
    (PermissionError(13, "Permission denied"), "linux", "no_access", "kein Lesezugriff"),
    (DownloadError("Failed to decrypt with DPAPI. See  https://github.com/yt-dlp/yt-dlp/issues/10927  for more info"),
     "win32", "app_bound", "in Firefox auf youtube.com anmelden"),
    (sqlite3.OperationalError("database is locked"), "linux", "locked", "Edge muss vollständig geschlossen sein"),
    (sqlite3.DatabaseError("file is not a database"), "linux", "unreadable", "nicht lesbar"),
    (SecretStorageLocked("collection is locked"), "linux", "keyring", "Schlüsselbund entsperren"),
    (ValueError("unknown browser: edge"), "linux", "unsupported", "nicht unterstützt"),
    (ValueError("unsupported platform: linux"), "linux", "unsupported", "nicht unterstützt"),
    (RuntimeError(f"kaputt {SECRET}"), "linux", "error", "konnten nicht gelesen werden (RuntimeError)"),
])
def test_failure_message_per_cause(yp, browsers, monkeypatch, failure, platform, code, snippet):
    monkeypatch.setattr(yp.sys, "platform", platform)
    browsers.jars = {"edge": failure}
    with pytest.raises(yp._BrowserCookieError) as info:
        yp._read_browser_cookies("edge")
    assert info.value.code == code
    yt, err, used = yp.login_with_browser_cookies("edge")
    assert yt is None and snippet in err
    assert err.startswith("Edge")
    assert SECRET not in err and "github.com" not in err


@pytest.mark.parametrize("note", [
    "Extracted 12 cookies from chrome (40 could not be decrypted)",
    "cannot decrypt v11 cookies: no key found",
    "secretstorage not available as the `secretstorage` module is not installed",
    "kwallet-query failed with return code 1. Please consult the kwallet-query man page for details",
    "failed to decrypt cookie (AES-CBC) because UTF-8 decoding failed. Possibly the key is wrong?",
])
def test_undecryptable_chromium_cookies_are_not_reported_as_signed_out(yp, browsers, note):
    def jar(profile, logger):
        logger.warning(note, only_once=True)
        return [cookie("PREF", "unverschlüsselt")]

    browsers.jars = {"chrome": jar}
    yt, err, used = yp.login_with_browser_cookies("chrome")
    assert yt is None
    assert err == yp.describe_browser_failure("chrome", "decrypt")
    assert "entschlüsselt" in err and "nicht bei YouTube angemeldet" not in err


def test_decrypt_hint_is_ignored_when_login_cookie_is_present(yp, browsers):
    def jar(profile, logger):
        logger.info("Extracted 3 cookies from chrome (2 could not be decrypted)")
        return [cookie()]

    browsers.jars = {"chrome": jar}
    assert yp.login_with_browser_cookies("chrome")[2] == "chrome"


def test_ytdlp_logger_interface_is_silent(yp, capsys):
    log = yp._CookieExtractLog()
    log.debug("debug")
    log.info("Extracting cookies from firefox")
    log.warning("Warnung", only_once=True)
    log.error("Fehler")
    assert not hasattr(log, "progress_bar")
    out = capsys.readouterr()
    assert out.out == "" and out.err == ""
    assert log.notes == ["extracting cookies from firefox", "warnung", "fehler"]


def test_describe_failure_never_echoes_free_text(yp):
    text = yp.describe_browser_failure("chrome", "error", f"SID={SECRET}; x")
    assert SECRET not in text and text == "Chrome: Die Cookies konnten nicht gelesen werden."
    assert yp.describe_browser_failure("chrome", "gibt-es-nicht") == text
    assert yp.describe_browser_failure("quatsch", "not_found").startswith("Browser: ")


# ---------------------------------------------------------------------------
# Abgelaufene / fehlende Cookies
# ---------------------------------------------------------------------------
def chromium_time(unix_seconds):
    return int((unix_seconds + CHROMIUM_EPOCH_OFFSET) * 1_000_000)


@pytest.mark.parametrize("expires,alive", [
    (None, True),                                   # Sitzungs-Cookie
    (lambda now: now + 3600, True),
    (lambda now: now - 60, False),
    (lambda now: (now + 3600) * 1000, True),        # Millisekunden
    (lambda now: (now - 60) * 1000, False),
    (lambda now: chromium_time(now + 3600), True),  # Chromium: µs seit 1601
    (lambda now: chromium_time(now - 60), False),
    (lambda now: float(now + 3600), True),
])
def test_cookie_expiry_units(yp, expires, alive):
    value = expires(int(time.time())) if callable(expires) else expires
    assert yp._is_safe_cookie(cookie(expires=value)) is alive


def test_expired_chromium_login_cookie_means_not_logged_in(yp, browsers):
    past = chromium_time(time.time() - 3600)
    browsers.jars = {
        "chrome": [cookie(expires=past), cookie("SID", "sid", expires=chromium_time(time.time() + 3600))],
        "edge": [cookie(value="frisch", expires=chromium_time(time.time() + 3600))],
    }
    with pytest.raises(yp._BrowserCookieError) as info:
        yp._read_browser_cookies("chrome")
    assert info.value.code == "not_logged_in"
    yt, err, used = yp.login_with_browser_cookies()
    assert used == "edge" and yt.auth["cookie"] == "__Secure-3PAPISID=frisch"


@pytest.mark.parametrize("jar", [
    [],
    [cookie("SID", "sid")],                                  # Sitzungsschlüssel fehlt
    [cookie("SAPISID", "nur-der-alte-name")],
    [cookie(domain=".google.com")],                          # richtige Namen, falsche Domain
    [cookie(expires=int(time.time()) - 5)],
    [cookie(value="a\r\nx-evil: 1")],
])
def test_missing_or_unusable_login_cookie(yp, browsers, jar):
    browsers.jars = {"firefox": jar}
    yt, err, used = yp.login_with_browser_cookies("firefox")
    assert yt is None
    assert err == "Firefox: nicht bei YouTube angemeldet. In Firefox auf youtube.com anmelden und erneut versuchen."
    assert not yp.SESSION_FILE.exists()


# ---------------------------------------------------------------------------
# Domain-Filter: nur youtube.com verlässt den Leser
# ---------------------------------------------------------------------------
def test_only_youtube_cookies_are_kept_and_stored(yp, browsers):
    browsers.jars = {"firefox": [
        cookie(),
        cookie("LOGIN_INFO", "info", "music.youtube.com"),
        cookie("SID", "google-sid", ".google.com"),
        cookie("NID", "nid", "accounts.google.com"),
        cookie("sessionid", "bank", ".meinebank.example"),
        cookie("__Secure-3PAPISID", "falsch", ".youtube.com.evil.example"),
        cookie("x", "y", "notyoutube.com"),
    ]}
    kept = yp._read_browser_cookies("firefox")
    assert [(c.name, c.domain) for c in kept] == [
        ("__Secure-3PAPISID", ".youtube.com"), ("LOGIN_INFO", "music.youtube.com")]
    yt, err, used = yp.login_with_browser_cookies("firefox")
    saved = json.loads(yp.SESSION_FILE.read_text(encoding="utf-8"))
    assert saved["cookie"] == f"__Secure-3PAPISID={SECRET}; LOGIN_INFO=info"
    for foreign in ("google-sid", "nid", "bank", "falsch"):
        assert foreign not in yp.SESSION_FILE.read_text(encoding="utf-8")


def test_cookie_values_never_reach_stderr(yp, browsers, capsys):
    browsers.jars = {"firefox": RuntimeError(f"Wert {SECRET}"), "chrome": [cookie()]}
    yt, err, used = yp.login_with_browser_cookies()
    assert used == "chrome"
    captured = capsys.readouterr()
    assert SECRET not in captured.err and SECRET not in captured.out
    assert "firefox: error" in captured.err


def test_unusable_session_is_not_saved_and_stops_the_search(yp, browsers):
    browsers.jars = {"firefox": [cookie()], "chrome": [cookie()]}
    FakeYTMusic.fail = True
    yt, err, used = yp.login_with_browser_cookies()
    assert yt is None and "ungültige Sitzung" in err and used == ""
    assert browsers.tried == ["firefox"]
    assert not yp.SESSION_FILE.exists()


def test_build_ytmusic_from_cookies_keeps_two_value_contract(yp, browsers):
    browsers.jars = {"opera": [cookie()]}
    yt, err = yp.build_ytmusic_from_cookies("opera")
    assert isinstance(yt, FakeYTMusic) and err is None


# ---------------------------------------------------------------------------
# Zeitlimit und Abbruch
# ---------------------------------------------------------------------------
@pytest.fixture
def hang(browsers):
    """Ein Browser, dessen Auslesen hängt (z.B. wartende KWallet-Abfrage)."""
    release = threading.Event()
    started = []

    def jar(profile, logger):
        started.append(threading.current_thread())
        release.wait(10)
        return [cookie(value="zu-spaet")]

    yield jar, release, started
    release.set()
    for thread in started:
        thread.join(5)


def test_hanging_browser_times_out(yp, browsers, hang, monkeypatch):
    jar, _release, started = hang
    browsers.jars = {"chrome": jar}
    begin = time.monotonic()
    with pytest.raises(yp._BrowserCookieError) as info:
        yp._read_browser_cookies("chrome", timeout=0.2)
    assert info.value.code == "timeout"
    assert time.monotonic() - begin < 3
    assert started[0].daemon and started[0].name == "yplayer-cookies-chrome"
    text = yp.describe_browser_failure("chrome", "timeout")
    assert f"{int(yp.BROWSER_COOKIE_TIMEOUT)} Sekunden" in text and "entsperren" in text


def test_late_result_of_abandoned_read_is_discarded(yp, browsers, hang, monkeypatch):
    jar, release, started = hang
    monkeypatch.setattr(yp, "BROWSER_COOKIE_TIMEOUT", 0.2)
    browsers.jars = {"chrome": jar}
    yt, err, used = yp.login_with_browser_cookies("chrome")
    assert yt is None and "nicht innerhalb von" in err
    release.set()
    started[0].join(5)
    assert not started[0].is_alive()
    assert not yp.SESSION_FILE.exists()


def test_auto_skips_other_chromium_browsers_after_a_timeout(yp, browsers, hang, monkeypatch):
    jar, _release, _started = hang
    monkeypatch.setattr(yp, "BROWSER_COOKIE_TIMEOUT", 0.2)
    browsers.jars = {"chrome": jar, "edge": [cookie()]}
    yt, err, used = yp.login_with_browser_cookies()
    assert yt is None
    assert browsers.tried == ["firefox", "chrome"]      # derselbe Schlüsselbund würde wieder hängen
    assert "Chrome hat nicht innerhalb von" in err


def test_firefox_is_still_tried_after_a_chromium_timeout(yp, browsers, hang, monkeypatch):
    jar, _release, _started = hang
    monkeypatch.setattr(yp, "BROWSER_COOKIE_TIMEOUT", 0.2)
    browsers.jars = {"chrome": jar, "firefox": [cookie()]}
    yt, err, used = yp.login_with_browser_cookies(preferred="chrome")
    assert used == "firefox" and browsers.tried == ["chrome", "firefox"]


def test_cancel_stops_waiting_and_trying(yp, browsers, hang):
    jar, _release, _started = hang
    browsers.jars = {"firefox": jar, "chrome": [cookie()]}
    cancel = threading.Event()
    threading.Timer(0.2, cancel.set).start()
    begin = time.monotonic()
    yt, err, used = yp.login_with_browser_cookies(cancel=cancel)
    assert yt is None and err == "Anmeldung abgebrochen."
    assert time.monotonic() - begin < 3
    assert browsers.tried == ["firefox"]


# ---------------------------------------------------------------------------
# Worker und Fenster
# ---------------------------------------------------------------------------
def test_worker_passes_settings_and_reports_browser(yp, monkeypatch):
    seen = []

    def fake_login(browser, profile, preferred, cancel):
        seen.append((browser, profile, preferred, cancel.is_set()))
        return object(), None, "brave"

    monkeypatch.setattr(yp, "login_with_browser_cookies", fake_login)
    worker = yp.GoogleLoginWorker("BRAVE", "Profile 1", "edge")
    events = []
    worker.finished.connect(lambda ok, msg: events.append((ok, msg)))
    worker.run()
    assert seen == [("brave", "Profile 1", "edge", False)]
    assert events == [(True, "Erfolgreich mit Google angemeldet")]
    assert worker.browser_used == "brave"


def test_worker_sanitises_arguments_and_can_be_cancelled(yp, monkeypatch):
    worker = yp.GoogleLoginWorker({"kaputt": 1}, 5, None)
    assert (worker.browser, worker.profile) == ("auto", "")
    seen = []
    monkeypatch.setattr(yp, "login_with_browser_cookies",
                        lambda b, p, pref, cancel: seen.append(cancel.is_set()) or (None, "x", ""))
    worker.cancel()
    worker.run()
    assert seen == [True] and worker.browser_used == ""


@pytest.fixture
def dialogs(yp, monkeypatch):
    """Modale Dialoge würden die Tests blockieren: abfangen und protokollieren."""
    calls = []

    def record(kind):
        def _fn(*args, **kwargs):
            calls.append((kind, args[2] if len(args) > 2 else ""))
            return yp.QMessageBox.StandardButton.Ok
        return _fn

    for kind in ("information", "warning", "question"):
        monkeypatch.setattr(yp, f"message_{kind}", record(kind))
    return calls


class RecordingLoginWorker:
    """Nimmt die Argumente entgegen, startet aber keinen Thread."""
    created = []

    def __init__(self, *args):
        type(self).created.append(args)


def test_window_starts_login_with_browser_settings(yp, window, monkeypatch, dialogs):
    RecordingLoginWorker.created = []
    monkeypatch.setattr(yp, "GoogleLoginWorker", RecordingLoginWorker)
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: None)
    monkeypatch.setattr(window, "_start_worker", lambda *a, **k: None)
    window.settings.update(google_browser="vivaldi", google_browser_profile="Profile 3", google_browser_last="edge")
    window.handle_google_auth()
    assert RecordingLoginWorker.created == [("vivaldi", "Profile 3", "edge")]


def test_window_without_browser_settings_uses_auto(yp, window, monkeypatch, dialogs):
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: None)
    started = []
    monkeypatch.setattr(window, "_start_worker", lambda attr, worker, *a, **k: started.append(worker))
    for key in ("google_browser", "google_browser_profile", "google_browser_last"):
        window.settings.pop(key, None)
    window.handle_google_auth()
    assert (started[0].browser, started[0].profile) == ("auto", "")


def test_window_remembers_browser_that_worked(yp, window, monkeypatch, dialogs):
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: object())
    monkeypatch.setattr(window, "fetch_google_account_info", lambda: None)
    monkeypatch.setattr(window, "refresh_home_view", lambda: None)
    window.settings.pop("google_browser", None)
    window.google_worker = types.SimpleNamespace(browser_used="edge", isRunning=lambda: False)
    window.on_google_login_finished(True, "ok")
    assert window.settings["google_browser_last"] == "edge"
    assert window.settings["google_browser"] == "auto"         # Schlüssel wird sichtbar, Wahl bleibt
    saved = json.loads(yp.SETTINGS_FILE.read_text(encoding="utf-8"))
    assert saved["google_browser_last"] == "edge" and saved["google_browser"] == "auto"
    assert dialogs[0][0] == "information" and "Sitzung aus Edge übernommen." in dialogs[0][1]
    assert SECRET not in dialogs[0][1]


def test_window_keeps_explicit_browser_choice_and_ignores_bogus_worker_value(yp, window, monkeypatch, dialogs):
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: object())
    monkeypatch.setattr(window, "fetch_google_account_info", lambda: None)
    monkeypatch.setattr(window, "refresh_home_view", lambda: None)
    window.settings.update(google_browser="chrome", google_browser_last="chrome")
    window.google_worker = types.SimpleNamespace(browser_used="kein-browser", isRunning=lambda: False)
    window.on_google_login_finished(True, "ok")
    assert window.settings["google_browser"] == "chrome" and window.settings["google_browser_last"] == "chrome"
    assert "übernommen" not in dialogs[0][1]


def test_window_failure_dialog_no_longer_claims_firefox_only(yp, window, dialogs):
    window.on_google_login_finished(False, yp.describe_browser_failure("chrome", "locked"))
    kind, text = dialogs[0]
    assert kind == "warning"
    assert "Chrome muss vollständig geschlossen sein" in text
    assert "in deinem Browser" in text
