"""Lückenschluss nach Mutationstests des Härtungs-Codes: Venv-Prüfung, Hilfsprogramme, Cookie-Auswahl,
Arbeitskopien der Browser-Datenbank, Profilpfade, Titel-Normalisierung, Dialoge, Thumbnail-Budget.

Jeder Test hier ist aus einem überlebenden Mutanten entstanden: einer kleinen, plausiblen Änderung
am Code (Grenze um eins verschoben, Prüfung entfernt, "and" statt "or"), die keinem Test auffiel.
Nichts davon berührt Netz, echtes Home, Schlüsselbund oder Discord.
"""
import hashlib
import logging
import os
import sqlite3
import sys
import tempfile
import threading
import types

import pytest

POSIX = os.name == "posix"
posix_only = pytest.mark.skipif(not POSIX, reason="Dateirechte und Besitzer gibt es nur unter POSIX")
VID = "dQw4w9WgXcQ"
R = "[geschwärzt]"
M = "[…]"


# ----------------------------------------------------------------------------
# Venv im Datenverzeichnis
# ----------------------------------------------------------------------------
@pytest.fixture
def venv_tree(tmp_path):
    """Ein Venv, wie install.sh es anlegt (ohne echten Interpreter), mit Rechten wie bei umask 022."""
    venv = tmp_path / "data" / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "lib" / "python3.11" / "site-packages").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    (venv / ".yplayer-venv").write_text("Dieses Venv wurde von YPlayer (install.sh) angelegt\n")
    real = tmp_path / "system-python3"
    real.write_text("#!/bin/sh\n")
    (venv / "bin" / "python3").symlink_to(real)
    for folder in (tmp_path / "data", venv, venv / "bin", venv / "lib", venv / "lib" / "python3.11",
                   venv / "lib" / "python3.11" / "site-packages"):
        folder.chmod(0o755)
    for file in (venv / "pyvenv.cfg", venv / ".yplayer-venv"):
        file.chmod(0o644)
    real.chmod(0o755)
    return venv


def _python(venv):
    return str(venv / "bin" / "python3")


@posix_only
def test_venv_check_only_applies_where_the_venv_switch_exists(yp, venv_tree, monkeypatch):
    venv_tree.chmod(0o777)
    assert yp._venv_trust_problem(_python(venv_tree)) == f"{venv_tree} ist für alle Benutzer beschreibbar"
    with monkeypatch.context() as m:
        m.setattr(yp.sys, "platform", "win32")
        assert yp._venv_trust_problem(_python(venv_tree)) is None
    with monkeypatch.context() as m:
        m.delattr(yp.os, "getuid")
        assert yp._venv_trust_problem(_python(venv_tree)) is None
    assert yp._venv_trust_problem(_python(venv_tree)) is not None


@posix_only
def test_venv_with_missing_or_misshapen_parts_is_rejected_with_the_reason(yp, venv_tree):
    python = _python(venv_tree)
    assert yp._venv_trust_problem(python) is None
    # site-packages ist eine Datei
    site = venv_tree / "lib" / "python3.11" / "site-packages"
    site.rmdir()
    site.write_text("x")
    assert yp._venv_trust_problem(python) == f"{site} ist kein Ordner"
    site.unlink()
    assert yp._venv_trust_problem(python) is None          # ohne site-packages gibt es dort nichts zu prüfen
    # der Interpreter fehlt
    os.unlink(python)
    assert yp._venv_trust_problem(python) == f"{python} ist nicht lesbar (FileNotFoundError)"
    # bin ist eine Datei
    (venv_tree / "bin").rmdir()
    (venv_tree / "bin").write_text("x")
    assert yp._venv_trust_problem(python) == f"{venv_tree / 'bin'} ist kein Ordner"


@posix_only
def test_venv_with_unreadable_lib_folder_is_rejected(yp, venv_tree, monkeypatch):
    real_listdir = os.listdir

    def listdir(path):
        if str(path) == str(venv_tree / "lib"):
            raise PermissionError(13, "Permission denied")
        return real_listdir(path)

    monkeypatch.setattr(yp.os, "listdir", listdir)
    assert yp._venv_trust_problem(_python(venv_tree)) == f"{venv_tree}/lib ist nicht lesbar (PermissionError)"


@posix_only
@pytest.mark.parametrize("owner, trusted", [(0, True), (1, False)])
def test_venv_owned_by_root_is_trusted_but_no_other_foreign_owner(yp, venv_tree, monkeypatch, owner, trusted):
    me = os.getuid()
    if me in (0, 1):
        pytest.skip("Test unterscheidet den eigenen Benutzer von root und UID 1")
    real_stat, real_lstat = os.stat, os.lstat

    def as_owner(st):
        return types.SimpleNamespace(st_mode=st.st_mode, st_uid=owner, st_gid=st.st_gid)

    monkeypatch.setattr(yp.os, "stat", lambda path, *a, **k: as_owner(real_stat(path, *a, **k)))
    monkeypatch.setattr(yp.os, "lstat", lambda path, *a, **k: as_owner(real_lstat(path, *a, **k)))
    problem = yp._venv_trust_problem(_python(venv_tree))
    if trusted:
        assert problem is None
    else:
        assert problem == f"{venv_tree.parent} gehört einem anderen Benutzer"


@posix_only
def test_foreign_group_only_matters_for_group_writable_parts(yp, venv_tree, monkeypatch):
    other = os.getgid() + 12345
    monkeypatch.setattr(yp.os, "getgid", lambda: other)
    # 0755/0644: die Gruppe darf nicht schreiben - welche Gruppe es ist, spielt dann keine Rolle
    assert yp._venv_trust_problem(_python(venv_tree)) is None
    (venv_tree / "bin").chmod(0o775)
    assert yp._venv_trust_problem(_python(venv_tree)) == f"{venv_tree / 'bin'} ist für eine fremde Gruppe beschreibbar"


@posix_only
def test_symlinked_venv_folders_are_judged_by_their_target(yp, venv_tree, tmp_path):
    # Ordner werden aufgelöst geprüft (ein nach ~/.local/share verlinktes Datenverzeichnis ist üblich)
    python = _python(venv_tree)
    site = venv_tree / "lib" / "python3.11" / "site-packages"
    moved = tmp_path / "site-packages-woanders"
    site.rename(moved)
    site.symlink_to(moved)
    bin_dir = tmp_path / "bin-woanders"
    (venv_tree / "bin").rename(bin_dir)
    (venv_tree / "bin").symlink_to(bin_dir)
    assert yp._venv_trust_problem(python) is None
    link = tmp_path / "verlinkt"
    link.mkdir(mode=0o755)
    (link / "venv").symlink_to(venv_tree)
    assert yp._venv_trust_problem(str(link / "venv" / "bin" / "python3")) is None
    data_link = tmp_path / "data-link"
    data_link.symlink_to(venv_tree.parent)
    assert yp._venv_trust_problem(str(data_link / "venv" / "bin" / "python3")) is None
    # ... und das Ziel muss dann auch stimmen
    moved.chmod(0o777)
    assert yp._venv_trust_problem(python) == f"{site} ist für alle Benutzer beschreibbar"


@posix_only
def test_interpreter_symlink_itself_is_checked_not_its_target(yp, venv_tree, tmp_path):
    # Der Interpreter eines Venvs ist ein Symlink auf das System-Python; geprüft wird, wem der
    # Symlink gehört - die Rechte des Ziels liegen außerhalb des Venvs.
    target = tmp_path / "system-python3"
    target.chmod(0o777)
    assert yp._venv_trust_problem(_python(venv_tree)) is None
    # Ein kopierter Interpreter ist dagegen Teil des Venvs
    os.unlink(_python(venv_tree))
    copied = venv_tree / "bin" / "python3"
    copied.write_text("#!/bin/sh\n")
    copied.chmod(0o777)
    assert yp._venv_trust_problem(_python(venv_tree)) == f"{copied} ist für alle Benutzer beschreibbar"


# ----------------------------------------------------------------------------
# Hilfsprogramme von yt-dlp
# ----------------------------------------------------------------------------
def test_windows_helper_extensions_are_pinned(yp):
    assert yp._HELPER_EXTENSIONS_WINDOWS == (".exe", ".com")


def test_helper_search_dirs_drops_relative_and_duplicate_entries(yp, monkeypatch, tmp_path):
    a, b = str(tmp_path / "a"), str(tmp_path / "b")
    monkeypatch.setattr(yp.sysconfig, "get_path", lambda name, *args, **kwargs: "relativ/scripts")
    env = {"PATH": os.pathsep.join([a, b, a, a + os.sep, f'"{b}"', "rel", ""])}
    assert yp._helper_search_dirs(env) == [a, b]
    # sysconfig kennt keinen Skriptordner
    monkeypatch.setattr(yp.sysconfig, "get_path", lambda name, *args, **kwargs: None)
    assert yp._helper_search_dirs(env) == [a, b]
    monkeypatch.setattr(yp.sysconfig, "get_path", lambda name, *args, **kwargs: a)
    assert yp._helper_search_dirs({"PATH": b}) == [a, b]       # Skriptordner zuerst


@posix_only
def test_helper_search_dirs_on_windows_requires_a_drive(yp, monkeypatch, tmp_path):
    # "\\tools" ist unter Windows absolut, hängt aber vom aktuellen Laufwerk ab. Hier (POSIX-Pfadregeln)
    # hat kein Eintrag ein Laufwerk: mit os.name == "nt" bleibt nur der Skriptordner.
    scripts = str(tmp_path / "scripts")
    monkeypatch.setattr(yp.sysconfig, "get_path", lambda name, *args, **kwargs: scripts)
    env = {"PATH": str(tmp_path / "tools")}
    assert yp._helper_search_dirs(env) == [scripts, str(tmp_path / "tools")]
    with monkeypatch.context() as m:
        m.setattr(yp.os, "name", "nt")
        dirs = yp._helper_search_dirs(env)
    assert dirs == [scripts]


# ----------------------------------------------------------------------------
# Cookie-Auswahl
# ----------------------------------------------------------------------------
def _ns_cookie(**values):
    base = dict(name="SID", value="wert", domain=".youtube.com", path="/", secure=True, expires=None,
                is_expired=lambda: False)
    base.update(values)
    return types.SimpleNamespace(**base)


def test_cookie_whose_expiry_check_fails_is_rejected(yp):
    def broken():
        raise TypeError("expires ist kein Zeitwert")

    assert yp._is_safe_cookie(_ns_cookie()) is True
    assert yp._is_safe_cookie(_ns_cookie(is_expired=broken)) is False


@pytest.mark.parametrize("domain", [None, "", 5, b".youtube.com", [".youtube.com"]])
def test_cookie_without_a_text_domain_never_matches(yp, domain):
    assert yp._cookie_matches_ytmusic(_ns_cookie(domain=domain)) is False


@pytest.mark.parametrize("domain, expected", [
    (".youtube.com", True), (".music.youtube.com", True), ("music.youtube.com", True),
    (".YouTube.com", True), ("MUSIC.youtube.com", True),
    # kein Teilstring-Vergleich: "music" endet auf "sic", "sic.youtube.com" ist trotzdem ein anderer Host
    (".sic.youtube.com", False), (".usic.youtube.com", False), ("sic.youtube.com", False),
    (".c.youtube.com", False), (".studio.youtube.com", False), ("youtube.com", False),
    (".com", False), (".notyoutube.com", False), (".music.youtube.com.evil.example", False),
])
def test_cookie_domain_matching_is_label_exact(yp, domain, expected):
    assert yp._cookie_matches_ytmusic(_ns_cookie(domain=domain)) is expected


@pytest.mark.parametrize("name", ["__Secure-3PAPISID", "__Host-GAPS", "__secure-x", "__HOST-x"])
def test_prefixed_cookie_needs_the_secure_attribute(yp, name):
    domain = "music.youtube.com"        # __Host- verlangt ohnehin ein Host-Cookie
    assert yp._cookie_matches_ytmusic(_ns_cookie(name=name, domain=domain, secure=True)) is True
    assert yp._cookie_matches_ytmusic(_ns_cookie(name=name, domain=domain, secure=False)) is False
    without = _ns_cookie(name=name, domain=domain)
    del without.secure                  # fehlt das Attribut, gilt das Cookie als nicht sicher
    assert yp._cookie_matches_ytmusic(without) is False
    # ohne Präfix spielt Secure keine Rolle (die Verbindung ist HTTPS)
    assert yp._cookie_matches_ytmusic(_ns_cookie(name="SID", domain=domain, secure=False)) is True


def test_origin_attributes_are_parsed_exactly(yp):
    assert yp._origin_attributes("^userContextId=2&partitionKey=%28https%2Cexample.com%29") == {
        "userContextId": "2", "partitionKey": "(https,example.com)"}
    assert yp._origin_attributes("^userContextId=&partitionKey=") == {"userContextId": "", "partitionKey": ""}
    assert yp._origin_attributes("") == {}
    for odd in (None, 5, b"^userContextId=2", ["x"]):
        assert yp._origin_attributes(odd) == {}


def _firefox_db(folder, rows):
    """cookies.sqlite; rows: (originAttributes, name, value, host, path)."""
    folder.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(folder / "cookies.sqlite")
    con.execute("CREATE TABLE moz_cookies (id INTEGER PRIMARY KEY, originAttributes TEXT, name TEXT, value TEXT, "
                "host TEXT, path TEXT)")
    con.executemany("INSERT INTO moz_cookies (originAttributes, name, value, host, path) VALUES (?,?,?,?,?)", rows)
    con.commit()
    con.close()
    return str(folder / "cookies.sqlite")


