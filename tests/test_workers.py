"""Tests für die asynchronen Worker (Suche, Google-Bibliothek, Thumbnails).

Die Worker werden nicht als Threads gestartet; run() wird direkt aufgerufen.
Netzwerkzugriffe (yt_dlp, ytmusicapi, urllib) sind durchgehend gemockt.
"""
import gc
import json
import logging
import threading
from unittest.mock import MagicMock

import pytest

VID = "dQw4w9WgXcQ"
VID2 = "aaaaaaaaaaa"


# ---------------------------------------------------------------------------
# Hilfsmittel
# ---------------------------------------------------------------------------
def _png_bytes(color=0xFF336699, size=4):
    from PyQt6.QtCore import QBuffer, QIODevice
    from PyQt6.QtGui import QImage

    img = QImage(size, size, QImage.Format.Format_ARGB32)
    img.fill(color)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    assert img.save(buf, "PNG")
    return bytes(buf.data())


@pytest.fixture(scope="module")
def png(qapp):
    return _png_bytes()


class FakeResponse:
    def __init__(self, data, url="https://i.ytimg.com/img.png", headers=None):
        self._data = data
        self._pos = 0
        self._url = url
        self.headers = headers if headers is not None else {}

    def read(self, amt=None):
        end = len(self._data) if amt is None else self._pos + amt
        chunk = self._data[self._pos:end]
        self._pos += len(chunk)
        return chunk

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeUrlopen:
    def __init__(self, response=None, exc=None):
        self.response = response
        self.exc = exc
        self.calls = []

    def __call__(self, req, timeout=None):
        self.calls.append(req.full_url if hasattr(req, "full_url") else req)
        if self.exc:
            raise self.exc
        return self.response


@pytest.fixture
def urlopen(yp, monkeypatch):
    # Bilder laufen über den eigenen, auf https beschränkten Opener (nicht mehr urlopen)
    fake = FakeUrlopen()
    monkeypatch.setattr(yp.urllib.request, "urlopen", fake)
    monkeypatch.setattr(yp._IMAGE_OPENER, "open", fake)
    return fake


@pytest.fixture
def thumbs(yp, tmp_path, monkeypatch):
    d = tmp_path / "thumbs"
    d.mkdir()
    monkeypatch.setattr(yp, "CACHE_THUMBS", d)
    return d


def capture(worker):
    """Zeichnet alle finished/error-Emissionen eines Workers auf."""
    events = []
    worker.finished.connect(lambda *a: events.append(("finished",) + a))
    if hasattr(worker, "error"):
        worker.error.connect(lambda *a: events.append(("error",) + a))
    return events


def run_worker(worker):
    events = capture(worker)
    worker.run()
    return events


class FakeYDL:
    """Ersatz für yt_dlp.YoutubeDL."""
    info = None
    exc = None
    instances = []

    def __init__(self, opts=None):
        self.opts = opts or {}
        self.targets = []
        FakeYDL.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, target, download=True):
        self.targets.append((target, download))
        if FakeYDL.exc:
            raise FakeYDL.exc
        return FakeYDL.info


@pytest.fixture
def ydl(yp, monkeypatch):
    FakeYDL.info = None
    FakeYDL.exc = None
    FakeYDL.instances = []
    monkeypatch.setattr(yp.yt_dlp, "YoutubeDL", FakeYDL)
    return FakeYDL


# ---------------------------------------------------------------------------
# Kleine Helfer
# ---------------------------------------------------------------------------
def test_short_error(yp):
    assert yp._short_error(ValueError("erste Zeile\nzweite Zeile")) == "erste Zeile"
    assert yp._short_error(KeyError()) == "KeyError"
    assert yp._short_error(TimeoutError()) == "TimeoutError"
    long = yp._short_error(RuntimeError("x" * 5000))
    assert len(long) == yp.ERROR_MAX_LEN and long.endswith("…")
    assert not hasattr(yp, "short_error_text")  # es gibt nur noch diese eine Funktion


@pytest.mark.parametrize("error,expected", [
    # Ausnahmen und Texte werden gleich behandelt
    ("erste Zeile\nzweite Zeile", "erste Zeile"),
    (ValueError("  \n\n  eigentliche Meldung  \nRest"), "eigentliche Meldung"),
    # Meldungen von yt-dlp: Farbcodes und das vorangestellte "ERROR:" entfallen
    ("ERROR: \x1b[0;31mkaputt\x1b[0m\nmehr", "kaputt"),
    (RuntimeError("\x1b[0;31mERROR:\x1b[0m [youtube] abc: Video unavailable"), "[youtube] abc: Video unavailable"),
    ("ERROR: ERROR: doppelt", "doppelt"),
    ("ERROR:\nDetails in Zeile zwei", "Details in Zeile zwei"),
    ("\x1b[2K\x1b[1;31mrot\x1b[m", "rot"),
    # "ERROR" mitten im Text oder kleingeschrieben bleibt stehen
    ("HTTP ERROR: 403", "HTTP ERROR: 403"),
    ("error: klein", "error: klein"),
    # Steuerzeichen werden zu Leerzeichen, die Meldung bleibt einzeilig
    ("a\tb\x00c\rd", "a b c"),
    ("\x07\x1b[0m", "Unbekannter Fehler"),
    # Nichts Brauchbares: Name der Ausnahme bzw. fester Text
    ("", "Unbekannter Fehler"),
    ("   \n \n", "Unbekannter Fehler"),
    ("ERROR:", "Unbekannter Fehler"),
    (None, "None"),
    (ValueError(""), "ValueError"),
    (OSError("ERROR: "), "OSError"),
    (KeyError("schluessel"), "'schluessel'"),
    (42, "42"),
])
def test_short_error_cases(yp, error, expected):
    result = yp._short_error(error)
    assert result == expected
    assert "\n" not in result and "\x1b" not in result


