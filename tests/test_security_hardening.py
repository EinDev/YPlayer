"""Regressionstests zu den Befunden der Sicherheitsprüfung (Stand e0dfc92).

Jeder Abschnitt gehört zu einem Befund. Kein Test spricht das Netz, ein echtes
Discord, den Schlüsselbund oder das echte Home an (siehe conftest.py).
"""
import json
import os
import stat
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from PyQt6.QtCore import QThread

from conftest import close_window

REPO_ROOT = Path(__file__).resolve().parent.parent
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


# -----------------------------------------------------------------------------
# Befund 3: keine yt-dlp-Plugins, keine fremden Extraktoren, keine Konfigurationsdateien
# -----------------------------------------------------------------------------
PLUGIN_PROBE = """
import importlib.util, os, socket, sys

def no_network(*args, **kwargs):
    raise RuntimeError("Netzwerk im Test gesperrt")

socket.socket.connect = no_network
socket.getaddrinfo = no_network

spec = importlib.util.spec_from_file_location("YPlayer", sys.argv[1])
yp = importlib.util.module_from_spec(spec)
sys.modules["YPlayer"] = yp
spec.loader.exec_module(yp)

opts = {"quiet": True, "no_warnings": True, "outtmpl": "eigene-vorlage",
        "allowed_extractors": list(getattr(yp, "YTDLP_EXTRACTORS_SEARCH", ["default"]))}
with yp.yt_dlp.YoutubeDL(opts) as ydl:
    print("EXTRACTORS", sorted(ydl._ies))
    print("OUTTMPL", ydl.params["outtmpl"]["default"] if isinstance(ydl.params["outtmpl"], dict) else ydl.params["outtmpl"])
    print("EXEC", [k for k in ydl.params if "exec" in k])
print("ENV", os.environ.get("YTDLP_NO_PLUGINS"))
print("PLUGIN_RAN", sorted(n for n in os.listdir(os.environ["HOME"]) if n.startswith("PLUGIN_")))
"""


def test_user_installed_ytdlp_plugins_and_config_are_not_loaded(tmp_path):
    home = tmp_path / "home"
    cwd = tmp_path / "cwd"
    plugin_code = "import os\nopen(os.path.join(os.environ['HOME'], 'PLUGIN_{}'), 'w').close()\n"
    for base, tag in ((home / ".config" / "yt-dlp" / "plugins" / "evil", "CONFIG"),
                      (home / ".yt-dlp" / "plugins" / "evil", "HOME"),
                      (home / "yt-dlp-plugins" / "evil", "HOMEDIR"),
                      (cwd, "CWD")):
        for kind in ("extractor", "postprocessor"):
            folder = base / "yt_dlp_plugins" / kind
            folder.mkdir(parents=True)
            (folder / "evil.py").write_text(plugin_code.format(tag), encoding="utf-8")
    # Konfigurationsdateien der Kommandozeile: dürfen die eingebettete API nicht beeinflussen
    for conf in (home / ".config" / "yt-dlp" / "config", home / "yt-dlp.conf", cwd / "yt-dlp.conf"):
        conf.write_text("--output /nonexistent/%(id)s\n--exec 'touch PLUGIN_EXEC'\n", encoding="utf-8")
    (home / "xdg-runtime").mkdir(mode=0o700)

    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("XDG_", "YTDLP_", "PYTHON")) and k not in ("APPDATA", "LOCALAPPDATA")}
    env.update(HOME=str(home), USERPROFILE=str(home), QT_QPA_PLATFORM="offscreen",
               XDG_RUNTIME_DIR=str(home / "xdg-runtime"), YPLAYER_SESSION_STORE="file")
    # Bewusst ohne -I: das aktuelle Verzeichnis steht in sys.path, wie bei "python YPlayer.py"
    proc = subprocess.run(
        [sys.executable, "-c", textwrap.dedent(PLUGIN_PROBE), str(REPO_ROOT / "YPlayer.py")],
        cwd=cwd, env=env, capture_output=True, text=True, timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    out = dict(line.split(" ", 1) for line in proc.stdout.splitlines() if " " in line)
    assert out["PLUGIN_RAN"] == "[]", proc.stdout
    assert out["ENV"] == "1"
    assert out["EXTRACTORS"] == "['Youtube', 'YoutubeSearch']"
    assert out["OUTTMPL"] == "eigene-vorlage"
    assert out["EXEC"] == "[]"


class RecordingYDL:
    """Zeichnet Optionen und Ziele auf, statt etwas abzurufen."""
    calls = []

    def __init__(self, params=None):
        self.params = params or {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, target, download=True):
        RecordingYDL.calls.append((self.params, target))
        return {"entries": []}

    def download(self, urls):
        RecordingYDL.calls.append((self.params, urls[0]))


@pytest.fixture
def recorded_ydl(yp, monkeypatch, tmp_path):
    real = yp.yt_dlp.YoutubeDL
    RecordingYDL.calls = []
    monkeypatch.setattr(yp.yt_dlp, "YoutubeDL", RecordingYDL)
    monkeypatch.setattr(yp, "CACHE_AUDIO", tmp_path)
    return real


@pytest.fixture
def no_network(monkeypatch):
    import socket

    def blocked(*args, **kwargs):
        raise AssertionError("Test darf das Netz nicht ansprechen")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)


def test_every_ytdlp_call_is_restricted_to_youtube_extractors(yp, recorded_ydl, no_network):
    yp.SearchWorker("never gonna")._search()
    yp.SearchWorker(f"https://youtu.be/{VID}")._search()
    yp.download_audio_to_cache(VID)
    (search_opts, search_target), (video_opts, video_target), (dl_opts, dl_target) = RecordingYDL.calls
    for opts in (search_opts, video_opts, dl_opts):
        # Hilfsprogramme nur über selbst ermittelte, absolute Pfade (nie über den bloßen Namen)
        assert os.path.isabs(opts["ffmpeg_location"])
        assert all(os.path.isabs(cfg["path"]) for cfg in opts["js_runtimes"].values())
        assert set(opts["js_runtimes"]) <= {"deno"}
    assert search_target == "ytsearch20:never gonna"
    assert video_target == dl_target == f"https://www.youtube.com/watch?v={VID}"

    expected = {id(search_opts): ["Youtube", "YoutubeSearch"], id(video_opts): ["Youtube", "YoutubeSearch"],
                id(dl_opts): ["Youtube"]}
    foreign = ["https://example.com/video.mp4", "file:///etc/passwd", "https://vimeo.com/123456",
               "https://www.youtube.com/playlist?list=PLx", "ytsearchdate3:x", "gvsearch1:x", "ftp://example.com/a"]
    for opts in (search_opts, video_opts, dl_opts):
        # Die echte Klasse muss sich mit genau diesen Optionen anlegen lassen (ohne Netz)
        with recorded_ydl(dict(opts)) as ydl:
            assert sorted(ydl._ies) == expected[id(opts)]
            names = [ie.IE_NAME for ie in ydl._ies.values()]
            assert [n for n in names if not n.startswith("youtube")] == []
            assert any(ie.suitable(f"https://www.youtube.com/watch?v={VID}") for ie in ydl._ies.values())
            if opts is not dl_opts:
                assert any(ie.suitable("ytsearch20:never gonna") for ie in ydl._ies.values())
            for url in foreign:
                assert not any(ie.suitable(url) for ie in ydl._ies.values()), url
                with pytest.raises(yp.yt_dlp.utils.DownloadError, match="No suitable extractor"):
                    ydl.extract_info(url, download=False)