def _chromium_db(folder, rows):
    """Cookies; rows: (host_key, top_frame_site_key, name, path)."""
    folder.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(folder / "Cookies")
    con.execute("CREATE TABLE cookies (host_key TEXT, top_frame_site_key TEXT, name TEXT, path TEXT)")
    con.executemany("INSERT INTO cookies VALUES (?,?,?,?)", rows)
    con.commit()
    con.close()
    return str(folder / "Cookies")


def test_partition_check_needs_database_and_private_directory(yp, tmp_path):
    database = _firefox_db(tmp_path / "profil", [("", "SID", "a", ".youtube.com", "/")])
    work = tmp_path / "arbeit"
    work.mkdir()
    assert yp._unpartitioned_cookie_keys("firefox", database, str(work), "none") == (
        "allow", {(".youtube.com", "SID", "/"): {"a"}})
    assert yp._unpartitioned_cookie_keys("firefox", None, str(work), "none") is None
    assert yp._unpartitioned_cookie_keys("firefox", "", str(work), "none") is None
    assert yp._unpartitioned_cookie_keys("firefox", database, None, "none") is None
    assert yp._unpartitioned_cookie_keys("firefox", database, "", "none") is None
    assert yp._unpartitioned_cookie_keys("firefox", str(tmp_path / "fehlt.sqlite"), str(work), "none") is None
    assert yp._unpartitioned_cookie_keys("firefox", str(tmp_path / "profil"), str(work), "none") is None
    # die Arbeitskopie der Datenbank bleibt in keinem Fall liegen
    assert os.listdir(work) == []


def test_partition_check_separates_containers_and_partitions(yp, tmp_path):
    database = _firefox_db(tmp_path / "profil", [
        ("", "SID", "normal", ".youtube.com", "/"),
        ("", "SID", "normal-2", ".youtube.com", "/"),
        ("^userContextId=2", "SID", "arbeit", ".youtube.com", "/"),
        ("^partitionKey=%28https%2Cexample.com%29", "SID", "eingebettet", ".youtube.com", "/"),
        ("^userContextId=2&partitionKey=%28https%2Cexample.com%29", "SID", "beides", ".youtube.com", "/"),
    ])
    work = tmp_path / "arbeit"
    work.mkdir()
    key = (".youtube.com", "SID", "/")
    assert yp._unpartitioned_cookie_keys("firefox", database, str(work), "none") == (
        "allow", {key: {"normal", "normal-2"}})
    assert yp._unpartitioned_cookie_keys("librewolf", database, str(work), "Arbeit") == ("allow", {key: {"arbeit"}})
    assert os.listdir(work) == []


def test_partition_check_reads_chromium_rows_with_undecodable_text(yp, tmp_path):
    database = _chromium_db(tmp_path / "Default", [
        (".youtube.com", "", "SID", "/"),
        (".youtube.com", None, "HSID", "/"),
        (".youtube.com", "https://example.com", "SID", "/"),
    ])
    con = sqlite3.connect(database)
    con.execute("INSERT INTO cookies VALUES ('.youtube.com', 'https://example.org', CAST(x'ff4142' AS TEXT), '/')")
    con.commit()
    con.close()
    work = tmp_path / "arbeit"
    work.mkdir()
    # Ein einzelner nicht dekodierbarer Name darf die Prüfung nicht für alle Cookies abschalten
    assert yp._unpartitioned_cookie_keys("chrome", database, str(work), "none") == (
        "deny", {(".youtube.com", "SID", "/"), (".youtube.com", "\ufffdAB", "/")})
    assert os.listdir(work) == []


def test_partition_check_closes_its_database_connection(yp, tmp_path, monkeypatch):
    closed = []

    class Connection(sqlite3.Connection):
        def close(self):
            closed.append(1)
            super().close()

    work = tmp_path / "arbeit"
    work.mkdir()
    database = _firefox_db(tmp_path / "profil", [("", "SID", "a", ".youtube.com", "/")])
    other = tmp_path / "anders.sqlite"
    con = sqlite3.connect(other)
    con.execute("CREATE TABLE irgendwas (x TEXT)")
    con.commit()
    con.close()
    real_connect = sqlite3.connect
    monkeypatch.setattr(yp.sqlite3, "connect", lambda path, *a, **k: real_connect(path, *a, factory=Connection, **k))
    assert yp._unpartitioned_cookie_keys("firefox", database, str(work), "none") is not None
    assert closed == [1]
    # auch wenn die Abfrage scheitert (fremdes Schema)
    assert yp._unpartitioned_cookie_keys("chrome", str(other), str(work), "none") is None
    assert closed == [1, 1] and os.listdir(work) == []


# ----------------------------------------------------------------------------
# Einstellungen und Profilpfade der Browser-Anmeldung
# ----------------------------------------------------------------------------
def test_container_name_length_limit_is_inclusive(yp):
    assert yp.GOOGLE_BROWSER_CONTAINER_MAX_LEN == 64
    assert yp.sanitize_google_browser_container("x" * 64) == "x" * 64
    assert yp.sanitize_google_browser_container("x" * 65) == "none"


def test_profile_roots_drop_everything_that_is_not_a_path(yp, monkeypatch):
    monkeypatch.setattr(yp._ytdlp_cookies, "_firefox_browser_dirs", lambda: ["", None, b"/bytes", "/wurzel", 7])
    assert yp._browser_profile_roots("firefox") == ["/wurzel"]


def test_profile_path_below_a_browser_root_must_be_an_existing_folder(yp, tmp_path, monkeypatch):
    root = tmp_path / "config" / "chromium"
    (root / "Default").mkdir(parents=True)
    (root / "datei").write_text("x")
    monkeypatch.setattr(yp, "_browser_profile_roots", lambda browser: [str(root)])
    assert yp._checked_profile_path("chromium", str(root / "Default")) == os.path.realpath(root / "Default")
    for bad in (root / "fehlt", root / "datei", root / "Default" / "fehlt" / "tiefer"):
        with pytest.raises(yp._BrowserCookieError) as refused:
            yp._checked_profile_path("chromium", str(bad))
        assert refused.value.code == "profile", bad


def test_network_path_hidden_in_a_variable_is_refused_before_it_is_resolved(yp, monkeypatch):
    resolved = []
    real_realpath = os.path.realpath
    monkeypatch.setenv("YP_TEST_SHARE", "//fileserver/profile")
    monkeypatch.setattr(yp.os.path, "realpath", lambda path, *a, **k: resolved.append(path) or real_realpath(path))
    with pytest.raises(yp._BrowserCookieError) as refused:
        yp._checked_profile_path("firefox", os.path.join("$YP_TEST_SHARE", "x"))
    assert refused.value.code == "profile"
    assert resolved == []               # schon das Auflösen spräche den fremden Server an


# ----------------------------------------------------------------------------
# Private Arbeitskopien der Cookie-Datenbank
# ----------------------------------------------------------------------------
@pytest.fixture
def browser_tmp(yp, tmp_path, monkeypatch):
    path = tmp_path / "daten" / "browser-tmp"
    monkeypatch.setattr(yp, "BROWSER_TMP_DIR", path)
    yield path
    with yp._cookie_tmp_lock:
        for entry in list(yp._cookie_tmp_active):
            if entry.startswith(str(tmp_path)):
                yp._cookie_tmp_active.discard(entry)


def test_stale_working_copies_are_swept_from_exactly_the_age_limit(yp, browser_tmp, monkeypatch):
    assert yp.BROWSER_TMP_MAX_AGE == 600.0
    assert yp.sweep_browser_tmp() == 0          # Ordner fehlt: nichts zu tun, kein Fehler
    browser_tmp.mkdir(parents=True)
    now = 1_800_000_000.0
    monkeypatch.setattr(yp.time, "time", lambda: now)
    for name, age in (("read-frisch", 599.0), ("read-grenze", 600.0), ("read-alt", 601.0)):
        (browser_tmp / name).mkdir()
        (browser_tmp / name / "cookies.sqlite").write_text("x")
        os.utime(browser_tmp / name, (now - age, now - age))
    assert yp.sweep_browser_tmp() == 2
    assert sorted(p.name for p in browser_tmp.iterdir()) == ["read-frisch"]
    assert yp.sweep_browser_tmp(max_age=599.0) == 1
    assert list(browser_tmp.iterdir()) == []


def test_tempfile_shim_redirects_only_when_no_directory_was_chosen(yp, tmp_path):
    calls = []

    class Real:
        marker = "durchgereicht"

        def TemporaryDirectory(self, *args, **kwargs):
            calls.append((args, kwargs))
            return "ergebnis"

    shim = yp._CookieTempfile(Real())
    assert shim.marker == "durchgereicht"
    private = str(tmp_path / "privat")
    yp._cookie_tmp_local.dir = private
    try:
        assert shim.TemporaryDirectory() == "ergebnis"
        assert shim.TemporaryDirectory("suffix", "prefix") == "ergebnis"
        assert shim.TemporaryDirectory(prefix="p", dir=None) == "ergebnis"
        # ein ausdrücklich gewählter Ort bleibt - als Schlüsselwort wie als drittes Argument
        assert shim.TemporaryDirectory(dir="/anderswo") == "ergebnis"
        assert shim.TemporaryDirectory("suffix", "prefix", "/anderswo") == "ergebnis"
    finally:
        yp._cookie_tmp_local.dir = None
    assert shim.TemporaryDirectory(prefix="p") == "ergebnis"       # außerhalb eines Lesevorgangs: unverändert
    assert calls == [
        ((), {"dir": private}),
        (("suffix", "prefix"), {"dir": private}),
        ((), {"prefix": "p", "dir": private}),
        ((), {"dir": "/anderswo"}),
        (("suffix", "prefix", "/anderswo"), {}),
        ((), {"prefix": "p"}),
    ]


def test_tempfile_shim_is_installed_once_and_only_over_the_real_module(yp, monkeypatch):
    cookies = yp._ytdlp_cookies
    # frischer Zustand: yt-dlp benutzt das echte Modul
    monkeypatch.setitem(yp._cookie_tmp_state, "shim", False)
    monkeypatch.setattr(cookies, "tempfile", tempfile)
    assert yp._install_cookie_tempfile() is True
    shim = cookies.tempfile
    assert isinstance(shim, yp._CookieTempfile) and shim._real is tempfile
    assert yp._cookie_tmp_state["shim"] is True
    assert yp._install_cookie_tempfile() is True and cookies.tempfile is shim      # kein zweites Mal verpackt
    # Zustand vergessen (z. B. Modul neu geladen), der Stellvertreter hängt aber schon: gilt als eingehängt
    yp._cookie_tmp_state["shim"] = False
    assert yp._install_cookie_tempfile() is True and cookies.tempfile is shim
    assert yp._cookie_tmp_state["shim"] is True
    # yt-dlp ist anders gebaut: nichts anfassen, und der Aufrufer erfährt es
    for foreign in (None, object()):
        yp._cookie_tmp_state["shim"] = False
        monkeypatch.setattr(cookies, "tempfile", foreign, raising=False)
        assert yp._install_cookie_tempfile() is False
        assert cookies.tempfile is foreign and yp._cookie_tmp_state["shim"] is False


def test_no_working_directory_without_the_tempfile_shim(yp, browser_tmp, monkeypatch):
    monkeypatch.setattr(yp, "_install_cookie_tempfile", lambda: False)
    assert yp._create_browser_tmp() is None
    assert not browser_tmp.exists()


@posix_only
def test_working_directory_is_private_tracked_and_discarded(yp, browser_tmp):
    path = yp._create_browser_tmp()                    # legt auch fehlende Elternordner an
    assert path is not None and os.path.dirname(path) == str(browser_tmp)
    assert os.path.basename(path).startswith("read-")
    assert os.stat(browser_tmp).st_mode & 0o777 == 0o700 and os.stat(path).st_mode & 0o777 == 0o700
    assert path in yp._cookie_tmp_active
    with open(os.path.join(path, "cookies.sqlite"), "w") as fh:
        fh.write("x")
    yp._discard_browser_tmp(path)
    assert not os.path.exists(path) and path not in yp._cookie_tmp_active
    yp._discard_browser_tmp(None)                      # ohne Verzeichnis: nichts zu tun
    yp._discard_browser_tmp("")


@posix_only
def test_existing_working_directory_is_made_private_again(yp, browser_tmp):
    browser_tmp.mkdir(parents=True)
    browser_tmp.chmod(0o755)
    path = yp._create_browser_tmp()
    assert path is not None
    assert os.stat(browser_tmp).st_mode & 0o777 == 0o700
    yp._discard_browser_tmp(path)


@posix_only
def test_symlinked_working_directory_is_not_used(yp, browser_tmp, tmp_path):
    elsewhere = tmp_path / "fremd"
    elsewhere.mkdir()
    browser_tmp.parent.mkdir(parents=True)
    browser_tmp.symlink_to(elsewhere)
    before = set(yp._cookie_tmp_active)
    assert yp._create_browser_tmp() is None
    assert list(elsewhere.iterdir()) == [] and set(yp._cookie_tmp_active) == before


