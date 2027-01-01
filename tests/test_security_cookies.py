"""Sicherheitsprüfung der Browser-Anmeldung: Cookie-Auswahl, Arbeitskopien, Profilpfade.

Die Tests lesen echte SQLite-Dateien im Format von Firefox bzw. Chromium, die sie
selbst in tmp_path anlegen - nie ein echtes Browserprofil und nie einen Schlüsselbund.
"""
import glob
import http.cookiejar
import os
import sqlite3
import tempfile
import threading
import time
import types
from pathlib import Path

import pytest
import yt_dlp.cookies

POSIX = os.name == "posix"
MAIN = "AAAAAAAAAAAAAAAA/ABBBBBBBBBBBBBBBB"
WORK = "CCCCCCCCCCCCCCCC/ADDDDDDDDDDDDDDDD"
LOGIN = "__Secure-3PAPISID"


def _future():
    return int(time.time()) + 86400


def firefox_profile(path, rows, containers=None):
    """Legt cookies.sqlite an; rows: (originAttributes, name, value, host, path, isSecure)."""
    path.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path / "cookies.sqlite")
    con.execute("CREATE TABLE moz_cookies (id INTEGER PRIMARY KEY, originAttributes TEXT, name TEXT, value TEXT, "
                "host TEXT, path TEXT, expiry INTEGER, isSecure INTEGER)")
    con.executemany(
        "INSERT INTO moz_cookies (originAttributes, name, value, host, path, expiry, isSecure) VALUES (?,?,?,?,?,?,?)",
        [(attrs, name, value, host, cpath, _future(), secure) for attrs, name, value, host, cpath, secure in rows])
    con.commit()
    con.close()
    if containers is not None:
        import json
        (path / "containers.json").write_text(json.dumps({"identities": [
            {"userContextId": ident, "name": name} for ident, name in containers.items()]}), encoding="utf-8")
    return path


def chromium_profile(path, rows):
    """Legt eine Chromium-"Cookies"-Datenbank mit Klartextwerten an; rows: (host, name, value, path, secure, top_frame)."""
    path.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path / "Cookies")
    con.execute("CREATE TABLE meta (key TEXT, value TEXT)")
    con.execute("INSERT INTO meta VALUES ('version', '24')")
    con.execute("CREATE TABLE cookies (host_key TEXT, top_frame_site_key TEXT, name TEXT, value TEXT, "
                "encrypted_value BLOB, path TEXT, expires_utc INTEGER, is_secure INTEGER)")
    expires = (_future() + 11644473600) * 1_000_000
    con.executemany("INSERT INTO cookies VALUES (?,?,?,?,x'',?,?,?)",
                    [(host, top, name, value, cpath, expires, secure) for host, name, value, cpath, secure, top in rows])
    con.commit()
    con.close()
    return path


class FakeDecryptor:
    _cookie_counts = {"v10": 0, "v11": 0, "other": 0}

    def decrypt(self, encrypted_value):
        return None


@pytest.fixture
def no_keyring(monkeypatch):
    """Chromium-Lesen ohne Schlüsselbund: die Testdatenbank enthält nur Klartextwerte."""
    monkeypatch.setattr(yt_dlp.cookies, "get_cookie_decryptor", lambda *a, **k: FakeDecryptor())


def names(cookies):
    return sorted(c.name for c in cookies)


def system_tmp_leftovers():
    return glob.glob(os.path.join(tempfile.gettempdir(), "yt_dlp*"))