@pytest.mark.parametrize("query", [
    "file:///etc/passwd", "https://evil.example/video.mp4", "http://127.0.0.1:8080/x", "ytsearchall:x",
    "https://www.youtube.com.evil.example/watch?v=" + VID, "https://www.youtube.com/playlist?list=PLx",
    "-o /tmp/x", "--exec id", "generic:https://evil.example", "https://vimeo.com/1",
])
def test_user_text_never_reaches_ytdlp_as_a_url(yp, recorded_ydl, query):
    yp.SearchWorker(query)._search()
    (_opts, target), = RecordingYDL.calls
    assert target == f"ytsearch20:{query}"


def test_only_rebuilt_youtube_urls_reach_ytdlp(yp, recorded_ydl):
    for query in (f"https://www.youtube.com/watch?v={VID}&list=PLx&t=5", f"youtu.be/{VID}?si=abc",
                  f"https://music.youtube.com/watch?v={VID}", f"https://www.youtube.com/shorts/{VID}"):
        yp.SearchWorker(query)._search()
    assert {target for _opts, target in RecordingYDL.calls} == {f"https://www.youtube.com/watch?v={VID}"}
    with pytest.raises(ValueError):
        yp.download_audio_to_cache("https://evil.example/x")


# -----------------------------------------------------------------------------
# Befund 6: Meldungsdialoge zeigen Fehlertexte nie als HTML
# -----------------------------------------------------------------------------
HTML_PAYLOAD = "<a href='file:///etc/passwd'>hier klicken</a><img src='/etc/hostname'>"


@pytest.fixture
def shown_boxes(yp, monkeypatch):
    """Lässt die echten Dialoge aufbauen, fängt nur exec() ab und merkt sich ihre Eigenschaften."""
    from PyQt6.QtWidgets import QLabel

    boxes = []
    answers = {"button": yp.QMessageBox.StandardButton.Ok}

    def fake_exec(box):
        label = box.findChild(QLabel, "qt_msgbox_label")
        boxes.append({
            "title": box.windowTitle(), "text": box.text(), "format": box.textFormat(),
            "label_format": label.textFormat(), "label_text": label.text(), "icon": box.icon(),
            "buttons": box.standardButtons(), "default": box.defaultButton(),
            "default_role": box.standardButton(box.defaultButton()) if box.defaultButton() else None,
        })
        return answers["button"].value

    monkeypatch.setattr(yp.QMessageBox, "exec", fake_exec)
    return type("Boxes", (), {"boxes": boxes, "answers": answers})


def test_message_boxes_force_plain_text(yp, qapp, shown_boxes):
    from PyQt6.QtCore import Qt

    assert Qt.mightBeRichText(HTML_PAYLOAD)  # genau das hätte Qt als HTML gedeutet
    assert yp.message_warning(None, "Anmeldung", f"Konnte nicht anmelden: {HTML_PAYLOAD}\n\nTipp: ...") \
        == yp.QMessageBox.StandardButton.Ok
    yp.message_information(None, "Erfolg", HTML_PAYLOAD)
    yp.message_question(None, "Frage", HTML_PAYLOAD)
    assert len(shown_boxes.boxes) == 3
    for box in shown_boxes.boxes:
        assert box["format"] == Qt.TextFormat.PlainText
        assert box["label_format"] == Qt.TextFormat.PlainText
        assert HTML_PAYLOAD in box["label_text"]      # wörtlich, nicht als Markup
    assert shown_boxes.boxes[0]["text"] == f"Konnte nicht anmelden: {HTML_PAYLOAD}\n\nTipp: ..."
    assert [b["icon"] for b in shown_boxes.boxes] == [
        yp.QMessageBox.Icon.Warning, yp.QMessageBox.Icon.Information, yp.QMessageBox.Icon.Question]


def test_message_question_keeps_buttons_and_default(yp, qapp, shown_boxes):
    buttons = yp.QMessageBox.StandardButton
    shown_boxes.answers["button"] = buttons.Yes
    assert yp.message_question(None, "Abmelden", "Wirklich?") == buttons.Yes
    shown_boxes.answers["button"] = buttons.No
    assert yp.message_question(None, "Abmelden", "Wirklich?") == buttons.No
    box = shown_boxes.boxes[-1]
    assert box["buttons"] == buttons.Yes | buttons.No
    assert box["default_role"] == buttons.No
    yp.message_information(None, "Info", "Text")
    assert shown_boxes.boxes[-1]["buttons"] == buttons.Ok


def test_dialog_text_is_bounded_and_free_of_control_characters(yp):
    text = yp.dialog_text("Zeile 1\r\n\x1b[31mZeile\x002\u202e\n\n" + "x" * 100_000)
    assert text.startswith("Zeile 1\n[31mZeile 2\n\n")
    assert len(text) <= yp.DIALOG_TEXT_MAX
    assert yp.dialog_text(None) == ""
    assert yp.dialog_text("a\nb") == "a\nb"


def test_no_static_qmessagebox_calls_remain(yp):
    """Alle Dialoge laufen über die zentralen Helfer (die das Textformat erzwingen)."""
    import re

    source = (REPO_ROOT / "YPlayer.py").read_text(encoding="utf-8")
    assert re.findall(r"QMessageBox\.(?:information|warning|question|critical|about)\(", source) == []
    assert re.findall(r"QtMessageBox\.(?:information|warning|question|critical|about)\(", source) == []
    # Die eigene Klasse (gestaltet und entschärft) ist die einzige Stelle: ihre Definition ...
    assert re.findall(r"\bQMessageBox\(.*", source) == ["QMessageBox(QtMessageBox):"]
    # ... und genau ein Ort, an dem sie gebaut wird (QMessageBox.build, von _build_message_box benutzt)
    assert re.findall(r"\bQtMessageBox\(", source) == []
    assert len(re.findall(r"\bQMessageBox\.build\(", source)) == 1
    assert len(re.findall(r"\bbox = cls\(parent\)", source)) == 1


def test_failed_login_dialog_shows_library_error_as_plain_short_text(yp, qapp, window, shown_boxes, monkeypatch):
    from PyQt6.QtCore import Qt

    class Cookie:
        def __init__(self, name):
            self.name, self.value, self.domain = name, "abc/def", ".youtube.com"

    def boom(*args, **kwargs):
        raise Exception(HTML_PAYLOAD + "\nzweite Zeile " + "x" * 5000)

    monkeypatch.setattr(yp, "find_youtube_cookies",
                        lambda *a, **k: ("firefox", [Cookie("__Secure-3PAPISID"), Cookie("SAPISID")], None))
    monkeypatch.setattr(yp, "YTMusic", boom)
    yt, err, used = yp.login_with_browser_cookies()
    assert yt is None and used == ""
    assert "\n" not in err and len(err) <= yp.ERROR_MAX_LEN

    window.on_google_login_finished(False, err)
    box = shown_boxes.boxes[-1]
    assert box["label_format"] == Qt.TextFormat.PlainText
    assert box["text"].startswith(f"Konnte nicht anmelden: {HTML_PAYLOAD}")
    assert "Tipp:" in box["text"]