@pytest.mark.parametrize("limit", [1, 2, 10, 80, 200])
def test_short_error_limit(yp, limit):
    text = yp._short_error("y" * 1000, limit=limit)
    assert len(text) == limit and text.endswith("…")
    assert yp._short_error("y" * limit, limit=limit) == "y" * limit
    # Unsinnige Grenzen führen nicht zu einem Fehler oder leerem Text
    assert yp._short_error("abc", limit=0) == "…"
    assert yp._short_error("abc", limit=-5) == "…"


def test_short_error_survives_broken_str(yp):
    class Kaputt(Exception):
        def __str__(self):
            return "ok\x1b[31m rot"

    assert yp._short_error(Kaputt()) == "ok rot"


@pytest.mark.parametrize("url,ok", [
    ("https://i.ytimg.com/vi/x/hq.jpg", True),
    ("HTTPS://I.YTIMG.COM/a.png", True),
    ("https://yt3.ggpht.com/a", True),
    ("https://lh3.googleusercontent.com/a=s88", True),
    # Nur https und nur bekannte Bild-Hosts (vorher: beliebige http(s)-Adressen)
    ("http://i.ytimg.com/a.png", False),
    ("http://example.com/a.png", False),
    ("https://example.com/a.png", False),
    ("file:///etc/passwd", False),
    ("ftp://example.com/a.png", False),
    ("data:image/png;base64,AAAA", False),
    ("/etc/passwd", False),
    ("https://", False),
    ("", False),
    (None, False),
    (123, False),
])
def test_normalize_image_url(yp, url, ok):
    assert bool(yp._normalize_image_url(url)) is ok


def test_normalize_image_url_protocol_relative(yp):
    assert yp._normalize_image_url("//lh3.googleusercontent.com/x") == "https://lh3.googleusercontent.com/x"


@pytest.mark.parametrize("query,expected", [
    (f"https://www.youtube.com/watch?v={VID}", VID),
    (f"https://www.youtube.com/watch?list=PLabc&v={VID}&t=3", VID),
    (f"https://music.youtube.com/watch?v={VID}", VID),
    (f"https://youtu.be/{VID}?t=10", VID),
    (f"youtu.be/{VID}", VID),
    (f"https://m.youtube.com/shorts/{VID}", VID),
    (f"https://www.youtube.com/embed/{VID}", VID),
    (f"https://www.youtube.com/live/{VID}", VID),
    # Frühere Fehl-Treffer der alten Regex (Schrägstrich + 11 Zeichen)
    ("rock/alternative", None),
    ("https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv", None),
    ("https://www.youtube.com/playlist?list=PLabcdefghijklmnop", None),
    (f"https://evil.example/{VID}", None),
    (f"https://evil.example/watch?v={VID}", None),
    (f"https://youtube.com.evil.example/watch?v={VID}", None),
    (f"file:///tmp/{VID}", None),
    ("https://www.youtube.com/watch?v=zukurz", None),
    (f"mein lied v={VID}", None),
    ("", None),
])
def test_extract_youtube_video_id(yp, query, expected):
    assert yp._extract_youtube_video_id(query) == expected


def test_cache_file_stem_no_traversal(yp):
    for raw in ("../../etc/passwd", "..\\..\\x", "a/b", "C:\\x", "x\x00y", "."):
        stem = yp._cache_file_stem(raw)
        assert "/" not in stem and "\\" not in stem and "." not in stem and "\x00" not in stem
    long_a = yp._cache_file_stem("a" * 5000)
    long_b = yp._cache_file_stem("a" * 4999 + "b")
    assert len(long_a) < 200 and long_a != long_b
    assert yp._cache_file_stem(VID) == VID