# -----------------------------------------------------------------------------
# Befund 3: Container, Host- und Pfadbindung, partitionierte Cookies
# -----------------------------------------------------------------------------
def test_firefox_containers_are_not_merged(yp, tmp_path):
    """Privates Konto im normalen Fenster, Arbeitskonto im Container: es gilt das normale Fenster."""
    profile = firefox_profile(tmp_path / "ff", [
        ("", LOGIN, MAIN, ".youtube.com", "/", 1),
        ("", "SID", "g.a000MAIN", ".youtube.com", "/", 1),
        # später eingefügt: ohne `container` gewönne diese Zeile ("letzte Zeile gewinnt")
        ("^userContextId=2", LOGIN, WORK, ".youtube.com", "/", 1),
        ("^userContextId=2", "SID", "g.a000WORK", ".youtube.com", "/", 1),
    ], containers={2: "Arbeit"})
    cookies = yp._read_browser_cookies("firefox", str(profile), timeout=20)
    assert {c.name: c.value for c in cookies} == {LOGIN: MAIN, "SID": "g.a000MAIN"}

    cookies = yp._read_browser_cookies("firefox", str(profile), timeout=20, container="Arbeit")
    assert {c.name: c.value for c in cookies} == {LOGIN: WORK, "SID": "g.a000WORK"}

    with pytest.raises(yp._BrowserCookieError) as info:
        yp._read_browser_cookies("firefox", str(profile), timeout=20, container="Gibt es nicht")
    assert info.value.code == "container"
    assert "google_browser_container" in yp.describe_browser_failure("firefox", "container")


def test_container_only_login_is_not_used_by_default(yp, tmp_path):
    profile = firefox_profile(tmp_path / "ff", [("^userContextId=2", LOGIN, WORK, ".youtube.com", "/", 1)],
                              containers={2: "Arbeit"})
    with pytest.raises(yp._BrowserCookieError) as info:
        yp._read_browser_cookies("firefox", str(profile), timeout=20)
    assert info.value.code == "not_logged_in"


def test_firefox_selection_follows_cookie_matching(yp, tmp_path):
    profile = firefox_profile(tmp_path / "ff", [
        ("", LOGIN, MAIN, ".youtube.com", "/", 1),
        ("", "MUSIC_HOST", "ok", "music.youtube.com", "/", 1),          # nur dieser Host: passt
        ("", "MUSIC_DOMAIN", "ok", ".music.youtube.com", "/", 1),
        ("", "PLAIN", "ok", ".youtube.com", "/", 0),                    # ohne Secure: bei HTTPS zulässig
        ("", "STUDIO", "hostonly", "studio.youtube.com", "/secret", 1),
        ("", "WWW", "hostonly", "www.youtube.com", "/", 1),
        ("", "BARE", "hostonly", "youtube.com", "/", 1),                # ohne Punkt: nur youtube.com selbst
        ("", "PATH", "x", ".youtube.com", "/embed", 1),
        ("", "GOOGLE", "x", ".google.com", "/", 1),
        ("", "LOOKALIKE", "x", "evil.youtube.com.attacker.net", "/", 1),
        ("", "NOTYT", "x", ".notyoutube.com", "/", 1),
        ("", "TLD", "x", ".com", "/", 1),
        ("", "__Secure-PLAIN", "x", ".youtube.com", "/", 0),            # Präfix ohne Secure: untergeschoben
        ("", "__Host-DOMAIN", "x", ".youtube.com", "/", 1),             # __Host- darf keine Domain tragen
        ("^partitionKey=%28https%2Cevil.example%29", "PARTITIONED", "p", ".youtube.com", "/", 1),
    ])
    cookies = yp._read_browser_cookies("firefox", str(profile), timeout=20)
    assert names(cookies) == sorted([LOGIN, "MUSIC_HOST", "MUSIC_DOMAIN", "PLAIN"])


def test_partitioned_duplicate_does_not_replace_real_cookie(yp, tmp_path):
    """Gleicher Name, einmal partitioniert (Einbettung auf fremder Seite): es zählt der normale Eintrag."""
    profile = firefox_profile(tmp_path / "ff", [
        ("", LOGIN, MAIN, ".youtube.com", "/", 1),
        ("^partitionKey=%28https%2Cevil.example%29", LOGIN, WORK, ".youtube.com", "/", 1),
    ])
    cookies = yp._read_browser_cookies("firefox", str(profile), timeout=20)
    # yt-dlp liefert für das Paar den zuletzt gelesenen Wert - hier den partitionierten
    assert [c.value for c in cookies if c.name == LOGIN] == [MAIN]

    only_partitioned = firefox_profile(tmp_path / "ff2", [
        ("^partitionKey=%28https%2Cevil.example%29", LOGIN, WORK, ".youtube.com", "/", 1)])
    with pytest.raises(yp._BrowserCookieError) as info:
        yp._read_browser_cookies("firefox", str(only_partitioned), timeout=20)
    assert info.value.code == "not_logged_in"