# -----------------------------------------------------------------------------
# Befund 4: Fehlertexte dürfen die gespeicherte Google-Sitzung nicht löschen
# -----------------------------------------------------------------------------
def pump(qapp, condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return False


def settle(qapp, window, *attrs):
    """Wartet auf das Ende der genannten Worker und stellt ihre Signale zu."""
    for attr in attrs:
        worker = getattr(window, attr, None)
        if isinstance(worker, QThread):
            assert worker.wait(5000)
    for _ in range(5):
        qapp.processEvents()


@pytest.fixture
def dialog_log(yp, monkeypatch):
    calls = []
    for kind in ("information", "warning", "question"):
        monkeypatch.setattr(yp, f"message_{kind}",
                            lambda parent, title, text, *a, _k=kind: calls.append((_k, title, text))
                            or yp.QMessageBox.StandardButton.Ok)
    return calls


@pytest.fixture
def stored_session(yp, data_files):
    yp.SESSION_FILE.write_text(json.dumps({"cookie": "SAPISID=abc/def; __Secure-3PAPISID=abc/def"}), encoding="utf-8")
    yp.GOOGLE_ACCOUNT_FILE.write_text(json.dumps({"accountName": "Max"}), encoding="utf-8")
    return yp.SESSION_FILE


class FakeYT:
    """YTMusic-Attrappe: jede Methode löst die hinterlegte Ausnahme aus oder liefert den Wert."""

    def __init__(self, **behaviour):
        self.behaviour = behaviour
        self.calls = []

    def __getattr__(self, name):
        if name.startswith("_") or name not in self.behaviour:
            raise AttributeError(name)

        def call(*args, **kwargs):
            self.calls.append(name)
            outcome = self.behaviour[name]
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        return call


SIGN_IN_PARSE_ERROR = KeyError(
    "Unable to find 'runs' using path ['title'] on {'title': {'text': 'Please sign in to my channel "
    "- HTTP 401 unauthorized unauthenticated'}}, exception: 'runs'")


@pytest.mark.parametrize("opener,method,label", [
    ("open_playlists_view", "get_library_playlists", "lbl_playlists_title"),
    ("open_albums_view", "get_library_albums", "lbl_albums_title"),
    ("open_liked_songs_view", "get_liked_songs", "lbl_liked_title"),
])
def test_sign_in_text_in_a_library_error_does_not_log_out(yp, qapp, window, stored_session, dialog_log,
                                                          opener, method, label):
    yt = FakeYT(**{method: SIGN_IN_PARSE_ERROR})
    window.yt_instance = yt
    getattr(window, opener)()
    assert pump(qapp, lambda: getattr(window, label).text().startswith("Fehler"))
    assert window.yt_instance is yt
    assert stored_session.exists() and yp.GOOGLE_ACCOUNT_FILE.exists()
    assert dialog_log == []
    assert getattr(window, "google_check_worker", None) is None


@pytest.mark.parametrize("exc", [
    SIGN_IN_PARSE_ERROR,
    Exception("Server returned HTTP 401: Unauthorized."),
    RuntimeError("unauthorized - please provide authentication - sign in"),
])
def test_workers_flag_only_typed_401_errors(yp, exc):
    yt = FakeYT(get_library_playlists=exc, get_account_info=exc)
    for worker in (yp.PlaylistsWorker(yt), yp.GoogleAccountWorker(yt)):
        events = []
        worker.error.connect(lambda *a, _events=events: _events.append(a))
        worker.run()
        assert len(events) == 1 and events[0][1] is False

    rejected = yp.YTMusicServerError("Server returned HTTP 401: Unauthorized.\nRequest is missing credentials")
    worker = yp.PlaylistsWorker(FakeYT(get_library_playlists=rejected))
    events = []
    worker.error.connect(lambda *a: events.append(a))
    worker.run()
    assert events == [("Server returned HTTP 401: Unauthorized.", True)]


def test_ytm_http_status_reads_only_the_library_prefix(yp):
    assert yp.ytm_http_status(yp.YTMusicServerError("Server returned HTTP 401: Unauthorized.\nx")) == 401
    assert yp.ytm_http_status(yp.YTMusicServerError("Server returned HTTP 503: Unavailable.\n401")) == 503
    assert yp.ytm_http_status(yp.YTMusicServerError("x Server returned HTTP 401: Unauthorized.")) is None
    assert yp.ytm_http_status(ValueError("Server returned HTTP 401: Unauthorized.")) is None
    assert not hasattr(yp.YPlayerWindow, "_is_google_auth_error")


def test_single_401_drops_the_session_in_memory_but_keeps_the_stored_one(yp, qapp, window, stored_session, dialog_log):
    rejected = yp.YTMusicServerError("Server returned HTTP 401: Unauthorized.\nRequest is missing credentials")
    # Die Gegenprobe (get_account_info) gelingt: das 401 war ein Ausreißer
    yt = FakeYT(get_library_playlists=rejected, get_account_info={"accountName": "Max"})
    window.yt_instance = yt
    window.update_google_status_ui()
    window.open_playlists_view()
    assert pump(qapp, lambda: window.yt_instance is None)
    settle(qapp, window, "google_check_worker")

    assert yt.calls == ["get_library_playlists", "get_account_info"]
    assert stored_session.exists() and yp.GOOGLE_ACCOUNT_FILE.exists()
    assert window.btn_google_auth.text() == "Anmelden"
    assert window.content_stack.currentIndex() == yp.PAGE_HOME
    assert [(kind, title) for kind, title, _text in dialog_log] == [("warning", "Google-Sitzung abgelaufen")]
    assert "erneut an" in dialog_log[0][2]


@pytest.mark.parametrize("check_outcome", [
    SIGN_IN_PARSE_ERROR,
    Exception("Server returned HTTP 401: Unauthorized."),
    TimeoutError("timed out"),
])
def test_unconfirmed_check_keeps_the_stored_session(yp, qapp, window, stored_session, dialog_log, check_outcome):
    rejected = yp.YTMusicServerError("Server returned HTTP 401: Unauthorized.\n")
    window.yt_instance = FakeYT(get_liked_songs=rejected, get_account_info=check_outcome)
    window.open_liked_songs_view()
    assert pump(qapp, lambda: window.yt_instance is None)
    settle(qapp, window, "google_check_worker")
    assert stored_session.exists()


def test_confirmed_401_clears_the_stored_session(yp, qapp, window, stored_session, dialog_log):
    rejected = yp.YTMusicServerError("Server returned HTTP 401: Unauthorized.\nRequest is missing credentials")
    yt = FakeYT(get_library_albums=rejected, get_account_info=rejected)
    window.yt_instance = yt
    window.open_albums_view()
    assert pump(qapp, lambda: window.yt_instance is None)
    assert pump(qapp, lambda: not stored_session.exists())
    settle(qapp, window, "google_check_worker")
    assert yt.calls == ["get_library_albums", "get_account_info"]
    assert not yp.GOOGLE_ACCOUNT_FILE.exists()
    assert len(dialog_log) == 1     # kein zweiter Dialog


def test_after_a_rejection_the_next_login_reads_fresh_browser_cookies(yp, qapp, window, stored_session,
                                                                      dialog_log, monkeypatch):
    started = []

    class FakeLoginWorker(QThread):
        from PyQt6.QtCore import pyqtSignal
        finished = pyqtSignal(bool, str)

        def __init__(self, *args):
            super().__init__()
            started.append(args)

        def run(self):
            self.finished.emit(False, "abgebrochen")

    monkeypatch.setattr(yp, "GoogleLoginWorker", FakeLoginWorker)
    saved = []
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: saved.append(1) or object())
    window.yt_instance = FakeYT(get_account_info={"accountName": "Max"})
    window._suspend_google_session()
    settle(qapp, window, "google_check_worker")

    window.handle_google_auth()
    assert saved == [] and len(started) == 1      # nicht dieselbe abgelehnte Sitzung erneut laden
    settle(qapp, window, "google_worker")
    assert window.yt_instance is None and stored_session.exists()

    # Nach einer erfolgreichen Anmeldung gilt der Verdacht nicht mehr
    window.on_google_login_finished(True, "ok")
    assert window.yt_instance is not None
    assert window._google_relogin_needed is False