def test_cleanup_at_exit_is_registered_exactly_once(yp, browser_tmp, monkeypatch):
    registered = []
    monkeypatch.setattr(yp.atexit, "register", lambda func, *a, **k: registered.append(func))
    monkeypatch.setitem(yp._cookie_tmp_state, "atexit", False)
    first = yp._create_browser_tmp()
    second = yp._create_browser_tmp()
    try:
        assert first and second and first != second
        assert registered == [yp._remove_active_browser_tmp]
        assert yp._cookie_tmp_state["atexit"] is True
    finally:
        yp._discard_browser_tmp(first)
        yp._discard_browser_tmp(second)


# ----------------------------------------------------------------------------
# Titel-Normalisierung
# ----------------------------------------------------------------------------
def test_track_limits_are_pinned(yp):
    assert yp.TRACK_TEXT_MAX == 300
    assert yp.TRACK_SHORT_TEXT_MAX == 32
    assert yp.TRACK_URL_MAX == 1024
    assert yp.TRACK_MAX_SECONDS == 359999       # 99:59:59


@pytest.mark.parametrize("raw, expected", [
    ("a\x00b", "a b"), ("a\x1fb", "a b"), ("a\x7fb", "a b"), ("a\x80b", "a b"), ("a\x9fb", "a b"),
    ("a\u2028b", "a b"), ("a\u2029b", "a b"), ("a\ud800b", "a b"), ("a\udfffb", "a b"),
    ("a\x00\x01\r\n\tb", "a b"),                # ein Lauf von Steuerzeichen wird EIN Leerzeichen
    ("a\u00a0b", "a\u00a0b"), ("a\x20b", "a b"), ("a\u2027b", "a\u2027b"), ("a\u00a0\u00a1b", "a\u00a0\u00a1b"),
    # Bidi-Überschreibungen entfallen ersatzlos, harmlose Richtungsmarken bleiben
    ("a\u202ab", "ab"), ("a\u202eb", "ab"), ("a\u2066b", "ab"), ("a\u2069b", "ab"),
    ("a\u200eb", "a\u200eb"), ("a\u200fb", "a\u200fb"), ("a\u2029\u202ab", "a b"), ("a\u2065b", "a\u2065b"),
    ("a\u206ab", "a\u206ab"),
])
def test_clean_text_character_classes_are_exact(yp, raw, expected):
    assert yp.clean_text(raw) == expected


def test_clean_text_length_limit_is_inclusive_and_at_least_one(yp):
    assert yp.clean_text("x" * 10, 10) == "x" * 10
    assert yp.clean_text("x" * 11, 10) == "x" * 9 + "…"
    assert yp.clean_text("abcdefgh  klm", 10) == "abcdefgh…"       # kein Leerraum vor der Auslassung
    assert yp.clean_text("abc", 1) == "…"
    assert yp.clean_text("abc", 0) == "…" and yp.clean_text("abc", -5) == "…"
    assert yp.clean_text("a", 0) == "a"
    assert yp.clean_text("x" * 300) == "x" * 300
    assert yp.clean_text("x" * 301) == "x" * 299 + "…"


def test_clean_text_looks_at_a_bounded_prefix_only(yp):
    # Angesehen werden 4 * Limit + 64 Zeichen: Was dahinter steht, zählt nicht mehr
    hidden = "\u202a" * 104
    assert yp.clean_text(hidden + "abc", 10, "leer") == "leer"
    assert yp.clean_text(hidden[:-1] + "abc", 10, "leer") == "a"
    assert yp.clean_text(hidden[:-3] + "abc", 10, "leer") == "abc"


@pytest.mark.parametrize("text, kept", [
    ("1:23", True), ("0:00", True), ("12:34", True), ("123:45", True), ("1:23:45", True), ("123:45:59", True),
    ("1234:56", False), (":23", False), ("123", False), ("1:2", False), ("1:234", False), ("1:23:4", False),
    ("1:23:45:07", False), ("1:23 ", True), ("1:23 min", False), ("x1:23", False), ("", False),
])
def test_duration_text_is_only_kept_in_clock_format(yp, text, kept):
    track = yp.normalize_track({"id": VID, "duration": text, "duration_sec": 61})
    assert track["duration"] == (text.strip() if kept else "1:01")


def test_normalize_tracks_removes_duplicates_by_default(yp):
    entry = {"id": VID, "title": "Eins"}
    other = {"id": "aaaaaaaaaaa", "title": "Zwei"}
    assert [t["id"] for t in yp.normalize_tracks([entry, other, dict(entry, title="Nochmal")])] == [VID, "aaaaaaaaaaa"]
    assert [t["id"] for t in yp.normalize_tracks([entry, other, entry], dedupe=False)] == [VID, "aaaaaaaaaaa", VID]
    assert [t["id"] for t in yp.normalize_tracks((entry, entry, other), limit=2)] == [VID, "aaaaaaaaaaa"]


# ----------------------------------------------------------------------------
# Meldungsdialoge
# ----------------------------------------------------------------------------
def test_dialog_limits_are_pinned(yp):
    assert yp.DIALOG_TEXT_MAX == 2000
    assert yp.DIALOG_LINE_MAX == 500


def test_dialog_text_limits_lines_and_total_length(yp):
    assert yp.dialog_text("x" * 500) == "x" * 500
    assert yp.dialog_text("x" * 501) == "x" * 499 + "…"
    assert yp.dialog_text("abcde\nfghi", limit=10) == "abcde\nfghi"                # genau am Limit
    assert yp.dialog_text("abcde\nfghij", limit=10) == "abcde\nfgh…"               # darüber: Limit samt "…"
    whole = "\n".join(["y" * 499] * 5)
    cut = yp.dialog_text(whole)
    assert len(cut) == 2000 and cut == whole[:1999] + "…"
    # angesehen werden höchstens 4 * Limit Zeichen
    assert yp.dialog_text(" " * 40 + "abc", limit=10) == ""
    assert yp.dialog_text(" " * 39 + "abc", limit=10) == "a"
    assert yp.dialog_text(None) == "" and yp.dialog_text("a\r\nb\n\n") == "a\nb"


def test_message_box_title_is_cleaned_and_limited(yp, qapp):
    buttons = yp.QMessageBox.StandardButton.Ok
    none = yp.QMessageBox.StandardButton.NoButton

    def title_of(title):
        box = yp._build_message_box(yp.QMessageBox.Icon.Warning, None, title, "Text", buttons, none)
        try:
            return box.windowTitle()
        finally:
            box.deleteLater()

    assert title_of("YPlayer") == "YPlayer"
    assert title_of("Zeile 1\nZeile\x002") == "Zeile 1 Zeile 2"
    assert title_of("t" * 100) == "t" * 100
    assert title_of("t" * 101) == "t" * 99 + "…"


def test_message_box_is_released_after_use_even_if_showing_fails(yp, qapp, monkeypatch):
    released = []
    monkeypatch.setattr(yp.QMessageBox, "deleteLater", lambda box: released.append(box.text()))
    monkeypatch.setattr(yp.QMessageBox, "exec", lambda box: int(yp.QMessageBox.StandardButton.Ok.value))
    assert yp.message_information(None, "Titel", "eins") == yp.QMessageBox.StandardButton.Ok
    assert released == ["eins"]

    def broken(box):
        raise RuntimeError("Anzeige weg")

    monkeypatch.setattr(yp.QMessageBox, "exec", broken)
    with pytest.raises(RuntimeError):
        yp.message_warning(None, "Titel", "zwei")
    assert released == ["eins", "zwei"]


# ----------------------------------------------------------------------------
# HTTP-Status eines ytmusicapi-Fehlers
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("text, status", [
    ("Server returned HTTP 401: Unauthorized.", 401),
    ("Server returned HTTP 403: Forbidden.\nSign in to continue", 403),
    ("Server returned HTTP 4011: Unauthorized.", None),        # genau drei Ziffern
    ("Server returned HTTP 40: Unauthorized.", None),
    ("Server returned HTTP 401 Unauthorized.", None),          # der Doppelpunkt gehört zur festen Form
    ("Server returned HTTP 401", None),
    ("Fehler: Server returned HTTP 401: Unauthorized.", None),  # nur am Anfang: dahinter steht Text vom Server
    ("\nServer returned HTTP 401: Unauthorized.", None),
])
def test_http_status_is_read_from_the_fixed_prefix_only(yp, text, status):
    error = yp.YTMusicServerError(text)
    assert yp.ytm_http_status(error) == status
    assert yp.is_google_auth_rejection(error) is (status == 401)
    assert yp.ytm_http_status(RuntimeError(text)) is None


# ----------------------------------------------------------------------------
# Thumbnail-Cache: Budget und Dateiname
# ----------------------------------------------------------------------------
def test_thumbnail_limits_are_pinned(yp):
    assert yp.THUMB_PRUNE_TARGET == 0.8
    assert yp.THUMB_WINDOW_SECONDS == 600
    assert yp.THUMB_KINDS == ("track", "playlist", "album")
    assert yp.THUMB_WINDOW_MAX_BYTES == yp.THUMB_CACHE_MAX_BYTES == 200 * 1024 * 1024
    assert yp.THUMB_SESSION_MAX_BYTES == 1000 * 1024 * 1024


@posix_only
def test_dir_size_counts_regular_files_directly_in_the_folder(yp, tmp_path):
    folder = tmp_path / "thumbs"
    assert yp._dir_size(folder) == 0            # fehlender Ordner
    folder.mkdir()
    assert yp._dir_size(folder) == 0
    (folder / "a.jpg").write_bytes(b"x" * 10)
    (folder / "b.jpg").write_bytes(b"x" * 20)
    (folder / "unter").mkdir()
    (folder / "unter" / "c.jpg").write_bytes(b"x" * 400)
    big = tmp_path / "gross.bin"
    big.write_bytes(b"x" * 5000)
    (folder / "link.jpg").symlink_to(big)       # ein Symlink zählt nicht (und schon gar nicht sein Ziel)
    (folder / "ordner-link").symlink_to(folder / "unter")
    assert yp._dir_size(folder) == 30


def test_thumb_budget_prunes_only_above_the_limit_and_recounts_afterwards(yp, monkeypatch):
    sizes, pruned = [1000], []
    monkeypatch.setattr(yp, "THUMB_CACHE_MAX_BYTES", 1000)
    monkeypatch.setattr(yp, "_dir_size", lambda folder: sizes.append(sizes[0]) or sizes[0])
    monkeypatch.setattr(yp, "prune_thumb_cache", pruned.append)
    budget = yp._ThumbCacheBudget()
    assert budget.note_write(5) is False        # erster Aufruf zählt den Ordner: genau am Limit
    assert len(sizes) == 2 and pruned == []
    assert budget.note_write(1) is True         # 1001 > 1000
    assert pruned == [800] and len(sizes) == 2  # ... gekürzt wird auf 80 %, gezählt wurde nicht erneut
    sizes[0] = 100
    assert budget.note_write(7) is False        # nach der Bereinigung wird neu gezählt statt addiert
    assert len(sizes) == 3 and pruned == [800]
    assert budget.note_write(900) is False and budget.note_write(1) is True     # 100 + 900, dann 1001
    assert pruned == [800, 800] and len(sizes) == 3


def test_thumb_budget_survives_a_failing_prune_and_never_waits_for_a_running_one(yp, monkeypatch, caplog):
    calls = []

    def failing(limit):
        calls.append(limit)
        raise RuntimeError("Platte weg")

    monkeypatch.setattr(yp, "THUMB_CACHE_MAX_BYTES", 10)
    monkeypatch.setattr(yp, "_dir_size", lambda folder: 11)
    monkeypatch.setattr(yp, "prune_thumb_cache", failing)
    budget = yp._ThumbCacheBudget()
    with caplog.at_level(logging.WARNING, logger="yplayer"):
        assert budget.note_write(1) is True
        assert budget.note_write(1) is True     # die Sperre ist wieder frei
    assert calls == [8, 8]
    assert [r.getMessage() for r in caplog.records] == [
        "Bereinigung des Thumbnail-Caches fehlgeschlagen: RuntimeError: Platte weg"] * 2
    # Läuft gerade eine Bereinigung, wartet kein weiterer Lader darauf
    results = []
    assert budget._prune_lock.acquire(blocking=False)
    try:
        worker = threading.Thread(target=lambda: results.append(budget.note_write(1)), daemon=True)
        worker.start()
        worker.join(10)
        assert not worker.is_alive() and results == [False]
    finally:
        budget._prune_lock.release()
    assert calls == [8, 8]