def test_chromium_partitioned_cookies_are_excluded(yp, tmp_path, no_keyring):
    profile = chromium_profile(tmp_path / "chromium" / "Default", [
        (".youtube.com", LOGIN, MAIN, "/", 1, ""),
        (".youtube.com", "SID", "g.a000MAIN", "/", 1, ""),
        (".youtube.com", "EMBED", "p", "/", 1, "https://evil.example"),
        ("studio.youtube.com", "STUDIO", "hostonly", "/", 1, ""),
        (".bank.example", "session", "BANK", "/", 1, ""),
    ])
    cookies = yp._read_browser_cookies("chromium", str(profile), timeout=20)
    assert names(cookies) == sorted([LOGIN, "SID"])


@pytest.mark.parametrize("domain, path, name, secure, expected", [
    (".youtube.com", "/", "SID", True, True),
    (".youtube.com", "/", "SID", False, True),
    (".YouTube.com", "/", "SID", True, True),
    ("music.youtube.com", "/", "X", True, True),
    (".music.youtube.com", None, "X", True, True),
    ("youtube.com", "/", "X", True, False),
    ("www.youtube.com", "/", "X", True, False),
    (".www.youtube.com", "/", "X", True, False),
    (".youtube.com", "/youtubei", "X", True, False),
    (".com", "/", "X", True, False),
    (".evil-youtube.com", "/", "X", True, False),
    ("", "/", "X", True, False),
    (None, "/", "X", True, False),
    (".youtube.com", "/", "__Secure-3PAPISID", False, False),
    (".youtube.com", "/", "__Host-X", True, False),
    ("music.youtube.com", "/", "__Host-X", True, True),
])
def test_cookie_matching_rules(yp, domain, path, name, secure, expected):
    cookie = types.SimpleNamespace(domain=domain, path=path, name=name, secure=secure)
    assert yp._cookie_matches_ytmusic(cookie) is expected


@pytest.mark.parametrize("value, expected", [
    ("Arbeit", "Arbeit"), ("  Privat  ", "Privat"), ("none", "none"), ("NONE", "none"), ("", "none"),
    (None, "none"), (5, "none"), ("a\nb", "none"), ("x" * 65, "none"), ("Bankgeschäfte", "Bankgeschäfte"),
])
def test_sanitize_google_browser_container(yp, value, expected):
    assert yp.sanitize_google_browser_container(value) == expected


def test_container_setting_is_read_from_settings_file(yp, tmp_path, monkeypatch):
    monkeypatch.setattr(yp, "SETTINGS_FILE", tmp_path / "settings.json")
    assert yp.google_browser_container_setting() == "none"
    yp.save_json(tmp_path / "settings.json", {"google_browser_container": " Arbeit "})
    assert yp.google_browser_container_setting() == "Arbeit"
    seen = []

    def fake_read(browser, profile, timeout, cancel, container):
        seen.append(container)
        raise yp._BrowserCookieError("not_logged_in")

    monkeypatch.setattr(yp, "_read_browser_cookies", fake_read)
    yp.find_youtube_cookies("firefox")
    yp.find_youtube_cookies("firefox", container="Privat\x00")
    assert seen == ["Arbeit", "none"]
    worker = yp.GoogleLoginWorker("firefox", container="  Musik ")
    assert worker.container == "Musik" and yp.GoogleLoginWorker("firefox").container is None


# -----------------------------------------------------------------------------
# Befund 7: Zeichen in Cookie-Namen und -Werten
# -----------------------------------------------------------------------------
def _cookie(name, value, expires=None):
    return http.cookiejar.Cookie(0, name, value, None, False, ".youtube.com", True, True, "/", True, True,
                                 expires, False, None, None, {})


