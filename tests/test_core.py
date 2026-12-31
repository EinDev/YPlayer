"""Tests für den Kernbereich von YPlayer.py (Pfade, JSON, Discord-Helfer, Google-Auth, main)."""
import http.cookiejar
import io
import json
import os
import stat
import struct
import sys
import time
import urllib.error
import urllib.request
import zlib
from email.message import Message

import pytest

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX-Dateirechte")



def _png_chunk(kind, payload):
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


def _png(width, height, complete=True):
    """Gültiges einfarbiges PNG; complete=False liefert nur einen Kopf mit behaupteter Größe."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    raw = b"".join(b"\0" + b"\0" * (width * 4) for _ in range(height)) if complete else b"\0" * 64
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(raw)) + _png_chunk(b"IEND", b""))


PNG = _png(8, 8)
VALID_HASH = "0123456789abcdef0123456789abcdef"


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


# ----------------------------------------------------------------------------
# save_json / load_json
# ----------------------------------------------------------------------------
def test_save_json_roundtrip_and_unicode(yp, tmp_path):
    target = tmp_path / "data.json"
    assert yp.save_json(target, {"titel": "Größe", "n": [1, 2]}) is True
    assert yp.load_json(target, {}) == {"titel": "Größe", "n": [1, 2]}
    assert "Größe" in target.read_text(encoding="utf-8")
    assert [p.name for p in tmp_path.iterdir()] == ["data.json"]  # keine Temp-Reste


@posix_only
def test_save_json_is_private_even_for_preexisting_file(yp, tmp_path):
    target = tmp_path / "google_session.json"
    target.write_text("{}")
    os.chmod(target, 0o644)
    assert yp.save_json(target, {"cookie": "geheim"})
    assert _mode(target) == 0o600


def test_save_json_failure_keeps_old_file(yp, tmp_path):
    target = tmp_path / "favorites.json"
    yp.save_json(target, [{"id": "a"}])
    # Nicht serialisierbare Daten: früher blieb eine abgeschnittene Datei zurück
    assert yp.save_json(target, [{"id": object()}]) is False
    assert json.loads(target.read_text(encoding="utf-8")) == [{"id": "a"}]
    assert [p.name for p in tmp_path.iterdir()] == ["favorites.json"]


def test_save_json_crash_during_replace_keeps_old_file(yp, tmp_path, monkeypatch):
    target = tmp_path / "history.json"
    yp.save_json(target, [1])

    def boom(src, dst):
        raise OSError("Platte voll")

    monkeypatch.setattr(yp.os, "replace", boom)
    assert yp.save_json(target, [2]) is False
    monkeypatch.undo()
    assert yp.load_json(target, []) == [1]
    assert [p.name for p in tmp_path.iterdir()] == ["history.json"]


def test_save_json_creates_missing_parent(yp, tmp_path):
    target = tmp_path / "neu" / "settings.json"
    assert yp.save_json(target, {"a": 1})
    assert yp.load_json(target, {}) == {"a": 1}


@posix_only
def test_save_json_writes_through_symlink(yp, tmp_path):
    real = tmp_path / "real.json"
    real.write_text("[]")
    link = tmp_path / "link.json"
    link.symlink_to(real)
    assert yp.save_json(link, [1])
    assert link.is_symlink()
    assert json.loads(real.read_text()) == [1]


def test_load_json_missing_returns_default(yp, tmp_path):
    assert yp.load_json(tmp_path / "fehlt.json", [1]) == [1]
    assert yp.load_json(tmp_path / "fehlt.json", None) is None


@pytest.mark.parametrize("content", ["", "{kaputt", "[1, 2", "\ud83d".encode("utf-8", "surrogatepass")])
def test_load_json_corrupt_falls_back_and_keeps_backup(yp, tmp_path, content):
    target = tmp_path / "favorites.json"
    raw = content if isinstance(content, bytes) else content.encode()
    target.write_bytes(raw)
    assert yp.load_json(target, []) == []
    assert not target.exists()
    assert (tmp_path / "favorites.json.corrupt").read_bytes() == raw


@pytest.mark.parametrize("content,default", [
    ('{"a": 1}', []),
    ("[1]", {}),
    ("null", []),
    ('"text"', {}),
    ("5", []),
])
def test_load_json_wrong_type_falls_back(yp, tmp_path, content, default):
    target = tmp_path / "x.json"
    target.write_text(content)
    assert yp.load_json(target, default) == default
    assert (tmp_path / "x.json.corrupt").read_text() == content


def test_load_json_default_none_accepts_any_type(yp, tmp_path):
    target = tmp_path / "google_account.json"
    target.write_text('{"accountName": "x"}')
    assert yp.load_json(target, None) == {"accountName": "x"}
    assert target.exists()


def test_load_json_accepts_str_path(yp, tmp_path):
    target = tmp_path / "s.json"
    target.write_text("[3]")
    assert yp.load_json(str(target), []) == [3]


# ----------------------------------------------------------------------------
# Verzeichnisse
# ----------------------------------------------------------------------------
@posix_only
def test_data_dir_is_private(yp):
    assert yp.DATA_DIR.is_dir()
    assert _mode(yp.DATA_DIR) == 0o700


@posix_only
def test_ensure_app_dirs_tightens_legacy_session_files(yp, monkeypatch, tmp_path):
    data = tmp_path / "data"
    data.mkdir(mode=0o755)
    session = data / "google_session.json"
    session.write_text("{}")
    os.chmod(session, 0o644)
    monkeypatch.setattr(yp, "DATA_DIR", data)
    monkeypatch.setattr(yp, "CACHE_THUMBS", tmp_path / "c" / "thumbs")
    monkeypatch.setattr(yp, "CACHE_AUDIO", tmp_path / "c" / "audio")
    monkeypatch.setattr(yp, "PRIVATE_FILES", (session, data / "fehlt.json"))
    monkeypatch.setattr(yp, "STARTUP_WARNINGS", [])
    yp.ensure_app_dirs()
    assert _mode(session) == 0o600
    assert _mode(data) == 0o700
    assert (tmp_path / "c" / "audio").is_dir()
    assert yp.STARTUP_WARNINGS == []


def test_ensure_app_dirs_does_not_raise_when_uncreatable(yp, monkeypatch, tmp_path):
    blocker = tmp_path / "datei"
    blocker.write_text("x")
    monkeypatch.setattr(yp, "DATA_DIR", blocker / "data")  # Elternteil ist eine Datei
    monkeypatch.setattr(yp, "CACHE_THUMBS", tmp_path / "thumbs")
    monkeypatch.setattr(yp, "CACHE_AUDIO", tmp_path / "audio")
    monkeypatch.setattr(yp, "PRIVATE_FILES", ())
    warnings = []
    monkeypatch.setattr(yp, "STARTUP_WARNINGS", warnings)
    yp.ensure_app_dirs()
    assert len(warnings) == 1 and "data" in warnings[0]
    assert (tmp_path / "thumbs").is_dir()


# ----------------------------------------------------------------------------
# Discord-Sitzung
# ----------------------------------------------------------------------------
@pytest.fixture
def discord_file(yp, monkeypatch, tmp_path):
    path = tmp_path / "discord_session.json"
    monkeypatch.setattr(yp, "DISCORD_SESSION_FILE", path)
    return path


def test_discord_session_roundtrip(yp, discord_file):
    user = {"id": "123456789012345678", "username": "luna", "avatar": VALID_HASH}
    assert yp.save_discord_session(user) is True
    assert yp.load_discord_session() == user
    if os.name == "posix":
        assert _mode(discord_file) == 0o600
    yp.clear_discord_session()
    assert not discord_file.exists()
    assert yp.load_discord_session() is None
    yp.clear_discord_session()  # doppelt löschen darf nicht scheitern


@pytest.mark.parametrize("content", [
    '["id", "username"]',                       # Liste: führte früher zu einem Absturz im Aufrufer
    '"id username"',
    '{"id": "../../etc/passwd", "username": "x"}',
    '{"id": "12/../3", "username": "x"}',
    '{"id": "123"}',
    '{"username": "x"}',
    '{"id": true, "username": "x"}',
    "{}",
    "kaputt",
])
def test_discord_session_rejects_invalid(yp, discord_file, content):
    discord_file.write_text(content)
    assert yp.load_discord_session() is None


def test_save_discord_session_rejects_non_dict(yp, discord_file):
    assert yp.save_discord_session(None) is False
    assert not discord_file.exists()


@pytest.mark.parametrize("value,ok", [
    ("123456789012345678", True), (42, True), ("0", True),
    ("", False), (None, False), ("12a", False), ("../1", False), ("1\n", False),
    ("١٢٣", False), (True, False), (1.5, False), ("1" * 21, False),
])
def test_is_valid_discord_id(yp, value, ok):
    assert yp.is_valid_discord_id(value) is ok


# ----------------------------------------------------------------------------
# Discord-Avatar
# ----------------------------------------------------------------------------
class _FakeResponse(io.BytesIO):
    def __init__(self, body, url):
        super().__init__(body)
        self._url = url
        self.headers = {}

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


@pytest.fixture
def fake_net(yp, monkeypatch, tmp_path):
    """Ersetzt den Bild-Opener; es findet kein echter Netzwerkzugriff statt."""
    thumbs = tmp_path / "thumbs"
    thumbs.mkdir()
    monkeypatch.setattr(yp, "CACHE_THUMBS", thumbs)
    calls = []
    state = {"body": PNG, "error": None, "final_url": None}

    def fake_open(req, timeout=None):
        calls.append((req.full_url, timeout))
        if state["error"]:
            raise state["error"]
        return _FakeResponse(state["body"], state["final_url"] or req.full_url)

    def no_urlopen(*args, **kwargs):
        raise AssertionError("Avatare müssen über den abgesicherten Bild-Opener geladen werden")

    monkeypatch.setattr(yp._IMAGE_OPENER, "open", fake_open)
    monkeypatch.setattr(yp.urllib.request, "urlopen", no_urlopen)
    state["calls"] = calls
    state["thumbs"] = thumbs
    return state


def test_avatar_download_ok(yp, qapp, fake_net):
    path = yp.download_discord_avatar("123", VALID_HASH)
    assert path == str(fake_net["thumbs"] / "discord_avatar_123.png")
    assert open(path, "rb").read() == PNG
    url, timeout = fake_net["calls"][0]
    assert url == f"https://cdn.discordapp.com/avatars/123/{VALID_HASH}.png?size=128"
    assert timeout and timeout <= 10
    assert os.listdir(fake_net["thumbs"]) == ["discord_avatar_123.png"]


def test_avatar_animated_hash_and_int_id(yp, qapp, fake_net):
    assert yp.download_discord_avatar(123, "a_" + VALID_HASH)
    assert fake_net["calls"][0][0].endswith(f"/avatars/123/a_{VALID_HASH}.png?size=128")


@pytest.mark.parametrize("user_id", [None, "", "../../x", "1/2", "abc", "12?x=1", "1 2", {"a": 1}])
def test_avatar_rejects_unsafe_user_id(yp, fake_net, user_id):
    assert yp.download_discord_avatar(user_id, VALID_HASH) is None
    assert fake_net["calls"] == []
    assert os.listdir(fake_net["thumbs"]) == []


@pytest.mark.parametrize("avatar_hash", [None, "", "../../../etc", "abc?x=1#", "zz" * 16, 12345, "a/b"])
def test_avatar_unsafe_hash_uses_default_avatar(yp, qapp, fake_net, avatar_hash):
    assert yp.download_discord_avatar("7", avatar_hash)
    assert fake_net["calls"][0][0] == "https://cdn.discordapp.com/embed/avatars/2.png"


def test_avatar_network_error_falls_back_to_cache(yp, qapp, fake_net):
    fake_net["error"] = OSError("offline")
    assert yp.download_discord_avatar("5", VALID_HASH) is None
    cached = fake_net["thumbs"] / "discord_avatar_5.png"
    cached.write_bytes(PNG)
    assert yp.download_discord_avatar("5", VALID_HASH) == str(cached)


SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>'


@pytest.mark.parametrize("body", [
    b"", b"<html>Login</html>", SVG,
    b"\x89PNG\r\n\x1a\n" + b"\x00" * 32,      # nur die Signatur, kein dekodierbares Bild
    _png(20000, 20000, complete=False),         # Kopf behauptet riesige Abmessungen
])
def test_avatar_undecodable_or_disallowed_image_does_not_overwrite_cache(yp, qapp, fake_net, body):
    cached = fake_net["thumbs"] / "discord_avatar_5.png"
    cached.write_bytes(PNG)
    fake_net["body"] = body
    assert yp.download_discord_avatar("5", VALID_HASH) == str(cached)
    assert cached.read_bytes() == PNG
    assert os.listdir(fake_net["thumbs"]) == ["discord_avatar_5.png"]


def test_avatar_oversized_is_rejected(yp, qapp, fake_net, monkeypatch):
    monkeypatch.setattr(yp, "MAX_AVATAR_BYTES", 16)
    fake_net["body"] = PNG  # deutlich mehr als 16 Bytes
    assert len(PNG) > 16
    assert yp.download_discord_avatar("5", VALID_HASH) is None
    assert os.listdir(fake_net["thumbs"]) == []


def test_avatar_response_from_other_host_is_rejected(yp, qapp, fake_net):
    # Netz unter dem Weiterleitungs-Handler: die endgültige Adresse muss Discords CDN sein
    for final_url in ("https://i.ytimg.com/x.png", "https://evil.example/x.png", "http://cdn.discordapp.com/x.png"):
        fake_net["final_url"] = final_url
        assert yp.download_discord_avatar("5", VALID_HASH) is None
    assert os.listdir(fake_net["thumbs"]) == []


def test_discord_cdn_is_allowed_only_for_the_avatar(yp, qapp, fake_net):
    url = f"https://cdn.discordapp.com/avatars/5/{VALID_HASH}.png"
    assert yp._normalize_image_url(url) == ""
    assert yp._fetch_image_bytes(url) is None
    assert fake_net["calls"] == []
    assert yp._normalize_image_url(url, yp.DISCORD_AVATAR_HOSTS) == url
    for other in ("https://discordapp.com/x.png", "https://cdn.discordapp.com.evil.example/x.png",
                  "https://evilcdn.discordapp.com.example/x.png", "http://cdn.discordapp.com/x.png",
                  "https://cdn.discordapp.com:8443/x.png", "https://i.ytimg.com/x.png"):
        assert yp._normalize_image_url(other, yp.DISCORD_AVATAR_HOSTS) == ""


def test_avatar_redirects_stay_on_discord_cdn(yp):
    handler = yp._ImageRedirectHandler()
    req = urllib.request.Request("https://cdn.discordapp.com/avatars/5/x.png")
    req.yplayer_image_hosts = yp.DISCORD_AVATAR_HOSTS
    for target in ("https://i.ytimg.com/x.png", "https://127.0.0.1/x", "http://cdn.discordapp.com/x.png"):
        with pytest.raises(urllib.error.HTTPError):
            handler.redirect_request(req, io.BytesIO(b""), 302, "Found", Message(), target)
    new = handler.redirect_request(req, io.BytesIO(b""), 302, "Found", Message(), "https://cdn.discordapp.com/b.png")
    assert new.full_url == "https://cdn.discordapp.com/b.png"
    # Die Beschränkung gilt auch für den nächsten Sprung der Kette
    assert new.yplayer_image_hosts == yp.DISCORD_AVATAR_HOSTS
    with pytest.raises(urllib.error.HTTPError):
        handler.redirect_request(new, io.BytesIO(b""), 302, "Found", Message(), "https://i.ytimg.com/x.png")
    # Gewöhnliche Bildabrufe dürfen umgekehrt nicht zu Discords CDN umgeleitet werden
    plain = urllib.request.Request("https://i.ytimg.com/a.jpg")
    with pytest.raises(urllib.error.HTTPError):
        handler.redirect_request(plain, io.BytesIO(b""), 302, "Found", Message(), "https://cdn.discordapp.com/b.png")


# ----------------------------------------------------------------------------
# format_duration
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("value,expected", [
    (None, "--:--"), (0, "--:--"), ("", "--:--"), (0.0, "--:--"),
    (0.4, "0:00"), (5, "0:05"), (65, "1:05"), (59.9, "0:59"),
    (3599, "59:59"), (3600, "1:00:00"), (3661, "1:01:01"), (360000, "100:00:00"),
    ("125", "2:05"), ("125.7", "2:05"),
    (-5, "--:--"), (-0.5, "0:00"),
    ("abc", "--:--"), ("3:45", "--:--"), ([1], "--:--"), ({"a": 1}, "--:--"),
    (float("nan"), "--:--"), (float("inf"), "--:--"),
])
def test_format_duration(yp, value, expected):
    assert yp.format_duration(value) == expected


# ----------------------------------------------------------------------------
# Qt-Helfer
# ----------------------------------------------------------------------------
def test_make_circular_pixmap(yp, qapp):
    from PyQt6.QtGui import QPixmap

    assert yp.make_circular_pixmap(None) is None
    assert yp.make_circular_pixmap(QPixmap()) is None
    src = QPixmap(10, 30)
    src.fill()
    assert yp.make_circular_pixmap(src, 0) is None
    out = yp.make_circular_pixmap(src, 24)
    assert (out.width(), out.height()) == (24, 24)
    # Ecken liegen außerhalb des Kreises und bleiben transparent
    assert out.toImage().pixelColor(0, 0).alpha() == 0
    assert out.toImage().pixelColor(12, 12).alpha() == 255


def test_icon_factory_all_icons_render(yp, qapp):
    names = [n for n, v in vars(yp.IconFactory).items() if isinstance(v, classmethod)]
    assert "play" in names and "google" in names
    for name in names:
        icon = getattr(yp.IconFactory, name)()
        assert not icon.isNull(), name
        img = icon.pixmap(24, 24).toImage()
        assert any(img.pixelColor(x, y).alpha() for x in range(img.width()) for y in range(img.height())), name


def test_clickable_card_click(yp, qapp):
    from PyQt6.QtCore import QPoint, Qt
    from PyQt6.QtTest import QTest

    card = yp.ClickableCard()
    card.resize(100, 100)
    hits = []
    card.clicked.connect(lambda: hits.append(1))
    QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    assert hits == [1]
    QTest.mouseClick(card, Qt.MouseButton.RightButton, pos=QPoint(10, 10))
    assert hits == [1]
    # Außerhalb losgelassen: kein Klick
    QTest.mousePress(card, Qt.MouseButton.LeftButton, pos=QPoint(10, 10))
    QTest.mouseRelease(card, Qt.MouseButton.LeftButton, pos=QPoint(500, 500))
    assert hits == [1]


# ----------------------------------------------------------------------------
# Google-Authentifizierung
# ----------------------------------------------------------------------------
def _cookie(name, value, domain, expires=None):
    return http.cookiejar.Cookie(
        0, name, value, None, False, domain, True, domain.startswith("."), "/", True,
        True, expires, False, None, None, {},
    )


class _FakeYTMusic:
    instances = []
    fail = False

    def __init__(self, auth=None):
        if type(self).fail:
            raise RuntimeError("ungültige Sitzung")
        self.auth = auth
        type(self).instances.append(self)


@pytest.fixture
def google(yp, monkeypatch, tmp_path):
    session = tmp_path / "google_session.json"
    monkeypatch.setattr(yp, "SESSION_FILE", session)
    _FakeYTMusic.instances = []
    _FakeYTMusic.fail = False
    monkeypatch.setattr(yp, "YTMusic", _FakeYTMusic)
    state = {"session": session, "cookies": [], "browsers": []}

    def fake_extract(browser, *args, **kwargs):
        state["browsers"].append(browser)
        return list(state["cookies"])

    monkeypatch.setattr(yp, "extract_cookies_from_browser", fake_extract)
    return state


@pytest.mark.parametrize("domain,ok", [
    (".youtube.com", True), ("youtube.com", True), ("music.youtube.com", True),
    (".YouTube.com", True),
    ("notyoutube.com", False), ("notyoutube.evil.com", False), ("youtube.com.evil.com", False),
    ("youtube.evil.com", False), ("evil.com", False), ("", False), (None, False),
])
def test_is_youtube_domain(yp, domain, ok):
    assert yp._is_youtube_domain(domain) is ok


def test_cookie_login_filters_foreign_and_expired_cookies(yp, google):
    google["cookies"] = [
        _cookie("__Secure-3PAPISID", "geheim", ".youtube.com"),
        _cookie("SID", "sid", ".youtube.com"),
        _cookie("EVIL", "boese", "notyoutube.evil.com"),
        _cookie("__Secure-3PAPISID", "falsch", ".youtube.com.evil.com"),
        _cookie("ALT", "abgelaufen", ".youtube.com", expires=int(time.time()) - 60),
        _cookie("INJ", "a\r\nx-evil: 1", ".youtube.com"),
        _cookie("SEMI", "a; SID=fake", ".youtube.com"),
    ]
    yt, err = yp.build_ytmusic_from_cookies()
    assert err is None and isinstance(yt, _FakeYTMusic)
    assert google["browsers"] == ["firefox"]
    saved = json.loads(google["session"].read_text(encoding="utf-8"))
    assert saved["cookie"] == "__Secure-3PAPISID=geheim; SID=sid"
    assert saved["authorization"].startswith("SAPISIDHASH ")
    assert saved["x-goog-authuser"] == "0"
    if os.name == "posix":
        assert _mode(google["session"]) == 0o600


def test_cookie_login_without_youtube_cookies(yp, google):
    google["cookies"] = [_cookie("__Secure-3PAPISID", "x", "notyoutube.evil.com")]
    yt, err = yp.build_ytmusic_from_cookies()
    assert yt is None and "In keinem Browser wurde eine YouTube-Anmeldung gefunden." in err
    assert "Nicht bei YouTube angemeldet: Firefox" in err
    assert not google["session"].exists()


def test_cookie_login_without_sapisid_gives_readable_message(yp, google):
    google["cookies"] = [_cookie("SID", "sid", ".youtube.com")]
    yt, err = yp.build_ytmusic_from_cookies()
    assert yt is None
    assert "Nicht bei YouTube angemeldet: Firefox" in err
    assert not google["session"].exists()


def test_cookie_login_does_not_save_unusable_session(yp, google):
    google["cookies"] = [_cookie("__Secure-3PAPISID", "geheim", ".youtube.com")]
    _FakeYTMusic.fail = True
    yt, err = yp.build_ytmusic_from_cookies()
    assert yt is None and "ungültige Sitzung" in err
    assert not google["session"].exists()


def test_cookie_login_reports_extract_error(yp, google, monkeypatch):
    def boom(browser, *a, **k):
        raise FileNotFoundError("kein Firefox-Profil")

    monkeypatch.setattr(yp, "extract_cookies_from_browser", boom)
    yt, err = yp.build_ytmusic_from_cookies()
    # Der Meldungstext von yt-dlp wird nicht durchgereicht, sondern übersetzt
    assert yt is None and "kein Firefox-Profil" not in err
    assert "In keinem Browser wurde eine YouTube-Anmeldung gefunden." in err


def test_saved_session_missing(yp, google):
    assert yp.build_ytmusic_from_saved() is None


def test_saved_session_refreshes_authorization(yp, google):
    yp.save_json(google["session"], {"cookie": "__Secure-3PAPISID=geheim; SID=1", "authorization": "alt"})
    yt = yp.build_ytmusic_from_saved()
    assert isinstance(yt, _FakeYTMusic)
    assert yt.auth["authorization"].startswith("SAPISIDHASH ")
    assert yt.auth["cookie"] == "__Secure-3PAPISID=geheim; SID=1"


@pytest.mark.parametrize("content", [
    "{}", "[]", '"text"', "kaputt", '{"cookie": ""}', '{"cookie": 5}',
    '{"cookie": "SID=1"}', '{"authorization": "x"}',
])
def test_saved_session_invalid_returns_none(yp, google, content):
    google["session"].write_text(content)
    assert yp.build_ytmusic_from_saved() is None
    assert _FakeYTMusic.instances == []


def test_saved_session_constructor_failure_returns_none(yp, google):
    yp.save_json(google["session"], {"cookie": "__Secure-3PAPISID=geheim"})
    _FakeYTMusic.fail = True
    assert yp.build_ytmusic_from_saved() is None


# ----------------------------------------------------------------------------
# Venv-Neustart
# ----------------------------------------------------------------------------
@pytest.fixture
def fake_venv(tmp_path):
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    py = venv / "bin" / "python3"
    py.write_text("#!/bin/sh\n")
    py.chmod(0o755)
    return venv


@posix_only
def test_venv_reexec_target_when_outside_venv(yp, fake_venv):
    target = yp._venv_python_for_reexec(str(fake_venv), "/usr", {}, True)
    assert target == str(fake_venv / "bin" / "python3")


@posix_only
def test_venv_no_reexec_inside_venv_even_via_symlink(yp, fake_venv, tmp_path):
    assert yp._venv_python_for_reexec(str(fake_venv), str(fake_venv), {}, True) is None
    link = tmp_path / "link"
    link.symlink_to(fake_venv, target_is_directory=True)
    # Früher: Zeichenkettenvergleich -> Endlosschleife bei abweichender Schreibweise
    assert yp._venv_python_for_reexec(str(fake_venv), str(link), {}, True) is None
    assert yp._venv_python_for_reexec(str(link), str(fake_venv), {}, True) is None
    assert yp._venv_python_for_reexec(str(fake_venv) + "/", str(fake_venv), {}, True) is None


@posix_only
def test_venv_guard_prevents_second_reexec(yp, fake_venv):
    env = {yp._VENV_REEXEC_GUARD: "1"}
    assert yp._venv_python_for_reexec(str(fake_venv), "/usr", env, True) is None
    assert env == {}  # Markierung wird nicht an Kindprozesse vererbt


@posix_only
def test_venv_no_reexec_when_only_imported(yp, fake_venv):
    assert yp._venv_python_for_reexec(str(fake_venv), "/usr", {}, False) is None
    # Unter pytest ist YPlayer nicht das Hauptskript
    assert yp._is_app_entry_point() is False
    assert yp._venv_python_for_reexec(str(fake_venv), "/usr", {}) is None


@posix_only
def test_venv_no_reexec_when_missing_or_not_executable(yp, fake_venv, tmp_path):
    assert yp._venv_python_for_reexec(str(tmp_path / "nix"), "/usr", {}, True) is None
    (fake_venv / "bin" / "python3").chmod(0o644)
    if os.geteuid() != 0:
        assert yp._venv_python_for_reexec(str(fake_venv), "/usr", {}, True) is None


def test_venv_no_reexec_when_frozen_or_windows(yp, fake_venv, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert yp._venv_python_for_reexec(str(fake_venv), "/usr", {}, True) is None
    monkeypatch.delattr(sys, "frozen")
    monkeypatch.setattr(yp.os, "name", "nt")
    try:
        assert yp._venv_python_for_reexec(str(fake_venv), "/usr", {}, True) is None
    finally:
        monkeypatch.undo()


@posix_only
def test_reexec_failure_continues_with_current_interpreter(yp, fake_venv, monkeypatch):
    monkeypatch.setattr(yp, "_venv_python_for_reexec", lambda: str(fake_venv / "bin" / "python3"))
    monkeypatch.delenv(yp._VENV_REEXEC_GUARD, raising=False)
    calls = []

    def fake_execv(path, argv):
        calls.append((path, argv))
        assert os.environ.get(yp._VENV_REEXEC_GUARD) == "1"
        raise OSError("Exec format error")

    monkeypatch.setattr(yp.os, "execv", fake_execv)
    yp._reexec_in_venv()  # darf nicht werfen
    assert calls and calls[0][1][0] == calls[0][0]
    assert yp._VENV_REEXEC_GUARD not in os.environ


@posix_only
def test_entry_point_detection_for_launchers(yp, monkeypatch, tmp_path):
    import types

    app_dir = os.path.dirname(os.path.realpath(yp.__file__))
    for name, expected in (("YPlayer", True), ("YPlayer.pyw", True), ("YPlayer.py", True), ("anderes.py", False)):
        fake_main = types.ModuleType("__main__")
        fake_main.__file__ = os.path.join(app_dir, name)
        monkeypatch.setitem(sys.modules, "__main__", fake_main)
        assert yp._is_app_entry_point() is expected, name
    # Gleichnamiges Skript in fremdem Ordner zählt nicht
    fake_main = types.ModuleType("__main__")
    fake_main.__file__ = str(tmp_path / "YPlayer")
    monkeypatch.setitem(sys.modules, "__main__", fake_main)
    assert yp._is_app_entry_point() is False
    # Symlink auf den Starter (z.B. ~/.local/bin/yplayer) zählt
    link = tmp_path / "yplayer"
    link.symlink_to(os.path.join(app_dir, "YPlayer"))
    fake_main.__file__ = str(link)
    assert yp._is_app_entry_point() is True
    # Interaktiv / python -c: kein __file__
    monkeypatch.setitem(sys.modules, "__main__", types.ModuleType("__main__"))
    assert yp._is_app_entry_point() is False


# ----------------------------------------------------------------------------
# Programmsymbol / main()
# ----------------------------------------------------------------------------
def test_find_app_icon_from_source_checkout(yp):
    icon = yp.find_app_icon()
    assert icon and os.path.isfile(icon)
    assert os.path.basename(icon) in ("yplayer.ico", "yplayer.png")


def test_find_app_icon_frozen_onedir_next_to_exe(yp, monkeypatch, tmp_path):
    # PyInstaller --onedir: Module in _internal, yplayer.ico liegt neben der EXE
    app_dir = tmp_path / "app"
    internal = app_dir / "_internal"
    internal.mkdir(parents=True)
    (app_dir / "yplayer.ico").write_bytes(b"ico")
    monkeypatch.setattr(yp, "__file__", str(internal / "YPlayer.pyc"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(internal), raising=False)
    monkeypatch.setattr(sys, "executable", str(app_dir / "YPlayer.exe"))
    monkeypatch.delenv("APPDIR", raising=False)
    assert yp.find_app_icon() == str(app_dir / "yplayer.ico")


def test_find_app_icon_appimage_and_missing(yp, monkeypatch, tmp_path):
    appdir = tmp_path / "AppDir"
    bindir = appdir / "usr" / "bin"
    (bindir / "_internal").mkdir(parents=True)
    monkeypatch.setattr(yp, "__file__", str(bindir / "_internal" / "YPlayer.pyc"))
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bindir / "_internal"), raising=False)
    monkeypatch.setattr(sys, "executable", str(bindir / "YPlayer"))
    monkeypatch.delenv("APPDIR", raising=False)
    assert yp.find_app_icon() is None
    (appdir / "yplayer.png").write_bytes(b"png")
    monkeypatch.setenv("APPDIR", str(appdir))
    assert yp.find_app_icon() == str(appdir / "yplayer.png")


def test_main_starts_window_and_reports_startup_warnings(yp, qapp, monkeypatch):
    events = []

    class FakeApp:
        def __init__(self, argv):
            events.append("app")

        def setApplicationName(self, name):
            events.append(("name", name))

        def setWindowIcon(self, icon):
            events.append(("icon", icon.isNull()))

        def setFont(self, font):
            pass

        def exec(self):
            return 7

    class FakeWindow:
        def show(self):
            events.append("show")

    monkeypatch.setattr(yp, "QApplication", FakeApp)
    monkeypatch.setattr(yp, "YPlayerWindow", FakeWindow)
    monkeypatch.setattr(yp, "STARTUP_WARNINGS", ["Verzeichnis X konnte nicht angelegt werden"])
    monkeypatch.setattr(yp.QMessageBox, "warning", lambda parent, title, text: events.append(("warn", text)))
    with pytest.raises(SystemExit) as exc:
        yp.main()
    assert exc.value.code == 7
    assert ("name", "YPlayer") in events and "show" in events
    assert ("icon", False) in events
    assert any(e[0] == "warn" and "Verzeichnis X" in e[1] for e in events if isinstance(e, tuple))