def test_thumb_download_budget_boundaries(yp, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(yp.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(yp, "THUMB_WINDOW_MAX_BYTES", 100)
    monkeypatch.setattr(yp, "THUMB_SESSION_MAX_BYTES", 250)
    budget = yp._ThumbCacheBudget()
    budget.note_download(0)                     # vor der ersten Anfrage: kein Fehler, zählt nichts
    assert budget.allow_download() is True
    budget.note_download(99)
    assert budget.allow_download() is True      # 99 < 100
    budget.note_download(1)
    assert budget.allow_download() is False     # Fenster voll
    clock[0] = 1000.0 + 599.9
    assert budget.allow_download() is False
    clock[0] = 1000.0 + 600
    assert budget.allow_download() is True      # neues Fenster ab genau THUMB_WINDOW_SECONDS
    budget.note_download(99)
    assert budget.allow_download() is True
    clock[0] += 600
    assert budget.allow_download() is True      # Summe des Laufs: 199
    budget.note_download(50)
    assert budget.allow_download() is True      # 249 < 250
    budget.note_download(1)
    clock[0] += 6000
    assert budget.allow_download() is False     # 250: für diesen Programmlauf ist Schluss
    budget.reset()
    assert budget.allow_download() is True


def test_thumb_cache_file_name_is_kind_id_and_short_url_hash(yp, monkeypatch, tmp_path):
    monkeypatch.setattr(yp, "CACHE_THUMBS", tmp_path)
    url = "https://i.ytimg.com/vi/x/hq.jpg"
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
    assert yp.thumb_cache_path("track", VID, url) == tmp_path / f"track_{VID}_{digest[:12]}.jpg"
    assert yp.thumb_cache_path("album", VID, url) == tmp_path / f"album_{VID}_{digest[:12]}.jpg"
    assert yp.thumb_cache_path("unbekannt", VID, url) == tmp_path / f"track_{VID}_{digest[:12]}.jpg"
    # die geprüfte Adresse geht ein: eine unzulässige Adresse zählt wie "keine"
    empty = hashlib.sha256(b"").hexdigest()[:12]
    assert yp.thumb_cache_path("track", VID, "https://evil.example/x.jpg") == tmp_path / f"track_{VID}_{empty}.jpg"
    assert yp.thumb_cache_path("track", VID, "//i.ytimg.com/vi/x/hq.jpg") == tmp_path / f"track_{VID}_{digest[:12]}.jpg"


# ----------------------------------------------------------------------------
# Protokoll: Auszüge aus Ausnahmetexten
# ----------------------------------------------------------------------------
def test_exception_text_tables_are_pinned(yp):
    assert yp._LOG_IDENTIFIER_EXCEPTIONS == frozenset({
        "AttributeError", "TypeError", "NameError", "ImportError", "ModuleNotFoundError", "UnboundLocalError",
        "NotImplementedError"})
    assert yp._LOG_TRACEBACK_FIXED_LINES == (
        "Traceback (most recent call last):", "Stack (most recent call last):",
        "The above exception was the direct cause of the following exception:",
        "During handling of the above exception, another exception occurred:")


@pytest.mark.parametrize("text, expected", [
    ("von @ab gesendet", "von @ab gesendet"),                   # zu kurz für einen Kanalnamen
    ("von @abc gesendet", f"von @{M} gesendet"),
    ("von @" + "a" * 30 + " x", f"von @{M} x"),                 # 30 Zeichen: die ganze Kennung
    ("von @kanal.name-1 x", f"von @{M} x"),
    ("wort@abcd", "wort@abcd"), ("a.@abc b", "a.@abc b"), ("@@abc", "@@abc"),
])
def test_channel_handles_are_masked_from_three_characters(yp, text, expected):
    assert yp._log_exception_text("", text) == expected


@pytest.mark.parametrize("content, plain, with_identifiers", [
    ("", True, True), ("12", True, True), ("-12", True, True), ("+12", True, True), ("12.5", True, True),
    ("1" * 12, True, True), ("1" * 13, False, False), ("1.123456", True, True), ("1.1234567", False, False),
    ("12abc", False, False), ("1 2", False, False),
    ("~/x", True, True), ("~\\x", True, True), ("/etc", True, True), ("./x", True, True), ("../x", False, False),
    ("C:\\x", True, True), ("C:/x", True, True), ("C:x", False, False), ("a:", False, False), ("a:\\", True, True),
    ("x:y/", False, False), ("ab:/", False, False), ("a:X", False, False),
    ("ab", True, True), ("videoId", True, True), ("a.b.c.d.e.f", True, True), ("a.b.c.d.e.f.g", False, False),
    ("a" * 60, True, True), ("a" * 61, False, False), ("a.b c", False, False),
    ("NoneType", False, True), ("Foo.bar", False, True),
    ("mein titel", False, False), ("[…]", True, True), ("[geschwärzt] x", True, True), ("[IP] x", True, True),
])
def test_which_quoted_strings_stay_readable(yp, content, plain, with_identifiers):
    assert yp._log_quoted_is_safe(content, False) is plain
    assert yp._log_quoted_is_safe(content, True) is with_identifiers


@pytest.mark.parametrize("text, expected", [
    ("Titel 'a b' fehlt", f"Titel '{M}' fehlt"),
    ("it's 'a b' x", f"it's '{M}' x"),                          # Apostroph im Wort ist kein Anführungszeichen
    ("x'a b'y", "x'a b'y"), ("'a b'z", "'a b'z"),
    ("\\'a b' c 'd e'", f"\\'a b' c '{M}'"),
    ("\"a 'b\" c", f"\"{M}\" c"), ("'a\\'b c' d", f"'{M}' d"),
    ("'" + "a " * 150 + "'", f"'{M}'"),                         # 300 Zeichen Inhalt
    ("Typ 'NoneType'", f"Typ '{M}'"), ("Feld 'videoId' fehlt", "Feld 'videoId' fehlt"),
    ("kein zitat", "kein zitat"),
])
def test_quoted_content_is_masked(yp, text, expected):
    assert yp._mask_quoted(text) == expected


def test_type_names_in_quotes_stay_only_when_asked(yp):
    assert yp._mask_quoted("Typ 'NoneType'", identifiers=True) == "Typ 'NoneType'"
    assert yp._log_exception_text("TypeError", "Objekt 'NoneType' hat kein 'videoId'") == (
        "Objekt 'NoneType' hat kein 'videoId'")
    assert yp._log_exception_text("builtins.TypeError", "Objekt 'NoneType'") == "Objekt 'NoneType'"
    assert yp._log_exception_text("KeyError", "Objekt 'NoneType' hat kein 'videoId'") == (
        f"Objekt '{M}' hat kein 'videoId'")
    assert yp._log_exception_text("pkg.mod.KeyError", "Objekt 'NoneType'") == f"Objekt '{M}'"
    assert yp._log_exception_text("", "Objekt 'NoneType'") == f"Objekt '{M}'"


def test_overlong_quoted_content_is_masked_too(yp):
    text = yp.log_exc(ValueError("Fehler bei '" + "mein geheimer titel " * 20 + "' Ende"))
    assert "geheimer titel" not in text


@pytest.mark.parametrize("text, expected", [
    ("Fehler [youtube] abc: x {daten}", "Fehler [youtube] abc: x…"),
    ("Fehler [Errno 2] x [1, 2, 3]", "Fehler [Errno 2] x [1, 2, 3]"),
    ("[a] [" + "x" * 24 + "] rest [" + "x" * 25 + "] weg", "[a] [" + "x" * 24 + "] rest…"),
    ("x [a{b] y", "x…"), ("x ['a'] y", "x…"), ("x [a\nb] y", "x…"), ("x [a\"b] y", "x…"), ("x [a}b] y", "x…"),
    ("['a', 'b'] rest", ""), ("[] leer", ""), ("{", ""), ("[tag] {x", "[tag]…"),
    ("a [ b [tag] c", "a…"), ("a [ b", "a…"), ("ohne", "ohne"), ("", ""),
])
def test_excerpt_ends_before_the_first_embedded_structure(yp, text, expected):
    assert yp._log_excerpt(text) == expected


class _Err(Exception):
    pass


@pytest.mark.parametrize("text, expected", [
    ("HTTP Error 403: Forbidden", "_Err (HTTP 403)"), ("http 429 too many", "_Err (HTTP 429)"),
    ("HTTP: 503", "_Err (HTTP 503)"), ("HTTP error: 404", "_Err (HTTP 404)"),
    ("status http 999", "_Err (ohne Einordnung)"), ("http 099", "_Err (ohne Einordnung)"),
    ("http 600", "_Err (ohne Einordnung)"), ("HTTP Error 4031", "_Err (ohne Einordnung)"),
    ("Sign in to confirm your AGE", "_Err (Altersgrenze)"), ("HTTP Error 403: age", "_Err (Altersgrenze, HTTP 403)"),
    ("timed out, age", "_Err (Altersgrenze)"),                  # die erste passende Bezeichnung gilt
    ("irgendwas", "_Err (ohne Einordnung)"),
    ("x" * 1999 + "q", "_Err (Rand)"), ("x" * 2000 + "q", "_Err (ohne Einordnung)"),   # angesehen: 2000 Zeichen
])
def test_log_exc_type_names_only_type_label_and_status(yp, text, expected):
    patterns = [("Altersgrenze", ("age", "confirm your age")), ("Netz", ("timed out",)), ("Rand", ("q",))]
    assert yp.log_exc_type(_Err(text), patterns) == expected


@pytest.mark.parametrize("private, text, expected", [
    ("Mein Song", "x mein  song y", f"x {M} y"), ("Mein Song", "x MEIN+SONG y", f"x {M} y"),
    ("Mein Song", "x mein%20song y", f"x {M} y"), ("Mein Song", "x mein\\nsong y", f"x {M} y"),
    ("Mein Song", "x mein\\tsong y", f"x {M} y"), ("Mein Song", "x mein%0Asong y", f"x {M} y"),
    ("Mein Song", "x mein" + " " * 16 + "song y", f"x {M} y"),
    ("Mein Song", "x mein" + " " * 17 + "song y", "x mein" + " " * 17 + "song y"),
    ("äb", "x %C3%A4b y", f"x {M} y"), ("äb", "x \\xc3\\xa4b y", f"x {M} y"), ("äb", "x \\u00e4b y", f"x {M} y"),
    ("äb", "x \\\\u00e4b y", f"x {M} y"), ("ÄB", "x äb y", f"x {M} y"),
    ("😀x", "x \\U0001f600x y", f"x {M} y"), ("😀x", "x %F0%9F%98%80x y", f"x {M} y"),
    ("\uffffx", "a \\uffffx b", f"a {M} b"), ("\U00010000x", "a \\U00010000x b", f"a {M} b"),
    ("\U00010001x", "a \\U00010001x b", f"a {M} b"),
    ("a.b", "x a%2Eb y", f"x {M} y"), ("a.b", "x aXb y", "x aXb y"), ("a.b", "x a.b y", f"x {M} y"),
    ("a.b", "x a\\x2eb y", f"x {M} y"),
    ("ab cd", "x \\u0061b cd y", "x \\u0061b cd y"),            # ASCII-Zeichen haben keine \\u-Schreibweise
    ("\u0149x", "a \u0149x b", f"a {M} b"),                       # Großform besteht aus zwei Zeichen
    # angesehen werden 40 Wörter und je Wort 200 Zeichen
    (" ".join(f"w{i}" for i in range(45)), " ".join(f"w{i}" for i in range(45)), f"{M} w40 w41 w42 w43 w44"),
    ("z" * 205, "a " + "z" * 205 + " b", f"a {M}zzzzz b"),
])
def test_hidden_text_is_found_in_every_spelling(yp, private, text, expected):
    assert yp._log_hide_pattern(private).sub(M, text) == expected


def test_hidden_text_is_compared_in_normalised_form(yp):
    assert yp._log_hide_pattern(" ") is None and yp._log_hide_pattern("a") is None
    assert yp._log_hide_pattern(" a ") is None and yp._log_hide_pattern("ab") is not None
    # zerlegte und zusammengesetzte Schreibweise desselben Zeichens (é) - auf beiden Seiten
    assert yp.log_exc(ValueError("Suche nach caf\u00e9 xy fehlgeschlagen"), hide=("cafe\u0301 xy",)) == (
        f"ValueError: Suche nach {M} fehlgeschlagen")
    assert yp.log_exc(ValueError("Suche nach cafe\u0301 xy fehlgeschlagen"), hide=("caf\u00e9 xy",)) == (
        f"ValueError: Suche nach {M} fehlgeschlagen")
    assert yp.log_exc(ValueError("a\nb  c\td")) == "ValueError: a b c d"


def test_traceback_lines_are_prefixed_and_exception_texts_reduced(yp):
    traceback_text = "\n".join([
        "Traceback (most recent call last):",
        '  File "/x/y.py", line 3, in f',
        "    wert = daten['mein titel']",
        "KeyError: 'mein titel'",
        "Notiz eins 'a b'",
        "Notiz zwei",
        "Notiz drei",
        "Notiz vier",
        "Notiz fünf",
        "",
        "The above exception was the direct cause of the following exception:",
        "",
        "Traceback (most recent call last):",
        '  File "/x/z.py", line 9, in g',
        "RuntimeError: Titel 'a b' von @kanal_x",
        "123 keine Ausnahmezeile 'e f'",
        "pkg.mod.TypeError: 'NoneType' und 'x y'",
        "ValueError",
        "Stack (most recent call last):",
        "During handling of the above exception, another exception occurred:",
        "TypeError: 'NoneType' z",
        " eingerückte Folgezeile 'g h'",
        "KeyError: " + "w " * 150,
    ])
    assert yp._redact_traceback(traceback_text).split("\n") == [
        "  | Traceback (most recent call last):",
        '  |   File "/x/y.py", line 3, in f',
        "  |     wert = daten['mein titel']",              # Quelltext ist öffentlich und bleibt
        f"  | KeyError: '{M}'",
        f"  | Notiz eins '{M}'",
        "  | Notiz zwei",
        "  | Notiz drei",                                   # höchstens drei Folgezeilen je Ausnahme
        "  | ",
        "  | The above exception was the direct cause of the following exception:",
        "  | ",
        "  | Traceback (most recent call last):",
        '  |   File "/x/z.py", line 9, in g',
        f"  | RuntimeError: Titel '{M}' von @{M}",
        f"  | 123 keine Ausnahmezeile '{M}'",
        f"  | pkg.mod.TypeError: '{M}' und '{M}'",
        "  | ValueError",
        "  | Stack (most recent call last):",
        "  | During handling of the above exception, another exception occurred:",
        "  | TypeError: 'NoneType' z",
        f"  |  eingerückte Folgezeile '{M}'",
        "  | " + ("KeyError: " + "w " * 150)[:199] + "…",     # Folgezeile: als Ganzes auf 200 Zeichen gekürzt
    ]


def test_note_limit_counts_per_exception(yp):
    # Nach einer Ausnahmezeile zählt alles als Folgezeile - auch was wie eine weitere Ausnahme aussieht
    text = "KeyError: x\neins\nzwei\ndrei\nvier\nValueError: y\nA"
    assert yp._redact_traceback(text).split("\n") == ["  | " + line for line in ("KeyError: x", "eins", "zwei", "drei")]
    # Eine Leerzeile (oder feste Zeile) beendet den Text; die nächste Ausnahme zählt neu
    text = "KeyError: x\n1\n2\n3\n4\n\nValueError: y\nA\nB\nC\nD"
    assert yp._redact_traceback(text).split("\n") == [
        "  | " + line for line in ("KeyError: x", "1", "2", "3", "", "ValueError: y", "A", "B", "C")]
    first = "KeyError: " + "w " * 150
    assert yp._redact_traceback(first) == "  | KeyError: " + ("w " * 150)[:199] + "…"


def test_traceback_exception_lines_are_recognised_exactly(yp):
    # langer Ausnahmename: der Typ wird erkannt (Typnamen in Anführungszeichen bleiben bei TypeError & Co.)
    assert yp._redact_traceback("ModuleNotFoundError: Typ 'NoneType' fehlt") == (
        "  | ModuleNotFoundError: Typ 'NoneType' fehlt")
    name = "a." + "ab." * 30 + "TypeError"                      # 101 Zeichen: gerade noch ein Name
    assert yp._redact_traceback(f"{name}: Typ 'NoneType'") == f"  | {name}: Typ 'NoneType'"
    assert yp._redact_traceback(f"b{name}: Typ 'NoneType'") == f"  | b{name}: Typ '{M}'"
    # keine Ausnahmezeile ("Name: Text" oder nur "Name"): die ganze Zeile gilt als Text aus Daten
    assert yp._redact_traceback("Fehler bei 'a b'") == f"  | Fehler bei '{M}'"
    assert yp._redact_traceback("KeyError 'a b'") == f"  | KeyError '{M}'"
    assert yp._redact_traceback("KeyError:'a b'") == f"  | KeyError:'{M}'"
    assert yp._redact_traceback("KeyError") == "  | KeyError"
    # eine Zeile, die wie eine Rahmenzeile aussieht, beendet den Ausnahmetext NICHT: sie ist selbst
    # Ausnahmetext (aus Daten) und wird samt der eingerückten Zeile danach maskiert
    frame = '  File "<string von x>", line 1, in <module>'
    assert yp._redact_traceback(f"KeyError: x\n{frame}\n    a = 'b c'").split("\n") == [
        "  | KeyError: x", f'  |   File "{M}", line 1, in <module>', f"  |     a = '{M}'"]
    # unter einer Kopfzeile dagegen ist sie eine Rahmenzeile und bleibt, wie sie ist
    assert yp._redact_traceback(f"Traceback (most recent call last):\n{frame}\n    a = 'b c'\nKeyError: x").split("\n") == [
        "  | Traceback (most recent call last):", "  | " + frame, "  |     a = 'b c'", "  | KeyError: x"]


def test_failed_redaction_never_lets_the_raw_text_through(yp):
    def broken(text):
        raise RuntimeError(f"Regel kaputt bei {text}")

    assert yp.RedactingFilter._safe(broken, "SID=geheim") == f"{R} (Schwärzung fehlgeschlagen: RuntimeError)"
    assert yp.RedactingFilter._safe(str.upper, "ab") == "AB"


@pytest.mark.parametrize("name, expected", [
    ("MainThread", "MainThread"), ("ab " * 16, "ab " * 16),             # 48 Zeichen: unverändert
    ("ab " * 16 + "c", "ab " * 16), ("a\nb", "a\\nb"), ("a\x1b[31mb", "ab"), ("fäden", "fäden"),
    ("SID=abc123; HSID=def456; x=1 und noch viel mehr Text dahinter", f"SID={R}; HSID={R}; x=1 und noch viel mehr "),
    # in einer Cookie-Folge bleiben nur erkennbar harmlose Werte stehen (kurzes Wort, kleine Zahl)
    ("SID=abc123; HSID=def456; x=Geheim1 und noch viel mehr Text dahinter", f"SID={R}; HSID={R}; x={R} und noch viel"),
    ("x" * 47 + "é", "x" * 47 + "é"), ("x" * 48 + "é", "x" * 48),
    # kurze, druckbare ASCII-Namen vergibt das Programm selbst: bis 48 Zeichen bleiben sie unberührt
    ("token=abc123def456ghi789jkl " + "x" * 20, "token=abc123def456ghi789jkl " + "x" * 20),
    ("token=abc123def456ghi789jkl " + "x" * 21, f"token={R} " + "x" * 20),
])
def test_thread_name_is_cleaned_like_a_message(yp, name, expected):
    record = logging.LogRecord("yplayer", logging.WARNING, __file__, 1, "Meldung", None, None)
    record.threadName = name
    assert yp.RedactingFilter().filter(record) is True
    assert record.threadName == expected


def test_qt_message_keeps_type_names_and_is_cut_at_the_limit(yp, monkeypatch, caplog):
    from PyQt6.QtCore import QtMsgType

    monkeypatch.setitem(yp._log_state, "qt_count", 0)
    monkeypatch.setattr(sys, "stderr", None)
    caplog.set_level(logging.DEBUG, logger="yplayer")
    exact = ("ab " * 167)[:500]
    yp._qt_message_to_log(QtMsgType.QtWarningMsg, None, "Klasse 'QMediaPlayer' meldet 'mein titel'")
    yp._qt_message_to_log(QtMsgType.QtWarningMsg, None, exact)
    yp._qt_message_to_log(QtMsgType.QtWarningMsg, None, exact + "c")
    assert yp.QT_LOG_MESSAGE_MAX_LEN == 500
    assert [r.getMessage() for r in caplog.records if r.getMessage().startswith("Qt")] == [
        f"Qt [default]: Klasse 'QMediaPlayer' meldet '{M}'",
        "Qt [default]: " + exact,
        "Qt [default]: " + exact[:499] + "…",
    ]


# ----------------------------------------------------------------------------
# Protokoll: Schlüsselnamen und ihre Werte
# ----------------------------------------------------------------------------
def test_redaction_key_tables_are_pinned(yp):
    assert yp._LOG_HEADER_KEYS == frozenset({
        "authorization", "proxyauthorization", "cookie", "setcookie", "xgoogvisitorid", "xyoutubeidentitytoken",
        "xgoogpageid"})
    assert yp._LOG_STRONG_PARTS == (
        "token", "secret", "passwor", "passwd", "passphrase", "nonce", "signature", "apikey", "visitordata",
        "visitorid", "credential", "apisid", "logininfo", "privatekey", "sessionkey", "authkey", "authorization",
        "sapisidhash", "sessionid", "bearer", "datasyncid", "oauthcode", "cookievalue")
    assert yp._LOG_STRONG_KEYS == frozenset({"pwd", "pass", "pw", "jwt", "pot", "dsid"})
    assert yp._LOG_COOKIE_KEYS == frozenset({
        "ysc", "sig", "lsig", "visitorinfo1live", "visitorprivacymetadata", "pref", "socs", "consent", "nid", "aec"})
    assert yp._LOG_WEAK_KEYS == frozenset({
        "code", "key", "auth", "authcode", "otp", "pin", "challenge", "verifier", "codeverifier", "session",
        "continuation", "clicktrackingparams", "serializedshareentity", "s", "n", "xgoogauthuser"})
    assert yp._LOG_PII_KEYS == frozenset({
        "username", "globalname", "displayname", "nickname", "nick", "email", "mail", "phone", "accountname",
        "channelhandle", "handle", "firstname", "lastname", "fullname", "givenname", "familyname", "user",
        "discriminator"})
    assert yp._LOG_PII_QUOTED_KEYS == frozenset({
        "title", "name", "artist", "artists", "album", "author", "uploader", "channel", "description", "query", "q",
        "searchquery", "playlist", "text", "label", "subtitle", "byline", "owner"})
    assert yp._LOG_VALUE_CONNECTORS == ("is ", "was ", "ist ", "war ", "lautet ", "value ", "wert ")
    # freie Zuordnung (Wert ohne ":" oder "=" am Schlüssel): Füllwörter, Fenster, Folgezeilen
    assert yp._LOG_LOOSE_FILLERS == ("is", "was", "ist", "war", "lautet", "value", "wert", "str", "b")
    assert (yp._LOG_LOOSE_WINDOW, yp._LOG_CONTINUATION_LINES) == (32, 64)
    # Schwellen des Sprachmodells: unter -4 gilt ein Abschnitt als Zufallswert, hinter einem Schlüssel unter 4
    assert (yp._LOG_LM_OPAQUE_BELOW, yp._LOG_LM_KEYED_BELOW) == (-4, 4)
    assert yp._LOG_PLAIN_VALUES == frozenset({
        "none", "null", "true", "false", "nil", "undefined", "unknown", "unbekannt"})
    assert yp._LOG_URL_SECRET_SEGMENTS == frozenset({
        "sig", "lsig", "signature", "ip", "token", "key", "expire", "ei", "id", "pot"})


@pytest.mark.parametrize("name, tier", [
    ("a" * 64, None), ("token" + "a" * 59, "strong"), ("token" + "a" * 60, None),      # höchstens 64 Zeichen
    ("", None), ("_", None), ("-_", None), ("1", None), ("12", None), ("1a", None), ("a", None),
    ("X-Goog-Visitor-Id", "header"), ("__Secure-x", "cookie"), ("__HOST-x", "cookie"),
    ("xsid", "cookie"), ("sidcc", "cookie"), ("asidts", "cookie"), ("sidx", None), ("nid", "cookie"),
    ("code", "weak"), ("Code", "weak"), ("KEY", "weak"), ("pin", "weak"), ("api-key", "strong"),
    ("user_name", "pii"), ("q", "pii_quoted"), ("qq", None), ("title", "pii_quoted"), ("my_token_x", "strong"),
])
def test_key_names_are_classified(yp, name, tier):
    assert yp._log_key_tier(name) == tier


def test_key_tier_cache_is_bounded(yp, monkeypatch):
    cache = {}
    monkeypatch.setattr(yp, "_log_key_tiers", cache)
    assert yp._log_cached_key_tier("token") == "strong" and cache == {"token": "strong"}
    cache.update({f"k{i}": None for i in range(4095)})
    assert len(cache) == 4096
    assert yp._log_cached_key_tier("neu") is None
    assert len(cache) == 4097                       # 4096 Einträge: noch kein Anlass zu leeren
    assert yp._log_cached_key_tier("nochmal") is None
    assert cache == {"nochmal": None}               # darüber beginnt der Zwischenspeicher von vorn


@pytest.mark.parametrize("text, kwargs, expected", [
    ("abc def", {}, (3, False)), ("", {}, (0, False)),
    ("b'ab c' d", {}, (7, False)), ("B\"ab\" d", {}, (5, False)), ("b", {}, (1, False)),
    ("bx'a' c", {}, (2, False)), ("b'", {}, (2, True)), ("X'ab' c", {}, (1, False)), ("Xab Xc d", {}, (3, False)),
    ("ab[ cd ef", {}, (3, False)),
    ("'a\\'b' c", {}, (6, False)), ("\"a\\\\\" c", {}, (5, False)), ("'a'", {}, (3, False)),
    ("'a\nb' c", {}, (2, True)), ("'offen bis ende", {}, (15, True)), ("'offen\nzeile2", {}, (6, True)),
    ("'ab\\", {}, (4, True)),
    ('\\"a b\\" c', {}, (7, False)), ("\\'a b\\' c", {}, (7, False)), ('\\"offen c', {}, (9, True)),
    ('\\"a\\\\" b\\" c', {}, (6, False)),
    ("abc def\nx", {"to_line_end": True}, (7, True)), ("abc", {"to_line_end": True}, (3, True)),
    ("ab[Benutzer]cd ef", {}, (14, False)), ("ab[x]cd ef", {}, (4, False)), ("ab[IP] ef", {}, (6, False)),
    ("a,b", {}, (1, False)), ("a,b", {"cookie": True}, (3, False)), ("a&b;c", {"cookie": True}, (3, False)),
    ("x" * 1030, {}, (1024, False)),
    ("'" + "x" * 5000, {}, (5001, True)), ("'" + "x" * 4094 + "' y", {}, (4096, False)),
    ("'" + "x" * 4096 + "' y", {}, (4100, True)),             # das schließende Zeichen liegt hinter dem Suchfenster
])
def test_value_end(yp, text, kwargs, expected):
    kwargs = dict(kwargs)
    if kwargs.pop("cookie", False):
        kwargs["stops"] = yp._LOG_COOKIE_VALUE_END
    assert yp._log_value_end(text, 0, **kwargs) == expected


def test_value_end_counts_from_the_given_start(yp):
    assert yp._log_value_end("xx'ab' c", 2) == (6, False)
    assert yp._log_value_end("xxb'ab' c", 2) == (7, False)
    assert yp._log_value_end("xx abc\ndef", 3, to_line_end=True) == (6, True)
    assert yp._log_line_end("ab\ncd", 0) == 2 and yp._log_line_end("\nab", 0) == 0 and yp._log_line_end("ab", 1) == 2


@pytest.mark.parametrize("text, expected", [
    ("=x", (1, "eq")), (":x", (1, "eq")), (" = x", (3, "eq")), ("\t:\tx", (3, "eq")),
    ("        = x", (10, "eq")), ("         = x", (8, "ws")),       # höchstens 8 Leerzeichen vor dem Trenner
    ("=        x", (9, "eq")), ("=         x", (9, "eq")),          # ... und 8 dahinter
    ("' : x", (4, "eq")), ('": x', (3, "eq")), ('\\": x', (4, "eq")), ("\\': x", (4, "eq")),
    (" x", (1, "ws")), (" is x", (4, "ws")), (" was x", (5, "ws")), (" ist x", (5, "ws")), (" war x", (5, "ws")),
    (" lautet x", (8, "ws")), (" value x", (7, "ws")), (" wert x", (6, "ws")), (" isx", (1, "ws")),
    ("  is  x", (5, "ws")), (" com x", (1, "ws")),
    ("' x", None), ("' is x", None), ('\\" x', None), ("x", None), ("", None), ("-x", None),
    ("X: x", None), ("X= x", None), ("Xabc", None), ("=Xx", (1, "eq")), (" is was x", (4, "ws")),
])
def test_separator_after_a_key(yp, text, expected):
    assert yp._log_separator(text, 0) == expected


@pytest.mark.parametrize("value, expected", [
    ("abc", False), ("ab1", False), ("abc1", True), ("'ab1'", False), ("'abc1'", True), ('"a1b2"', True),
    ("1234", True), ("....", False), ("fehlgeschlagen", False), ("gefunden", False), ("expired", False),
    # Ohne Ziffer entscheidet ab 8 Zeichen (davon 4 Buchstaben) das Sprachmodell: Wertung unter 4 = Zufall
    ("wunzabst", False), ("kereiabwwq", False), ("abunxzwei", True),        # Wertung 5, 4 und 3
    ("abcdefgh", False), ("abcdefghijklmno", True), ("abcdefghijklmnop", True),
    ("xkqzwvjp", True), ("xkqzwvj", False),                                 # 8 Zeichen / 7 Zeichen
    ("aBcDeFgH", True), ("aBcDeFg", False), ("aBcDabcd", True), ("cagushjZ", True),
    ("abcdE_F_G_H", True), ("q-z-k-x-", True), ("q-z-k---", False),         # mindestens 4 Buchstaben
])
def test_value_after_a_bare_key_must_look_random(yp, value, expected):
    assert yp._log_looks_random(value) is expected


@pytest.mark.parametrize("word, score", [("wunzabst", 5), ("kereiabwwq", 4), ("abunxzwei", 3), ("abcdefgh", 4)])
def test_keyed_threshold_of_the_letter_model_is_exclusive(yp, word, score):
    """Die Grenzfälle oben liegen wirklich genau an der Schwelle _LOG_LM_KEYED_BELOW."""
    assert yp._log_naturalness(word) == score
    assert yp._log_looks_random(word) is (score < yp._LOG_LM_KEYED_BELOW)


@pytest.mark.parametrize("text, expected", [
    ("token=abc", (f"token={R}", False)), ("x token=abc", (f"x token={R}", False)),
    ("Authorization: Bearer abc def\nzeile", (f"Authorization: {R}\nzeile", False)),
    ("Authorization: Bearer abc def\nzeile2 x", (f"Authorization: {R}\nzeile2 x", False)),
    # Eine Folgezeile aus einem einzigen Wort, das wie ein Wert aussieht, gilt als umbrochener Wert
    ("Authorization: Bearer abc def\nzeile2", (f"Authorization: {R}", True)),
    ("Authorization: Bearer abc def\n  xkqzwvjpq\nEnde", (f"Authorization: {R}\nEnde", False)),
    ("Authorization: Bearer abc def\n zeilezwei", (f"Authorization: {R}\n zeilezwei", False)),
    ("token=abc1\nzeile2\nabc9\nText hier", (f"token={R}\nText hier", False)),
    ("Authorization: Bearer abc def", (f"Authorization: {R}", True)),
    ("Authorization: x\nCookie: y", (f"Authorization: {R}\nCookie: {R}", True)),
    ("Authorization=[abc] x", (f"Authorization={R}", True)),
    ("title=abc", ("title=abc", False)), ("'title': 'abc'", (f"'title': {M}", False)),
    ('"title": "Mein Lied" x', (f'"title": {M} x', False)), ("title: 'abc'", ("title: 'abc'", False)),
    ("xtitle': 'abc'", ("xtitle': 'abc'", False)), ("'q': 'suche'", (f"'q': {M}", False)),
    ('"name":"A B"', (f'"name":{M}', False)), ("'name' = 'A'", (f"'name' = {M}", False)),
    ("token={'a': 1}", ("token={'a': 1}", False)), ("token=[1]", ("token=[1]", False)),
    ("token=(1)", ("token=(1)", False)),
    ("user Max", ("user Max", False)), ("handle  Max Müller.", ("handle  Max Müller.", False)),
    ("username Max Mustermann, 42", (f"username {M}, 42", False)),
    ("username Max Mustermann: 42", (f"username {M}: 42", False)),
    ("nickname Max Mustermann (x", (f"nickname {M}(x", False)),
    ("username\tMax Mustermann;x", (f"username\t{M};x", False)),
    ("username " + "Max " * 30 + "Ende", (f"username {M}" + "Max " * 10 + "Ende", False)),   # höchstens 80 Zeichen
    ("username   ", ("username   ", False)),
    ("username=none", ("username=none", False)), ("username=None x", ("username=None x", False)),
    ("username=Max", (f"username={M}", False)), ("user=Max", (f"user={M}", False)),
    ("nickname=Max x", (f"nickname={M} x", False)), ("email=a b", (f"email={M} b", False)),
    ("code=none", ("code=none", False)), ("code=true", ("code=true", False)),
    ("'title': None", ("'title': None", False)), ("'title': 'unknown'", ("'title': 'unknown'", False)),
    ("code=403", ("code=403", False)), ("code=12345", ("code=12345", False)),
    ("code=123456", (f"code={R}", False)), ("code=abc", ("code=abc", False)), ("code=a1", (f"code={R}", False)),
    ("code='4/0AbCd'", (f"code={R}", False)), ("key=Space", ("key=Space", False)),
    ("pin=1234", ("pin=1234", False)), ("otp=12a", (f"otp={R}", False)),
    ("token ist abc1", (f"token ist {R}", False)), ("token ist kaputt", ("token ist kaputt", False)),
    ("token abc1 x", (f"token {R} x", False)), ("password is hunter2x", (f"password is {R}", False)),
    ("nonce war abc1.", (f"nonce war {R}", False)),
    ("secret=", ("secret=", False)), ("secret= ", ("secret= ", False)), ("secret=   x", (f"secret=   {R}", False)),
    ("token=[geschwärzt]", ("token=[geschwärzt]", False)), ("token=[…]", ("token=[…]", False)),
    ("SID=abc,def&x;y", (f"SID={R};y", False)), ("SAPISID=abc,def x", (f"SAPISID={R},def x", False)),
    ("token=abc,def", (f"token={R},def", False)), ("token=abc&x", (f"token={R}&x", False)),
    ("__Secure-3PSID=a(b)c; x", (f"__Secure-3PSID={R}; x", False)),
    ("token\n=abc", ("token\n=abc", False)), ("a token", ("a token", False)), ("token", ("token", False)),
    ("q=suche", ("q=suche", False)),
    ("token=Xabc", (f"token={R}", False)), ("username Max Xaver, 1", (f"username {M}, 1", False)),
    ("username Max Mustermann", (f"username {M}", False)), ("token=; x", ("token=; x", False)),
])
def test_values_behind_key_names(yp, text, expected):
    assert yp._redact_key_values(text) == expected


# ----------------------------------------------------------------------------
# Protokoll: Zufallswerte
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("1234", 1.0), ("YoutubeDL", 7 / 9), ("PyQt", 1.0), ("PyQt6", 1.0), ("Qt", 1.0), ("DBus", 1.0),
    ("PyObject", 1.0), ("ABC", 1.0), ("AB", 0.0), ("ABCD", 1.0), ("Ab", 0.0), ("Abc", 1.0), ("aB", 0.0),
])
def test_word_coverage(yp, text, expected):
    assert yp._log_word_coverage(text, sum(ch.isalpha() for ch in text)) == expected