@pytest.mark.parametrize("name, value, safe", [
    ("SID", "g.a000abc-_DEF/123+=:%&()", True),
    ("__Secure-3PAPISID", MAIN, True),
    ("EMPTY", "", True),
    ("EMPTY_NONE", None, True),
    ("TAB", "a\tb", False),
    ("VT", "a\x0bb", False),
    ("US", "a\x1fb", False),
    ("DEL", "a\x7fb", False),
    ("SPACE", "a b", False),
    ("EURO", "wert-€", False),
    ("UMLAUT", "wert-ü", False),
    ("C1", "a\x85b", False),
    ("SEMI", "a; SID=forged", False),
    ("CRLF", "a\r\nX-Evil: 1", False),
    ("NUL", "a\x00b", False),
    ("NAME EQ", "v", False),
    ("NAME=EQ", "v", False),
    ("NÄME", "v", False),
    ("NAME\t", "v", False),
    ("", "v", False),
    (None, "v", False),
    ("BYTES", b"v", False),
])
def test_is_safe_cookie_character_rules(yp, name, value, safe):
    assert yp._is_safe_cookie(_cookie(name, value)) is safe


def test_is_safe_cookie_tolerates_broken_expiry(yp):
    assert yp._is_safe_cookie(_cookie("A", "b", expires="123")) is False
    assert yp._is_safe_cookie(_cookie("A", "b", expires=int(time.time()) - 5)) is False
    assert yp._is_safe_cookie(_cookie("A", "b", expires=_future())) is True


def test_cookie_header_from_hostile_profile_is_sendable(yp, tmp_path):
    """Ein "€" im Wert ließ http.client beim Senden mit UnicodeEncodeError scheitern."""
    profile = firefox_profile(tmp_path / "ff", [
        ("", LOGIN, MAIN, ".youtube.com", "/", 1),
        ("", "UNI", "wert-€-ü", ".youtube.com", "/", 1),
        ("", "TAB", "a\tb\x0bc\x1fd", ".youtube.com", "/", 1),
        ("", "NAME=EQ x", "v", ".youtube.com", "/", 1),
        ("", "INJ", "a\r\nX-Evil: 1", ".youtube.com", "/", 1),
    ])
    cookies = yp._read_browser_cookies("firefox", str(profile), timeout=20)
    header = "; ".join(f"{c.name}={c.value}" for c in cookies)
    assert header == f"{LOGIN}={MAIN}"
    header.encode("latin-1")
    import http.client
    assert http.client._is_illegal_header_value(header.encode("latin-1")) is None


# -----------------------------------------------------------------------------
# Befund 5: Arbeitskopie der Cookie-Datenbank, verlassene Leser, Profilpfade
# -----------------------------------------------------------------------------
def test_database_copy_lives_in_private_directory_and_is_removed(yp, tmp_path, no_keyring, monkeypatch):
    profile = chromium_profile(tmp_path / "chromium" / "Default", [(".youtube.com", LOGIN, MAIN, "/", 1, "")])
    seen = {}
    real_copy = yt_dlp.cookies._open_database_copy

    def spying_copy(database_path, tmpdir):
        seen["tmpdir"] = tmpdir
        seen["mode"] = os.stat(os.path.dirname(tmpdir)).st_mode & 0o777
        return real_copy(database_path, tmpdir)

    monkeypatch.setattr(yt_dlp.cookies, "_open_database_copy", spying_copy)
    before = set(system_tmp_leftovers())
    cookies = yp._read_browser_cookies("chromium", str(profile), timeout=20)
    assert names(cookies) == [LOGIN]
    work = Path(seen["tmpdir"])
    assert yp.BROWSER_TMP_DIR in work.parents, "die Kopie liegt nicht im privaten Arbeitsverzeichnis"
    if POSIX:
        assert seen["mode"] == 0o700
        assert os.stat(yp.BROWSER_TMP_DIR).st_mode & 0o777 == 0o700
    assert list(yp.BROWSER_TMP_DIR.iterdir()) == []
    assert set(system_tmp_leftovers()) == before
    assert not yp._cookie_tmp_active