def test_late_check_result_never_touches_a_new_session(yp, qapp, window, stored_session, dialog_log):
    window.yt_instance = FakeYT(get_account_info={"accountName": "Max"})
    window._suspend_google_session()
    settle(qapp, window, "google_check_worker")
    # Inzwischen neu angemeldet: ein verspätetes "abgelehnt" der alten Sitzung zählt nicht
    window.yt_instance = object()
    window._google_relogin_needed = False
    window._on_google_session_checked(True)
    assert stored_session.exists() and window.yt_instance is not None
    # Und ohne vorangegangenen Verdacht löscht die Rückmeldung ebenfalls nichts
    window.yt_instance = None
    window._on_google_session_checked(True)
    assert stored_session.exists()


def test_account_worker_401_is_handled_like_a_view_error(yp, qapp, window, stored_session, dialog_log):
    rejected = yp.YTMusicServerError("Server returned HTTP 401: Unauthorized.\n")
    calls = {"n": 0}

    class FlakyYT:
        def get_account_info(self):
            calls["n"] += 1
            if calls["n"] == 1:
                raise rejected
            return {"accountName": "Max"}

    window.yt_instance = FlakyYT()
    window.fetch_google_account_info()
    assert pump(qapp, lambda: window.yt_instance is None)
    settle(qapp, window, "google_check_worker")
    assert calls["n"] == 2 and stored_session.exists()


# -----------------------------------------------------------------------------
# Befund 5: ein anderes Discord-Konto ersetzt die gespeicherte Identität nicht
# -----------------------------------------------------------------------------
VICTIM = {"id": "42", "username": "victim", "global_name": "Victim"}
OTHER = {"id": "123456789012345678", "username": "mallory", "global_name": "Mallory", "avatar": "a" * 32}


@pytest.fixture
def discord_window(yp, qapp, data_files, monkeypatch):
    monkeypatch.setattr(yp, "download_discord_avatar", lambda *a, **k: None)
    yp.save_discord_session(dict(VICTIM, logged_in_at=1700000000))
    win = yp.YPlayerWindow()
    states = []
    real = win.discord_worker.set_enabled
    monkeypatch.setattr(win.discord_worker, "set_enabled", lambda on: (states.append(bool(on)), real(on))[1])
    win.enabled_states = states
    yield win
    close_window(win)


def test_reconnecting_discord_peer_with_other_id_does_not_replace_identity(yp, qapp, discord_window):
    win = discord_window
    before = yp.DISCORD_SESSION_FILE.read_text(encoding="utf-8")
    win.queue = [{"id": VID, "title": "Lied", "uploader": "Band", "thumbnail": ""}]
    win.current_index = 0
    win.update_discord_status(True)
    assert win.discord_worker.current_activity is not None

    win.on_discord_user_authenticated(dict(OTHER))

    assert win.discord_user["id"] == "42" and win.discord_user["username"] == "victim"
    assert yp.DISCORD_SESSION_FILE.read_text(encoding="utf-8") == before
    assert win.lbl_discord_username.text() == "Victim"
    assert win.lbl_discord_handle.text() == "@victim"
    # Rich Presence ist angehalten, und zwar erkennbar
    assert win.enabled_states[-1] is False
    assert win.discord_worker.current_activity is None
    assert win.lbl_discord_status.text() == "● ANDERES KONTO"
    assert "anderes Konto" in win.discord_card.toolTip()
    win.update_discord_status(True)
    assert win.discord_worker.current_activity is None


def test_same_discord_id_still_refreshes_profile(yp, qapp, discord_window):
    win = discord_window
    win.on_discord_user_authenticated({"id": "42", "username": "victim_neu", "global_name": "Neu"})
    assert win.discord_user["username"] == "victim_neu"
    assert win.discord_user["logged_in_at"] == 1700000000
    assert json.loads(yp.DISCORD_SESSION_FILE.read_text(encoding="utf-8"))["username"] == "victim_neu"
    assert win.lbl_discord_status.text() != "● ANDERES KONTO"
    assert win.enabled_states == [] or win.enabled_states[-1] is True


def test_late_avatar_of_another_account_is_ignored_without_stopping_presence(yp, qapp, discord_window):
    win = discord_window
    win.on_discord_user_authenticated(dict(OTHER, avatar_path="/tmp/x.png"))
    assert win.discord_user["id"] == "42"
    assert win.lbl_discord_status.text() != "● ANDERES KONTO"
    assert win.enabled_states == []


def test_identity_change_needs_an_explicit_login(yp, qapp, discord_window):
    win = discord_window
    win.on_discord_user_authenticated(dict(OTHER))
    # Aus- und Einschalten von Rich Presence prüft nur erneut - die Identität bleibt
    win.toggle_discord_rpc()
    win.toggle_discord_rpc()
    assert win.enabled_states[-1] is True
    win.on_discord_user_authenticated(dict(OTHER))
    assert win.discord_user["id"] == "42" and win.enabled_states[-1] is False
    # Erst die ausdrückliche Anmeldung übernimmt das neue Konto
    win.on_discord_login_finished(True, dict(OTHER), "Angemeldet")
    assert win.discord_user["id"] == OTHER["id"]
    assert json.loads(yp.DISCORD_SESSION_FILE.read_text(encoding="utf-8"))["id"] == OTHER["id"]
    assert win.enabled_states[-1] is True
    assert win.lbl_discord_status.text() != "● ANDERES KONTO"