@pytest.mark.parametrize("part, expected", [
    ("abc", True), ("ab", False), ("12", False), ("abcX", True), ("abX", False), ("abcXY", False),
    ("download", True), ("a1b2", False),
])
def test_natural_looking_parts(yp, part, expected):
    assert yp._log_is_natural(part) is expected


@pytest.mark.parametrize("atom, expected", [
    ("a1B2c3D4e5F", False), ("a1B2c3D4e5F6", True), ("__a1B2c3D4e5F--", False), ("_a1B2c3D4e5F6+", True),
    ("dQw4w9WgXcQ", False),
    ("0x7f3a2b1c9d8e", False), ("0x7f3a2b1c9d8eZZ", True),                  # nur eine ganze Speicheradresse
    ("cafebabedeadbe12", False), ("cafebabedead1234", True), ("cafebabedeadb123", False),
    ("cafebabedeadbeef", False), ("cafebabedeaX1234", False), ("cafebabedea1234", False),
    ("AB123456789cde", False), ("1a2b3c4d5e6f7", True), ("1a2b3c4d5e678", False), ("123456789012345678", False),
    ("abcdef" * 5 + "ab", True), ("abcdef" * 5 + "a", False), ("abcdef" * 5 + "abXX", False),
    ("zusammengesetztewortewieimdeutschen", False),
    ("wort_" + "z" * 32, False), ("wort_" + "z" * 31 + "1", True), ("x_" + "a1" * 15 + "a", True),
    # Ab 12 Zeichen mit Ziffer entscheidet das Sprachmodell (Wertung unter -4 = Zufallswert), nicht die Länge
    ("VerbindungFehlgeschlag42", False), ("VerbindungFehlgeschla42", False), ("QThreadPoolThread", False),
    ("abcd1E2F3G4H", True), ("abc1E2F3G4H5", True), ("hJ8kLmN0pQrStUvW", True),
    ("abc123xyz789", True), ("abc123xyz78", False),                         # 11 Zeichen: nie (Video-ID)
    ("2Jq7ungwqung", False), ("wqabceinpX7ein", False), ("verdenZkZk2abc", True),    # Wertung -3, -4 und -5
    ("aBcDeFgHiJkLmNoP", True), ("aBcDeFgHiJkLmNo", False),
    ("a_b_c_d_e_f_g_h_i", False), ("A_B_C_D_E_F_G_H_I", False),
])
def test_what_counts_as_an_opaque_value(yp, atom, expected):
    assert yp._log_is_opaque(atom) is expected


