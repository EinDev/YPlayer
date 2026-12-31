"""Regressionstests zu den Befunden der Sicherheitsprüfung (Stand e0dfc92).

Jeder Abschnitt gehört zu einem Befund. Kein Test spricht das Netz, ein echtes
Discord, den Schlüsselbund oder das echte Home an (siehe conftest.py).
"""
import json
import os
import stat
import time

import pytest

from conftest import close_window

VID = "dQw4w9WgXcQ"
VID2 = "aaaaaaaaaaa"


@pytest.fixture
def data_files(yp):
    """Zustandsdateien vor und nach dem Test entfernen (samt Quarantäne-Kopien)."""
    files = [yp.FAVORITES_FILE, yp.HISTORY_FILE, yp.SETTINGS_FILE, yp.SESSION_FILE,
             yp.GOOGLE_ACCOUNT_FILE, yp.DISCORD_SESSION_FILE]

    def wipe():
        for f in files:
            f.unlink(missing_ok=True)
            f.with_name(f.name + ".corrupt").unlink(missing_ok=True)

    wipe()
    yield
    wipe()


# -----------------------------------------------------------------------------
# Befund 1: übergroße / manipulierte Titel-Metadaten
# -----------------------------------------------------------------------------
def test_normalize_track_caps_lengths_and_strips_control_characters(yp):
    track = yp.normalize_track({
        "id": VID,
        "title": "W\n" * 2_000_000,
        "uploader": "A\x00B\x1b[31mC\u2028D\x85E" + "x" * 5_000_000,
        "duration": "3:21\n" * 1000,
        "duration_sec": 201,
        "thumbnail": "https://i.ytimg.com/vi/x/hq.jpg",
        "geheim": "y" * 1_000_000,
    })
    assert set(track) == {"id", "title", "uploader", "duration", "duration_sec", "thumbnail"}
    assert len(track["title"]) <= yp.TRACK_TEXT_MAX and "\n" not in track["title"]
    assert len(track["uploader"]) <= yp.TRACK_TEXT_MAX
    assert track["uploader"].startswith("A B [31mC D E")
    assert track["duration"] == "3:21"
    assert len(json.dumps(track)) < 4096


def test_normalize_track_keeps_unicode_and_neutralises_bidi_overrides(yp):
    title = "Für Elise – 月光 🎹 שלום \u200fعربى e\u0301"
    assert yp.normalize_track({"id": VID, "title": title})["title"] == title
    spoof = yp.normalize_track({"id": VID, "title": "song\u202egpj.exe", "uploader": "\u2066a\u2069\u202db"})
    assert spoof["title"] == "songgpj.exe"
    assert spoof["uploader"] == "ab"
    # Ein einzelnes Surrogat ließe sich nicht als UTF-8 speichern
    assert yp.normalize_track({"id": VID, "title": "a\ud800b"})["title"] == "a b"


@pytest.mark.parametrize("bad_id", [None, "", 7, "kurz", VID + "x", "../../../etc", "a b c d e f", ["x"], {"$ne": 1}])
def test_normalize_track_requires_a_valid_video_id(yp, bad_id):
    assert yp.normalize_track({"id": bad_id, "title": "t"}) is None
    assert yp.normalize_tracks([{"id": bad_id, "title": "t"}, 5, None, [], "x"]) == []


@pytest.mark.parametrize("value,expected", [
    (125, 125), ("125", 125), (125.9, 125), (-5, 0), (None, 0), (True, 0), ("abc", 0),
    (float("nan"), 0), (float("inf"), 0), (float("-inf"), 0), (1e300, None), ("9" * 10000, 0), ([1], 0),
])
def test_duration_seconds_are_finite_non_negative_and_capped(yp, value, expected):
    track = yp.normalize_track({"id": VID, "duration_sec": value})
    if expected is None:
        expected = yp.TRACK_MAX_SECONDS
    assert track["duration_sec"] == expected
    assert isinstance(track["duration_sec"], int)