def test_private_tempdir_is_thread_local(yp, tmp_path):
    """Andere Threads (Downloads) behalten ihr normales Temp-Verzeichnis; tempfile.tempdir bleibt unberührt."""
    assert yp._install_cookie_tempfile() is True
    before = tempfile.tempdir
    private = tmp_path / "privat"
    private.mkdir()
    yp._cookie_tmp_local.dir = str(private)
    try:
        with yt_dlp.cookies.tempfile.TemporaryDirectory(prefix="yt_dlp") as here:
            assert Path(here).parent == private
        other = {}

        def elsewhere():
            with yt_dlp.cookies.tempfile.TemporaryDirectory(prefix="yt_dlp") as there:
                other["parent"] = Path(there).parent

        thread = threading.Thread(target=elsewhere)
        thread.start()
        thread.join()
        assert other["parent"] != private
    finally:
        yp._cookie_tmp_local.dir = None
    assert tempfile.tempdir == before
    assert yt_dlp.cookies.tempfile.gettempdir() == tempfile.gettempdir()      # alles andere wird durchgereicht


def test_timeout_removes_copy_and_blocks_second_reader(yp, tmp_path, monkeypatch):
    """Hängt yt-dlp am Schlüsselbund, verschwindet die Kopie sofort - und es stapeln sich keine Leser."""
    profile = chromium_profile(tmp_path / "chromium" / "Default", [
        (".bank.example", "session", "PLAINTEXT-BANK-SESSION", "/", 1, "")])
    release = threading.Event()
    copied = threading.Event()

    def hanging_decryptor(*args, **kwargs):
        copied.set()
        release.wait(30)            # die Entsperr-Abfrage des Schlüsselbunds, die niemand beantwortet
        return FakeDecryptor()

    monkeypatch.setattr(yt_dlp.cookies, "get_cookie_decryptor", hanging_decryptor)
    before = set(system_tmp_leftovers())
    try:
        with pytest.raises(yp._BrowserCookieError) as info:
            yp._read_browser_cookies("chromium", str(profile), timeout=1.0)
        assert info.value.code == "timeout" and copied.is_set()
        reader = yp._cookie_abandoned["chromium"]
        assert reader.is_alive()
        if POSIX:
            assert list(yp.BROWSER_TMP_DIR.iterdir()) == [], "Kopie der Cookie-Datenbank blieb liegen"
        assert set(system_tmp_leftovers()) == before

        started = threading.active_count()
        for browser in ("chromium", "chrome", "brave"):         # derselbe Schlüsselbund
            with pytest.raises(yp._BrowserCookieError) as info:
                yp._read_browser_cookies(browser, str(profile) if browser == "chromium" else "", timeout=5)
            assert info.value.code == "busy"
        assert threading.active_count() == started
        assert "Leseversuch" in yp.describe_browser_failure("chromium", "busy")

        # Firefox hängt nie am Schlüsselbund und wird weiter gelesen
        firefox = firefox_profile(tmp_path / "ff", [("", LOGIN, MAIN, ".youtube.com", "/", 1)])
        assert names(yp._read_browser_cookies("firefox", str(firefox), timeout=20)) == [LOGIN]
    finally:
        release.set()
    reader.join(10)
    assert not reader.is_alive()
    assert list(yp.BROWSER_TMP_DIR.iterdir()) == []
    # Ist der verlassene Leser fertig, geht es wieder
    monkeypatch.setattr(yt_dlp.cookies, "get_cookie_decryptor", lambda *a, **k: FakeDecryptor())
    with pytest.raises(yp._BrowserCookieError) as info:
        yp._read_browser_cookies("chromium", str(profile), timeout=20)
    assert info.value.code == "not_logged_in"


def test_auto_mode_treats_busy_like_a_stuck_keyring(yp, monkeypatch):
    tried = []

    def fake_read(browser, profile, timeout, cancel, container):
        tried.append(browser)
        raise yp._BrowserCookieError("busy" if browser == "chrome" else "not_found")

    monkeypatch.setattr(yp, "_read_browser_cookies", fake_read)
    monkeypatch.setattr(yp.sys, "platform", "linux")
    used, cookies, error = yp.find_youtube_cookies()
    assert used is None and cookies is None and "Leseversuch" in error
    assert tried == ["firefox", "librewolf", "chrome"]          # kein weiterer Chromium-Browser