@pytest.mark.parametrize("atom, score", [("2Jq7ungwqung", -3), ("wqabceinpX7ein", -4), ("verdenZkZk2abc", -5)])
def test_opaque_threshold_of_the_letter_model_is_exclusive(yp, atom, score):
    assert yp._log_naturalness(atom) == score
    assert yp._log_is_opaque(atom) is (score < yp._LOG_LM_OPAQUE_BELOW)


@pytest.mark.parametrize("text, expected", [
    ("a1B2c3D4e5F", "a1B2c3D4e5F"), ("x a1B2c3D4e5F6g7H8 y", f"x {R} y"), ("wert+a1B2c3D4e5F6g7H8", R),
    # Base64 mit "/": zusammen beurteilt, solange es kein Pfad ist
    ("aB3dE6gH9k/L2mN5pQ8rS", R), ("x aB3dE6gH9k/L2mN5pQ8rS", f"x {R}"), ("~ aB3dE6gH9k/L2mN5pQ8rS", f"~ {R}"),
    ("~aB3dE6gH9k/L2mN5pQ8rS", "~aB3dE6gH9k/L2mN5pQ8rS"), ("\\aB3dE6gH9k/L2mN5pQ8rS", "\\aB3dE6gH9k/L2mN5pQ8rS"),
    ("/aB3dE6gH9k/L2mN5pQ8rS", "/aB3dE6gH9k/L2mN5pQ8rS"), ("x.aB3dE6gH9k/L2mN5pQ8rS", "x.aB3dE6gH9k/L2mN5pQ8rS"),
    ("x.y.aB3dE6gH9k/L2mN5pQ8rS", "x.y.aB3dE6gH9k/L2mN5pQ8rS"),
    ("aB3dE6gH9k//L2mN5pQ8rS", "aB3dE6gH9k//L2mN5pQ8rS"),
    ("aB3dE6gH9k/L2mN5pQ8rS/download", "aB3dE6gH9k/L2mN5pQ8rS/download"),
    ("aB3dE6gH9k/L2mN5pQ8rS.wort", f"{R}.wort"),
    ("aB3dE/L2mN5", "aB3dE/L2mN5"), ("aB3dE6/L2mN5", "aB3dE6/L2mN5"), ("aB3dE6/L2mN5p", R),     # ab 12 Zeichen
    ("ab3de6gh9k/l2mn5pq8rs", "ab3de6gh9k/l2mn5pq8rs"), ("AB3DE6GH9K/L2MN5PQ8RS", "AB3DE6GH9K/L2MN5PQ8RS"),
    ("aBcdEfgHik/LmmNopQrrS", "aBcdEfgHik/LmmNopQrrS"), ("Ver3bindung/Feh4lschlag", "Ver3bindung/Feh4lschlag"),
    ("aB3dE6/gH9kL2/mN5pQ8", R), ("aB3d/E6gH/9kL2/mN5p", "aB3d/E6gH/9kL2/mN5p"),                 # höchstens 3 Teile
    ("aB3dE6/gH9kL2/mN5pQ8/rS1tU4", R),                                                           # ... oder ab 24 Zeichen
    ("pfad/a1B2c3D4e5F6g7H8/datei.txt", f"pfad/{R}/datei.txt"), ("a1B2c3D4e5F6g7H8/x9Y8z7W6v5U4t3S2", R),
    ("modul.a1B2c3D4e5F6g7H8.py", f"modul.{R}.py"),
    # "<zufall>.GaBcDe.<zufall>": kurze, nicht wortartige Nachbarn gehören dazu
    ("a1B2c3D4e5F6g7H8.GaBcDe.x9Y8z7W6v5U4t3S2", R), ("a1B2c3D4e5F6g7H8.GaBcDe", R),
    ("GaBcDe.a1B2c3D4e5F6g7H8", R), ("a1B2c3D4e5F6g7H8.GaBc", R), ("a1B2c3D4e5F6g7H8.GaB", f"{R}.GaB"),
    ("a1B2c3D4e5F6g7H8.Gab.x", f"{R}.Gab.x"), ("a1B2c3D4e5F6g7H8.1234", f"{R}.1234"),
    ("a1B2c3D4e5F6g7H8.download.GaBcDe", f"{R}.download.GaBcDe"),
    ("a1B2c3D4e5F6g7H8.GaBcDe.QrStUv", f"{R}.QrStUv"),         # nur der direkte Nachbar
    ("GaBcDe/a1B2c3D4e5F6g7H8.QrStUv", R),
    ("1234567890aB", "1234567890aB"),                           # ohne "/" gilt allein die Regel für Einzelwerte
    ("abcdXY1Z/abcdXY1Z", "abcdXY1Z/abcdXY1Z"), ("abcdX1Y2Z3W/abcdX1Y2Z3W", "abcdX1Y2Z3W/abcdX1Y2Z3W"),
    # ab 12 Zeichen beurteilt das Sprachmodell jeden Abschnitt für sich
    ("abcdX1Y2Z3W/2abcdX1Y2Z3W", f"abcdX1Y2Z3W/{R}"), ("abcdX1Y2Z3/2abcdX1Y2Z3W", f"abcdX1Y2Z3/{R}"),
])
def test_opaque_runs(yp, text, expected):
    assert yp._LOG_OPAQUE_RUN_RE.sub(yp._redact_opaque_run, text) == expected


