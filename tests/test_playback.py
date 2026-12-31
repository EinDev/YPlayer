"""Tests für Audio-Cache, Download-Engine, Wiedergabe und Queue-Verwaltung.

Es wird weder echtes Netzwerk noch ein echtes Audio-Backend benutzt:
yt_dlp.YoutubeDL und der QMediaPlayer des Fensters werden ersetzt.
"""
import os
import threading
import time
from unittest.mock import MagicMock

import pytest
from PyQt6.QtMultimedia import QMediaPlayer

PLAYING = QMediaPlayer.PlaybackState.PlayingState
STOPPED = QMediaPlayer.PlaybackState.StoppedState
STATUS = QMediaPlayer.MediaStatus


def tid(n):
    """Gültige 11-stellige Titel-ID."""
    return f"track{n:06d}"


def make_track(n):
    return {"id": tid(n), "title": f"Titel {n}", "uploader": "Künstler", "duration": "3:00", "thumbnail": ""}


def make_cached(yp, track_id, size=200 * 1024, ext="webm", mtime=None):
    path = yp.CACHE_AUDIO / f"{track_id}.{ext}"
    path.write_bytes(b"\0" * size)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def wait_until(qapp, condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    qapp.processEvents()
    return condition()


def pump(qapp, seconds=0.15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        qapp.processEvents()
        time.sleep(0.01)


@pytest.fixture
def fake_ydl(yp, monkeypatch):
    """Ersetzt yt_dlp.YoutubeDL durch eine steuerbare Attrappe."""

    class FakeYDL:
        calls = []
        gates = {}
        fail = False
        lock = threading.Lock()

        def __init__(self, params=None):
            self.params = params or {}

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def _hooks(self):
            for hook in self.params.get("progress_hooks", []):
                hook({"status": "downloading"})

        def download(self, urls):
            track_id = urls[0].rsplit("=", 1)[1]
            with self.lock:
                type(self).calls.append((urls[0], self.params))
            target = self.params["outtmpl"].replace("%(ext)s", "webm")
            part = target + ".part"
            with open(part, "wb") as fh:
                fh.write(b"\0" * (150 * 1024))
            gate = type(self).gates.get(track_id)
            while gate is not None and not gate.wait(0.01):
                self._hooks()
            self._hooks()
            if type(self).fail:
                raise RuntimeError("ERROR: keine Verbindung\nzweite Zeile")
            os.replace(part, target)

    monkeypatch.setattr(yp.yt_dlp, "YoutubeDL", FakeYDL)
    yield FakeYDL
    for gate in FakeYDL.gates.values():
        gate.set()


@pytest.fixture(autouse=True)
def clean_cache(yp, fake_ydl):
    def wipe():
        for p in yp.CACHE_AUDIO.iterdir():
            if p.is_file():
                p.unlink()

    wipe()
    yield
    for gate in fake_ydl.gates.values():
        gate.set()
    deadline = time.monotonic() + 5
    while yp._INFLIGHT_DOWNLOADS and time.monotonic() < deadline:
        time.sleep(0.01)
    wipe()


@pytest.fixture
def pwin(window, qapp):
    """Fenster mit ersetztem QMediaPlayer."""
    player = MagicMock()
    player.playbackState.return_value = STOPPED
    player.position.return_value = 0
    player.duration.return_value = 0
    player.source.return_value.isEmpty.return_value = True
    window.player = player
    window.queue = []
    window.current_index = -1
    yield window
    window.close()
    window.thread_pool.waitForDone(5000)


def played_files(win):
    return [os.path.basename(c.args[0].toLocalFile()) for c in win.player.setSource.call_args_list
            if not c.args[0].isEmpty()]


# ---------------------------------------------------------------------------
# Cache-Erkennung & IDs
# ---------------------------------------------------------------------------
def test_valid_track_id(yp):
    assert yp.is_valid_track_id("dQw4w9WgXcQ")
    assert yp.is_valid_track_id("a-b_c-d_e-f")
    for bad in (None, "", "short", "dQw4w9WgXcQ\n", "dQw4w9WgXc&", "../../etc/pw", "dQw4w9WgXcQ&list=PL1", 12345678901):
        assert not yp.is_valid_track_id(bad)


def test_cached_path_ignores_partial_and_temp_files(yp):
    t = tid(1)
    for name in (f"{t}.webm.part", f"{t}.webm.ytdl", f"{t}.webm.part-Frag3", f"{t}.f251.webm", f"{t}.part", f"{t}.tmp"):
        (yp.CACHE_AUDIO / name).write_bytes(b"\0" * (300 * 1024))
    assert yp.get_cached_audio_path(t) is None

    final = make_cached(yp, t)
    assert yp.get_cached_audio_path(t) == str(final)


def test_cached_path_size_threshold_and_invalid_ids(yp):
    t = tid(2)
    make_cached(yp, t, size=10)
    assert yp.get_cached_audio_path(t) is None
    assert yp.get_cached_audio_path(t, min_size=1) is not None
    assert yp.get_cached_audio_path(None) is None
    assert yp.get_cached_audio_path("*") is None
    assert yp.get_cached_audio_path("../../../x") is None


def test_cached_path_does_not_match_other_ids_with_same_prefix(yp):
    make_cached(yp, tid(3))
    assert yp.get_cached_audio_path(tid(3)[:-1] + "X") is None


# ---------------------------------------------------------------------------
# Download-Engine
# ---------------------------------------------------------------------------
def test_download_options_and_url(yp, fake_ydl):
    path = yp.download_audio_to_cache(tid(4))
    assert path and path.endswith(f"{tid(4)}.webm")
    url, params = fake_ydl.calls[0]
    assert url == f"https://www.youtube.com/watch?v={tid(4)}"
    assert params["noplaylist"] is True
    assert params["socket_timeout"] > 0
    assert params["retries"] >= 1
    assert not yp.is_download_in_flight(tid(4))


def test_download_rejects_invalid_id_without_network(yp, fake_ydl):
    with pytest.raises(ValueError):
        yp.download_audio_to_cache("abc&list=evil")
    assert fake_ydl.calls == []


def test_download_uses_cache_without_network(yp, fake_ydl):
    cached = make_cached(yp, tid(5))
    assert yp.download_audio_to_cache(tid(5)) == str(cached)
    assert fake_ydl.calls == []


def test_concurrent_downloads_of_same_id_are_deduplicated(yp, fake_ydl):
    t = tid(6)
    gate = fake_ydl.gates[t] = threading.Event()
    results = []

    def run():
        results.append(yp.download_audio_to_cache(t))

    threads = [threading.Thread(target=run) for _ in range(3)]
    for th in threads:
        th.start()
    deadline = time.monotonic() + 5
    while not fake_ydl.calls and time.monotonic() < deadline:
        time.sleep(0.01)
    assert yp.is_download_in_flight(t)
    # Solange der Download läuft, gilt der Titel nicht als gecacht (nur .part vorhanden)
    assert yp.get_cached_audio_path(t) is None
    # Prefetch-Modus: nicht warten, sondern sofort zurückkehren
    assert yp.download_audio_to_cache(t, wait_for_inflight=False) is None
    time.sleep(0.1)
    gate.set()
    for th in threads:
        th.join(5)
    assert len(fake_ydl.calls) == 1
    assert len(results) == 3 and len(set(results)) == 1 and results[0]
    assert not yp.is_download_in_flight(t)


def test_download_cancel_is_cooperative(yp, fake_ydl):
    t = tid(7)
    fake_ydl.gates[t] = threading.Event()
    cancel = threading.Event()
    outcome = []

    def run():
        try:
            outcome.append(yp.download_audio_to_cache(t, cancel.is_set))
        except yp.DownloadCancelled:
            outcome.append("cancelled")

    th = threading.Thread(target=run)
    th.start()
    time.sleep(0.05)
    cancel.set()
    th.join(5)
    assert outcome == ["cancelled"]
    assert not yp.is_download_in_flight(t)
    assert yp.get_cached_audio_path(t) is None


def test_waiting_download_takes_over_after_failure(yp, fake_ydl):
    t = tid(8)
    gate = fake_ydl.gates[t] = threading.Event()
    cancel = threading.Event()
    first = threading.Thread(target=lambda: _swallow(yp, t, cancel.is_set))
    first.start()
    deadline = time.monotonic() + 5
    while not fake_ydl.calls and time.monotonic() < deadline:
        time.sleep(0.01)
    result = []
    second = threading.Thread(target=lambda: result.append(yp.download_audio_to_cache(t)))
    second.start()
    time.sleep(0.05)
    cancel.set()          # erster Download bricht ab ...
    first.join(5)
    gate.set()            # ... der wartende übernimmt und lädt selbst
    second.join(5)
    assert result and result[0]
    assert len(fake_ydl.calls) == 2


def _swallow(yp, track_id, is_cancelled):
    try:
        yp.download_audio_to_cache(track_id, is_cancelled)
    except yp.DownloadCancelled:
        pass


def test_worker_emits_error_for_invalid_id(yp, qapp, fake_ydl):
    worker = yp.AudioDownloadWorker({"id": "bad id"})
    errors = []
    worker.error.connect(errors.append)
    worker.start()
    assert worker.wait(5000)
    qapp.processEvents()
    assert errors == ["Ungültige Titel-ID"]
    assert fake_ydl.calls == []


def test_cancelled_worker_emits_nothing(yp, qapp, fake_ydl):
    t = tid(9)
    fake_ydl.gates[t] = threading.Event()
    worker = yp.AudioDownloadWorker(make_track(9))
    seen = []
    worker.ready.connect(lambda *a: seen.append("ready"))
    worker.error.connect(lambda *a: seen.append("error"))
    worker.start()
    time.sleep(0.05)
    worker.cancel()
    assert worker.wait(5000)
    qapp.processEvents()
    assert seen == []


def test_short_error_text(yp):
    assert yp.short_error_text("ERROR: \x1b[0;31mkaputt\x1b[0m\nmehr") == "kaputt"
    assert yp.short_error_text("") == "Unbekannter Fehler"
    assert len(yp.short_error_text("x" * 500)) <= 80


# ---------------------------------------------------------------------------
# Cache-Begrenzung
# ---------------------------------------------------------------------------
def test_prune_removes_least_recently_used_first(yp):
    now = time.time()
    old = make_cached(yp, tid(10), mtime=now - 3000)
    mid = make_cached(yp, tid(11), mtime=now - 2000)
    new = make_cached(yp, tid(12), mtime=now - 1000)
    removed = yp.prune_audio_cache(max_bytes=450 * 1024)
    assert removed == [str(old)]
    assert not old.exists() and mid.exists() and new.exists()


def test_prune_never_deletes_protected_or_in_flight(yp):
    now = time.time()
    playing = make_cached(yp, tid(13), mtime=now - 3000)
    loading = yp.CACHE_AUDIO / f"{tid(14)}.webm.part"
    loading.write_bytes(b"\0" * (200 * 1024))
    os.utime(loading, (now - 2500, now - 2500))
    other = make_cached(yp, tid(15), mtime=now - 1000)
    with yp._INFLIGHT_LOCK:
        yp._INFLIGHT_DOWNLOADS[tid(14)] = threading.Event()
    try:
        yp.prune_audio_cache(max_bytes=1, protected_ids=[tid(13)])
    finally:
        with yp._INFLIGHT_LOCK:
            yp._INFLIGHT_DOWNLOADS.pop(tid(14), None)
    assert playing.exists() and loading.exists()
    assert not other.exists()


def test_prune_disabled_and_under_limit(yp):
    f = make_cached(yp, tid(16))
    assert yp.prune_audio_cache(max_bytes=0) == []
    assert yp.prune_audio_cache(max_bytes=10 * 1024 * 1024) == []
    assert f.exists()


def test_playing_touches_mtime_for_lru(yp, pwin):
    f = make_cached(yp, tid(17), mtime=time.time() - 5000)
    pwin.queue = [make_track(17)]
    pwin.play_index(0)
    assert time.time() - f.stat().st_mtime < 60


def test_cache_prune_runs_with_setting(yp, pwin):
    now = time.time()
    old = make_cached(yp, tid(18), mtime=now - 5000)
    make_cached(yp, tid(19), mtime=now - 4000)
    pwin.settings["audio_cache_max_mb"] = 0.25
    pwin.queue = [make_track(19)]
    pwin.play_index(0)
    assert pwin.thread_pool.waitForDone(5000)
    assert not old.exists()
    assert yp.get_cached_audio_path(tid(19))


# ---------------------------------------------------------------------------
# Wiedergabe-Start, veraltete Worker, Fehler
# ---------------------------------------------------------------------------
def test_cached_track_plays_and_refreshes_queue_highlight(yp, pwin):
    make_cached(yp, tid(20))
    make_cached(yp, tid(21))
    pwin.queue = [make_track(20), make_track(21)]
    pwin.play_index(0)
    pwin.play_index(1)
    assert played_files(pwin) == [f"{tid(20)}.webm", f"{tid(21)}.webm"]
    rows = [pwin.list_queue.itemWidget(pwin.list_queue.item(i)) for i in range(pwin.list_queue.count())]
    assert [r.is_playing for r in rows] == [False, True]
    assert pwin.download_worker is None


def test_on_audio_ready_ignores_non_current_track(yp, pwin):
    f = make_cached(yp, tid(22))
    pwin.queue = [make_track(22), make_track(23)]
    pwin.current_index = 1
    pwin.on_audio_ready(make_track(22), str(f))
    assert played_files(pwin) == []
    pwin.current_index = -1
    pwin.on_audio_ready(make_track(22), str(f))
    assert played_files(pwin) == []


def test_stale_download_does_not_start_playback(yp, pwin, qapp, fake_ydl):
    gate_a = fake_ydl.gates[tid(24)] = threading.Event()
    gate_b = fake_ydl.gates[tid(25)] = threading.Event()
    pwin.is_shuffle = True  # kein Prefetch, damit die Aufrufzählung eindeutig bleibt
    pwin.queue = [make_track(24), make_track(25)]

    pwin.play_index(0)
    worker_a = pwin.download_worker
    pwin.play_index(1)
    worker_b = pwin.download_worker
    assert worker_a is not worker_b
    assert worker_a.is_cancelled()
    assert worker_a in pwin._retired_downloads  # Referenz bleibt bis zum Thread-Ende erhalten

    gate_a.set()
    gate_b.set()
    assert wait_until(qapp, lambda: played_files(pwin) != [])
    assert wait_until(qapp, lambda: worker_a.isFinished() and worker_b.isFinished())
    pump(qapp)
    assert played_files(pwin) == [f"{tid(25)}.webm"]
    assert pwin.current_index == 1
    assert worker_a not in pwin._retired_downloads


def test_late_ready_signal_of_replaced_worker_is_ignored(yp, pwin, qapp, fake_ydl):
    """Auch ein nicht mehr abbrechbarer (fast fertiger) alter Worker darf nichts starten."""
    pwin.is_shuffle = True
    pwin.queue = [make_track(26), make_track(27)]
    gate_b = fake_ydl.gates[tid(27)] = threading.Event()
    pwin.play_index(0)
    worker_a = pwin.download_worker
    assert worker_a.wait(5000)          # A ist fertig, "ready" liegt noch in der Event-Queue
    pwin.play_index(1)                  # Nutzer wechselt, bevor das Signal zugestellt wurde
    pump(qapp)
    assert played_files(pwin) == []
    gate_b.set()
    assert wait_until(qapp, lambda: played_files(pwin) == [f"{tid(27)}.webm"])


def test_replaying_same_loading_track_keeps_worker(yp, pwin, qapp, fake_ydl):
    gate = fake_ydl.gates[tid(28)] = threading.Event()
    pwin.queue = [make_track(28)]
    pwin.play_index(0)
    worker = pwin.download_worker
    pwin.play_index(0)
    assert pwin.download_worker is worker and not worker.is_cancelled()
    gate.set()
    assert wait_until(qapp, lambda: played_files(pwin) == [f"{tid(28)}.webm"])
    assert len(fake_ydl.calls) == 1


def test_switching_to_uncached_track_stops_old_playback(yp, pwin, qapp, fake_ydl):
    make_cached(yp, tid(29))
    fake_ydl.gates[tid(30)] = threading.Event()
    pwin.is_shuffle = True
    pwin.queue = [make_track(29), make_track(30)]
    pwin.play_index(0)
    pwin.player.stop.reset_mock()
    pwin.play_index(1)
    pwin.player.stop.assert_called()
    assert pwin.player.setSource.call_args.args[0].isEmpty()


def test_download_error_auto_skips_but_not_endlessly(yp, pwin, qapp, fake_ydl, monkeypatch):
    monkeypatch.setattr(yp, "AUTO_SKIP_DELAY_MS", 0)
    fake_ydl.fail = True
    pwin.queue = [make_track(n) for n in range(31, 37)]
    pwin.play_index(0)
    assert wait_until(qapp, lambda: getattr(pwin, "_consecutive_failures", 0) >= yp.MAX_CONSECUTIVE_FAILURES)
    pump(qapp, 0.3)
    # Nach drei Fehlschlägen in Folge ist Schluss - nicht die ganze Queue durchrasen
    assert pwin.current_index == yp.MAX_CONSECUTIVE_FAILURES - 1
    assert pwin.lbl_stream_status.text() == "FEHLER: keine Verbindung"
    assert played_files(pwin) == []


def test_auto_skip_is_dropped_when_user_picks_another_track(yp, pwin, qapp, monkeypatch):
    monkeypatch.setattr(yp, "AUTO_SKIP_DELAY_MS", 0)
    make_cached(yp, tid(39))
    pwin.queue = [make_track(37), make_track(38), make_track(39)]
    pwin.current_index = 0
    pwin._handle_track_failure("kaputt")
    pwin.play_index(2)
    pump(qapp)
    assert pwin.current_index == 2


def test_no_auto_skip_at_end_of_queue(yp, pwin, qapp, monkeypatch):
    monkeypatch.setattr(yp, "AUTO_SKIP_DELAY_MS", 0)
    pwin.queue = [make_track(40), make_track(41)]
    pwin.current_index = 1
    pwin._handle_track_failure("kaputt")
    pump(qapp)
    assert pwin.current_index == 1
    assert pwin.lbl_stream_status.text() == "FEHLER: kaputt"


def test_failure_counter_resets_when_media_loads(pwin):
    pwin._consecutive_failures = 2
    pwin.on_media_status_changed(STATUS.LoadedMedia)
    assert pwin._consecutive_failures == 0


def test_invalid_media_counts_as_failure(yp, pwin):
    pwin.queue = [make_track(42)]
    pwin.current_index = 0
    pwin.player.source.return_value.isEmpty.return_value = False
    pwin.on_media_status_changed(STATUS.InvalidMedia)
    assert pwin.lbl_stream_status.text().startswith("FEHLER")


def test_tracks_without_valid_id_are_rejected(yp, pwin):
    pwin.play_track_now({"title": "ohne ID"})
    pwin.add_to_queue({"id": "x&list=PL", "title": "böse"})
    assert pwin.queue == []
    pwin.search_results = [{"title": "kaputt"}, make_track(43)]
    pwin.play_all_search_results()
    assert [t["id"] for t in pwin.queue] == [tid(43)]


def test_play_pause_with_nothing_loaded_restarts_current_track(yp, pwin):
    for n in (44, 45, 46):
        make_cached(yp, tid(n))
    pwin.queue = [make_track(44), make_track(45), make_track(46)]
    pwin.current_index = 2
    pwin.toggle_play_pause()
    assert pwin.current_index == 2
    assert played_files(pwin) == [f"{tid(46)}.webm"]


def test_play_pause_with_empty_queue_does_nothing(pwin):
    pwin.toggle_play_pause()
    pwin.player.play.assert_not_called()
    assert pwin.lbl_stream_status.text() != "SPIELT"


# ---------------------------------------------------------------------------
# Weiter/Zurück, Repeat, Shuffle, Titelende
# ---------------------------------------------------------------------------
@pytest.fixture
def cached_queue(yp, pwin):
    def build(start, count):
        for n in range(start, start + count):
            make_cached(yp, tid(n))
        pwin.queue = [make_track(n) for n in range(start, start + count)]
        return pwin
    return build


def end_of_media(win):
    win.player.duration.return_value = 180000
    win.player.position.return_value = 180000
    win.on_media_status_changed(STATUS.EndOfMedia)


def test_next_and_prev_at_boundaries(cached_queue):
    win = cached_queue(50, 3)
    win.play_index(2)
    win.play_next()
    assert win.current_index == 2 and win.lbl_stream_status.text() == "ENDE"
    win.repeat_mode = "all"
    win.play_next()
    assert win.current_index == 0
    win.play_prev()
    assert win.current_index == 2


def test_manual_next_at_end_keeps_status_while_playing(cached_queue):
    win = cached_queue(53, 2)
    win.play_index(1)
    win.player.playbackState.return_value = PLAYING
    win.play_next()
    assert win.lbl_stream_status.text() == "SPIELT"


def test_prev_restarts_track_after_three_seconds(cached_queue):
    win = cached_queue(55, 2)
    win.play_index(1)
    win.player.position.return_value = 5000
    win.play_prev()
    win.player.setPosition.assert_called_with(0)
    assert win.current_index == 1


def test_end_of_media_repeat_modes(cached_queue):
    win = cached_queue(57, 2)
    win.play_index(0)
    end_of_media(win)
    assert win.current_index == 1
    end_of_media(win)
    assert win.current_index == 1 and win.lbl_stream_status.text() == "ENDE"

    win.repeat_mode = "all"
    end_of_media(win)
    assert win.current_index == 0

    win.repeat_mode = "one"
    win.player.setPosition.reset_mock()
    end_of_media(win)
    assert win.current_index == 0
    win.player.setPosition.assert_called_with(0)


def test_single_track_repeat_all_loops(cached_queue):
    win = cached_queue(59, 1)
    win.repeat_mode = "all"
    win.play_index(0)
    end_of_media(win)
    assert len(played_files(win)) == 2


def test_shuffle_never_repeats_current_and_prev_goes_back(cached_queue):
    win = cached_queue(60, 4)
    win.toggle_shuffle()
    win.play_index(0)
    visited = [0]
    for _ in range(30):
        before = win.current_index
        win.play_next()
        assert win.current_index != before
        visited.append(win.current_index)
    win.play_prev()
    assert win.current_index == visited[-2]
    win.play_prev()
    assert win.current_index == visited[-3]


def test_shuffle_with_single_track_ends_instead_of_looping(cached_queue):
    win = cached_queue(64, 1)
    win.toggle_shuffle()
    win.play_index(0)
    end_of_media(win)
    assert len(played_files(win)) == 1
    assert win.lbl_stream_status.text() == "ENDE"


# ---------------------------------------------------------------------------
# Queue-Verwaltung
# ---------------------------------------------------------------------------
def test_remove_before_current_keeps_current_track(cached_queue):
    win = cached_queue(65, 4)
    win.play_index(2)
    current = win.queue[2]
    win.remove_from_queue(win.queue[0])
    assert win.current_index == 1 and win.queue[win.current_index] is current
    win.remove_from_queue(win.queue[2])  # hinter dem aktuellen
    assert win.current_index == 1 and win.queue[win.current_index] is current
    assert len(played_files(win)) == 1


def test_remove_current_continues_with_successor(cached_queue):
    win = cached_queue(69, 3)
    win.play_index(0)
    successor = win.queue[1]
    win.remove_from_queue(win.queue[0])
    assert win.current_index == 0 and win.queue[0] is successor
    assert played_files(win)[-1] == f"{successor['id']}.webm"


def test_remove_last_current_resets_player(cached_queue):
    win = cached_queue(72, 1)
    win.play_index(0)
    win.remove_from_queue(win.queue[0])
    assert win.queue == [] and win.current_index == -1
    win.player.stop.assert_called()
    assert win.current_title_lbl.text() == "Kein Titel ausgewählt"
    # Die Queue ist wieder "frisch": der nächste hinzugefügte Titel startet
    win.add_to_queue(make_track(72))
    assert win.current_index == 0


def test_remove_prefers_clicked_duplicate(cached_queue):
    win = cached_queue(73, 2)
    dup = dict(win.queue[0])
    win.queue.append(dup)
    win.play_index(0)
    win.remove_from_queue(dup)
    assert len(win.queue) == 2 and all(t is not dup for t in win.queue)
    assert win.current_index == 0


def test_remove_unknown_track_is_noop(cached_queue):
    win = cached_queue(75, 2)
    win.play_index(1)
    win.remove_from_queue(make_track(99))
    assert len(win.queue) == 2 and win.current_index == 1


def test_clear_queue_stops_playback(cached_queue):
    win = cached_queue(77, 2)
    win.play_index(0)
    win.player.stop.reset_mock()
    win.clear_queue()
    assert win.queue == [] and win.current_index == -1
    win.player.stop.assert_called()
    assert win.player.setSource.call_args.args[0].isEmpty()
    assert win.lbl_stream_status.text() == "BEREIT"


def test_clear_queue_cancels_running_download(yp, pwin, qapp, fake_ydl):
    fake_ydl.gates[tid(79)] = threading.Event()
    pwin.queue = [make_track(79)]
    pwin.play_index(0)
    worker = pwin.download_worker
    pwin.clear_queue()
    assert pwin.download_worker is None
    assert worker.wait(5000)
    pump(qapp)
    assert played_files(pwin) == []


def test_add_to_queue_starts_first_track_only(cached_queue):
    win = cached_queue(80, 1)
    track = win.queue.pop()
    win.add_to_queue(track)
    assert win.current_index == 0
    win.add_to_queue(make_track(81))
    assert win.current_index == 0 and len(win.queue) == 2


# ---------------------------------------------------------------------------
# Seek & Lautstärke
# ---------------------------------------------------------------------------
def test_seek_with_zero_duration(pwin):
    pwin.slider_progress.setValue(700)
    pwin.on_seek_moved(700)
    assert pwin.is_seeking
    pwin.on_seek_released()
    assert not pwin.is_seeking
    pwin.player.setPosition.assert_not_called()
    assert pwin.slider_progress.value() == 0
    pwin.seek_relative(5000)
    pwin.player.setPosition.assert_not_called()


def test_seek_and_position_updates(pwin):
    pwin.player.duration.return_value = 200000
    pwin.on_position_changed(50000)
    assert pwin.slider_progress.value() == 250
    pwin.on_seek_moved(500)
    pwin.on_position_changed(60000)          # während des Ziehens nicht überschreiben
    assert pwin.slider_progress.value() == 250
    pwin.slider_progress.setValue(500)
    pwin.on_seek_released()
    pwin.player.setPosition.assert_called_with(100000)
    pwin.on_position_changed(400000)         # Position hinter der Dauer
    assert pwin.slider_progress.value() == 1000

    pwin.player.position.return_value = 199000
    pwin.seek_relative(5000)
    pwin.player.setPosition.assert_called_with(200000)
    pwin.player.position.return_value = 1000
    pwin.seek_relative(-5000)
    pwin.player.setPosition.assert_called_with(0)


def test_position_with_unknown_duration_resets_slider(pwin):
    pwin.slider_progress.setValue(400)
    pwin.on_position_changed(0)
    assert pwin.slider_progress.value() == 0


def test_volume_change_unmutes(pwin):
    audio = pwin.audio_output = MagicMock()
    audio.isMuted.return_value = True
    pwin.on_volume_changed(40)
    audio.setVolume.assert_called_with(0.4)
    audio.setMuted.assert_called_with(False)

    audio.reset_mock()
    pwin.on_volume_changed(0)
    audio.setMuted.assert_not_called()


def test_toggle_mute_roundtrip(pwin):
    audio = pwin.audio_output = MagicMock()
    audio.isMuted.return_value = False
    pwin.toggle_mute()
    audio.setMuted.assert_called_with(True)
    audio.isMuted.return_value = True
    pwin.toggle_mute()
    audio.setMuted.assert_called_with(False)
    audio.setVolume.assert_not_called()      # Lautstärke bleibt unverändert erhalten


# ---------------------------------------------------------------------------
# Verlauf & Favoriten
# ---------------------------------------------------------------------------
def test_history_dedup_cap_and_broken_entries(pwin):
    pwin.history = [{"title": "ohne ID"}, "kaputt", make_track(1)]
    pwin.add_to_history(make_track(1))
    assert [h.get("id") for h in pwin.history] == [tid(1), None]
    pwin.add_to_history({"title": "ohne ID"})
    assert len(pwin.history) == 2

    pwin.history = []
    for n in range(150):
        pwin.add_to_history(make_track(n))
    assert len(pwin.history) == 100
    assert pwin.history[0]["id"] == tid(149)
    pwin.add_to_history(make_track(120))
    assert len(pwin.history) == 100 and pwin.history[0]["id"] == tid(120)
    assert sum(1 for h in pwin.history if h["id"] == tid(120)) == 1


def test_favorites_toggle_by_id(pwin):
    pwin.favorites = []
    pwin.toggle_favorite(make_track(1))
    pwin.toggle_favorite(make_track(2))
    assert [f["id"] for f in pwin.favorites] == [tid(2), tid(1)]
    pwin.toggle_favorite(dict(make_track(1)))    # anderes Objekt, gleiche ID
    assert [f["id"] for f in pwin.favorites] == [tid(2)]


def test_favorites_tolerate_missing_ids(pwin):
    pwin.favorites = [{"title": "Altlast ohne ID"}]
    pwin.switch_view(pwin.content_stack.count() - 1)  # Seite ohne Listen-Neuaufbau
    pwin.toggle_favorite({"title": "ohne ID"})
    assert len(pwin.favorites) == 1
    pwin.toggle_favorite(make_track(3))
    assert len(pwin.favorites) == 2
    pwin.toggle_favorite(make_track(3))
    assert pwin.favorites == [{"title": "Altlast ohne ID"}]
    pwin.favorites = []


def test_current_favorite_button_follows_toggle(cached_queue):
    win = cached_queue(85, 1)
    win.favorites = []
    win.play_index(0)
    win.update_current_fav_ui = MagicMock()
    win.toggle_current_favorite()
    win.update_current_fav_ui.assert_called_with(True)
    win.toggle_current_favorite()
    win.update_current_fav_ui.assert_called_with(False)
    assert win.favorites == []


# ---------------------------------------------------------------------------
# Beenden
# ---------------------------------------------------------------------------
def test_close_shuts_down_running_download(yp, pwin, qapp, fake_ydl):
    fake_ydl.gates[tid(90)] = threading.Event()
    fake_ydl.gates[tid(91)] = threading.Event()
    pwin.is_shuffle = True
    pwin.queue = [make_track(90), make_track(91)]
    pwin.play_index(0)
    retired = pwin.download_worker
    pwin.play_index(1)
    current = pwin.download_worker
    orphans_before = set(yp._ORPHANED_THREADS)

    started = time.monotonic()
    pwin.close()
    assert time.monotonic() - started < 6
    assert retired.isFinished() and current.isFinished()
    assert not pwin.discord_worker.isRunning()
    assert set(yp._ORPHANED_THREADS) == orphans_before
    pump(qapp)
    assert played_files(pwin) == []


def test_close_cancels_prefetch(yp, pwin, qapp, fake_ydl):
    make_cached(yp, tid(92))
    fake_ydl.gates[tid(93)] = threading.Event()
    pwin.queue = [make_track(92), make_track(93)]
    pwin.play_index(0)
    assert wait_until(qapp, lambda: yp.is_download_in_flight(tid(93)))
    pwin.close()
    assert pwin.thread_pool.waitForDone(5000)
    assert not yp.is_download_in_flight(tid(93))
    assert yp.get_cached_audio_path(tid(93)) is None


def test_prefetch_next_track_and_cancel_on_skip(yp, pwin, qapp, fake_ydl):
    for n in (94, 96):
        make_cached(yp, tid(n))
    fake_ydl.gates[tid(95)] = threading.Event()
    pwin.queue = [make_track(94), make_track(95), make_track(96), make_track(97)]
    pwin.play_index(0)
    assert wait_until(qapp, lambda: yp.is_download_in_flight(tid(95)))
    # Nutzer springt direkt zu Titel 3: der Prefetch von Titel 2 wird nicht mehr gebraucht
    pwin.play_index(2)
    assert wait_until(qapp, lambda: not yp.is_download_in_flight(tid(95)))
    assert yp.get_cached_audio_path(tid(95)) is None
    assert wait_until(qapp, lambda: yp.get_cached_audio_path(tid(97)) is not None)
