"""Tests für die UI-Schicht: Track-Zeilen, Fensteraufbau, Google-Anmeldung, Ansichten, Suche, Thumbnails."""
import json
import threading
import time

import pytest
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QImage
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QLabel


# -----------------------------------------------------------------------------
# Hilfsmittel
# -----------------------------------------------------------------------------
def make_track(i, **extra):
    track = {
        "id": f"vid{i:08d}",
        "title": f"Titel {i}",
        "uploader": f"Interpret {i}",
        "duration": "3:21",
        "thumbnail": "",
    }
    track.update(extra)
    return track


def pump(qapp, condition, timeout=5.0):
    """Verarbeitet Qt-Events, bis `condition()` wahr ist (oder Timeout)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        qapp.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    qapp.processEvents()
    return condition()


def png_bytes(width=8, height=8):
    from PyQt6.QtCore import QBuffer, QIODevice

    img = QImage(width, height, QImage.Format.Format_RGB32)
    img.fill(0x336699)
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


class FakeListWorker(QThread):
    """Ersatz für Such-/Listen-Worker: liefert vorgegebene Daten, optional erst nach Freigabe."""
    finished = pyqtSignal(list)
    error = pyqtSignal(str)

    def __init__(self, result=None, fail=None, gate=None):
        super().__init__()
        self.result = result if result is not None else []
        self.fail = fail
        self.gate = gate
        self.run_thread = None

    def run(self):
        if self.gate is not None:
            self.gate.wait(10)
        if self.fail is not None:
            self.error.emit(self.fail)
        else:
            self.finished.emit(self.result)


class FakeDictWorker(FakeListWorker):
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)


class FakeLoginWorker(QThread):
    finished = pyqtSignal(bool, str)
    instances = []

    def __init__(self, gate=None, outcome=(False, "abgebrochen")):
        super().__init__()
        self.gate = gate
        self.outcome = outcome
        FakeLoginWorker.instances.append(self)

    def run(self):
        if self.gate is not None:
            self.gate.wait(10)
        self.finished.emit(*self.outcome)


@pytest.fixture(autouse=True)
def dialogs(yp, monkeypatch):
    """Modale Dialoge würden die Tests blockieren: abfangen und protokollieren."""
    calls = []
    answer = {"question": yp.QMessageBox.StandardButton.Yes}

    def record(kind):
        def _fn(*args, **kwargs):
            calls.append((kind, args[1] if len(args) > 1 else "", args[2] if len(args) > 2 else ""))
            if kind == "question":
                return answer["question"]
            return yp.QMessageBox.StandardButton.Ok
        return _fn

    for kind in ("information", "warning", "question"):
        monkeypatch.setattr(yp, f"message_{kind}", record(kind))
    return type("Dialogs", (), {"calls": calls, "answer": answer})


@pytest.fixture(autouse=True)
def clean_data_files(yp):
    """Jeder Test startet und endet ohne gespeicherte Zustandsdateien."""
    files = [yp.FAVORITES_FILE, yp.HISTORY_FILE, yp.SETTINGS_FILE, yp.SESSION_FILE,
             yp.GOOGLE_ACCOUNT_FILE, yp.DISCORD_SESSION_FILE]
    for f in files:
        f.unlink(missing_ok=True)
    yield
    for f in files:
        f.unlink(missing_ok=True)


@pytest.fixture
def no_thumb_pool(window, monkeypatch):
    """Fängt Thumbnail-Aufträge ab, statt sie im Thread-Pool auszuführen."""
    started = []
    monkeypatch.setattr(window.thumb_pool, "start", lambda task, *a: started.append(task), raising=False)
    return started


def finish_workers(qapp, *workers):
    for w in workers:
        assert w.wait(5000)
    qapp.processEvents()
    qapp.processEvents()


# -----------------------------------------------------------------------------
# TrackRowWidget
# -----------------------------------------------------------------------------
def test_track_row_renders_untrusted_text_as_plain_text(yp, qapp):
    html = '<img src="http://evil.invalid/x.png"><a href="http://evil.invalid">Klick</a>'
    row = yp.TrackRowWidget({"id": "x", "title": html, "uploader": "<b>fett</b>", "duration": "<i>1</i>"})
    assert row.title_lbl.textFormat() == Qt.TextFormat.PlainText
    assert row.artist_lbl.textFormat() == Qt.TextFormat.PlainText
    assert row.title_lbl.text() == html
    for lbl in row.findChildren(QLabel):
        assert lbl.textFormat() == Qt.TextFormat.PlainText or lbl is row.thumb_label


def test_track_row_tolerates_missing_and_non_string_fields(yp, qapp):
    row = yp.TrackRowWidget({"id": "x", "title": None, "uploader": 2024, "duration": None})
    assert row.title_lbl.text() == ""
    assert row.artist_lbl.text() == "2024"
    # Kein Dict -> leere Zeile statt Absturz
    assert yp.TrackRowWidget(None).track == {}


def test_queue_row_update_fav_icon_does_not_crash(yp, qapp):
    row = yp.TrackRowWidget(make_track(1), is_queue=True)
    row.update_fav_icon(True)
    assert row.is_fav is True
    assert not hasattr(row, "fav_btn")


def test_track_row_buttons_emit_their_track(yp, qapp):
    track = make_track(7)
    row = yp.TrackRowWidget(track)
    got = []
    row.play_requested.connect(lambda t: got.append(("play", t["id"])))
    row.queue_requested.connect(lambda t: got.append(("queue", t["id"])))
    row.fav_requested.connect(lambda t: got.append(("fav", t["id"])))
    row.play_btn.click()
    row.queue_btn.click()
    row.fav_btn.click()
    assert got == [("play", track["id"]), ("queue", track["id"]), ("fav", track["id"])]


def test_set_thumbnail_ignores_null_pixmap(yp, qapp):
    from PyQt6.QtGui import QPixmap

    row = yp.TrackRowWidget(make_track(1))
    row.set_thumbnail(None)
    row.set_thumbnail(QPixmap())
    assert row.thumb_label.pixmap().isNull()


# -----------------------------------------------------------------------------
# Zustand von der Festplatte
# -----------------------------------------------------------------------------
def test_sanitize_tracks_drops_invalid_entries(yp):
    data = [
        make_track(1),
        "kein dict",
        None,
        {"title": "ohne id"},
        {"id": "", "title": "leere id"},
        {"id": 42, "title": "id ist keine Zeichenkette"},
        {"id": "zu_kurz", "title": "keine Video-ID"},
        {"id": "../../../etc", "title": "keine Video-ID"},
        {"id": "nur_id_0001"},
        make_track(1, title="Duplikat"),
        {"id": "zahlen_0001", "title": 5, "uploader": None, "duration": 200, "thumbnail": ["x"]},
    ]
    result = yp.YPlayerWindow._sanitize_tracks(data)
    assert [t["id"] for t in result] == ["vid00000001", "nur_id_0001", "zahlen_0001"]
    assert result[1]["title"] == "Unbekannter Titel"
    assert result[2] == {"id": "zahlen_0001", "title": "5", "uploader": "Unbekannter Interpret", "duration": "3:20", "thumbnail": ""}
    assert yp.YPlayerWindow._sanitize_tracks({"id": "x"}) == []
    assert yp.YPlayerWindow._sanitize_tracks(None) == []
    # Ohne Duplikat-Filter (Suchergebnisse) bleibt die Reihenfolge vollständig
    assert len(yp.YPlayerWindow._sanitize_tracks([make_track(1), make_track(1)], dedupe=False)) == 2


def test_sanitize_settings(yp):
    fn = yp.YPlayerWindow._sanitize_settings
    skin = yp.DEFAULT_SKIN
    assert fn(None) == {"discord_rpc": True, "google_auto_login": False, "skin": skin}
    assert fn([1, 2]) == {"discord_rpc": True, "google_auto_login": False, "skin": skin}
    cleaned = fn({"discord_rpc": "nein", "google_auto_login": "yes", "volume": 55})
    assert cleaned == {"discord_rpc": True, "google_auto_login": False, "volume": 55, "skin": skin}
    assert fn({"discord_rpc": False, "google_auto_login": True}) == {"discord_rpc": False, "google_auto_login": True, "skin": skin}


def test_window_survives_corrupt_state_files(yp, qapp):
    yp.FAVORITES_FILE.write_text(json.dumps([{"title": "ohne id"}, 3, make_track(1)]), encoding="utf-8")
    yp.HISTORY_FILE.write_text(json.dumps({"kein": "array"}), encoding="utf-8")
    yp.SETTINGS_FILE.write_text(json.dumps(["falscher", "typ"]), encoding="utf-8")
    yp.GOOGLE_ACCOUNT_FILE.write_text(json.dumps("text"), encoding="utf-8")
    yp.DISCORD_SESSION_FILE.write_text(json.dumps(["id", "username"]), encoding="utf-8")

    win = yp.YPlayerWindow()
    try:
        assert [f["id"] for f in win.favorites] == ["vid00000001"]
        assert win.history == []
        assert win.settings == {"discord_rpc": True, "google_auto_login": False, "skin": yp.DEFAULT_SKIN}
        assert win.google_account_info is None
        assert win.discord_user is None
        assert win.yt_instance is None
        assert win.content_stack.currentIndex() == yp.PAGE_DISCORD_LOGIN
        assert "(1)" in win.btn_nav_favs.text()
        # Die bereinigten Daten lassen sich überall anzeigen
        for page in (yp.PAGE_HOME, yp.PAGE_FAVORITES, yp.PAGE_HISTORY, yp.PAGE_QUEUE):
            win.switch_view(page)
        assert win.list_favs.count() == 1
    finally:
        win.close()


def test_history_is_capped_on_load(yp, qapp):
    yp.HISTORY_FILE.write_text(json.dumps([make_track(i) for i in range(150)]), encoding="utf-8")
    win = yp.YPlayerWindow()
    try:
        assert len(win.history) == 100
    finally:
        win.close()


def test_auto_login_only_with_real_boolean(yp, qapp, monkeypatch):
    built = []
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: built.append(1) or object())
    yp.SETTINGS_FILE.write_text(json.dumps({"google_auto_login": "false"}), encoding="utf-8")
    win = yp.YPlayerWindow()
    try:
        assert built == [] and win.yt_instance is None
    finally:
        win.close()

    yp.SETTINGS_FILE.write_text(json.dumps({"google_auto_login": True}), encoding="utf-8")
    win = yp.YPlayerWindow()
    try:
        assert built == [1] and win.yt_instance is not None
        assert win.btn_google_auth.text() == "Abmelden"
        assert win.btn_nav_playlists.isEnabled()
    finally:
        win.close()


# -----------------------------------------------------------------------------
# Fensteraufbau, Navigation, Shortcuts
# -----------------------------------------------------------------------------
def test_page_indices_match_constants(yp, window):
    stack = window.content_stack
    assert stack.count() == 12
    assert stack.widget(yp.PAGE_DESIGN) is window.view_design
    assert stack.widget(yp.PAGE_HOME) is window.view_home
    assert stack.widget(yp.PAGE_DISCORD_LOGIN) is window.view_discord_login
    expected = {
        yp.PAGE_SEARCH: window.list_search,
        yp.PAGE_PLAYLISTS: window.list_playlists,
        yp.PAGE_PLAYLIST_DETAIL: window.list_pdetail,
        yp.PAGE_ALBUMS: window.list_albums,
        yp.PAGE_ALBUM_DETAIL: window.list_adetail,
        yp.PAGE_LIKED: window.list_liked,
        yp.PAGE_QUEUE: window.list_queue,
        yp.PAGE_FAVORITES: window.list_favs,
        yp.PAGE_HISTORY: window.list_hist,
    }
    for page, list_w in expected.items():
        assert list_w.parentWidget() is stack.widget(page)


def test_labels_for_untrusted_text_are_plain_text(window):
    names = [
        "current_title_lbl", "current_artist_lbl", "lbl_stream_status", "lbl_search_header",
        "lbl_playlists_title", "lbl_pdetail_title", "lbl_albums_title", "lbl_adetail_title",
        "lbl_liked_title", "lbl_google_username", "lbl_google_handle",
        "lbl_discord_username", "lbl_discord_handle", "lbl_login_status",
    ]
    for name in names:
        assert getattr(window, name).textFormat() == Qt.TextFormat.PlainText, name


def test_nav_highlight_follows_page_and_detail_pages(yp, window):
    # Der aktive Eintrag wird als Zustand ("active") markiert, nicht über Farben im Code
    def active(btn):
        return bool(btn.property("active"))

    window.switch_view(yp.PAGE_SEARCH)
    assert active(window.btn_nav_search)
    assert not active(window.btn_nav_home)
    window.switch_view(yp.PAGE_PLAYLIST_DETAIL)
    assert active(window.btn_nav_playlists)
    assert not active(window.btn_nav_search)
    window.switch_view(yp.PAGE_ALBUM_DETAIL)
    assert active(window.btn_nav_albums)
    assert not active(window.btn_nav_playlists)
    assert all(btn.styleSheet() == "" for btn in window.nav_buttons.values())


def test_badge_counts(window):
    window.queue = [make_track(1), make_track(2)]
    window.favorites = [make_track(3)]
    window.update_badge_counts()
    assert "(2)" in window.btn_nav_queue.text()
    assert "(1)" in window.btn_nav_favs.text()
    assert window.lbl_card_queue_sub.text() == "2 Titel"
    assert window.lbl_card_favs_sub.text() == "1 Favoriten"


def test_home_recent_shows_history(yp, window, no_thumb_pool):
    window.history = [make_track(i) for i in range(8)]
    window.switch_view(yp.PAGE_HOME)
    assert window.list_home_recent.count() == 5
    assert not window.list_home_recent.isHidden()
    assert window.lbl_home_empty_recent.isHidden()
    window.history = []
    window.refresh_home_recent()
    assert window.list_home_recent.count() == 0
    assert window.list_home_recent.isHidden()


def test_typing_in_search_field_does_not_trigger_shortcuts(yp, qapp, window):
    window.show()
    window.switch_view(yp.PAGE_SEARCH)
    window.activateWindow()
    window.search_input.setFocus()
    qapp.processEvents()
    if qapp.focusWidget() is not window.search_input:
        pytest.skip("Plattform vergibt keinen Tastaturfokus")

    window.queue = [make_track(1), make_track(2)]
    window.current_index = 0
    QTest.keyClicks(window.search_input, "mf np")
    qapp.processEvents()
    assert window.search_input.text() == "mf np"
    assert window.audio_output.isMuted() is False
    assert window.favorites == []
    assert window.current_index == 0

    # Außerhalb des Textfelds greifen die Shortcuts weiterhin
    window.list_search.setFocus()
    qapp.processEvents()
    QTest.keyClick(window.list_search, Qt.Key.Key_M)
    qapp.processEvents()
    assert window.audio_output.isMuted() is True


def test_toggle_shortcuts_do_not_auto_repeat(window):
    by_key = {s.key().toString(): s for s in window.shortcuts}
    assert set(by_key) == {"Space", "Right", "Left", "N", "P", "M", "F", "D"}
    for key in ("Space", "N", "P", "M", "F", "D"):
        assert by_key[key].autoRepeat() is False
    assert by_key["Right"].autoRepeat() is True


# -----------------------------------------------------------------------------
# Suche & Worker-Lebensdauer
# -----------------------------------------------------------------------------
def test_stale_search_result_is_ignored_and_old_worker_kept_alive(yp, qapp, window, monkeypatch, no_thumb_pool):
    gate = threading.Event()
    workers = {}
    handler_threads = []

    def factory(query, limit=20):
        if query == "a":
            w = FakeListWorker([make_track(1, title="Ergebnis A")], gate=gate)
        else:
            w = FakeListWorker([make_track(2, title="Ergebnis B")])
        workers[query] = w
        return w

    monkeypatch.setattr(yp, "SearchWorker", factory)
    original = window.on_search_finished

    def spy(results):
        handler_threads.append(threading.current_thread() is threading.main_thread())
        original(results)

    monkeypatch.setattr(window, "on_search_finished", spy, raising=False)

    window.search_input.setText("a")
    window.start_search()
    window.search_input.setText("b")
    window.start_search()

    assert window.search_worker is workers["b"]
    # Der abgelöste, noch laufende Worker darf nicht freigegeben werden
    assert workers["a"] in window._retired_workers
    assert workers["a"].isRunning()

    assert pump(qapp, lambda: window.list_search.count() == 1)
    assert window.search_results[0]["title"] == "Ergebnis B"

    gate.set()
    finish_workers(qapp, workers["a"], workers["b"])
    assert window.search_results[0]["title"] == "Ergebnis B"
    assert window.lbl_search_header.text() == "SUCHERGEBNISSE (1)"
    assert handler_threads == [True]


def test_search_error_is_shown_and_clears_previous_results(yp, qapp, window, monkeypatch, no_thumb_pool):
    window.search_results = [make_track(1)]
    worker = FakeListWorker(fail="<b>kaputt</b>")
    monkeypatch.setattr(yp, "SearchWorker", lambda q, limit=20: worker)
    window.search_input.setText("irgendwas")
    window.start_search()
    assert window.search_results == []
    assert pump(qapp, lambda: window.lbl_search_header.text().startswith("FEHLER"))
    assert window.lbl_search_header.text() == "FEHLER: <b>kaputt</b>"
    finish_workers(qapp, worker)
    # "Alle abspielen" ohne Treffer ist wirkungslos
    window.play_all_search_results()
    assert window.queue == []


def test_stale_search_error_does_not_overwrite_newer_result(yp, qapp, window, monkeypatch, no_thumb_pool):
    gate = threading.Event()
    workers = []

    def factory(query, limit=20):
        w = FakeListWorker(fail="alt", gate=gate) if not workers else FakeListWorker([make_track(5)])
        workers.append(w)
        return w

    monkeypatch.setattr(yp, "SearchWorker", factory)
    window.search_input.setText("eins")
    window.start_search()
    window.search_input.setText("zwei")
    window.start_search()
    assert pump(qapp, lambda: window.list_search.count() == 1)
    gate.set()
    finish_workers(qapp, *workers)
    assert window.lbl_search_header.text() == "SUCHERGEBNISSE (1)"


def test_empty_search_does_nothing(yp, window, monkeypatch):
    monkeypatch.setattr(yp, "SearchWorker", lambda *a, **k: pytest.fail("darf nicht starten"))
    window.switch_view(yp.PAGE_HOME)
    window.search_input.setText("   ")
    window.start_search()
    assert window.content_stack.currentIndex() == yp.PAGE_HOME


def test_search_results_without_id_are_dropped(window, no_thumb_pool):
    window.on_search_finished([{"id": None, "title": "kaputt"}, make_track(1), "x"])
    assert [t["id"] for t in window.search_results] == ["vid00000001"]
    assert window.list_search.count() == 1


def test_quick_search_starts_search(yp, qapp, window, monkeypatch, no_thumb_pool):
    queries = []

    def factory(query, limit=20):
        queries.append(query)
        return FakeListWorker([make_track(1)])

    monkeypatch.setattr(yp, "SearchWorker", factory)
    window.trigger_quick_search("Rock Classics")
    assert queries == ["Rock Classics"]
    assert window.content_stack.currentIndex() == yp.PAGE_SEARCH
    assert pump(qapp, lambda: window.list_search.count() == 1)
    finish_workers(qapp, window.search_worker)


# -----------------------------------------------------------------------------
# Listenaufbau
# -----------------------------------------------------------------------------
def test_populate_list_marks_playing_and_favorite_rows(window, no_thumb_pool):
    tracks = [make_track(i) for i in range(3)]
    window.queue = [tracks[1]]
    window.current_index = 0
    window.favorites = [tracks[2]]
    window.populate_list(window.list_search, tracks)
    rows = [window.list_search.itemWidget(window.list_search.item(i)) for i in range(3)]
    assert [r.is_playing for r in rows] == [False, True, False]
    assert [r.is_fav for r in rows] == [False, False, True]


def test_populate_list_tolerates_tracks_without_id(window, no_thumb_pool):
    window.queue = [{"title": "ohne id"}]
    window.current_index = 0
    window.favorites = [{"title": "auch ohne id"}]
    window.populate_list(window.list_search, [{"title": "x"}, None, make_track(1)])
    assert window.list_search.count() == 2
    first = window.list_search.itemWidget(window.list_search.item(0))
    assert first.is_playing is False and first.is_fav is False
    window.populate_list(window.list_search, None)
    assert window.list_search.count() == 0


def test_large_list_is_built_in_batches(qapp, window, no_thumb_pool):
    batch = window.POPULATE_BATCH
    tracks = [make_track(i) for i in range(batch * 3 + 7)]
    lw = window.list_favs
    window.populate_list(lw, tracks)
    # Alle Einträge sind sofort vorhanden, Widgets zunächst nur für den ersten Block
    assert lw.count() == len(tracks)
    assert lw.itemWidget(lw.item(batch - 1)) is not None
    assert lw.itemWidget(lw.item(batch)) is None
    assert pump(qapp, lambda: lw.itemWidget(lw.item(len(tracks) - 1)) is not None)
    assert lw.itemWidget(lw.item(len(tracks) - 1)).track is tracks[-1]


def test_repopulating_cancels_pending_batches(qapp, window, no_thumb_pool):
    batch = window.POPULATE_BATCH
    lw = window.list_favs
    window.populate_list(lw, [make_track(i) for i in range(batch * 3)])
    new_tracks = [make_track(1000 + i) for i in range(batch + 5)]
    window.populate_list(lw, new_tracks)
    assert pump(qapp, lambda: lw.itemWidget(lw.item(lw.count() - 1)) is not None)
    for _ in range(5):
        qapp.processEvents()
    assert lw.count() == len(new_tracks)
    assert [lw.itemWidget(lw.item(i)).track["id"] for i in range(lw.count())] == [t["id"] for t in new_tracks]

    # Leeren während des Aufbaus darf ebenfalls nichts mehr nachliefern
    window.populate_list(lw, [make_track(i) for i in range(batch * 2)])
    window._clear_list(lw)
    for _ in range(5):
        qapp.processEvents()
    assert lw.count() == 0


# -----------------------------------------------------------------------------
# Thumbnails
# -----------------------------------------------------------------------------
def test_thumbnail_requests_are_deduplicated_and_only_http(yp, window, no_thumb_pool):
    t1 = make_track(1, thumbnail="https://i.ytimg.com/vi/x/hqdefault.jpg")
    t2 = make_track(2, thumbnail="file:///etc/passwd")
    rows = [yp.TrackRowWidget(t1), yp.TrackRowWidget(t1), yp.TrackRowWidget(t2)]
    window.request_thumbnail(t1, rows[0])
    window.request_thumbnail(t1, rows[1])
    window.request_thumbnail(t2, rows[2])
    window.request_thumbnail({"title": "ohne id"}, rows[2])
    assert [(task.track_id, task.url) for task in no_thumb_pool] == [
        (t1["id"], t1["thumbnail"]),
        (t2["id"], None),
    ]
    # Nach Ablauf der Sperrfrist wird ein fehlgeschlagener Abruf erneut versucht
    window._thumb_requested_at[t1["id"]] -= window.THUMB_RETRY_SECONDS + 1
    window.request_thumbnail(t1, rows[0])
    assert len(no_thumb_pool) == 3


def test_loaded_thumbnail_reaches_all_waiting_rows(yp, window, no_thumb_pool):
    track = make_track(1)
    window.queue = [track]
    window.current_index = 0
    window.populate_list(window.list_search, [track])
    window.populate_list(window.list_hist, [track])
    # Playlist-Übersicht wurde früher nie aktualisiert
    window.on_playlists_loaded([{"playlistId": track["id"], "title": "Liste"}])

    window.on_thumb_loaded(track["id"], png_bytes())

    for lw in (window.list_search, window.list_hist):
        row = lw.itemWidget(lw.item(0))
        assert not row.thumb_label.pixmap().isNull()
    # Eine Playlist mit derselben ID teilt sich den Namensraum nicht mit dem Titel ...
    playlist_row = window.list_playlists.itemWidget(window.list_playlists.item(0))
    assert playlist_row.thumb_label.pixmap().isNull()
    # ... sie erhält ihr eigenes Bild
    window.on_thumb_loaded(f"playlist:{track['id']}", png_bytes())
    assert not playlist_row.thumb_label.pixmap().isNull()
    assert not window.current_thumb.pixmap().isNull()
    assert track["id"] not in window._thumb_waiters

    # Neue Zeilen erhalten das Bild direkt aus dem Cache, ohne neuen Auftrag
    before = len(no_thumb_pool)
    row = yp.TrackRowWidget(track)
    window.request_thumbnail(track, row)
    assert len(no_thumb_pool) == before
    assert not row.thumb_label.pixmap().isNull()


def test_thumbnail_callback_decodes_and_scales_off_thread(qapp, window, no_thumb_pool):
    track = make_track(1, thumbnail="https://example.invalid/a.jpg")
    window.populate_list(window.list_search, [track])
    task = no_thumb_pool[0]
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("r", task.callback(track["id"], png_bytes(960, 720))))
    t.start()
    t.join(5)
    assert pump(qapp, lambda: track["id"] in window.cached_pixmaps)
    pix = window.cached_pixmaps[track["id"]]
    assert max(pix.width(), pix.height()) == window.THUMB_MAX_EDGE
    # Unlesbare Daten werden stillschweigend verworfen
    task.callback("anderes", b"kein bild")
    window.on_thumb_loaded("anderes", b"kein bild")
    qapp.processEvents()
    assert "anderes" not in window.cached_pixmaps


def test_thumbnail_for_deleted_rows_is_harmless(qapp, window, no_thumb_pool):
    from PyQt6 import sip

    track = make_track(1)
    window.populate_list(window.list_search, [track])
    row = window.list_search.itemWidget(window.list_search.item(0))
    sip.delete(row)
    window.on_thumb_loaded(track["id"], png_bytes())
    assert track["id"] in window.cached_pixmaps
    # Auch der direkte Zugriff auf eine gelöschte Zeile wirft nicht
    row.set_thumbnail(window.cached_pixmaps[track["id"]])


def test_pixmap_cache_is_bounded_lru(yp, window, monkeypatch, no_thumb_pool):
    monkeypatch.setattr(window, "THUMB_CACHE_MAX", 3, raising=False)
    data = png_bytes()
    for i in range(3):
        window.on_thumb_loaded(f"id{i}", data)
    # id0 wird benutzt und bleibt deshalb erhalten
    window.request_thumbnail({"id": "id0"}, yp.TrackRowWidget({"id": "id0"}))
    window.on_thumb_loaded("id3", data)
    window.on_thumb_loaded("id4", data)
    assert list(window.cached_pixmaps) == ["id0", "id3", "id4"]


def test_thread_pool_is_bounded(window):
    assert 1 <= window.thread_pool.maxThreadCount() <= 8


# -----------------------------------------------------------------------------
# Google-Ansichten
# -----------------------------------------------------------------------------
def test_google_views_without_session_start_login_instead_of_crashing(yp, window, monkeypatch):
    calls = []
    monkeypatch.setattr(window, "handle_google_auth", lambda: calls.append(1), raising=False)
    window.switch_view(yp.PAGE_HOME)
    window.open_playlists_view()
    window.open_albums_view()
    window.open_liked_songs_view()
    window.open_playlist_detail({"playlistId": "PL1", "title": "x"})
    window.open_album_detail({"browseId": "B1", "title": "x"})
    assert len(calls) == 5
    assert window.content_stack.currentIndex() == yp.PAGE_HOME
    assert not window.btn_nav_playlists.isEnabled()


def test_play_all_with_nothing_loaded_is_a_no_op(window):
    window.play_all_playlist_tracks()
    window.play_all_album_tracks()
    window.play_all_liked_tracks()
    window.current_playlist_tracks = []
    window.current_album_tracks = []
    window.current_liked_tracks = []
    window.play_all_playlist_tracks()
    window.play_all_album_tracks()
    window.play_all_liked_tracks()
    assert window.queue == [] and window.current_index == -1


@pytest.mark.parametrize("payload", [None, [], [None, "x", {}, {"title": "ohne id"}]])
def test_loaded_handlers_accept_empty_or_broken_data(window, no_thumb_pool, payload):
    window.on_playlists_loaded(payload)
    window.on_albums_loaded(payload)
    window.on_liked_songs_loaded(payload)
    assert window.list_playlists.count() == 0
    assert window.list_albums.count() == 0
    assert window.list_liked.count() == 0
    assert window.playlists_data == [] and window.albums_data == []
    assert window.lbl_playlists_title.text() == "MEINE GOOGLE PLAYLISTS (0)"
    assert window.lbl_liked_title.text() == "LIEBLINGSLIEDER (0 TITEL)"


@pytest.mark.parametrize("payload", [None, {}, {"title": None, "tracks": None, "artists": None}])
def test_detail_handlers_accept_empty_or_broken_data(window, no_thumb_pool, payload):
    window.on_playlist_detail_loaded(payload)
    window.on_album_detail_loaded(payload)
    assert window.current_playlist_tracks == [] and window.current_album_tracks == []
    assert window.lbl_pdetail_title.text() == "PLAYLIST (0 TITEL)"
    assert window.lbl_adetail_title.text() == "ALBUM (0 TITEL)"


def test_playlists_and_albums_with_missing_keys(yp, window, no_thumb_pool):
    window.on_playlists_loaded([
        {"playlistId": "PL1", "title": None, "thumbnails": None},
        {"playlistId": "PL2", "title": "<b>Mix</b>", "count": 12, "thumbnails": [{"url": "https://x/y.jpg"}]},
        {"playlistId": "PL3", "thumbnails": ["kaputt"]},
    ])
    rows = [window.list_playlists.itemWidget(window.list_playlists.item(i)) for i in range(3)]
    assert [r.title_lbl.text() for r in rows] == ["Unbenannte Playlist", "<b>Mix</b>", "Unbenannte Playlist"]
    assert [r.artist_lbl.text() for r in rows] == ["Playlist", "12 Titel", "Playlist"]
    assert len(window.playlists_data) == window.list_playlists.count() == 3

    window.on_albums_loaded([
        {"browseId": "B1", "title": "Album", "artists": None, "year": None},
        {"browseId": "B2", "title": "Zwei", "artists": [{"name": "A"}, {"name": None}, None], "year": "1999"},
        {"browseId": "B3", "year": 2001},
    ])
    rows = [window.list_albums.itemWidget(window.list_albums.item(i)) for i in range(3)]
    assert [r.artist_lbl.text() for r in rows] == ["", "A", "2001"]
    assert rows[2].title_lbl.text() == "Unbekanntes Album"


def test_track_conversion_handles_none_fields(window, no_thumb_pool):
    raw = [
        None,
        {"videoId": None, "title": "nicht abspielbar"},
        {"videoId": "kurz", "title": "keine Video-ID"},
        {"videoId": "video_____1", "title": None, "artists": None, "duration": None, "thumbnails": None},
        {"videoId": "video_____2", "title": "Zwei", "artists": [{"name": "A"}, {"name": "B"}], "duration": "2:00",
         "thumbnails": [{"url": "https://i.ytimg.com/1.jpg"}, {"url": "https://i.ytimg.com/2.jpg"}]},
    ]
    window.on_playlist_detail_loaded({"title": "Meine Liste", "tracks": raw})
    assert window.current_playlist_tracks == [
        {"id": "video_____1", "title": "Unbekannter Titel", "uploader": "Unbekannt", "duration": "--:--",
         "thumbnail": "https://i.ytimg.com/vi/video_____1/hqdefault.jpg"},
        {"id": "video_____2", "title": "Zwei", "uploader": "A, B", "duration": "2:00",
         "thumbnail": "https://i.ytimg.com/2.jpg"},
    ]
    assert window.lbl_pdetail_title.text() == "MEINE LISTE (2 TITEL)"

    window.on_album_detail_loaded({"title": "Platte", "artists": [{"name": "Band"}], "tracks": raw})
    assert [t["uploader"] for t in window.current_album_tracks] == ["Band", "A, B"]
    assert window.lbl_adetail_title.text() == "PLATTE - Band (2 TITEL)"

    window.on_liked_songs_loaded(raw)
    assert [t["id"] for t in window.current_liked_tracks] == ["video_____1", "video_____2"]
    assert window.list_liked.count() == 2


def test_playlist_row_button_opens_that_playlist(window, monkeypatch, no_thumb_pool):
    opened = []
    monkeypatch.setattr(window, "open_playlist_detail", lambda pl: opened.append(pl["playlistId"]), raising=False)
    window.on_playlists_loaded([{"playlistId": "PL1", "title": "a"}, {"playlistId": "PL2", "title": "b"}])
    for i in range(2):
        window.list_playlists.itemWidget(window.list_playlists.item(i)).play_btn.click()
    window.on_playlist_item_clicked(window.list_playlists.item(1))
    assert opened == ["PL1", "PL2", "PL2"]


def test_playlist_detail_without_id_shows_message(yp, window, monkeypatch):
    monkeypatch.setattr(yp, "PlaylistTracksWorker", lambda *a: pytest.fail("darf nicht starten"))
    monkeypatch.setattr(yp, "AlbumTracksWorker", lambda *a: pytest.fail("darf nicht starten"))
    window.yt_instance = object()
    window.open_playlist_detail({"title": None})
    assert window.content_stack.currentIndex() == yp.PAGE_PLAYLIST_DETAIL
    assert window.lbl_pdetail_title.text() == "PLAYLIST (NICHT VERFÜGBAR)"
    window.open_album_detail({})
    assert window.lbl_adetail_title.text() == "ALBUM (NICHT VERFÜGBAR)"
    window.open_playlist_detail(None)


def test_stale_playlist_detail_is_ignored(yp, qapp, window, monkeypatch, no_thumb_pool):
    gate = threading.Event()
    workers = {}

    def factory(yt, pid):
        data = {"title": pid, "tracks": [{"videoId": f"video___{pid}", "title": pid}]}
        workers[pid] = FakeDictWorker(data, gate=gate if pid == "ALT" else None)
        return workers[pid]

    monkeypatch.setattr(yp, "PlaylistTracksWorker", factory)
    window.yt_instance = object()
    window.open_playlist_detail({"playlistId": "ALT", "title": "alt"})
    window.open_playlist_detail({"playlistId": "NEU", "title": "neu"})
    assert pump(qapp, lambda: window.list_pdetail.count() == 1)
    gate.set()
    finish_workers(qapp, *workers.values())
    assert window.lbl_pdetail_title.text() == "NEU (1 TITEL)"
    assert window.current_playlist_tracks[0]["id"] == "video___NEU"


def test_view_error_is_shown_but_keeps_session(yp, qapp, window, monkeypatch):
    worker = FakeListWorker(fail="Zeitüberschreitung")
    monkeypatch.setattr(yp, "PlaylistsWorker", lambda yt: worker)
    marker = object()
    window.yt_instance = marker
    window.open_playlists_view()
    assert window.content_stack.currentIndex() == yp.PAGE_PLAYLISTS
    assert pump(qapp, lambda: window.lbl_playlists_title.text().startswith("Fehler"))
    finish_workers(qapp, worker)
    assert window.lbl_playlists_title.text() == "Fehler: Zeitüberschreitung"
    assert window.yt_instance is marker


class FakeRejectedWorker(FakeListWorker):
    """Wie ein Google-Worker, dessen Aufruf Google mit HTTP 401 abgelehnt hat."""
    error = pyqtSignal(str, bool)

    def run(self):
        self.error.emit(self.fail, True)


@pytest.mark.parametrize("opener, worker_name", [
    ("open_playlists_view", "PlaylistsWorker"),
    ("open_albums_view", "AlbumsWorker"),
    ("open_liked_songs_view", "LikedSongsWorker"),
])
def test_rejected_session_is_reflected_as_logged_out(yp, qapp, window, monkeypatch, dialogs, opener, worker_name):
    worker = FakeRejectedWorker(fail="Server returned HTTP 401: Unauthorized.")
    monkeypatch.setattr(yp, worker_name, lambda yt: worker)
    yp.SESSION_FILE.write_text("{}", encoding="utf-8")
    window.yt_instance = object()
    window.update_google_status_ui()
    getattr(window, opener)()
    assert pump(qapp, lambda: window.yt_instance is None)
    finish_workers(qapp, worker, window.google_check_worker)
    # Die Gegenprobe hat kein 401 bestätigt (die Attrappe kennt den Aufruf gar nicht):
    # abgemeldet wird nur im Arbeitsspeicher, die gespeicherte Sitzung bleibt.
    assert yp.SESSION_FILE.exists()
    assert window.btn_google_auth.text() == "Anmelden"
    assert not window.btn_nav_playlists.isEnabled()
    assert window.content_stack.currentIndex() == yp.PAGE_HOME
    assert [c[0] for c in dialogs.calls] == ["warning"]


def test_is_google_auth_rejection(yp):
    fn = yp.is_google_auth_rejection
    assert fn(yp.YTMusicServerError("Server returned HTTP 401: Unauthorized.\nRequest is missing credentials"))
    assert not fn(yp.YTMusicServerError("Server returned HTTP 403: Forbidden.\n"))
    assert not fn(yp.YTMusicServerError("Server returned HTTP 500: x.\nServer returned HTTP 401: Unauthorized."))
    # Der Text allein entscheidet nichts
    assert not fn(Exception("Server returned HTTP 401: Unauthorized."))
    assert not fn("Server returned HTTP 401: Unauthorized.")
    assert not fn(KeyError("Please sign in"))
    assert not fn(None)


# -----------------------------------------------------------------------------
# Google-Anmeldung
# -----------------------------------------------------------------------------
def test_logout_clears_memory_files_avatar_and_lists(yp, qapp, window, dialogs, no_thumb_pool, tmp_path):
    avatar = yp.CACHE_THUMBS / "google_avatar_tester.png"
    avatar.write_bytes(png_bytes())
    yp.SESSION_FILE.write_text("{}", encoding="utf-8")
    yp.GOOGLE_ACCOUNT_FILE.write_text("{}", encoding="utf-8")
    window.yt_instance = object()
    window.google_account_info = {"accountName": "Tester", "channelHandle": "@tester", "avatar_path": str(avatar)}
    window.update_google_status_ui()
    assert window.lbl_google_username.text() == "Tester"
    assert window.lbl_google_handle.text() == "@tester"
    window.on_playlists_loaded([{"playlistId": "PL1", "title": "a"}])
    window.on_liked_songs_loaded([{"videoId": "v1", "title": "t"}])
    window.switch_view(yp.PAGE_LIKED)

    window.handle_google_auth()

    assert window.yt_instance is None
    assert window.google_account_info is None
    assert not yp.SESSION_FILE.exists()
    assert not yp.GOOGLE_ACCOUNT_FILE.exists()
    assert not avatar.exists()
    assert window.playlists_data == [] and window.current_liked_tracks == []
    assert window.list_playlists.count() == 0 and window.list_liked.count() == 0
    assert window.lbl_google_username.text() == "Google-Konto"
    assert window.btn_google_auth.text() == "Anmelden"
    assert not window.btn_nav_liked.isEnabled()
    assert window.content_stack.currentIndex() == yp.PAGE_HOME
    assert [c[0] for c in dialogs.calls] == ["question", "information"]


def test_logout_declined_keeps_session(yp, window, dialogs):
    dialogs.answer["question"] = yp.QMessageBox.StandardButton.No
    marker = object()
    yp.SESSION_FILE.write_text("{}", encoding="utf-8")
    window.yt_instance = marker
    window.handle_google_auth()
    assert window.yt_instance is marker
    assert yp.SESSION_FILE.exists()


def test_logout_never_deletes_files_outside_the_cache(yp, window, tmp_path):
    foreign = tmp_path / "google_avatar_fremd.png"
    foreign.write_bytes(b"wichtig")
    window.yt_instance = object()
    window.google_account_info = {"avatar_path": str(foreign)}
    window.handle_google_auth()
    assert window.yt_instance is None
    assert foreign.exists()


def test_account_info_arriving_after_logout_is_discarded(yp, qapp, window, monkeypatch):
    gate = threading.Event()
    worker = FakeDictWorker({"accountName": "Alt"}, gate=gate)
    monkeypatch.setattr(yp, "GoogleAccountWorker", lambda yt: worker)
    window.yt_instance = object()
    window.fetch_google_account_info()
    window.handle_google_auth()  # Abmelden (Dialog antwortet mit Ja)
    gate.set()
    finish_workers(qapp, worker)
    assert window.google_account_info is None
    assert not yp.GOOGLE_ACCOUNT_FILE.exists()
    # Auch ein direkter Aufruf ohne Sitzung bzw. mit unbrauchbaren Daten ändert nichts
    window.on_google_account_info_loaded({"accountName": "X"})
    window.yt_instance = object()
    window.on_google_account_info_loaded(None)
    assert window.google_account_info is None


def test_account_info_is_stored_while_logged_in(yp, qapp, window, monkeypatch):
    worker = FakeDictWorker({"accountName": "<i>Neu</i>", "channelHandle": 123})
    monkeypatch.setattr(yp, "GoogleAccountWorker", lambda yt: worker)
    window.yt_instance = object()
    window.fetch_google_account_info()
    assert pump(qapp, lambda: window.google_account_info is not None)
    finish_workers(qapp, worker)
    assert window.lbl_google_username.text() == "<i>Neu</i>"
    assert window.lbl_google_handle.text() == "123"
    assert json.loads(yp.GOOGLE_ACCOUNT_FILE.read_text(encoding="utf-8"))["accountName"] == "<i>Neu</i>"


def test_rejected_session_detected_by_account_lookup(yp, qapp, window, monkeypatch, dialogs):
    worker = FakeRejectedWorker(fail="Server returned HTTP 401: Unauthorized.")
    monkeypatch.setattr(yp, "GoogleAccountWorker", lambda yt: worker)
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: object())
    yp.SESSION_FILE.write_text("{}", encoding="utf-8")
    window.handle_google_auth()  # gespeicherte Sitzung wird übernommen
    assert pump(qapp, lambda: window.yt_instance is None)
    finish_workers(qapp, worker, window.google_check_worker)
    # Nur ein Verdacht (die Gegenprobe bestätigt kein 401): die gespeicherte Sitzung bleibt
    assert yp.SESSION_FILE.exists()
    assert [c[0] for c in dialogs.calls] == ["information", "warning"]


def test_double_click_starts_only_one_login_worker(yp, qapp, window, monkeypatch, dialogs):
    gate = threading.Event()
    FakeLoginWorker.instances = []
    monkeypatch.setattr(yp, "GoogleLoginWorker", lambda *a, **k: FakeLoginWorker(gate=gate))
    window.handle_google_auth()
    window.handle_google_auth()
    window.open_playlists_view()
    assert len(FakeLoginWorker.instances) == 1
    assert not window.btn_google_auth.isEnabled()
    gate.set()
    assert pump(qapp, lambda: len(dialogs.calls) == 1)
    finish_workers(qapp, *FakeLoginWorker.instances)
    assert dialogs.calls[0][0] == "warning"
    assert window.yt_instance is None
    assert window.btn_google_auth.isEnabled()
    assert window.btn_google_auth.text() == "Anmelden"


def test_login_success_without_loadable_session_is_reported_as_failure(yp, window, monkeypatch, dialogs):
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: None)
    window.on_google_login_finished(True, "Erfolgreich mit Google angemeldet")
    assert window.yt_instance is None
    assert dialogs.calls[0][0] == "warning"
    assert window.btn_google_auth.text() == "Anmelden"


def test_login_success_updates_ui(yp, qapp, window, monkeypatch, dialogs):
    marker = object()
    worker = FakeDictWorker({"accountName": "Tester"})
    monkeypatch.setattr(yp, "build_ytmusic_from_saved", lambda: marker)
    monkeypatch.setattr(yp, "GoogleAccountWorker", lambda yt: worker)
    window.on_google_login_finished(True, "ok")
    assert window.yt_instance is marker
    assert window.btn_google_auth.text() == "Abmelden"
    assert window.btn_google_auth.isEnabled()
    assert window.btn_nav_albums.isEnabled()
    assert dialogs.calls[0][0] == "information"
    assert pump(qapp, lambda: window.lbl_google_username.text() == "Tester")
    finish_workers(qapp, worker)


def test_auto_login_toggle_is_persisted(yp, window, dialogs):
    assert window.btn_google_autologin.text() == "AUS"
    window.toggle_google_auto_login()
    assert window.btn_google_autologin.text() == "AN"
    assert json.loads(yp.SETTINGS_FILE.read_text(encoding="utf-8"))["google_auto_login"] is True
    window.toggle_google_auto_login()
    assert json.loads(yp.SETTINGS_FILE.read_text(encoding="utf-8"))["google_auto_login"] is False
    assert len(dialogs.calls) == 2


def test_google_avatar_pixmap_handles_bad_paths(yp, window):
    window.google_account_info = {"avatar_path": 123}
    assert window.get_google_avatar_pixmap() is None
    window.google_account_info = {"avatar_path": "/gibt/es/nicht.png"}
    assert window.get_google_avatar_pixmap() is None
    window.google_account_info = None
    assert window.get_google_avatar_pixmap() is None


def test_nav_search_label_shows_ampersand(window):
    # Ein einzelnes "&" wäre in Qt ein Tastenkürzel-Marker und würde als "_" dargestellt.
    assert "&&" in window.btn_nav_search.text()
    assert window.btn_nav_search.shortcut().isEmpty()