# ---------------------------------------------------------------------------
# SearchWorker
# ---------------------------------------------------------------------------
def test_search_text_query_uses_ytsearch_prefix(yp, ydl):
    ydl.info = {"entries": [{"id": VID, "title": "T", "uploader": "U", "duration": 61.7}]}
    events = run_worker(yp.SearchWorker("  never gonna  "))
    assert events == [("finished", [{
        "id": VID, "title": "T", "uploader": "U", "duration": "1:01", "duration_sec": 61,
        "thumbnail": f"https://i.ytimg.com/vi/{VID}/hqdefault.jpg",
    }])]
    inst = ydl.instances[-1]
    assert inst.targets == [("ytsearch20:never gonna", False)]
    assert inst.opts.get("socket_timeout")
    assert inst.opts.get("extract_flat") is True


@pytest.mark.parametrize("query", [
    "file:///etc/passwd",
    "https://evil.example/video.mp4",
    "ytsearch999:foo",
    "rock/alternative",
    "-o /tmp/x",
])
def test_search_special_queries_are_always_plain_searches(yp, ydl, query):
    ydl.info = {"entries": []}
    events = run_worker(yp.SearchWorker(query))
    assert events == [("finished", [])]
    assert ydl.instances[-1].targets == [(f"ytsearch20:{query}", False)]


def test_search_youtube_url_is_canonicalised(yp, ydl):
    ydl.info = {"id": VID, "title": "Einzelvideo", "channel": "Kanal", "duration": 10,
                "thumbnail": "https://i.ytimg.com/vi/x/max.jpg"}
    events = run_worker(yp.SearchWorker(f"https://youtu.be/{VID}?list=PL123"))
    assert ydl.instances[-1].targets == [(f"https://www.youtube.com/watch?v={VID}", False)]
    assert events == [("finished", [{
        "id": VID, "title": "Einzelvideo", "uploader": "Kanal", "duration": "0:10",
        "duration_sec": 10, "thumbnail": "https://i.ytimg.com/vi/x/max.jpg",
    }])]


def test_search_filters_bad_entries_and_dedupes(yp, ydl):
    ydl.info = {"entries": iter([
        None,
        "kaputt",
        {"id": None, "title": "ohne id"},
        {"title": "gar keine id"},
        {"id": "UCabcdefghijklmnopqrstuv", "title": "Kanal"},
        {"id": 12345678901, "title": "falscher Typ"},
        {"id": VID, "title": None, "uploader": None, "channel": None, "duration": None,
         "thumbnail": "file:///etc/passwd"},
        {"id": VID, "title": "Duplikat"},
        {"id": VID2, "title": "Zwei", "duration": "abc"},
    ])}
    events = run_worker(yp.SearchWorker("x"))
    assert len(events) == 1 and events[0][0] == "finished"
    results = events[0][1]
    assert [r["id"] for r in results] == [VID, VID2]
    first = results[0]
    assert first["title"] == "Unbekannter Titel"
    assert first["uploader"] == "Unbekannter Interpret"
    assert first["duration"] == "--:--" and first["duration_sec"] == 0
    assert first["thumbnail"] == f"https://i.ytimg.com/vi/{VID}/hqdefault.jpg"
    assert results[1]["duration_sec"] == 0
    for r in results:
        assert set(r) == {"id", "title", "uploader", "duration", "duration_sec", "thumbnail"}
        assert all(isinstance(r[k], str) for k in ("id", "title", "uploader", "duration", "thumbnail"))


def test_search_limit_is_clamped_and_enforced(yp, ydl):
    assert yp.SearchWorker("x", limit=10**6).limit == yp.SEARCH_MAX_RESULTS
    assert yp.SearchWorker("x", limit=0).limit == 1
    assert yp.SearchWorker("x", limit="quatsch").limit == 20
    ydl.info = {"entries": [{"id": f"{i:011d}", "title": str(i)} for i in range(30)]}
    events = run_worker(yp.SearchWorker("x", limit=5))
    assert len(events[0][1]) == 5
    assert ydl.instances[-1].targets[0][0] == "ytsearch5:x"


@pytest.mark.parametrize("query", ["", "   ", None])
def test_search_empty_query_emits_empty_without_network(yp, ydl, query):
    events = run_worker(yp.SearchWorker(query))
    assert events == [("finished", [])]
    assert ydl.instances == []


@pytest.mark.parametrize("info", [None, [], "x", {"entries": None}])
def test_search_unexpected_info_emits_empty(yp, ydl, info):
    ydl.info = info
    assert run_worker(yp.SearchWorker("x")) == [("finished", [])]


def test_search_error_emits_single_short_error(yp, ydl):
    ydl.exc = RuntimeError("ERROR: kaputt\n" + "Traceback " * 500)
    events = run_worker(yp.SearchWorker("x"))
    # Das "ERROR:" von yt-dlp entfällt: die Oberfläche setzt selbst "FEHLER:" davor
    assert events == [("error", "kaputt")]


def test_search_error_while_iterating_entries(yp, ydl):
    def gen():
        yield {"id": VID, "title": "a"}
        raise OSError("Verbindung weg")

    ydl.info = {"entries": gen()}
    assert run_worker(yp.SearchWorker("x")) == [("error", "Verbindung weg")]