# ----------------------------------------------------------------------------
# Protokoll: Adressen, Kennungen, Pfade
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("https://a.example/x?y=1", "https://a.example/x?…"), ("https://a.example/x#frag", "https://a.example/x?…"),
    ("https://a.example?x=1", "https://a.example?…"),
    ("siehe https://a.example/x.", "siehe https://a.example/x."), ("(https://a.example/x)", "(https://a.example/x)"),
    ("https://a.example/x]}!", "https://a.example/x]}!"), ("https://u:p@a.example/x", "https://a.example/x"),
    ("https://rr1.googlevideo.com/videoplayback/sig/abc", "https://rr1.googlevideo.com/…"),
    ("https://googlevideo.com", "https://googlevideo.com"), ("https://GoogleVideo.com:443/x", "https://GoogleVideo.com:443/…"),
    ("https://xgooglevideo.com/a/b/c", "https://xgooglevideo.com/a/b/c"),
    ("https://a.example/a/b/c", "https://a.example/a/b/c"),
    ("https://a.example/sig/abc/ip/1.2.3.4/x", "https://a.example/sig/…/ip/…/x"),
    ("https://a.example/SIG/abc/x", "https://a.example/SIG/…/x"), ("https://a.example/x/sig/", "https://a.example/x/sig/"),
    ("https://a.example/x/y/key", "https://a.example/x/y/key"),
    ("https://a.example/id/abc", "https://a.example/id/abc"),              # erst ab drei Pfadabschnitten
    ("https://a.example/x/id/abc/token/def", "https://a.example/x/id/…/token/…"),
    ("https://a.example/a/b/ei/x/expire/y/lsig/z/signature/q/pot/w",
     "https://a.example/a/b/ei/…/expire/…/lsig/…/signature/…/pot/…"),
    ("ftp://a.example/pfad/sig/wert", "ftp://a.example/pfad/sig/…"),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=x", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
    ("https://www.youtube.com/watch?list=x&v=dQw4w9WgXcQ#t=1", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQx", "https://www.youtube.com/watch?…"),
    ("https://www.youtube.com/watch?xv=dQw4w9WgXcQ", "https://www.youtube.com/watch?…"),
    ("https://youtu.be/dQw4w9WgXcQ?v=dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ?v=dQw4w9WgXcQ"),
    ("https://evil.example/watch?v=dQw4w9WgXcQ", "https://evil.example/watch?…"),
    ("https://music.youtube.com:443/watch?v=dQw4w9WgXcQ", "https://music.youtube.com:443/watch?v=dQw4w9WgXcQ"),
    ("https://[::1]:8080/x?y", "https://[::1]:8080/x?…"),
    ("x://a", "x://a"), ("ab://c/d?e", "ab://c/d?…"),
    ("a" * 16 + "://x/y?z", "a" * 16 + "://x/y?…"), ("a" * 17 + "://x/y?z", "a" * 17 + "://x/y?z"),
    ("xhttps://a/b?c", "xhttps://a/b?…"), ("https://a.example/x?y=X", "https://a.example/x?…"),
    ("https://a.example/" + "p" * 300 + "?q=1", "https://a.example/" + "p" * 300 + "?…"),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQx&a=1", "https://www.youtube.com/watch?…"),
    ("https://a.example/" + "p" * 300 + "/sig/abc/x", "https://a.example/" + "p" * 300 + "/sig/…/x"),
])
def test_urls_are_reduced_to_scheme_host_and_path(yp, text, expected):
    assert yp._redact_core(text)[0] == expected


@pytest.mark.parametrize("text, expected", [
    ("/v1/browse?alt=json&key=abc", "/v1/browse?…"), ("/watch?v=dQw4w9WgXcQ", "/watch?v=dQw4w9WgXcQ"),
    ("/watch?v=dQw4w9WgXcQ).", "/watch?v=dQw4w9WgXcQ)."),
    # Mehr als zwei Satzzeichen oder weitere Parameter: übrig bleibt allein die Video-ID
    ("/watch?v=dQw4w9WgXcQ).,", "/watch?v=dQw4w9WgXcQ"), ("/watch?v=dQw4w9WgXcQ&t=1).,", "/watch?v=dQw4w9WgXcQ"),
    ("/watch?list=abc).,", "/watch?…"),
    ("/watch?v=dQw4w9WgXcQx", "/watch?…"), ("/x?" + "k" * 64 + "=1", "/x?…"),
    ("/x?" + "k" * 65 + "=1", "/x?" + "k" * 65 + "=1"), ("/x?k= y", "/x?… y"), ("/x?k=", "/x?…"),
    ("was? nein", "was? nein"),
    ("ftp u:p@host x", f"ftp {R}@host x"), ("u:p@ x", "u:p@ x"), ("a.b:pw@[::1]", f"{R}@[::1]"),
    ("x u:" + "p" * 128 + "@h", f"x {R}@h"),
    ("mail a@b.de x", "mail [E-Mail] x"), ("a@b", "a@b"), ("x.a@b.de", "[E-Mail]"),
    ("Bearer abc123", f"Bearer {R}"), ("bearer\tabc", f"bearer {R}"), ("Bearer  abc, x", f"Bearer {R}, x"),
    ("Basic abc;x", f"Basic {R};x"), ("SAPISIDHASH 1_abc", f"SAPISIDHASH {R}"),
    ("SAPISID1PHASH 1_abc", f"SAPISID1PHASH {R}"), ("SAPISID3PHASH 1_abc", f"SAPISID3PHASH {R}"),
    ("Bearer" + " " * 8 + "abc", f"Bearer {R}"), ("Bearer" + " " * 9 + "abc", "Bearer" + " " * 9 + "abc"),
    ("xBearer abc", "xBearer abc"), ("Bearer [x] y", "Bearer [x] y"),
    # Cookie-Folge ohne bekannte Namen: geschwärzt wird jeder Wert, der kein kurzes Kleinbuchstaben-Wort
    # (bis 8 Zeichen) und keine kleine Zahl (bis 5 Ziffern) ist - "ext=webm; tries=3" ist eine Diagnosezeile
    ("a=1; b=2", "a=1; b=2"), ("a=1; b=2; c; d=4", "a=1; b=2; c; d=4"), ("x a=1;b=2 y", "x a=1;b=2 y"),
    ("a=abcdefgh; b=12345", "a=abcdefgh; b=12345"), ("a=abcdefghi; b=123456", f"a={R}; b={R}"),
    ("a=Ab; b=a1", f"a={R}; b={R}"), ("a=Geheim; b=2; c; d=X4", f"a={R}; b=2; c; d={R}"),
    ("x a=A1;b=B2 y", f"x a={R};b={R} y"), ("a=; b=2", "a=; b=2"),
    ("a=1; b", "a=1; b"), ("a=[geschwärzt]; b=2", f"a={R}; b=2"), ("a=[geschwärzt]; b=B2", f"a={R}; b={R}"),
    # Die Video-ID bleibt nur hinter einem Namen stehen, der sie ankündigt
    ("id=dQw4w9WgXcQ; ext=webm", "id=dQw4w9WgXcQ; ext=webm"), ("x=dQw4w9WgXcQ; ext=webm", f"x={R}; ext=webm"),
    ("video_id=dQw4w9WgXcQ; v=dQw4w9WgXcQ; vid=dQw4w9WgXcQ; Video-ID=dQw4w9WgXc",
     f"video_id=dQw4w9WgXcQ; v=dQw4w9WgXcQ; vid=dQw4w9WgXcQ; Video-ID={R}"),
    ("123e4567-e89b-12d3-a456-426614174000", R), ("123E4567-E89B-12D3-A456-426614174000", R),
    ("12345678901234567", "[ID]"), ("1234567890123456", "1234567890123456"),
    ("12345678901234567890", "[ID]"), ("123456789012345678901", "123456789012345678901"),
    ("x12345678901234567", "x12345678901234567"),
    ("0x7f3a2b1c9d8e0f11", "0x7f3a2b1c9d8e0f11"), ("0X7F3A2B1C9D8E0F11", "0X7F3A2B1C9D8E0F11"),
    ("/home/erika/x", "/home/[Benutzer]/x"), ("/Users/erika/x", "/Users/[Benutzer]/x"),
    ("/home/[Benutzer]/x", "/home/[Benutzer]/x"), ("x/home/erika", "x/home/erika"),
    ("/home/erika:x", "/home/[Benutzer]:x"),
    ("C:\\Users\\Erika\\x", "C:\\Users\\[Benutzer]\\x"), ("c:/users/erika/x", "c:/users/[Benutzer]/x"),
    ("C:\\\\Users\\\\Erika\\\\x", "C:\\\\Users\\\\[Benutzer]\\\\x"), ("xC:\\Users\\Erika", "xC:\\Users\\Erika"),
    ("C:\\Users\\[Benutzer]\\x", "C:\\Users\\[Benutzer]\\x"),
    ("D:\\Users\\Erika Muster\\x", "D:\\Users\\[Benutzer]\\x"),
])
def test_core_rules_at_their_boundaries(yp, text, expected):
    assert yp._redact_core(text)[0] == expected


@pytest.mark.parametrize("text, expected", [
    ("10.1.2.3", "[IP]"), ("255.255.255.255", "[IP]"), ("256.1.1.1", "256.1.1.1"),
    ("127.0.0.1", "127.0.0.1"), ("0.0.0.0", "0.0.0.0"), ("1.2.3.4.5", "1.2.3.4.5"),
    ("x1.2.3.4", "x1.2.3.4"), ("1.2.3.4x", "1.2.3.4x"), ("1.2.3.4.", "[IP]."), ("1.2.3.4.x", "[IP].x"),
    ("Version 6.8.1.0", "Version 6.8.1.0"), ("version: 6.8.1.0", "version: 6.8.1.0"), ("Qt 6.8.1.0", "Qt 6.8.1.0"),
    ("Kernel 6.8.1.0", "Kernel 6.8.1.0"), ("Windows 10.0.1.2", "Windows 10.0.1.2"), ("ver. 1.2.3.4", "ver. 1.2.3.4"),
    ("yt-dlp 2024.1.2.3", "yt-dlp 2024.1.2.3"), ("pyqt6 6.8.1.0", "pyqt6 6.8.1.0"),
    ("Version : 1.2.3.4", "Version : 1.2.3.4"), ("Version:   1.2.3.4", "Version:   [IP]"),
    ("Version x 1.2.3.4", "Version x [IP]"), ("Version von heute 1.2.3.4", "Version von heute [IP]"),
    ("ytmusicapi" + " = 1.2.3.4", "ytmusicapi = 1.2.3.4"),             # 16 Zeichen davor werden angesehen
    ("12:34", "12:34"), ("::", "::"), ("::1", "::1"), ("23:59:59", "23:59:59"), ("std::string", "std::string"),
    ("2001:db8::1", "[IP]"), ("2001:0db8:0000:0000:0000:0000:0000:0001", "[IP]"), ("fe80::1 x", "[IP] x"),
    ("::ffff", "[IP]"), ("a::", "[IP]"), ("1::2:3", "[IP]"), ("1:2:3:4:5:6:7:8", "[IP]"),
    ("1:2:3:4:5:6:7:8:9", "1:2:3:4:5:6:7:8:9"), ("x2001:db8::1", "x2001:db8::1"),
    ("dead::beef::1", "dead::beef::1"),
    ("aa:bb:cc:dd:ee:ff", "[IP]"), ("aa:bb:cc:dd:ee:fff", "aa:bb:cc:dd:ee:fff"),
    ("aa:bb:cc:dd:ee", "aa:bb:cc:dd:ee"), ("a:b:c:d:e:f", "a:b:c:d:e:f"),
])
def test_network_addresses(yp, text, expected):
    assert yp._redact_core(text)[0] == expected