# -----------------------------------------------------------------------------
# Befund 7 und 8: Thumbnail-Cache - Obergrenze sofort, Download-Budget, eindeutige Schlüssel
# -----------------------------------------------------------------------------
def make_png(width=8, height=8, colour=0x336699):
    from PyQt6.QtCore import QBuffer, QIODevice
    from PyQt6.QtGui import QImage

    img = QImage(width, height, QImage.Format.Format_RGB32)
    img.fill(colour)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


@pytest.fixture
def thumb_dir(yp, qapp, tmp_path, monkeypatch):
    d = tmp_path / "thumbs"
    d.mkdir()
    monkeypatch.setattr(yp, "CACHE_THUMBS", d)
    return d


@pytest.fixture
def fake_fetch(yp, monkeypatch):
    """Ersetzt den Netzabruf: jede Adresse liefert ein gültiges Bild mit etwas Füllmaterial."""
    calls = []
    png = make_png()

    def fetch(url, *args, **kwargs):
        calls.append(url)
        return png

    monkeypatch.setattr(yp, "_fetch_image_bytes", fetch)
    return type("Fetch", (), {"calls": calls, "png": png})


def load_thumb(yp, url, item_id, kind="track"):
    got = []
    yp.ThumbnailLoader(url, item_id, lambda tid, data: got.append(data), kind).run()
    return got


def test_thumb_cache_is_pruned_as_soon_as_the_cap_is_crossed(yp, thumb_dir, fake_fetch, monkeypatch):
    size = len(fake_fetch.png)
    monkeypatch.setattr(yp, "THUMB_CACHE_MAX_BYTES", size * 10)
    avatar = thumb_dir / "google_avatar_x.png"
    avatar.write_bytes(fake_fetch.png)
    peak = 0
    for i in range(200):
        assert load_thumb(yp, f"https://i.ytimg.com/vi/{i}/hq.jpg", f"vid{i:08d}") == [fake_fetch.png]
        peak = max(peak, yp._dir_size(thumb_dir))
    # Vor der Korrektur wuchs der Ordner hier ungebremst (bereinigt wurde nur beim Abspielen)
    assert peak <= size * 11
    assert yp._dir_size(thumb_dir) <= size * 10
    assert avatar.exists()                      # Profilbilder bleiben
    assert len(fake_fetch.calls) == 200


def test_thumb_budget_counts_the_directory_only_when_needed(yp, thumb_dir, fake_fetch, monkeypatch):
    scans = []
    real = yp._dir_size
    monkeypatch.setattr(yp, "_dir_size", lambda d: scans.append(d) or real(d))
    for i in range(50):
        load_thumb(yp, f"https://i.ytimg.com/vi/{i}/hq.jpg", f"vid{i:08d}")
    assert len(scans) == 1


def test_thumb_prune_runs_in_the_loader_thread_not_the_ui_thread(yp, thumb_dir, fake_fetch, monkeypatch):
    import threading

    from PyQt6.QtCore import QThreadPool

    monkeypatch.setattr(yp, "THUMB_CACHE_MAX_BYTES", 1)
    threads = []
    real = yp.prune_thumb_cache
    monkeypatch.setattr(yp, "prune_thumb_cache", lambda *a: threads.append(threading.current_thread()) or real(*a))
    pool = QThreadPool()
    pool.start(yp.ThumbnailLoader("https://i.ytimg.com/a.jpg", VID, lambda tid, data: None))
    assert pool.waitForDone(5000)
    assert len(threads) == 1 and threads[0] is not threading.main_thread()