# ---------------------------------------------------------------------------
# GoogleLoginWorker
# ---------------------------------------------------------------------------
def test_google_login_success(yp, monkeypatch):
    monkeypatch.setattr(yp, "login_with_browser_cookies", lambda *a, **k: (object(), None, "firefox"))
    assert run_worker(yp.GoogleLoginWorker()) == [("finished", True, "Erfolgreich mit Google angemeldet")]


@pytest.mark.parametrize("err,expected", [
    ("Keine Cookies", "Keine Cookies"),
    (None, "Anmeldung fehlgeschlagen"),
    ("", "Anmeldung fehlgeschlagen"),
])
def test_google_login_failure(yp, monkeypatch, err, expected):
    monkeypatch.setattr(yp, "login_with_browser_cookies", lambda *a, **k: (None, err, ""))
    assert run_worker(yp.GoogleLoginWorker()) == [("finished", False, expected)]


def test_google_login_exception_still_emits(yp, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("Firefox-Profil gesperrt")

    monkeypatch.setattr(yp, "login_with_browser_cookies", boom)
    assert run_worker(yp.GoogleLoginWorker()) == [("finished", False, "Firefox-Profil gesperrt")]


# ---------------------------------------------------------------------------
# GoogleAccountWorker
# ---------------------------------------------------------------------------
def test_account_without_session(yp):
    assert run_worker(yp.GoogleAccountWorker(None)) == [("error", "Keine aktive Google-Sitzung", False)]


@pytest.mark.parametrize("info", [None, {}, [], "text"])
def test_account_empty_info_is_error(yp, info):
    yt = MagicMock()
    yt.get_account_info.return_value = info
    assert run_worker(yp.GoogleAccountWorker(yt)) == [("error", "Keine Kontoinformationen erhalten", False)]


def test_account_api_error(yp):
    yt = MagicMock()
    yt.get_account_info.side_effect = Exception("401 Unauthorized\nlanger Body")
    assert run_worker(yp.GoogleAccountWorker(yt)) == [("error", "401 Unauthorized", False)]


def test_account_downloads_avatar_atomically(yp, thumbs, urlopen, png):
    urlopen.response = FakeResponse(png)
    yt = MagicMock()
    raw = {"accountName": "Max", "channelHandle": "@../../max", "accountPhotoUrl": "https://yt3.ggpht.com/p"}
    yt.get_account_info.return_value = raw
    events = run_worker(yp.GoogleAccountWorker(yt))
    assert len(events) == 1 and events[0][0] == "finished"
    info = events[0][1]
    assert info["accountName"] == "Max" and info["channelHandle"] == "@../../max"
    avatar = yp.Path(info["avatar_path"])
    assert avatar.parent == thumbs and avatar.read_bytes() == png
    assert [p.name for p in thumbs.iterdir()] == [avatar.name]  # keine Temp-Datei übrig
    assert "avatar_path" not in raw  # Eingabe wird nicht verändert
    json.dumps(info)


@pytest.mark.parametrize("photo_url", ["file:///etc/passwd", "ftp://x/y.png", None, 42])
def test_account_rejects_non_http_avatar_url(yp, thumbs, urlopen, png, photo_url):
    urlopen.response = FakeResponse(png)
    yt = MagicMock()
    yt.get_account_info.return_value = {"accountName": "Max", "channelHandle": None, "accountPhotoUrl": photo_url}
    events = run_worker(yp.GoogleAccountWorker(yt))
    assert events[0][0] == "finished" and "avatar_path" not in events[0][1]
    assert urlopen.calls == [] and list(thumbs.iterdir()) == []


def test_account_avatar_not_an_image_is_not_cached(yp, thumbs, urlopen):
    urlopen.response = FakeResponse(b"<html>Login</html>")
    yt = MagicMock()
    yt.get_account_info.return_value = {"accountName": "Max", "accountPhotoUrl": "https://yt3.ggpht.com/y"}
    events = run_worker(yp.GoogleAccountWorker(yt))
    assert events[0][0] == "finished" and "avatar_path" not in events[0][1]
    assert list(thumbs.iterdir()) == []


def test_account_avatar_download_error_still_finishes(yp, thumbs, urlopen):
    urlopen.exc = OSError("offline")
    yt = MagicMock()
    yt.get_account_info.return_value = {"accountName": "Max", "accountPhotoUrl": "https://yt3.ggpht.com/y"}
    events = run_worker(yp.GoogleAccountWorker(yt))
    assert events == [("finished", {"accountName": "Max", "accountPhotoUrl": "https://yt3.ggpht.com/y"})]


def test_account_corrupt_cached_avatar_is_redownloaded(yp, thumbs, urlopen, png):
    (thumbs / f"google_avatar_{yp._cache_file_stem('@max')}.png").write_bytes(b"abgeschnitten")
    urlopen.response = FakeResponse(png)
    yt = MagicMock()
    yt.get_account_info.return_value = {"channelHandle": "@max", "accountPhotoUrl": "https://yt3.ggpht.com/y"}
    events = run_worker(yp.GoogleAccountWorker(yt))
    assert (thumbs / f"google_avatar_{yp._cache_file_stem('@max')}.png").read_bytes() == png
    assert events[0][1]["avatar_path"] == str(thumbs / f"google_avatar_{yp._cache_file_stem('@max')}.png")


def test_account_valid_cached_avatar_is_reused(yp, thumbs, urlopen, png):
    (thumbs / f"google_avatar_{yp._cache_file_stem('@max')}.png").write_bytes(png)
    yt = MagicMock()
    yt.get_account_info.return_value = {"channelHandle": "@max", "accountPhotoUrl": "https://yt3.ggpht.com/y"}
    events = run_worker(yp.GoogleAccountWorker(yt))
    assert urlopen.calls == []
    assert events[0][1]["avatar_path"] == str(thumbs / f"google_avatar_{yp._cache_file_stem('@max')}.png")


def test_account_info_is_json_serialisable(yp, thumbs, urlopen):
    urlopen.exc = OSError("offline")
    yt = MagicMock()
    yt.get_account_info.return_value = {
        "accountName": 123, "channelHandle": ["@x"], "accountPhotoUrl": "https://yt3.ggpht.com/y",
        "obj": object(), "avatar_path": "/etc/passwd",
    }
    events = run_worker(yp.GoogleAccountWorker(yt))
    info = events[0][1]
    json.dumps(info)
    assert "obj" not in info and "channelHandle" not in info and "avatar_path" not in info


# ---------------------------------------------------------------------------
# Bibliotheks-Worker (Playlists, Alben, Lieblingslieder)
# ---------------------------------------------------------------------------
MESSY_TRACKS = [
    None,
    "kaputt",
    {"videoId": None, "title": "nicht verfügbar", "artists": None},
    {"title": "Podcast-Episode ohne videoId"},
    {"videoId": "", "title": "leer"},
    {"videoId": 5, "title": "falscher Typ"},
    {"videoId": VID, "title": None, "artists": None, "thumbnails": None, "duration": None,
     "duration_seconds": None},
    {"videoId": VID2, "title": "Gut", "artists": [{"name": "A", "id": "1"}, {"name": None}, None, "x"],
     "thumbnails": [], "duration_seconds": 125},
    {"videoId": "ccccccccccc", "title": "Mit Bild", "artists": [],
     "thumbnails": [{"url": "file:///etc/passwd"}, None, {"url": "https://lh3.googleusercontent.com/x", "width": 60}],
     "duration": "3:21", "album": {"name": "Album"}},
]


def _assert_clean_tracks(tracks):
    assert [t["videoId"] for t in tracks] == [VID, VID2, "ccccccccccc"]
    assert tracks[0]["title"] == "Unbekannter Titel"
    assert tracks[0]["artists"] == [] and tracks[0]["thumbnails"] == []
    assert not tracks[0].get("duration")
    assert tracks[1]["artists"] == [{"name": "A", "id": "1"}]
    assert tracks[1]["duration"] == "2:05"
    assert tracks[2]["thumbnails"] == [{"url": "https://lh3.googleusercontent.com/x", "width": 60}]
    assert tracks[2]["duration"] == "3:21" and tracks[2]["album"] == {"name": "Album"}
    # Genau die Ausdrücke, die das Hauptfenster auf die Daten anwendet
    for t in tracks:
        ", ".join([a.get("name", "") for a in t.get("artists", [])])
        if t.get("thumbnails"):
            t["thumbnails"][-1].get("url", "")
        assert isinstance(t.get("duration") or "--:--", str)


def test_liked_songs_are_cleaned(yp):
    yt = MagicMock()
    yt.get_liked_songs.return_value = {"tracks": list(MESSY_TRACKS)}
    events = run_worker(yp.LikedSongsWorker(yt))
    assert len(events) == 1 and events[0][0] == "finished"
    _assert_clean_tracks(events[0][1])
    assert yt.get_liked_songs.call_args.kwargs["limit"] > 200


@pytest.mark.parametrize("raw,kind", [
    ({"tracks": None}, "finished"),
    ({}, "finished"),
    (None, "error"),
    ([], "error"),
])
def test_liked_songs_odd_responses(yp, raw, kind):
    yt = MagicMock()
    yt.get_liked_songs.return_value = raw
    events = run_worker(yp.LikedSongsWorker(yt))
    assert len(events) == 1 and events[0][0] == kind
    if kind == "finished":
        assert events[0][1] == []


def test_playlist_tracks_are_cleaned(yp):
    yt = MagicMock()
    yt.get_playlist.return_value = {"title": None, "tracks": list(MESSY_TRACKS), "trackCount": 9}
    events = run_worker(yp.PlaylistTracksWorker(yt, "PL123"))
    assert len(events) == 1 and events[0][0] == "finished"
    data = events[0][1]
    assert data["title"] == "Playlist" and data["trackCount"] == 9
    data["title"].upper()
    _assert_clean_tracks(data["tracks"])
    assert yt.get_playlist.call_args.args == ("PL123",)
    assert yt.get_playlist.call_args.kwargs["limit"] > 200


def test_album_tracks_are_cleaned(yp):
    yt = MagicMock()
    yt.get_album.return_value = {"title": "LP", "artists": None, "tracks": list(MESSY_TRACKS)}
    events = run_worker(yp.AlbumTracksWorker(yt, "MPREb_1"))
    data = events[0][1]
    assert events[0][0] == "finished" and data["title"] == "LP" and data["artists"] == []
    _assert_clean_tracks(data["tracks"])
    yt.get_album.assert_called_once_with("MPREb_1")


@pytest.mark.parametrize("cls,method,bad_id,msg", [
    ("PlaylistTracksWorker", "get_playlist", None, "Ungültige Playlist-ID"),
    ("PlaylistTracksWorker", "get_playlist", "  ", "Ungültige Playlist-ID"),
    ("AlbumTracksWorker", "get_album", None, "Ungültige Album-ID"),
    ("AlbumTracksWorker", "get_album", 7, "Ungültige Album-ID"),
])
def test_detail_workers_reject_missing_id(yp, cls, method, bad_id, msg):
    yt = MagicMock()
    events = run_worker(getattr(yp, cls)(yt, bad_id))
    assert events == [("error", msg, False)]
    getattr(yt, method).assert_not_called()


@pytest.mark.parametrize("cls,method", [
    ("PlaylistTracksWorker", "get_playlist"),
    ("AlbumTracksWorker", "get_album"),
])
def test_detail_workers_non_dict_response_is_error(yp, cls, method):
    yt = MagicMock()
    getattr(yt, method).return_value = None
    events = run_worker(getattr(yp, cls)(yt, "id1"))
    assert len(events) == 1 and events[0][0] == "error" and events[0][1]


def test_playlists_are_cleaned_and_not_truncated(yp):
    yt = MagicMock()
    yt.get_library_playlists.return_value = [
        None,
        {"title": "ohne id"},
        {"playlistId": None, "title": "None-id"},
        {"playlistId": "PL1", "title": None, "thumbnails": None, "count": None},
        {"playlistId": "PL1", "title": "Duplikat"},
        {"playlistId": "LM", "title": "Lieblingslieder", "thumbnails": [{"url": "https://yt3.ggpht.com/y"}], "count": 12},
    ]
    events = run_worker(yp.PlaylistsWorker(yt))
    assert len(events) == 1 and events[0][0] == "finished"
    playlists = events[0][1]
    assert [p["playlistId"] for p in playlists] == ["PL1", "LM"]
    assert playlists[0]["title"] == "Unbenannte Playlist"
    assert playlists[0]["thumbnails"] == [] and playlists[0]["count"] == ""
    assert playlists[1]["count"] == "12"
    assert yt.get_library_playlists.call_args.kwargs == {"limit": yp.LIBRARY_COLLECTION_LIMIT}


def test_albums_are_cleaned_and_not_truncated(yp):
    yt = MagicMock()
    yt.get_library_albums.return_value = [
        {"browseId": None, "title": "kaputt"},
        {"title": "ohne browseId"},
        {"browseId": "MPREb_1", "title": None, "artists": None, "year": None, "thumbnails": []},
        {"browseId": "MPREb_2", "title": "B", "artists": [{"name": "X"}], "year": "1999",
         "thumbnails": [{"url": "//lh3.googleusercontent.com/a"}]},
    ]
    events = run_worker(yp.AlbumsWorker(yt))
    albums = events[0][1]
    assert events[0][0] == "finished" and [a["browseId"] for a in albums] == ["MPREb_1", "MPREb_2"]
    assert albums[0]["title"] == "Unbekanntes Album" and albums[0]["artists"] == [] and albums[0]["year"] == ""
    assert albums[1]["thumbnails"] == [{"url": "https://lh3.googleusercontent.com/a"}]
    # Ausdruck aus on_albums_loaded darf nie None liefern
    for a in albums:
        uploader = ", ".join([art.get("name", "") for art in a.get("artists", [])]) or a.get("year", "")
        assert isinstance(uploader, str)
    assert yt.get_library_albums.call_args.kwargs == {"limit": yp.LIBRARY_COLLECTION_LIMIT}


@pytest.mark.parametrize("cls,method", [
    ("PlaylistsWorker", "get_library_playlists"),
    ("AlbumsWorker", "get_library_albums"),
])
def test_collection_workers_none_response_is_empty_list(yp, cls, method):
    yt = MagicMock()
    getattr(yt, method).return_value = None
    assert run_worker(getattr(yp, cls)(yt)) == [("finished", [])]


LIBRARY_WORKERS = [
    ("PlaylistsWorker", "get_library_playlists", ()),
    ("PlaylistTracksWorker", "get_playlist", ("PL1",)),
    ("AlbumsWorker", "get_library_albums", ()),
    ("AlbumTracksWorker", "get_album", ("MPREb_1",)),
    ("LikedSongsWorker", "get_liked_songs", ()),
]


@pytest.mark.parametrize("cls,method,args", LIBRARY_WORKERS)
def test_library_workers_api_error_emits_exactly_one_error(yp, cls, method, args):
    yt = MagicMock()
    getattr(yt, method).side_effect = Exception("Server returned HTTP 401: Unauthorized.\n{...}")
    events = run_worker(getattr(yp, cls)(yt, *args))
    assert events == [("error", "Server returned HTTP 401: Unauthorized.", False)]


@pytest.mark.parametrize("cls,method,args", LIBRARY_WORKERS)
def test_library_workers_without_session(yp, cls, method, args):
    events = run_worker(getattr(yp, cls)(None, *args))
    assert events == [("error", "Keine aktive Google-Sitzung", False)]


def test_yt_calls_are_serialised(yp):
    """Zwei Worker dürfen die gemeinsame YTMusic-Instanz nicht gleichzeitig benutzen."""
    state = {"active": 0, "max": 0}
    guard = threading.Lock()
    both_started = threading.Barrier(2, timeout=5)

    def slow_call(*a, **kw):
        with guard:
            state["active"] += 1
            state["max"] = max(state["max"], state["active"])
        threading.Event().wait(0.05)
        with guard:
            state["active"] -= 1
        return []

    yt = MagicMock()
    yt.get_library_playlists.side_effect = slow_call
    yt.get_library_albums.side_effect = slow_call
    workers = [yp.PlaylistsWorker(yt), yp.AlbumsWorker(yt)]

    def go(w):
        both_started.wait()
        w.run()

    threads = [threading.Thread(target=go, args=(w,)) for w in workers]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    assert state["max"] == 1


def test_running_worker_survives_losing_its_reference(yp, qapp):
    """Ein überschriebenes Worker-Attribut darf den laufenden QThread nicht zerstören."""
    release = threading.Event()
    started = threading.Event()

    def blocking(*a, **kw):
        started.set()
        release.wait(5)
        return []

    yt = MagicMock()
    yt.get_library_playlists.side_effect = blocking
    worker = yp.PlaylistsWorker(yt)
    worker.start()
    assert started.wait(5)
    assert worker in yp._ACTIVE_WORKERS
    del worker
    gc.collect()
    alive = [w for w in yp._ACTIVE_WORKERS if isinstance(w, yp.PlaylistsWorker)]
    assert len(alive) == 1 and alive[0].isRunning()
    release.set()
    assert alive[0].wait(5000)

    # Beim nächsten Start werden beendete Worker wieder freigegeben
    yt2 = MagicMock()
    yt2.get_library_albums.return_value = []
    nxt = yp.AlbumsWorker(yt2)
    nxt.start()
    assert nxt.wait(5000)
    assert alive[0] not in yp._ACTIVE_WORKERS


# ---------------------------------------------------------------------------
# ThumbnailLoader
# ---------------------------------------------------------------------------
def run_loader(yp, url, track_id):
    calls = []
    yp.ThumbnailLoader(url, track_id, lambda tid, data: calls.append((tid, data))).run()
    return calls


def test_thumbnail_download_and_cache(yp, thumbs, urlopen, png):
    urlopen.response = FakeResponse(png)
    assert run_loader(yp, "https://i.ytimg.com/vi/x/hq.jpg", VID) == [(VID, png)]
    cache_file = yp.thumb_cache_path("track", VID, "https://i.ytimg.com/vi/x/hq.jpg")
    assert [p.name for p in thumbs.iterdir()] == [cache_file.name]
    assert cache_file.read_bytes() == png

    # Zweiter Aufruf kommt aus dem Cache
    urlopen.calls.clear()
    assert run_loader(yp, "https://i.ytimg.com/vi/x/hq.jpg", VID) == [(VID, png)]
    assert urlopen.calls == []


@pytest.mark.parametrize("url", [
    "file:///etc/passwd", "ftp://example.com/x.png", "data:image/png;base64,AAAA", "/etc/passwd", "", None, 5,
])
def test_thumbnail_rejects_non_http_urls(yp, thumbs, urlopen, png, url):
    urlopen.response = FakeResponse(png)
    assert run_loader(yp, url, VID) == []
    assert urlopen.calls == [] and list(thumbs.iterdir()) == []


def test_thumbnail_local_file_is_not_read_into_cache(yp, thumbs, tmp_path, png):
    """Ohne Mock: eine file://-URL darf wirklich nichts in den Cache kopieren."""
    secret = tmp_path / "geheim.png"
    secret.write_bytes(png)
    assert run_loader(yp, secret.as_uri(), VID) == []
    assert list(thumbs.iterdir()) == []


def test_thumbnail_redirect_to_other_scheme_is_rejected(yp, thumbs, urlopen, png):
    urlopen.response = FakeResponse(png, url="ftp://intern/x.png")
    assert run_loader(yp, "https://i.ytimg.com/y.jpg", VID) == []
    assert list(thumbs.iterdir()) == []


def test_thumbnail_non_image_is_not_cached(yp, thumbs, urlopen):
    urlopen.response = FakeResponse(b"<html>429 Too Many Requests</html>")
    assert run_loader(yp, "https://i.ytimg.com/y.jpg", VID) == []
    assert list(thumbs.iterdir()) == []


def test_thumbnail_size_cap(yp, thumbs, urlopen, png, monkeypatch):
    monkeypatch.setattr(yp, "IMAGE_MAX_BYTES", len(png) - 1)
    urlopen.response = FakeResponse(png)
    assert yp._fetch_image_bytes("https://i.ytimg.com/y.jpg", max_bytes=len(png) - 1) is None
    urlopen.response = FakeResponse(png, headers={"Content-Length": str(10**9)})
    assert yp._fetch_image_bytes("https://i.ytimg.com/y.jpg", max_bytes=len(png) + 10) is None
    assert list(thumbs.iterdir()) == []


def test_thumbnail_truncated_download_is_not_cached(yp, thumbs, urlopen, png):
    urlopen.response = FakeResponse(png, headers={"Content-Length": str(len(png) + 100)})
    assert run_loader(yp, "https://i.ytimg.com/y.jpg", VID) == []
    assert list(thumbs.iterdir()) == []


@pytest.mark.parametrize("cached", [b"", b"kein bild", b"\xff\xd8\xff"])
def test_thumbnail_corrupt_cache_is_redownloaded(yp, thumbs, urlopen, png, cached):
    cache_file = yp.thumb_cache_path("track", VID, "https://i.ytimg.com/y.jpg")
    cache_file.write_bytes(cached)
    urlopen.response = FakeResponse(png)
    assert run_loader(yp, "https://i.ytimg.com/y.jpg", VID) == [(VID, png)]
    assert cache_file.read_bytes() == png


def test_thumbnail_corrupt_cache_and_failed_download(yp, thumbs, urlopen):
    yp.thumb_cache_path("track", VID, "https://i.ytimg.com/y.jpg").write_bytes(b"")
    urlopen.exc = OSError("offline")
    assert run_loader(yp, "https://i.ytimg.com/y.jpg", VID) == []


def test_thumbnail_write_failure_leaves_no_partial_file(yp, thumbs, urlopen, png, monkeypatch):
    urlopen.response = FakeResponse(png)

    def boom(src, dst):
        raise OSError("Platte voll")

    monkeypatch.setattr(yp.os, "replace", boom)
    # Daten werden trotzdem geliefert, aber nichts Halbfertiges bleibt liegen
    assert run_loader(yp, "https://i.ytimg.com/y.jpg", VID) == [(VID, png)]
    assert list(thumbs.iterdir()) == []


def test_thumbnail_id_cannot_escape_cache_dir(yp, thumbs, urlopen, png, tmp_path):
    urlopen.response = FakeResponse(png)
    evil = "../../ausbruch"
    assert run_loader(yp, "https://i.ytimg.com/y.jpg", evil) == [(evil, png)]
    files = [p for p in tmp_path.rglob("*") if p.is_file()]
    assert len(files) == 1 and files[0].parent == thumbs


@pytest.mark.parametrize("track_id", [None, "", 123, ["x"]])
def test_thumbnail_invalid_id_is_ignored(yp, thumbs, urlopen, png, track_id):
    urlopen.response = FakeResponse(png)
    assert run_loader(yp, "https://i.ytimg.com/y.jpg", track_id) == []
    assert urlopen.calls == []


def test_thumbnail_callback_exception_does_not_escape(yp, thumbs, urlopen, png, capsys, caplog):
    urlopen.response = FakeResponse(png)
    calls = []

    def boom(tid, data):
        calls.append((tid, data))
        raise RuntimeError("wrapped C/C++ object has been deleted")

    caplog.set_level(logging.DEBUG, logger="yplayer")
    # run() läuft im Thread-Pool: eine Ausnahme dort beendete das Programm
    assert yp.ThumbnailLoader("https://i.ytimg.com/y.jpg", VID, boom).run() is None
    assert calls == [(VID, png)]
    # Der Fehler wird gemeldet statt verschluckt ...
    assert capsys.readouterr().err == (
        "[YPlayer] Thumbnail konnte nicht geladen werden: RuntimeError: wrapped C/C++ object has been deleted\n")
    assert [r.getMessage() for r in caplog.records if "Thumbnail" in r.getMessage()] == [
        "Thumbnail konnte nicht geladen werden: RuntimeError: wrapped C/C++ object has been deleted"]
    # ... und das geladene Bild liegt trotzdem im Cache (der nächste Versuch braucht kein Netz)
    cache_file = yp.thumb_cache_path("track", VID, "https://i.ytimg.com/y.jpg")
    assert [p.name for p in thumbs.iterdir()] == [cache_file.name]
    assert cache_file.read_bytes() == png