def test_sweep_removes_stale_leftovers_only(yp):
    root = yp.BROWSER_TMP_DIR
    root.mkdir(parents=True, exist_ok=True)
    stale = root / "read-alt"
    (stale / "yt_dlpXYZ").mkdir(parents=True)
    (stale / "yt_dlpXYZ" / "temporary.sqlite").write_bytes(b"alle Cookies des Browsers")
    old = time.time() - 3600
    os.utime(stale, (old, old))
    fresh = root / "read-neu"                       # gehört womöglich einer zweiten, laufenden Instanz
    fresh.mkdir()
    active = root / "read-aktiv"
    active.mkdir()
    os.utime(active, (old, old))
    stray = root / "datei"
    stray.write_text("x", encoding="utf-8")
    yp._cookie_tmp_active.add(str(active))
    try:
        assert yp.sweep_browser_tmp() == 2
        assert sorted(p.name for p in root.iterdir()) == ["read-aktiv", "read-neu"]
    finally:
        yp._cookie_tmp_active.discard(str(active))
        fresh.rmdir()
        active.rmdir()
    assert yp.sweep_browser_tmp() == 0


def test_startup_sweeps_browser_tmp(yp, qapp, monkeypatch):
    calls = []
    monkeypatch.setattr(yp, "sweep_browser_tmp", lambda: calls.append(1) or 0)
    monkeypatch.setattr(yp, "setup_logging", lambda **kwargs: None)
    monkeypatch.setattr(yp, "log_startup_info", lambda debug: None)

    def stop(*args, **kwargs):
        raise SystemExit(0)

    monkeypatch.setattr(yp, "QApplication", stop)
    with pytest.raises(SystemExit):
        yp.main()
    assert calls == [1]


def test_active_copies_are_removed_at_exit(yp):
    path = tempfile.mkdtemp(prefix="read-", dir=str(yp.BROWSER_TMP_DIR)) if yp.BROWSER_TMP_DIR.is_dir() else None
    if path is None:
        yp.BROWSER_TMP_DIR.mkdir(parents=True)
        path = tempfile.mkdtemp(prefix="read-", dir=str(yp.BROWSER_TMP_DIR))
    Path(path, "temporary.sqlite").write_bytes(b"x")
    yp._cookie_tmp_active.add(path)
    yp._remove_active_browser_tmp()
    assert not os.path.exists(path)
    yp._discard_browser_tmp(path)
    assert path not in yp._cookie_tmp_active


def test_broad_profile_paths_are_refused_before_any_walk(yp, tmp_path, monkeypatch):
    walked = []
    real_walk = os.walk

    def spying_walk(top, *args, **kwargs):
        # yt_dlp.cookies.os ist das globale os-Modul; ab Python 3.12 räumt shutil.rmtree mit os.walk
        # auf. Das eigene Arbeitsverzeichnis von YPlayer zählt nicht als Suche im Profil.
        if not str(top).startswith(str(yp.BROWSER_TMP_DIR)):
            walked.append(str(top))
        return real_walk(top, *args, **kwargs)

    monkeypatch.setattr(yt_dlp.cookies.os, "walk", spying_walk)
    plain = tmp_path / "kein-profil"
    (plain / "tief" / "Default").mkdir(parents=True)
    chromium_profile(plain / "tief" / "Default", [(".youtube.com", LOGIN, MAIN, "/", 1, "")])
    for bad in ("/", "~/", os.path.expanduser("~"), str(tmp_path), str(plain), str(tmp_path / "fehlt" / "x"),
                str(plain / "tief" / "Default" / "Cookies")):
        with pytest.raises(yp._BrowserCookieError) as info:
            yp._read_browser_cookies("chromium", bad, timeout=20)
        assert info.value.code == "profile", bad
    for bad in (".", ".."):
        with pytest.raises(yp._BrowserCookieError) as info:
            yp._read_browser_cookies("chromium", bad, timeout=20)
        assert info.value.code == "profile", bad
    assert walked == []
    assert "google_browser_profile" in yp.describe_browser_failure("chromium", "profile")


