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
    assert len(re.findall(r"\bQMessageBox\(", source)) == 1    # nur in _build_message_box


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
