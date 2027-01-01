"""Lückenschluss nach Mutationstests: Download-Grenzen, Cache-Pfade, Bereinigung, ytmusicapi-Bereiniger."""
import os
import sys

import pytest

VID = "dQw4w9WgXcQ"
OTHER = "AAAAAAAAAAA"


@pytest.fixture
def cache(yp, monkeypatch, tmp_path):
    audio = tmp_path / "cache" / "audio"
    audio.mkdir(parents=True)
    monkeypatch.setattr(yp, "CACHE_AUDIO", audio)
    return audio


@pytest.fixture
def ydl(yp, monkeypatch):
    """Steuerbare Attrappe für yt_dlp.YoutubeDL: `action(params, track_id)` spielt den Download."""

    class FakeYDL:
        calls = []
        action = None

        def __init__(self, params=None):
            self.params = params or {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def download(self, urls):
            track_id = urls[0].rsplit("=", 1)[1]
            type(self).calls.append(urls[0])
            if type(self).action is not None:
                type(self).action(self.params, track_id)

    monkeypatch.setattr(yp.yt_dlp, "YoutubeDL", FakeYDL)
    return FakeYDL


def _target(params, ext="webm"):
    return params["outtmpl"].replace("%(ext)s", ext)


# ----------------------------------------------------------------------------
# Grenzwerte
# ----------------------------------------------------------------------------
def test_download_and_library_limits_are_pinned(yp):
    assert yp.AUDIO_MAX_DURATION_SECONDS == 4 * 3600
    assert yp.AUDIO_MAX_FILE_BYTES == 500 * 1024 * 1024
    assert yp.AUDIO_CACHE_MAX_BYTES == 2 * 1024 ** 3
    assert yp.THUMB_CACHE_MAX_BYTES == 200 * 1024 * 1024
    assert yp.TEMP_AUDIO_EXTENSIONS == {"part", "ytdl", "tmp", "temp"}
    assert yp.MAX_CONSECUTIVE_FAILURES == 3
    assert yp.SEARCH_MAX_RESULTS == 50
    assert yp.LIBRARY_TRACK_LIMIT == 5000
    assert yp.ERROR_MAX_LEN == 200


# ----------------------------------------------------------------------------
# Cache-Pfade
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("ext", ["part", "ytdl", "tmp", "temp", "PART", "Ytdl", "TMP", "Temp"])
def test_unfinished_download_files_are_never_returned(yp, cache, ext):
    (cache / f"{VID}.{ext}").write_bytes(b"x" * 10)
    assert yp.get_cached_audio_path(VID) is None
    (cache / f"{VID}.webm").write_bytes(b"x" * 10)
    assert yp.get_cached_audio_path(VID) == str(cache / f"{VID}.webm")


_NO_WILDCARD_FILENAMES = pytest.mark.skipif(sys.platform == "win32", reason="* und ? sind unter Windows keine gültigen Dateinamen")


@pytest.mark.parametrize("name", [
    "kurz", "zu-lange-id-123", "mit leer.z",
    pytest.param("*", marks=_NO_WILDCARD_FILENAMES), pytest.param("???????????", marks=_NO_WILDCARD_FILENAMES)])
def test_cache_lookup_ignores_files_for_invalid_ids(yp, cache, name):
    (cache / f"{name}.webm").write_bytes(b"x" * 10)
    (cache / f"{VID}.webm").write_bytes(b"x" * 10)
    assert yp.get_cached_audio_path(name) is None


@pytest.mark.parametrize("bad_id", ["*", "???????????", "../draussen", "..", "", None, 5, VID + "x"])
def test_remove_partial_audio_with_invalid_id_deletes_nothing(yp, cache, bad_id):
    inside = cache / f"{VID}.webm"
    inside.write_bytes(b"x")
    outside = cache.parent / "draussen.txt"
    outside.write_bytes(b"x")
    yp._remove_partial_audio(bad_id)
    assert inside.exists() and outside.exists()


def test_remove_partial_audio_removes_only_files_of_that_track(yp, cache):
    for name in (f"{VID}.webm", f"{VID}.webm.part", f"{VID}.f251.webm.ytdl", f"{OTHER}.webm"):
        (cache / name).write_bytes(b"x")
    (cache / f"{VID}.dir").mkdir()
    yp._remove_partial_audio(VID)
    assert sorted(p.name for p in cache.iterdir()) == [f"{OTHER}.webm", f"{VID}.dir"]


# ----------------------------------------------------------------------------
# Download
# ----------------------------------------------------------------------------
def test_file_that_appears_while_waiting_for_the_slot_is_not_downloaded_again(yp, cache, ydl, monkeypatch):
    answers = [None, str(cache / f"{VID}.webm")]
    monkeypatch.setattr(yp, "get_cached_audio_path", lambda track_id, min_size=1: answers.pop(0))
    assert yp.download_audio_to_cache(VID) == str(cache / f"{VID}.webm")
    assert ydl.calls == [] and answers == []
    assert not yp.is_download_in_flight(VID)


def test_oversized_download_is_rejected_with_the_real_limit_in_the_message(yp, cache, ydl):
    def action(params, track_id):
        with open(_target(params) + ".part", "wb") as fh:
            fh.write(b"x" * 100)
        for hook in params["progress_hooks"]:
            hook({"status": "downloading", "downloaded_bytes": yp.AUDIO_MAX_FILE_BYTES})        # genau am Limit: ok
            hook({"status": "downloading", "total_bytes": yp.AUDIO_MAX_FILE_BYTES + 1})

    ydl.action = action
    with pytest.raises(yp.DownloadRejected) as exc:
        yp.download_audio_to_cache(VID)
    assert str(exc.value) == "Titel ist zu groß (mehr als 500 MB)"
    assert list(cache.iterdir()) == []
    assert not yp.is_download_in_flight(VID)


def test_empty_result_file_does_not_count_as_download(yp, cache, ydl):
    ydl.action = lambda params, track_id: open(_target(params), "wb").close()
    assert yp.download_audio_to_cache(VID) is None


@pytest.mark.parametrize("size,accepted", [(10, True), (11, False)])
def test_final_file_size_limit_is_inclusive(yp, cache, ydl, monkeypatch, size, accepted):
    monkeypatch.setattr(yp, "AUDIO_MAX_FILE_BYTES", 10)

    def action(params, track_id):
        with open(_target(params), "wb") as fh:
            fh.write(b"x" * size)

    ydl.action = action
    if accepted:
        assert yp.download_audio_to_cache(VID) == str(cache / f"{VID}.webm")
    else:
        with pytest.raises(yp.DownloadRejected):
            yp.download_audio_to_cache(VID)
        assert list(cache.iterdir()) == []


def test_duration_limit_is_inclusive(yp):
    limit = yp.AUDIO_MAX_DURATION_SECONDS
    assert yp.audio_reject_reason({"duration": limit}) is None
    assert yp.audio_reject_reason({"duration": limit + 1}) == "Titel ist zu lang (mehr als 4 Stunden)"
    assert yp.audio_reject_reason({"duration": True}) is None
    assert yp.audio_reject_reason({"duration": "99999999"}) is None


# ----------------------------------------------------------------------------
# Bereinigung
# ----------------------------------------------------------------------------
def _fill(directory, sizes):
    for index, size in enumerate(sizes):
        path = directory / f"datei{index}.bin"
        path.write_bytes(b"x" * size)
        os.utime(path, (1000 + index, 1000 + index))


@pytest.mark.parametrize("limit", [0, -1, -10 ** 9, None])
def test_prune_without_a_positive_limit_deletes_nothing(yp, tmp_path, limit):
    _fill(tmp_path, [10, 10])
    assert yp._prune_cache_dir(tmp_path, limit) == []
    assert len(list(tmp_path.iterdir())) == 2


def test_prune_of_missing_directory_returns_empty_list(yp, tmp_path):
    assert yp._prune_cache_dir(tmp_path / "fehlt", 10) == []


def test_prune_keeps_everything_when_exactly_at_the_limit(yp, tmp_path):
    _fill(tmp_path, [10, 10, 10])
    assert yp._prune_cache_dir(tmp_path, 30) == []
    assert yp._prune_cache_dir(tmp_path, 29) == [str(tmp_path / "datei0.bin")]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["datei1.bin", "datei2.bin"]


# ----------------------------------------------------------------------------
# Fehlertexte und ytmusicapi-Bereiniger
# ----------------------------------------------------------------------------
def test_short_error_is_cut_to_exactly_the_limit(yp):
    assert yp._short_error("x" * 200) == "x" * 200
    assert yp._short_error("x" * 201) == "x" * 199 + "…"
    assert yp._short_error("abcdef", limit=3) == "ab…"
    assert yp._short_error("abcdef", limit=0) == "…"


def test_artist_names_are_normalised_to_text(yp):
    assert yp._clean_artists([{"name": 5, "id": "x"}, {"name": " "}, {"name": None}, "kein dict", {"name": "A"}]) == [
        {"name": "5", "id": "x"}, {"name": "A"}]


@pytest.mark.parametrize("title,expected", [
    ("Lied", "Lied"), (None, "Unbekannter Titel"), ("   ", "Unbekannter Titel"), (7, "7"), (["x"], "Unbekannter Titel"),
])
def test_track_title_is_always_text(yp, title, expected):
    assert yp._clean_ytm_track({"videoId": VID, "title": title})["title"] == expected
    assert yp._clean_ytm_track({"videoId": VID})["title"] == "Unbekannter Titel"


def test_collection_keeps_real_titles_and_normalises_year_and_count(yp):
    items = [
        {"playlistId": "PL1", "title": "Meine Liste", "year": 2020, "count": 12},
        {"playlistId": "PL2", "title": None, "year": None, "count": ["x"]},
        {"playlistId": "PL3"},
    ]
    result = yp._clean_ytm_collection(items, "playlistId", "Ohne Titel")
    assert [r["title"] for r in result] == ["Meine Liste", "Ohne Titel", "Ohne Titel"]
    assert (result[0]["year"], result[0]["count"]) == ("2020", "12")
    assert (result[1]["year"], result[1]["count"]) == ("", "")
    assert "year" not in result[2] and "count" not in result[2] and "artists" not in result[2]


@pytest.mark.parametrize("data", [None, [], [("title", "x")], "text", 5])
def test_detail_rejects_anything_but_a_dict(yp, data):
    with pytest.raises(ValueError, match="Unerwartete Antwort"):
        yp._clean_ytm_detail(data, "Album")


def test_unreadable_cache_directory_is_tolerated(yp, monkeypatch):
    class Unreadable:
        def glob(self, pattern):
            raise OSError("Ein-/Ausgabefehler")

    monkeypatch.setattr(yp, "CACHE_AUDIO", Unreadable())
    assert yp._remove_partial_audio(VID) is None
    assert yp.get_cached_audio_path(VID) is None


# ----------------------------------------------------------------------------
# Zweite Runde
# ----------------------------------------------------------------------------
def test_one_byte_file_is_a_cache_hit(yp, cache):
    (cache / f"{VID}.webm").write_bytes(b"x")
    assert yp.get_cached_audio_path(VID) == str(cache / f"{VID}.webm")
    assert yp.get_cached_audio_path(VID, min_size=2) is None


def test_cached_track_is_returned_even_when_the_request_is_already_cancelled(yp, cache, ydl):
    (cache / f"{VID}.webm").write_bytes(b"x" * 10)
    assert yp.download_audio_to_cache(VID, lambda: True) == str(cache / f"{VID}.webm")


def test_cancelled_request_never_builds_a_downloader(yp, cache, ydl, monkeypatch):
    built = []

    class Counting(ydl):
        def __init__(self, params=None):
            built.append(params)
            super().__init__(params)

    monkeypatch.setattr(yp.yt_dlp, "YoutubeDL", Counting)
    with pytest.raises(yp.DownloadCancelled):
        yp.download_audio_to_cache(VID, lambda: True)
    assert built == [] and not yp.is_download_in_flight(VID)


def test_waiting_for_another_download_can_be_cancelled(yp, cache, ydl, monkeypatch):
    import threading
    import time

    other = threading.Event()               # ein anderer Worker lädt denselben Titel und wird nicht fertig
    monkeypatch.setitem(yp._INFLIGHT_DOWNLOADS, VID, other)
    answers = iter([False])                 # erste Abfrage: läuft noch; danach: abgebrochen
    safety = threading.Timer(2.0, other.set)
    safety.start()
    start = time.monotonic()
    try:
        with pytest.raises(yp.DownloadCancelled):
            yp.download_audio_to_cache(VID, lambda: next(answers, True))
        assert time.monotonic() - start < 1.0
        assert yp._INFLIGHT_DOWNLOADS.get(VID) is other         # der fremde Eintrag bleibt unangetastet
    finally:
        safety.cancel()
        other.set()


def test_download_exactly_at_the_size_limit_is_accepted(yp, cache, ydl):
    def action(params, track_id):
        for hook in params["progress_hooks"]:
            hook({"status": "downloading", "downloaded_bytes": yp.AUDIO_MAX_FILE_BYTES,
                  "total_bytes": yp.AUDIO_MAX_FILE_BYTES})
            hook("kein dict")
        with open(_target(params), "wb") as fh:
            fh.write(b"x")

    ydl.action = action
    assert yp.download_audio_to_cache(VID) == str(cache / f"{VID}.webm")


def test_downloader_options_are_pinned(yp, cache, ydl, monkeypatch):
    seen = []
    ydl.action = lambda params, track_id: seen.append(params)
    # Hilfsprogramme: einmal je Lauf ermittelt (hier vorgegeben), yt-dlp bekommt nur absolute Pfade
    monkeypatch.setattr(yp, "_HELPER_OPTIONS", {"js_runtimes": {"deno": {"path": "/opt/x/deno"}},
                                                "ffmpeg_location": "/opt/x/ffmpeg"})
    yp.download_audio_to_cache(VID)
    params = dict(seen[0])
    assert callable(params.pop("match_filter"))
    hooks = params.pop("progress_hooks")
    assert len(hooks) == 1 and callable(hooks[0])
    assert params == {
        "format": "bestaudio/best",
        "allowed_extractors": ["youtube"],      # kein anderer Extraktor, auch nicht nach einer Weiterleitung
        "js_runtimes": {"deno": {"path": "/opt/x/deno"}},
        "ffmpeg_location": "/opt/x/ffmpeg",
        "max_filesize": 500 * 1024 * 1024,
        "outtmpl": str(cache / f"{VID}.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,             # eine Video-URL mit list= lädt nie die ganze Playlist
        "socket_timeout": 15,
        "retries": 3,
        "fragment_retries": 3,
    }
    assert ydl.calls == [f"https://www.youtube.com/watch?v={VID}"]


def test_track_rejected_by_the_filter_leaves_no_partial_files(yp, cache, ydl):
    def action(params, track_id):
        with open(_target(params) + ".part", "wb") as fh:
            fh.write(b"x" * 100)
        assert params["match_filter"]({"duration": 60}) is None
        assert params["match_filter"]({"is_live": True}, incomplete=True) == "Livestreams können nicht abgespielt werden"

    ydl.action = action
    with pytest.raises(yp.DownloadRejected, match="Livestreams"):
        yp.download_audio_to_cache(VID)
    assert list(cache.iterdir()) == []


@pytest.mark.parametrize("info,reason", [
    ({"live_status": "is_live"}, "Livestreams können nicht abgespielt werden"),
    ({"live_status": "is_upcoming"}, "Dieser Stream hat noch nicht begonnen"),
    ({"live_status": "was_live", "duration": 100}, None),
    ({"is_live": False, "live_status": "not_live"}, None),
    (None, None), ("text", None),
])
def test_audio_reject_reasons(yp, info, reason):
    assert yp.audio_reject_reason(info) == reason


def test_one_byte_download_result_counts(yp, cache, ydl):
    def action(params, track_id):
        with open(_target(params), "wb") as fh:
            fh.write(b"x")

    ydl.action = action
    assert yp.download_audio_to_cache(VID) == str(cache / f"{VID}.webm")


def test_prune_ignores_subdirectories_when_adding_up_the_size(yp, tmp_path):
    _fill(tmp_path, [10, 10])
    (tmp_path / "unterordner").mkdir()
    (tmp_path / "unterordner" / "x.bin").write_bytes(b"x" * 50)
    assert yp._prune_cache_dir(tmp_path, 20) == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["datei0.bin", "datei1.bin", "unterordner"]


def test_prune_reports_only_files_it_really_deleted(yp, tmp_path, monkeypatch):
    import pathlib

    _fill(tmp_path, [10, 10, 10])
    real_unlink = pathlib.Path.unlink

    def unlink(self, *args, **kwargs):
        if self.name == "datei0.bin":
            raise PermissionError("gesperrt")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(pathlib.Path, "unlink", unlink)
    # 30 Bytes, Limit 15: die älteste Datei ist gesperrt, also müssen die beiden nächsten weichen
    assert yp._prune_cache_dir(tmp_path, 15) == [str(tmp_path / "datei1.bin"), str(tmp_path / "datei2.bin")]
    assert [p.name for p in tmp_path.iterdir()] == ["datei0.bin"]


@pytest.mark.parametrize("value,expected", [
    (1, 1), (0, 0), (-5, 0), ("125", 125), ("abc", 0), (None, 0), (2.9, 2), (float("inf"), 0),
])
def test_as_seconds(yp, value, expected):
    assert yp._as_seconds(value) == expected


def test_track_duration_is_derived_or_dropped(yp):
    assert "duration" not in yp._clean_ytm_track({"videoId": VID, "duration": None})
    assert "duration" not in yp._clean_ytm_track({"videoId": VID, "duration": "", "duration_seconds": 0})
    assert yp._clean_ytm_track({"videoId": VID, "duration": None, "duration_seconds": 125})["duration"] == "2:05"
    assert yp._clean_ytm_track({"videoId": VID, "duration": "3:10", "duration_seconds": 5})["duration"] == "3:10"


def test_collection_and_detail_normalise_artists(yp):
    raw = [{"name": 5}, "kein dict", {"name": ""}, {"name": "A"}]
    result = yp._clean_ytm_collection([{"browseId": "B1", "artists": raw}], "browseId", "Album")
    assert result[0]["artists"] == [{"name": "5"}, {"name": "A"}]
    detail = yp._clean_ytm_detail({"title": "T", "artists": raw, "tracks": None}, "Album")
    assert detail["artists"] == [{"name": "5"}, {"name": "A"}] and detail["tracks"] == []


def test_prune_skips_a_file_that_vanishes_while_listing(yp, tmp_path, monkeypatch):
    import pathlib

    _fill(tmp_path, [10])
    try:
        (tmp_path / "weg.bin").symlink_to(tmp_path / "gibt-es-nicht")   # stat() scheitert wie bei einer gelöschten Datei
    except OSError:
        pytest.skip("Symlinks sind hier nicht erlaubt (unter Windows ohne Entwicklermodus/Adminrechte)")
    real_is_file = pathlib.Path.is_file
    monkeypatch.setattr(pathlib.Path, "is_file", lambda self: self.name == "weg.bin" or real_is_file(self))
    assert yp._prune_cache_dir(tmp_path, 15) == []
    assert (tmp_path / "datei0.bin").exists()