def test_profile_path_must_be_a_profile_or_below_a_browser_root(yp, tmp_path, monkeypatch):
    root = tmp_path / "config" / "chromium"
    default = chromium_profile(root / "Default", [(".youtube.com", LOGIN, MAIN, "/", 1, "")])
    modern = tmp_path / "anderswo" / "Profile 1"
    (modern / "Network").mkdir(parents=True)
    (modern / "Network" / "Cookies").write_bytes(b"")
    empty = root / "Profile 9"
    empty.mkdir()
    monkeypatch.setattr(yp, "_browser_profile_roots", lambda browser: [str(root)])
    assert yp._checked_profile_path("chromium", str(default)) == os.path.realpath(default)
    assert yp._checked_profile_path("chromium", str(modern)) == os.path.realpath(modern)
    assert yp._checked_profile_path("chromium", str(empty)) == os.path.realpath(empty)       # unter dem Profilordner
    assert yp._checked_profile_path("chromium", str(root)) == os.path.realpath(root)
    for bad in (tmp_path / "config", tmp_path / "config" / "chromium-evil", tmp_path):
        (tmp_path / "config" / "chromium-evil").mkdir(exist_ok=True)
        with pytest.raises(yp._BrowserCookieError):
            yp._checked_profile_path("chromium", str(bad))
    # Firefox: die Datei heißt cookies.sqlite; ein Chromium-Profil ist dafür kein Profil
    firefox = firefox_profile(tmp_path / "ffprofil", [("", LOGIN, MAIN, ".youtube.com", "/", 1)])
    monkeypatch.setattr(yp, "_browser_profile_roots", lambda browser: [])
    assert yp._checked_profile_path("firefox", str(firefox)) == os.path.realpath(firefox)
    with pytest.raises(yp._BrowserCookieError):
        yp._checked_profile_path("firefox", str(default))


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="braucht Symlinks")
def test_profile_symlink_to_broad_directory_is_refused(yp, tmp_path, monkeypatch):
    monkeypatch.setattr(yp, "_browser_profile_roots", lambda browser: [str(tmp_path / "root")])
    (tmp_path / "root").mkdir()
    link = tmp_path / "root" / "Default"
    try:
        link.symlink_to(tmp_path.parent, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks nicht erlaubt")
    with pytest.raises(yp._BrowserCookieError):
        yp._checked_profile_path("chromium", str(link))


@pytest.mark.parametrize("path", [r"\\server\share\Profile", "//server/share/Profile", r"\\?\UNC\server\share\x"])
def test_unc_profile_paths_are_refused_without_touching_them(yp, monkeypatch, path):
    touched = []
    monkeypatch.setattr(yp.os.path, "realpath", lambda p, **k: touched.append(p) or p)
    monkeypatch.setattr(yp.os.path, "isdir", lambda p: touched.append(p) or True)
    with pytest.raises(yp._BrowserCookieError) as info:
        yp._checked_profile_path("chrome", path)
    assert info.value.code == "profile" and touched == []


def test_known_profile_roots_come_from_ytdlp(yp):
    for browser in yp.GOOGLE_BROWSERS:
        roots = yp._browser_profile_roots(browser)
        assert roots and all(isinstance(root, str) and os.path.isabs(root) for root in roots), browser
    assert yp._browser_profile_roots("gibt-es-nicht") == []


# -----------------------------------------------------------------------------
# Härtung: Abmelden verwirft die Sitzung im Speicher zuerst
# -----------------------------------------------------------------------------
def test_logout_drops_memory_session_even_if_cleanup_fails(yp, window, monkeypatch):
    window.yt_instance = object()

    def failing_clear():
        raise RuntimeError("Schlüsselbund antwortet nicht")

    monkeypatch.setattr(yp, "clear_google_session_storage", failing_clear)
    with pytest.raises(RuntimeError):
        window._clear_google_session()
    assert window.yt_instance is None