@pytest.mark.parametrize("value,expected", [
    ("3:21", "3:21"), ("1:02:03", "1:02:03"), (200, "3:20"), (None, "--:--"), ("PLAYLIST", "--:--"),
    ("<b>1:00</b>", "--:--"), (float("nan"), "--:--"), (["1:00"], "--:--"), ("9" * 500, "--:--"),
])
def test_duration_text_is_validated(yp, value, expected):
    assert yp.normalize_track({"id": VID, "duration": value})["duration"] == expected


@pytest.mark.parametrize("thumb", [
    5, None, ["x"], "file:///etc/passwd", "http://i.ytimg.com/x.jpg", "https://127.0.0.1/x",
    "https://evil.example/x.jpg", "https://i.ytimg.com/" + "a" * 5000,
])
def test_thumbnail_must_be_a_short_https_url_of_a_known_host(yp, thumb):
    assert yp.normalize_track({"id": VID, "thumbnail": thumb})["thumbnail"] == ""


def test_search_results_go_through_the_shared_normaliser(yp):
    track = yp.SearchWorker._normalize_entry({
        "id": VID, "title": "T\u202e" + "x" * 100_000, "uploader": None, "channel": "K\nanal" * 1000,
        "duration": float("inf"), "thumbnail": "https://evil.example/x.jpg", "extra": "y" * 100_000,
    })
    assert set(track) == {"id", "title", "uploader", "duration", "duration_sec", "thumbnail"}
    assert len(track["title"]) <= yp.TRACK_TEXT_MAX and "\u202e" not in track["title"]
    assert len(track["uploader"]) <= yp.TRACK_TEXT_MAX and "\n" not in track["uploader"]
    assert track["duration"] == "--:--" and track["duration_sec"] == 0
    assert track["thumbnail"] == f"https://i.ytimg.com/vi/{VID}/hqdefault.jpg"
    assert yp.SearchWorker._normalize_entry({"id": "PLplaylist", "title": "t"}) is None


def test_library_tracks_and_collections_are_capped(yp, qapp, window, monkeypatch):
    monkeypatch.setattr(window.thumb_pool, "start", lambda task, *a: None, raising=False)
    raw = yp._clean_ytm_tracks([{
        "videoId": VID, "title": "T\n" * 500_000, "duration": "1:00\x00",
        "artists": [{"name": "N\u202e" + "n" * 500_000}], "thumbnails": [],
    }, {"videoId": "kurz", "title": "ungültig"}])
    assert len(raw) == 1 and len(raw[0]["title"]) <= yp.TRACK_TEXT_MAX
    tracks = window._convert_ytm_tracks(raw)
    assert [t["id"] for t in tracks] == [VID]
    assert len(tracks[0]["uploader"]) <= yp.TRACK_TEXT_MAX and "\u202e" not in tracks[0]["uploader"]
    assert tracks[0]["duration"] == "1:00"
    # Auch ohne Vorreinigung im Worker liefert die Umwandlung nur begrenzte Titel
    direct = window._convert_ytm_tracks([{"videoId": VID, "title": "x" * 10_000}, {"videoId": "../x", "title": "t"}])
    assert len(direct) == 1 and len(direct[0]["title"]) <= yp.TRACK_TEXT_MAX

    items = yp._clean_ytm_collection(
        [{"playlistId": "PL1", "title": "P\n" * 500_000, "count": "9" * 5000}], "playlistId", "Unbenannt")
    assert len(items[0]["title"]) <= yp.TRACK_TEXT_MAX and "\n" not in items[0]["title"]
    assert len(items[0]["count"]) <= yp.TRACK_SHORT_TEXT_MAX
    detail = yp._clean_ytm_detail({"title": "D" * 10_000, "tracks": []}, "Playlist")
    assert len(detail["title"]) <= yp.TRACK_TEXT_MAX