@pytest.mark.parametrize("text, expected", [
    ("ytsearch5:mein lied", (f"ytsearch5:{M}", True)), ("ytsearch:mein lied\nzeile", (f"ytsearch:{M}\nzeile", False)),
    ("ytsearchdate:abc\nx", (f"ytsearchdate:{M}\nx", False)), ("ytsearchall:abc x", (f"ytsearchall:{M}", True)),
    ("scsearch10:abc", (f"scsearch10:{M}", True)), ("YTSEARCH5:abc", (f"YTSEARCH5:{M}", True)),
    ("bilisearch:abc", (f"bilisearch:{M}", True)), ("nicosearch:abc", (f"nicosearch:{M}", True)),
    ("gvsearch1:a", (f"gvsearch1:{M}", True)), ("yvsearch:a", (f"yvsearch:{M}", True)),
    ("ytmsearch:a", (f"ytmsearch:{M}", True)), ("vor ytsearch3:abc", (f"vor ytsearch3:{M}", True)),
    ("ytsearch5://abc", ("ytsearch5://abc", False)), ("ytsearch12345:abc", ("ytsearch12345:abc", False)),
    # unbekannte Extraktoren nur mit Anzahl oder "all"
    ("foosearch5:abc", (f"foosearch5:{M}", True)), ("foosearch:abc", ("foosearch:abc", False)),
    ("foosearchall:abc", (f"foosearchall:{M}", True)), ("foosearchdate5:abc", (f"foosearchdate5:{M}", True)),
    ("asearch5:abc", ("asearch5:abc", False)), ("abcdefghijklsearch5:abc", (f"abcdefghijklsearch5:{M}", True)),
    # Ein Präfix, das selbst wie ein Zufallswert aussieht, wird zusätzlich geschwärzt (Sprachmodell) ...
    ("a" * 12 + "search5:abc", (f"{R}:{M}", True)),
    # ... und mit mehr als 12 Buchstaben vor "search" ist es kein Suchpräfix mehr: die Anfrage bleibt
    ("a" * 13 + "search5:abc", (f"{R}:abc", False)),
    ("abcdefghijklmsearch5:abc", ("abcdefghijklmsearch5:abc", False)),
    ("ytsearch5:", ("ytsearch5:", False)), ("ytsearch5:  \nx", ("ytsearch5:  \nx", False)),
    ("ytsearch5: […]", ("ytsearch5: […]", False)),
    ("ytsearch5:a\nytsearch:b\nc", (f"ytsearch5:{M}\nytsearch:{M}\nc", False)),
])
def test_search_query_behind_a_ytdlp_prefix(yp, text, expected):
    assert yp._redact_core(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("a%20b", "a%20b"), ("kein prozent", "kein prozent"), ("%", "%"), ("100% sicher", "100% sicher"),
    ("a%2Fb", "a%2Fb"), ("%zz", "%zz"),
    # Die dekodierte Form zählt nur, wenn sie MEHR offenlegt als die kodierte: hinter "SAPISID" und "token"
    # schwärzt die freie Zuordnung den Wert schon in der kodierten Form (siehe Test darunter)
    ("SAPISID%3Dabc123def456ghi", "SAPISID%3Dabc123def456ghi"),
    ("x SAPISID%253Dabc123def456ghi y", "x SAPISID%253Dabc123def456ghi y"),
    ("x SAPISID%25253Dabc y", "x SAPISID%25253Dabc y"),
    ("token%3Dabc x%41", "token%3Dabc x%41"), ("vor user%40example.com nach", "vor [E-Mail] nach"),
    ("Cookie%3A%20abc", f"Cookie: {R}"), ("a%3D1%3B%20b%3DGeheim12", f"a=1; b={R}"),
    ("x a%253D1%253B%2520b%253DGeheim12 y", f"x a=1; b={R} y"),        # auch doppelt kodiert
    ("x a%25253D1%25253B%252520b%25253DGeheim12 y", "x a%25253D1%25253B%252520b%25253DGeheim12 y"),   # dreifach nicht
    ("x%3D" + "y" * 1030, "x%3D" + "y" * 1030),                         # überlange Wörter sieht niemand an
    ("Cookie%3A" + "ab." * 338 + "a", f"Cookie:{R}"),                   # genau 1024 Zeichen
    ("Cookie%3A" + "ab." * 338 + "ab", "Cookie%3A" + "ab." * 338 + "ab"),
])
def test_percent_encoded_words_are_checked_decoded(yp, text, expected):
    assert yp._redact_percent_encoded(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("SAPISID%3Dabc123def456ghi", f"SAPISID%{R}"), ("x SAPISID%253Dabc123def456ghi y", f"x SAPISID%{R} y"),
    ("x SAPISID%25253Dabc y", f"x SAPISID%{R} y"), ("token%3Dabc x%41", f"token%{R} x%41"),
    ("token%3D" + "ab." * 338 + "ab", f"token%{R}"), ("x key%3DaB3dE6gH9kL2 y", f"x key%{R} y"),
    ("wert%3Dabc", "wert%3Dabc"),
])
def test_percent_encoded_value_behind_a_secret_name_never_survives(yp, text, expected):
    """Ende-zu-Ende: was _redact_percent_encoded stehen lässt, schwärzt die freie Zuordnung."""
    assert yp.redact_log_text(text) == expected


@pytest.mark.parametrize("text, limit, expected", [
    ("abc def", 7, ("abc def", False)), ("abc def", 6, ("abc", True)), ("abc def", 4, ("abc", True)),
    ("abc def", 3, ("abc", True)), ("abcdef", 3, ("[geschwärzt]", True)), ("ab cd ef", 5, ("ab cd", True)),
    (" abc", 2, ("", True)), ("a\tbcd", 3, ("a", True)), ("abc  def", 5, ("abc ", True)),
    ("abc d e", 4, ("abc", True)),
])
def test_precut_never_splits_a_word(yp, text, limit, expected):
    assert yp._log_precut(text, limit) == expected


@pytest.mark.parametrize("text, sizes", [
    ("x " * 2048, [4096]), ("x " * 2048 + "y", [4096, 1]),
    ("a" * 1000 + " " + "b" * 1000 + " " + "c" * 46 + "\n" + ("d" * 1000 + " ") * 3, [2049, 3003]),
    ("a " * 1023 + "z\n" + "b " * 1500, [4096, 952]),                  # Zeilenende vor der Hälfte zählt nicht
    ("a " * 1000 + "\n" + "b " * 1600, [4095, 1106]),
    ("a=1; " * 1000, [4095, 905]),                                      # nicht hinter einem Trennzeichen
    (("k" * 1000 + "; ") * 5, [4008, 1002]),                            # ... außer es gibt keine andere Stelle
    (("k" * 999 + ", ") * 5, [4004, 1001]),
    (("k" * 1000 + "=") * 5, [4096, 909]), (("k" * 1023 + " ") * 5, [4096, 1024]),
    ("a b" + ("k" * 1000 + ";") * 4 + "k" * 500, [4096, 411]),          # Leerraum im ersten Viertel zählt nicht
    ("k" * 5000, [4096, 904]), ("ab " + "k" * 5000, [4096, 907]),
    ("k" * 900 + " " + "k" * 4000, [4096, 805]), ("k" * 1024 + " " + "k" * 4000, [4096, 929]),
    ("k" * 1025 + " " + "k" * 4000, [1026, 4000]),
    (("w" * 1000 + " ") * 3 + "w" * 1000 + "; " + "w" * 1000, [3003, 2002]),   # lieber früher als hinter ";"
])
def test_chunks_prefer_line_ends_then_plain_whitespace(yp, text, sizes):
    chunks = list(yp._log_chunks(text))
    assert [len(chunk) for chunk in chunks] == sizes and "".join(chunks) == text


def test_every_unprintable_character_becomes_visible(yp):
    raw = "a\x00b\xffc\u0100d\uffffe\U00010000f\ng\th\rj\x7fk\u2028l é\x80\U000e0001\u0378\U0001fffe"
    assert yp._log_escape(raw, True) == (
        "a\\x00bÿcĀd\\uffffe𐀀f\ng\\th\\rj\\x7fk\\u2028l é\\x80\\U000e0001\\u0378\\U0001fffe")
    assert yp._log_escape("a\nb", False) == "a\\nb" and yp._log_escape("abc", True) == "abc"
    assert yp._log_escape("\xff\u0100", False) == "ÿĀ"


@pytest.mark.parametrize("text, expected", [
    ("", ""), (5, "5"), (None, "None"),
    ("a\x1b[31mb\x9b1mc", "abc"), ("a\x1b]0;titel\x07b\x9d x\x9cc\x1b]x\x1b\\d", "abcd"),
    ("a\x1b(Bb\x1b=c\x1bMd", "abcd"), ("a\x1b]" + "t" * 512 + "\x07b", "ab"),
    ("to\u00adk\u061cen\u180e=\u200ba\u200fb\u202ac\u2060d\ufeffe\ufff9f\u202eg\u206fh\ufffbi", f"token={R}"),
    ("x " + "k" * 1024 + " y", "x " + "k" * 1024 + " y"), ("x " + "k" * 1025 + " y", f"x {R} y"),
    ("k" * 1024, "k" * 1024),
])
def test_whole_text_cleanup(yp, text, expected):
    assert yp.redact_log_text(text) == expected


def test_limit_includes_the_truncation_marker(yp):
    assert yp._redact_log_text("abc def ghi", limit=5) == " … [gekürzt]"
    assert yp._redact_log_text("abc def ghi", limit=20) == "abc def ghi"
    assert yp._redact_log_text("abc def", limit=13) == "abc def"
    # Erst das Sichtbarmachen verlängert den Text über das Limit
    assert yp._redact_log_text("aä " * 3 + "\x00" * 20, limit=20) == "aä aä aä … [gekürzt]"
    assert yp._redact_log_text("a\nb", keep_newlines=False) == "a\\nb" and yp._redact_log_text("a\nb") == "a\nb"


def test_value_redacted_to_the_line_end_stays_redacted_across_chunks(yp):
    # Die Kopfzeile ist länger als ein Abschnitt: der Rest derselben Zeile darf nicht wieder auftauchen
    text = "Authorization: " + ("x" * 1000 + " ") * 5 + "ENDE\nzweite zeile ok"
    assert len(text) > yp.LOG_CHUNK_LEN
    assert yp.redact_log_text(text) == f"Authorization: {R}\nzweite zeile ok"
    # ... endet die Zeile genau mit dem Abschnitt, beginnt danach eine neue
    text = "Authorization: " + ("x" * 1000 + " ") * 3 + "x" * 1000 + "\n" + "neue zeile bleibt"
    assert yp.redact_log_text(text) == f"Authorization: {R}\nneue zeile bleibt"
    # ... beginnt der Folgeabschnitt mit dem Zeilenende, bleibt alles dahinter erhalten
    text = "Authorization:  " + ("x" * 1019 + " ") * 4 + "\nzweite zeile"
    assert [len(chunk) for chunk in yp._log_chunks(text)] == [4096, 13]
    assert yp.redact_log_text(text) == f"Authorization:  {R}\nzweite zeile"
    # ... und eine dritte Zeile ohne Zeilenende im Folgeabschnitt entfällt ganz
    text = "ytsearch5:" + "wort " * 1000
    assert yp.redact_log_text(text) == f"ytsearch5:{M}"


@pytest.mark.parametrize("char", [
    "\u00ad", "\u061c", "\u180e", "\u200b", "\u200d", "\u200e", "\u200f", "\u202a", "\u202e", "\u2060", "\u2066",
    "\u206f", "\ufeff", "\ufff9", "\ufffb",
])
def test_invisible_characters_cannot_split_a_key_name(yp, char):
    assert yp.redact_log_text(f"to{char}ken=abc1") == f"token={R}"
    assert yp.redact_log_text(f"wort{char}ende") == "wortende"


def test_url_rule_alone_keeps_only_an_exact_video_id(yp):
    # ohne die nachfolgenden Regeln, die einen stehengebliebenen Abfrageteil ebenfalls kürzen würden
    def url(text):
        return yp._LOG_URL_RE.sub(yp._redact_log_url, text)

    assert url("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=1") == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    assert url("https://www.youtube.com/watch?v=dQw4w9WgXcQx&t=1") == "https://www.youtube.com/watch?…"
    assert url("https://www.youtube.com/watch?v=dQw4w9WgXc&t=1") == "https://www.youtube.com/watch?…"
    assert url("https://a.example/" + "p" * 2030 + "?q=1") == "https://a.example/" + "p" * 2030 + "?…"