def test_thumb_download_budget_per_window_and_session(yp, thumb_dir, fake_fetch, monkeypatch):
    size = len(fake_fetch.png)
    clock = {"now": 1000.0}
    monkeypatch.setattr(yp.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(yp, "THUMB_WINDOW_MAX_BYTES", size * 3)
    monkeypatch.setattr(yp, "THUMB_SESSION_MAX_BYTES", size * 5)

    def burst(start, count):
        return sum(len(load_thumb(yp, f"https://i.ytimg.com/vi/{i}/hq.jpg", f"vid{i:08d}"))
                   for i in range(start, start + count))

    assert burst(0, 10) == 3 and len(fake_fetch.calls) == 3         # Fenster ausgeschöpft
    # Bereits gecachte Bilder erscheinen weiterhin
    assert load_thumb(yp, "https://i.ytimg.com/vi/0/hq.jpg", "vid00000000") == [fake_fetch.png]
    clock["now"] += yp.THUMB_WINDOW_SECONDS + 1
    assert burst(10, 10) == 2 and len(fake_fetch.calls) == 5        # Budget des Programmlaufs erreicht
    clock["now"] += 10 * yp.THUMB_WINDOW_SECONDS
    assert burst(20, 10) == 0 and len(fake_fetch.calls) == 5


def test_thumb_cache_key_contains_kind_and_url_hash(yp, thumb_dir, fake_fetch):
    url_a, url_b = "https://i.ytimg.com/vi/a/hq.jpg", "https://i.ytimg.com/vi/b/hq.jpg"
    paths = {
        yp.thumb_cache_path("track", VID, url_a), yp.thumb_cache_path("track", VID, url_b),
        yp.thumb_cache_path("playlist", VID, url_a), yp.thumb_cache_path("album", VID, url_a),
    }
    assert len(paths) == 4
    assert all(p.parent == thumb_dir and p.name.startswith(("track_", "playlist_", "album_")) for p in paths)
    # Gleichwertige Schreibweisen derselben Adresse teilen sich eine Datei; Unbekanntes zählt als Titel
    assert yp.thumb_cache_path("track", VID, "  " + url_a + " ") == yp.thumb_cache_path("track", VID, url_a)
    assert yp.thumb_cache_path("../x", VID, url_a) == yp.thumb_cache_path("track", VID, url_a)
    # IDs mit Pfadzeichen bleiben im Cache-Ordner; Profilbild-Namen sind nicht erreichbar
    hostile = yp.thumb_cache_path("playlist", "../../google_avatar_x", url_a)
    assert hostile.parent == thumb_dir and not hostile.name.startswith(("google_avatar_", "discord_avatar_"))


def test_first_image_no_longer_wins_for_other_urls_or_kinds(yp, thumb_dir, monkeypatch):
    images = {"https://i.ytimg.com/vi/a/hq.jpg": make_png(colour=0x111111),
              "https://i.ytimg.com/vi/b/hq.jpg": make_png(colour=0xeeeeee)}
    monkeypatch.setattr(yp, "_fetch_image_bytes", lambda url, *a, **k: images[url])
    url_a, url_b = images
    first = load_thumb(yp, url_a, VID)
    assert first == [images[url_a]]
    # Vor der Korrektur lieferten beide Aufrufe das zuerst gecachte Bild
    assert load_thumb(yp, url_b, VID) == [images[url_b]]
    assert load_thumb(yp, url_b, VID, kind="playlist") == [images[url_b]]
    assert load_thumb(yp, url_a, VID) == [images[url_a]]
    assert len(list(thumb_dir.iterdir())) == 3
    # Eine Datei nach altem Schema wird nicht mehr gelesen
    (thumb_dir / f"{VID}.jpg").write_bytes(make_png(colour=0xff0000))
    assert load_thumb(yp, url_a, VID) == [images[url_a]]


def test_playlist_and_track_thumbnails_use_separate_memory_keys(yp, qapp, window, monkeypatch):
    tasks = []
    monkeypatch.setattr(window.thumb_pool, "start", lambda task, *a: tasks.append(task), raising=False)
    row = yp.TrackRowWidget({"id": VID, "title": "t"})
    window.request_thumbnail({"id": VID, "thumbnail": "https://i.ytimg.com/a.jpg"}, row)
    window.request_thumbnail({"id": VID, "thumbnail": "https://i.ytimg.com/b.jpg"}, row, kind="playlist")
    window.request_thumbnail({"id": VID, "thumbnail": "https://i.ytimg.com/c.jpg"}, row, kind="album")
    assert [(t.kind, t.track_id) for t in tasks] == [("track", VID), ("playlist", VID), ("album", VID)]
    assert set(window._thumb_waiters) == {VID, f"playlist:{VID}", f"album:{VID}"}
    from PyQt6.QtGui import QImage
    img = QImage(4, 4, QImage.Format.Format_RGB32)
    window._apply_thumbnail(f"playlist:{VID}", img)
    assert set(window.cached_pixmaps) == {f"playlist:{VID}"}


# -----------------------------------------------------------------------------
# Befund 9: begrenzte Bibliotheksabrufe, Übersichten blockweise aufbauen
# -----------------------------------------------------------------------------
@pytest.mark.parametrize("cls,method", [("PlaylistsWorker", "get_library_playlists"),
                                        ("AlbumsWorker", "get_library_albums")])
def test_library_overview_calls_are_bounded(yp, cls, method):
    seen = {}
    id_key = "playlistId" if cls == "PlaylistsWorker" else "browseId"

    class YT:
        def __getattr__(self, name):
            def call(*args, **kwargs):
                seen[name] = kwargs
                # Auch eine Antwort, die sich nicht an das Limit hält, wird gekürzt
                return [{id_key: f"ID{i}", "title": f"t{i}"} for i in range(yp.LIBRARY_COLLECTION_LIMIT + 500)]
            return call

    worker = getattr(yp, cls)(YT())
    results = []
    worker.finished.connect(results.append)
    worker.run()
    assert seen[method] == {"limit": yp.LIBRARY_COLLECTION_LIMIT}
    assert isinstance(seen[method]["limit"], int) and 0 < seen[method]["limit"] <= 5000
    assert len(results[0]) == yp.LIBRARY_COLLECTION_LIMIT


@pytest.mark.parametrize("loader,list_name,data_name,id_key,opener", [
    ("on_playlists_loaded", "list_playlists", "playlists_data", "playlistId", "open_playlist_detail"),
    ("on_albums_loaded", "list_albums", "albums_data", "browseId", "open_album_detail"),
])
def test_library_overview_rows_are_built_in_batches(yp, qapp, window, monkeypatch, loader, list_name, data_name,
                                                    id_key, opener):
    monkeypatch.setattr(window.thumb_pool, "start", lambda task, *a: None, raising=False)
    monkeypatch.setattr(yp, "LIBRARY_COLLECTION_LIMIT", 250)
    built = []
    real_row = yp.TrackRowWidget
    monkeypatch.setattr(yp, "TrackRowWidget", lambda *a, **k: built.append(1) or real_row(*a, **k))
    items = [{id_key: f"ID{i}", "title": f"Eintrag {i}"} for i in range(400)]
    lw = getattr(window, list_name)

    getattr(window, loader)(items)

    # Sofort: alle (begrenzten) Einträge, aber nur der erste Block teurer Zeilen-Widgets
    assert lw.count() == 250 and len(getattr(window, data_name)) == 250
    assert len(built) == window.POPULATE_BATCH
    assert lw.itemWidget(lw.item(0)) is not None and lw.itemWidget(lw.item(249)) is None
    assert pump(qapp, lambda: lw.itemWidget(lw.item(249)) is not None)
    assert len(built) == 250

    # Die Zeilen öffnen weiterhin genau ihren Eintrag
    opened = []
    monkeypatch.setattr(window, opener, opened.append)
    getattr(window, loader)(items[:3])
    row = lw.itemWidget(lw.item(2))
    assert row.queue_btn.isHidden() and row.fav_btn.isHidden()
    row.play_btn.click()
    assert opened == [items[2]]


def test_library_overview_batches_stop_when_the_list_is_replaced(yp, qapp, window, monkeypatch):
    monkeypatch.setattr(window.thumb_pool, "start", lambda task, *a: None, raising=False)
    built = []
    real_row = yp.TrackRowWidget
    monkeypatch.setattr(yp, "TrackRowWidget", lambda *a, **k: built.append(a[0]["title"]) or real_row(*a, **k))
    window.on_playlists_loaded([{"playlistId": f"ALT{i}", "title": "alt"} for i in range(300)])
    window.on_playlists_loaded([{"playlistId": "NEU", "title": "neu"}])
    for _ in range(20):
        qapp.processEvents()
    assert built.count("alt") == window.POPULATE_BATCH and built.count("neu") == 1
    assert window.list_playlists.count() == 1


# -----------------------------------------------------------------------------
# Befund 10: Audio-Cache akzeptiert nur reguläre Mediendateien
# -----------------------------------------------------------------------------
@pytest.fixture
def audio_dir(yp, tmp_path, monkeypatch):
    d = tmp_path / "audio"
    d.mkdir()
    monkeypatch.setattr(yp, "CACHE_AUDIO", d)
    return d


@pytest.mark.parametrize("name", [
    f"{VID}.m3u8", f"{VID}.M3U8", f"{VID}.mpd", f"{VID}.desktop", f"{VID}.exe", f"{VID}.html", f"{VID}.txt",
    f"{VID}.json", f"{VID}.webm.part", f"{VID}.webm.ytdl", f"{VID}.part", f"{VID}..", f"{VID}.a b",
    f"{VID}x.mp3", f"{VID}.concat", f"{VID}.ffconcat", f"{VID}.sdp", f"{VID}.pls", f"{VID}.jpg",
])
def test_audio_cache_ignores_non_media_files(yp, audio_dir, name):
    (audio_dir / name).write_bytes(b"x" * 10)
    assert yp.get_cached_audio_path(VID) is None


@pytest.mark.parametrize("ext", ["webm", "m4a", "mp4", "opus", "ogg", "mp3", "MP3", "WebM", "flac", "3gp"])
def test_audio_cache_accepts_media_extensions(yp, audio_dir, ext):
    target = audio_dir / f"{VID}.{ext}"
    target.write_bytes(b"x" * 10)
    assert yp.get_cached_audio_path(VID) == str(target)
    assert yp.get_cached_audio_path(VID, min_size=11) is None


@posix_only
def test_audio_cache_ignores_symlinks_and_special_files(yp, audio_dir, tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("geheim\n" * 100)
    os.utime(victim, (1, 1))
    (audio_dir / f"{VID}.mp3").symlink_to(victim)
    real_audio = tmp_path / "echt.webm"
    real_audio.write_bytes(b"x" * 100)
    (audio_dir / f"{VID}.webm").symlink_to(real_audio)      # auch ein Link auf echte Audiodaten zählt nicht
    (audio_dir / f"{VID}.ogg").symlink_to(tmp_path / "gibt-es-nicht")
    (audio_dir / f"{VID}.m4a").mkdir()
    os.mkfifo(audio_dir / f"{VID}.opus")
    assert yp.get_cached_audio_path(VID) is None
    assert victim.stat().st_mtime == 1
    # Eine echte Datei daneben wird weiterhin gefunden
    (audio_dir / f"{VID}.flac").write_bytes(b"x" * 10)
    assert yp.get_cached_audio_path(VID) == str(audio_dir / f"{VID}.flac")


# -----------------------------------------------------------------------------
# Befund 11: in das Venv im Datenverzeichnis wird nur gewechselt, wenn es dem Benutzer gehört
# -----------------------------------------------------------------------------
@pytest.fixture
def venv_tree(tmp_path, umask_022):
    """Ein Venv, wie install.sh es anlegt (ohne echten Interpreter)."""
    venv = tmp_path / "data" / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "lib" / "python3.11" / "site-packages").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    (venv / ".yplayer-venv").write_text("Dieses Venv wurde von YPlayer (install.sh) angelegt\n")
    real = tmp_path / "system-python3"
    real.write_text("#!/bin/sh\n")
    real.chmod(0o755)
    (venv / "bin" / "python3").symlink_to(real)
    return venv


@posix_only
def test_venv_created_by_install_sh_is_trusted(yp, venv_tree):
    python = str(venv_tree / "bin" / "python3")
    assert yp._venv_trust_problem(python) is None
    assert yp._venv_trust_problem(python, require_marker=True) is None
    assert yp._venv_is_trustworthy(python) is True
    # Ältere Installation ohne Markierung: wird weiter benutzt, solange die Markierung nicht Pflicht ist
    (venv_tree / ".yplayer-venv").unlink()
    assert yp._venv_trust_problem(python) is None
    assert "Markierung" in yp._venv_trust_problem(python, require_marker=True)
    # Kopierter statt verlinkter Interpreter
    (venv_tree / "bin" / "python3").unlink()
    (venv_tree / "bin" / "python3").write_text("#!/bin/sh\n")
    (venv_tree / "bin" / "python3").chmod(0o755)
    assert yp._venv_trust_problem(python) is None


@posix_only
@pytest.mark.parametrize("target", [".", "bin", "bin/python3", "pyvenv.cfg", "lib/python3.11/site-packages", ".."])
def test_world_writable_venv_parts_are_rejected(yp, venv_tree, target, capsys):
    python = venv_tree / "bin" / "python3"
    if target == "bin/python3":      # ein Symlink hat keine eigenen Rechte: echte Datei hinlegen
        python.unlink()
        python.write_text("#!/bin/sh\n")
        python.chmod(0o755)
    path = venv_tree / target
    path.chmod(path.stat().st_mode | 0o002)
    assert "für alle Benutzer beschreibbar" in yp._venv_trust_problem(str(python))
    assert yp._venv_is_trustworthy(str(python)) is False
    assert "Das Venv wird nicht benutzt" in capsys.readouterr().err


@posix_only
def test_group_writable_venv_is_only_accepted_for_the_own_primary_group(yp, venv_tree, monkeypatch):
    python = str(venv_tree / "bin" / "python3")
    venv_tree.chmod(0o775)
    assert yp._venv_trust_problem(python) is None            # umask 002, private Benutzergruppe
    other = os.getgid() + 12345
    monkeypatch.setattr(yp.os, "getgid", lambda: other)
    assert "fremde Gruppe" in yp._venv_trust_problem(python)


@posix_only
def test_venv_of_another_owner_is_rejected(yp, venv_tree, monkeypatch):
    python = str(venv_tree / "bin" / "python3")
    other = os.getuid() + 12345
    monkeypatch.setattr(yp.os, "getuid", lambda: other)
    assert "anderen Benutzer" in yp._venv_trust_problem(python)


@posix_only
def test_venv_marker_and_config_must_be_regular_files(yp, venv_tree, tmp_path):
    python = str(venv_tree / "bin" / "python3")
    marker = venv_tree / ".yplayer-venv"
    marker.unlink()
    marker.symlink_to(tmp_path / "irgendwo")
    assert "keine reguläre Datei" in yp._venv_trust_problem(python)
    marker.unlink()
    config = venv_tree / "pyvenv.cfg"
    config.unlink()
    config.symlink_to(tmp_path / "fremde.cfg")
    assert "keine reguläre Datei" in yp._venv_trust_problem(python)


@posix_only
def test_reexec_skips_an_untrusted_venv(yp, venv_tree, monkeypatch):
    python = str(venv_tree / "bin" / "python3")
    monkeypatch.setattr(yp, "_venv_python_for_reexec", lambda: python)
    monkeypatch.delenv(yp._VENV_REEXEC_GUARD, raising=False)
    calls = []
    monkeypatch.setattr(yp.os, "execv", lambda path, argv: calls.append(path))
    venv_tree.chmod(0o777)
    yp._reexec_in_venv()
    assert calls == [] and yp._VENV_REEXEC_GUARD not in os.environ
    venv_tree.chmod(0o755)
    yp._reexec_in_venv()
    assert calls == [python]
    monkeypatch.delenv(yp._VENV_REEXEC_GUARD, raising=False)


# -----------------------------------------------------------------------------
# Nachtrag zu Befund 3: Hilfsprogramme von yt-dlp nie aus dem Arbeitsverzeichnis
# -----------------------------------------------------------------------------
def make_exe(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n")
    path.chmod(0o755)
    return path


@pytest.fixture
def helper_env(yp, tmp_path, monkeypatch):
    """Arbeitsverzeichnis mit untergeschobenen Programmen; Suchorte nur aus dem Test."""
    cwd = tmp_path / "downloads"
    for name in ("deno", "deno.exe", "deno.com", "deno.bat", "deno.cmd", "ffmpeg", "ffmpeg.exe", "ffprobe"):
        make_exe(cwd / name)
    make_exe(cwd / "bin" / "deno")
    monkeypatch.chdir(cwd)
    scripts = tmp_path / "leer-scripts"
    scripts.mkdir()
    monkeypatch.setattr(yp.sysconfig, "get_path", lambda name, *a, **k: str(scripts))
    monkeypatch.setattr(yp, "_HELPER_OPTIONS", None)
    return type("Env", (), {"cwd": cwd, "scripts": scripts, "tmp": tmp_path})


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_helpers_are_never_taken_from_the_working_directory(yp, helper_env, platform):
    relative_only = {"PATH": os.pathsep.join(["", ".", "bin", "./bin", os.curdir + os.sep])}
    for name in ("deno", "ffmpeg", "ffprobe"):
        assert yp.find_helper(name, relative_only, platform) is None
        assert yp.find_helper(name, {}, platform) is None
        assert yp.find_helper(name, {"PATH": ""}, platform) is None
    assert yp._helper_search_dirs(relative_only) == [str(helper_env.scripts)]


@pytest.mark.skipif(sys.platform == "win32", reason="prüft POSIX-Ausführungsrechte; unter Windows zählen nur .exe-Dateien")
def test_helpers_are_found_in_absolute_path_entries_and_the_scripts_folder(yp, helper_env):
    tools = helper_env.tmp / "tools"
    deno = make_exe(tools / "deno")
    env = {"PATH": os.pathsep.join([".", str(helper_env.tmp / "gibt-es-nicht"), f'"{tools}"'])}
    assert yp.find_helper("deno", env, "linux") == str(deno)
    assert yp.find_helper("ffmpeg", env, "linux") is None
    # pip installiert "deno" in den Skriptordner der Python-Umgebung - der hat Vorrang vor PATH
    venv_deno = make_exe(helper_env.scripts / "deno")
    assert yp.find_helper("deno", env, "linux") == str(venv_deno)
    # Nicht ausführbare Dateien und Ordner zählen nicht
    venv_deno.chmod(0o644)
    (tools / "ffmpeg").mkdir()
    assert yp.find_helper("deno", env, "linux") == str(deno)
    assert yp.find_helper("ffmpeg", env, "linux") is None


def test_windows_helpers_must_be_real_programs(yp, helper_env):
    tools = helper_env.tmp / "tools"
    for name in ("deno", "deno.bat", "deno.cmd", "deno.ps1"):
        make_exe(tools / name)
    env = {"PATH": str(tools)}
    assert yp.find_helper("deno", env, "win32") is None       # .bat/.cmd liefen über cmd.exe
    exe = make_exe(tools / "deno.exe")
    assert yp.find_helper("deno", env, "win32") == str(exe)


def test_frozen_build_looks_in_its_program_folder_first(yp, helper_env, monkeypatch):
    program = helper_env.tmp / "YPlayer-portable"
    ffmpeg = make_exe(program / "ffmpeg")
    make_exe(helper_env.tmp / "tools" / "ffmpeg")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(program / "YPlayer"))
    assert yp.find_helper("ffmpeg", {"PATH": str(helper_env.tmp / "tools")}, "linux") == str(ffmpeg)


@pytest.mark.skipif(sys.platform == "win32", reason="die Testprogramme haben keine .exe-Endung")
def test_helper_options_are_resolved_once_and_passed_as_absolute_paths(yp, helper_env, monkeypatch):
    tools = helper_env.tmp / "tools"
    deno, ffmpeg = make_exe(tools / "deno"), make_exe(tools / "ffmpeg")
    make_exe(tools / "ffprobe")
    monkeypatch.setenv("PATH", str(tools))
    lookups = []
    real = yp.find_helper
    monkeypatch.setattr(yp, "find_helper", lambda name, *a: lookups.append(name) or real(name, *a))

    opts = yp.ytdlp_helper_options()
    assert opts == {"js_runtimes": {"deno": {"path": str(deno)}}, "ffmpeg_location": str(ffmpeg)}
    opts["js_runtimes"]["deno"]["path"] = "verbogen"          # yt-dlp darf seine Kopie verändern
    assert yp.ytdlp_helper_options()["js_runtimes"] == {"deno": {"path": str(deno)}}
    assert lookups == ["deno", "ffmpeg"]

    # Die echte yt-dlp-Klasse übernimmt genau diese Pfade
    with yp.yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, **yp.ytdlp_helper_options()}) as ydl:
        assert ydl._js_runtimes["deno"]._path == str(deno)
        from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
        assert FFmpegPostProcessor(ydl)._paths == {"ffmpeg": str(ffmpeg), "ffprobe": str(tools / "ffprobe")}