def test_huge_title_in_history_does_not_slow_down_the_start(yp, qapp, data_files):
    yp.HISTORY_FILE.write_text(json.dumps([
        {"id": VID, "title": "W\n" * 1_500_000, "uploader": "u", "duration": "1:00", "thumbnail": ""},
        {"id": "../../../etc/passwd", "title": "x"},
    ]), encoding="utf-8")
    started = time.perf_counter()
    win = yp.YPlayerWindow()
    try:
        win.show()
        qapp.processEvents()
        elapsed = time.perf_counter() - started
        assert [h["id"] for h in win.history] == [VID]
        assert len(win.history[0]["title"]) <= yp.TRACK_TEXT_MAX
        # Vor der Korrektur: mehrere Sekunden (4 MB mit Zeilenumbrüchen: 21 s)
        assert elapsed < 3.0
    finally:
        close_window(win)


def test_load_json_quarantines_oversized_files(yp, tmp_path, monkeypatch):
    monkeypatch.setattr(yp, "JSON_MAX_BYTES", 1000)
    ok = tmp_path / "ok.json"
    ok.write_text(json.dumps(["x" * 900]), encoding="utf-8")
    assert yp.load_json(ok, []) == ["x" * 900]
    big = tmp_path / "history.json"
    big.write_text(json.dumps(["x" * 2000]), encoding="utf-8")
    assert yp.load_json(big, []) == []
    assert not big.exists()
    assert (tmp_path / "history.json.corrupt").stat().st_size > 1000


def test_json_size_limit_leaves_room_for_a_full_favourites_list(yp):
    """Eine von YPlayer selbst geschriebene Datei darf nie an der Größengrenze scheitern."""
    worst = yp.normalize_track({
        "id": VID, "title": "\U0001f3b5" * 1000, "uploader": "\U0001f3b5" * 1000, "duration": "99:59:59",
        "duration_sec": 10 ** 9, "thumbnail": "https://i.ytimg.com/" + "a" * (yp.TRACK_URL_MAX - 20),
    })
    assert worst["thumbnail"]
    size = len(json.dumps([worst] * yp.FAVORITES_MAX, indent=2, ensure_ascii=False).encode("utf-8"))
    assert size < yp.JSON_MAX_BYTES


def test_favourites_and_history_counts_are_capped(yp, qapp, data_files, monkeypatch):
    monkeypatch.setattr(yp, "FAVORITES_MAX", 5)
    monkeypatch.setattr(yp, "HISTORY_MAX", 3)
    many = [{"id": f"vid{i:08d}", "title": f"t{i}"} for i in range(50)]
    yp.FAVORITES_FILE.write_text(json.dumps(many), encoding="utf-8")
    yp.HISTORY_FILE.write_text(json.dumps(many), encoding="utf-8")
    win = yp.YPlayerWindow()
    try:
        assert [f["id"] for f in win.favorites] == [m["id"] for m in many[:5]]
        assert len(win.history) == 3
        # Eine volle Liste nimmt nichts mehr auf (und verliert dabei nichts) ...
        win.toggle_favorite({"id": VID, "title": "neu", "uploader": "u"})
        assert len(win.favorites) == 5 and VID not in [f["id"] for f in win.favorites]
        assert "voll" in win.lbl_stream_status.text()
        # ... Entfernen geht weiterhin
        win.toggle_favorite(win.favorites[0])
        assert len(win.favorites) == 4
        win.add_to_history({"id": VID, "title": "neu", "uploader": "u"})
        assert len(win.history) == 3 and win.history[0]["id"] == VID
    finally:
        close_window(win)


def test_google_account_file_is_capped(yp):
    info = yp.YPlayerWindow._sanitize_google_account({
        "accountName": "<b>x</b>\n" * 500_000, "channelHandle": {"a": 1}, "avatar_path": "/etc/passwd",
        "accountPhotoUrl": "https://yt3.ggpht.com/" + "a" * 100_000, "x" * 5000: "y", 5: "z",
    })
    assert set(info) == {"accountName", "accountPhotoUrl"}
    assert len(info["accountName"]) <= yp.ACCOUNT_TEXT_MAX and "\n" not in info["accountName"]
    assert len(info["accountPhotoUrl"]) <= yp.TRACK_URL_MAX


# -----------------------------------------------------------------------------
# Befund 2: Cache-Verzeichnisse und -Dateien nur für den eigenen Benutzer
# -----------------------------------------------------------------------------
posix_only = pytest.mark.skipif(os.name != "posix", reason="Dateirechte gibt es nur unter POSIX")