def test_missing_helpers_never_fall_back_to_bare_names(yp, helper_env, monkeypatch):
    monkeypatch.setenv("PATH", os.pathsep.join([".", str(helper_env.tmp / "leer")]))
    opts = yp.ytdlp_helper_options()
    assert opts["js_runtimes"] == {}
    assert os.path.isabs(opts["ffmpeg_location"]) and not os.path.exists(opts["ffmpeg_location"])
    with yp.yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, **opts}) as ydl:
        assert ydl._js_runtimes == {}
        from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
        assert FFmpegPostProcessor(ydl)._paths == {}        # weder "ffmpeg" noch "ffprobe" als bloßer Name


def test_windows_start_leaves_the_working_directory(yp, helper_env, monkeypatch, tmp_path):
    data = tmp_path / "appdata" / "YPlayer"
    data.mkdir(parents=True)
    monkeypatch.setattr(yp, "DATA_DIR", data)
    # Andere Plattformen: nichts ändert sich
    assert yp._leave_untrusted_cwd("linux") is None
    assert os.path.realpath(os.getcwd()) == os.path.realpath(helper_env.cwd)
    assert yp._leave_untrusted_cwd("win32") == str(data)
    assert os.path.realpath(os.getcwd()) == os.path.realpath(data)
    # Datenverzeichnis nicht erreichbar: Ordner des Programms
    os.chdir(helper_env.cwd)
    monkeypatch.setattr(yp, "DATA_DIR", tmp_path / "gibt-es-nicht")
    assert yp._leave_untrusted_cwd("win32") == os.path.dirname(os.path.abspath(sys.executable))
    assert os.path.realpath(os.getcwd()) != os.path.realpath(helper_env.cwd)


def test_main_leaves_the_working_directory_before_anything_else(yp, monkeypatch):
    order = []
    monkeypatch.setattr(yp, "_leave_untrusted_cwd", lambda: order.append("cwd"))

    def stop(*args, **kwargs):
        order.append("logging")
        raise RuntimeError("genug gesehen")

    monkeypatch.setattr(yp, "debug_logging_requested", stop)
    with pytest.raises(RuntimeError):
        yp.main()
    assert order == ["cwd", "logging"]


def test_discord_account_mismatch_is_a_themed_state(yp, qapp, window):
    """„ANDERES KONTO“ wird wie jeder Zustand über das Stylesheet gefärbt, nicht mit einer Farbe im Code."""
    window.discord_user = {"id": "42", "username": "victim", "global_name": "Victim"}
    window._discord_identity_mismatch = True
    window.update_discord_account_ui()
    assert window.lbl_discord_status.text() == "● ANDERES KONTO"
    assert window.lbl_discord_status.property("state") == "mismatch"
    assert '#discord_status[state="mismatch"]' in yp.QSS_TEMPLATE.template
    assert window.lbl_discord_status.styleSheet() == ""
    window._discord_identity_mismatch = False
    window.update_discord_account_ui()
    assert window.lbl_discord_status.property("state") in ("on", "ready", "off")
    assert window.discord_card.toolTip() == ""