def mode_of(path):
    return stat.S_IMODE(os.lstat(path).st_mode)


@pytest.fixture
def umask_022():
    old = os.umask(0o022)
    yield
    os.umask(old)


@pytest.fixture
def app_dirs(yp, tmp_path, monkeypatch):
    """Eigene Daten- und Cache-Ordner für einen Test (die echten bleiben unberührt)."""
    data, cache = tmp_path / "data", tmp_path / "cache" / "yplayer"
    monkeypatch.setattr(yp, "DATA_DIR", data)
    monkeypatch.setattr(yp, "CACHE_DIR", cache)
    monkeypatch.setattr(yp, "CACHE_THUMBS", cache / "thumbs")
    monkeypatch.setattr(yp, "CACHE_AUDIO", cache / "audio")
    monkeypatch.setattr(yp, "PRIVATE_FILES", ())
    monkeypatch.setattr(yp, "STARTUP_WARNINGS", [])
    return cache


@posix_only
def test_cache_directories_are_created_private(yp, app_dirs, umask_022):
    yp.ensure_app_dirs()
    for directory in (yp.DATA_DIR, yp.CACHE_DIR, yp.CACHE_THUMBS, yp.CACHE_AUDIO):
        assert mode_of(directory) == 0o700, directory
    assert yp.STARTUP_WARNINGS == []


@posix_only
def test_existing_cache_directories_and_avatars_are_tightened(yp, app_dirs, umask_022, tmp_path):
    for directory in (yp.CACHE_THUMBS, yp.CACHE_AUDIO):
        directory.mkdir(parents=True)
        directory.chmod(0o755)
    yp.CACHE_DIR.chmod(0o755)
    avatars = [yp.CACHE_THUMBS / "google_avatar__somehandle.png", yp.CACHE_THUMBS / "discord_avatar_42.png"]
    for avatar in avatars:
        avatar.write_bytes(b"x")
        avatar.chmod(0o644)
    # Ein untergeschobener Symlink darf nicht dazu führen, dass fremde Dateien umgestellt werden
    outside = tmp_path / "fremd.txt"
    outside.write_text("x")
    outside.chmod(0o644)
    (yp.CACHE_THUMBS / "google_avatar_link.png").symlink_to(outside)

    yp.ensure_app_dirs()

    for directory in (yp.CACHE_DIR, yp.CACHE_THUMBS, yp.CACHE_AUDIO):
        assert mode_of(directory) == 0o700, directory
    assert [mode_of(a) for a in avatars] == [0o600, 0o600]
    assert mode_of(outside) == 0o644


@posix_only
def test_cache_files_written_by_the_app_are_private(yp, tmp_path, umask_022):
    target = tmp_path / "google_avatar__somehandle.png"
    assert yp._write_bytes_atomic(target, b"bild")
    assert target.read_bytes() == b"bild"
    assert mode_of(target) == 0o600
    # Überschreiben behält die engen Rechte und hinterlässt keine temporären Dateien
    target.chmod(0o644)
    assert yp._write_bytes_atomic(target, b"neu")
    assert mode_of(target) == 0o600
    assert [p.name for p in tmp_path.iterdir()] == [target.name]


@posix_only
def test_audio_files_written_by_ytdlp_are_private(yp, tmp_path, monkeypatch, umask_022):
    audio = tmp_path / "audio"
    audio.mkdir()
    monkeypatch.setattr(yp, "CACHE_AUDIO", audio)

    class FakeYDL:
        def __init__(self, params=None):
            self.params = params or {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def download(self, urls):
            with open(self.params["outtmpl"].replace("%(ext)s", "webm"), "wb") as fh:
                fh.write(b"\0" * 2048)

    monkeypatch.setattr(yp.yt_dlp, "YoutubeDL", FakeYDL)
    path = yp.download_audio_to_cache(VID)
    assert path == str(audio / f"{VID}.webm")
    assert mode_of(path) == 0o600
