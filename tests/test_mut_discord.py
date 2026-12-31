"""Lückenschluss nach Mutationstests: Discord-Texte, Activity, IPC-Framing, Socket-Suche, Verbindungsaufbau.

Kein Test spricht ein echtes Discord an: Verbindungen laufen über socketpair() bzw. Attrappen,
und die Socket-Suche wird nur mit ersetzter Besitzprüfung bzw. vorgetäuschtem Windows aufgerufen.
"""
import decimal
import json
import os
import socket
import struct
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(not hasattr(socket, "socketpair") or os.name != "posix", reason="braucht AF_UNIX-Socketpaare")

TRACK = {"id": "dQw4w9WgXcQ", "title": "Lied", "uploader": "Band", "thumbnail": "https://i.ytimg.com/vi/x/hq.jpg"}


def frame(opcode, payload):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    return struct.pack("<II", opcode, len(data)) + data


@pytest.fixture
def pair(yp):
    ours, theirs = socket.socketpair()
    conn = yp.DiscordIPCConnection.from_socket(ours, timeout=1.0)
    yield conn, theirs
    conn.close()
    theirs.close()


@pytest.fixture(scope="module")
def real_find(yp):
    """Die echte Suchfunktion (die autouse-Fixture in conftest.py ersetzt yp.find_discord_sockets je Test)."""
    return yp.find_discord_sockets


# ----------------------------------------------------------------------------
# Grenzwerte und Texte
# ----------------------------------------------------------------------------
def test_discord_limits_and_image_hosts_are_pinned(yp):
    assert yp.DISCORD_IPC_MAX_PAYLOAD == 1024 * 1024
    assert (yp.DISCORD_TEXT_MIN, yp.DISCORD_TEXT_MAX) == (2, 128)
    assert yp.DISCORD_BUTTON_LABEL_MAX == 32
    assert yp.DISCORD_URL_MAX == 512
    assert yp.DISCORD_IMAGE_KEY_MAX == 256
    assert yp._DISCORD_IMAGE_HOSTS == ("i.ytimg.com",)
    assert yp._DISCORD_IMAGE_HOST_SUFFIXES == (".ytimg.com", ".googleusercontent.com", ".ggpht.com")


def test_clean_text_of_none_is_empty(yp):
    assert yp._discord_clean_text(None) == ""
    assert yp._discord_clean_text(0) == "0"


def test_clean_text_truncates_to_exactly_the_limit(yp):
    assert yp._discord_clean_text("a" * 128) == "a" * 128               # genau am Limit: ungekürzt
    assert yp._discord_clean_text("a" * 129) == "a" * 127 + "…"
    assert yp._discord_clean_text("a" * 500, 10) == "a" * 9 + "…"
    assert yp._discord_clean_text("ab cd ef", 6) == "ab cd…"
    # Emoji zählen bei Discord doppelt (UTF-16)
    result = yp._discord_clean_text("😀" * 100, 128)
    assert result == "😀" * 63 + "…"
    assert yp._utf16_len(result) <= 128


def test_activity_without_artist_does_not_invent_one(yp):
    playing = yp.build_discord_activity({"id": TRACK["id"], "title": "Lied"}, True, now=1000)
    assert playing["state"] == "YPlayer"
    paused = yp.build_discord_activity({"id": TRACK["id"], "title": "Lied", "uploader": None}, False, now=1000)
    assert paused["state"] == "Pausiert"


def test_paused_activity_assets_are_complete(yp):
    activity = yp.build_discord_activity(TRACK, False, now=1000)
    assert activity["assets"] == {
        "large_image": TRACK["thumbnail"], "large_text": "YPlayer", "small_image": "pause", "small_text": "Pausiert",
    }
    assert "timestamps" not in activity
    assert activity["state"] == "Pausiert • Band"


def test_activity_timestamps_for_a_one_second_track(yp):
    activity = yp.build_discord_activity(TRACK, True, position_ms=5000, duration_ms=1000, now=1000)
    assert activity["timestamps"] == {"start": 999, "end": 1000}       # Position auf die Dauer begrenzt
    unknown = yp.build_discord_activity(TRACK, True, position_ms=5000, duration_ms=0, now=1000)
    assert unknown["timestamps"] == {"start": 995}


def test_activity_image_with_empty_port_is_rejected(yp):
    assert yp._is_discord_image_url("https://i.ytimg.com:/vi/x/hq.jpg") is False
    assert yp._is_discord_image_url("https://i.ytimg.com:443/vi/x/hq.jpg") is True


def test_sanitize_user_rejects_non_text_ids_and_limits_names(yp):
    assert yp.sanitize_discord_user({"id": decimal.Decimal("123"), "username": "x"}) is None
    assert yp.sanitize_discord_user({"id": True, "username": "x"}) is None
    user = yp.sanitize_discord_user({"id": 123, "username": "u" * 100, "global_name": "g" * 100})
    assert user["id"] == "123"
    assert user["username"] == "u" * 63 + "…" and user["global_name"] == "g" * 63 + "…"
    exact = yp.sanitize_discord_user({"id": "1", "username": "u" * 64, "global_name": "g" * 64})
    assert exact["username"] == "u" * 64 and exact["global_name"] == "g" * 64


# ----------------------------------------------------------------------------
# Gegenstelle prüfen
# ----------------------------------------------------------------------------
@pytest.mark.skipif(not hasattr(socket, "SO_PEERCRED"), reason="SO_PEERCRED ist Linux-spezifisch")
def test_peer_uid_is_unknown_when_the_platform_lacks_so_peercred(yp, pair, monkeypatch):
    conn, _theirs = pair
    monkeypatch.setattr(yp.sys, "platform", "linux")
    assert conn._peer_uid() == os.getuid()
    monkeypatch.delattr(socket, "SO_PEERCRED")
    assert conn._peer_uid() is None


def test_is_path_inside_is_false_for_unresolvable_paths(yp, tmp_path):
    assert yp._is_path_inside("a\0b", str(tmp_path)) is False
    assert yp._is_path_inside(str(tmp_path / "x"), str(tmp_path)) is True
    assert yp._is_path_inside(str(tmp_path), str(tmp_path / "x")) is False


# ----------------------------------------------------------------------------
# Rohdaten und Frames
# ----------------------------------------------------------------------------
def test_recv_some_returns_none_on_timeout_even_with_zero_wait(pair):
    conn, theirs = pair
    assert conn._recv_some(4, 0) is None
    assert conn._recv_some(4, -1) is None
    theirs.sendall(b"abcd")
    assert conn._recv_some(4, 0.5) == b"abcd"


def test_recv_returns_data_that_arrives_later(pair):
    conn, theirs = pair
    timer = threading.Timer(0.2, theirs.sendall, [b"spaet"])
    timer.start()
    try:
        assert conn.recv(16) == b"spaet"
    finally:
        timer.join()


def test_recv_times_out_and_can_be_cancelled(yp, pair):
    conn, _theirs = pair
    conn.timeout = 0.15
    start = time.monotonic()
    with pytest.raises(yp.DiscordIPCError, match="Zeitüberschreitung"):
        conn.recv(4)
    assert time.monotonic() - start < 2
    conn.timeout = 5
    conn.cancel_event = threading.Event()
    conn.cancel_event.set()
    with pytest.raises(yp.DiscordIPCError, match="Abgebrochen"):
        conn.recv(4)


def test_closed_connection_is_reported_immediately_and_as_such(yp, pair):
    conn, theirs = pair
    conn.timeout = 5
    theirs.sendall(frame(1, {"a": 1})[:6])      # unvollständiger Kopf, dann Ende
    theirs.close()
    start = time.monotonic()
    with pytest.raises(yp.DiscordIPCError, match="Verbindung geschlossen"):
        conn.recv_frame()
    assert time.monotonic() - start < 2


def test_frame_without_payload_is_an_empty_dict(yp, pair):
    conn, theirs = pair
    theirs.sendall(struct.pack("<II", yp.DISCORD_OP_FRAME, 0))
    assert conn.recv_frame() == (yp.DISCORD_OP_FRAME, {})


def test_payload_limit_is_inclusive(yp, pair, monkeypatch):
    conn, theirs = pair
    monkeypatch.setattr(yp, "DISCORD_IPC_MAX_PAYLOAD", 16)
    body = json.dumps({"k": "v" * 7}).encode()      # genau 16 Bytes
    assert len(body) == 16
    theirs.sendall(struct.pack("<II", 1, 16) + body)
    assert conn.recv_frame() == (1, {"k": "v" * 7})
    theirs.sendall(struct.pack("<II", 1, 17))
    with pytest.raises(yp.DiscordIPCError, match="zu groß"):
        conn.recv_frame()


def test_unknown_opcodes_are_skipped_while_waiting_for_a_response(yp, pair):
    conn, theirs = pair
    theirs.sendall(frame(yp.DISCORD_OP_PONG, {"nonce": "n1", "falsch": True})
                   + frame(7, {"nonce": "n1", "falsch": True})
                   + frame(yp.DISCORD_OP_FRAME, {"nonce": "anders"})
                   + frame(yp.DISCORD_OP_FRAME, {"nonce": "n1", "evt": None}))
    assert conn.read_response("n1") == {"nonce": "n1", "evt": None}


def test_handle_control_frame_results(yp, pair):
    conn, theirs = pair
    assert conn._handle_control_frame(yp.DISCORD_OP_FRAME, {}) is False
    assert conn._handle_control_frame(yp.DISCORD_OP_PONG, {}) is True
    assert conn._handle_control_frame(yp.DISCORD_OP_PING, {"x": 1}) is True
    assert theirs.recv(64) == frame(yp.DISCORD_OP_PONG, {"x": 1})
    with pytest.raises(yp.DiscordIPCError, match=r"beendet \(ohne Angabe\)"):
        conn._handle_control_frame(yp.DISCORD_OP_CLOSE, {})


# ----------------------------------------------------------------------------
# has_data
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("without_poll", [False, True])
def test_has_data_with_and_without_poll(pair, monkeypatch, without_poll):
    import select

    conn, theirs = pair
    if without_poll and hasattr(select, "poll"):
        monkeypatch.delattr(select, "poll")
    assert conn.has_data() is False
    theirs.sendall(b"x")
    assert conn.has_data() is True
    if without_poll:
        assert conn.sock.gettimeout() == conn.timeout   # der Blick in den Puffer lässt den Socket nicht nicht-blockierend
    assert conn._recv_some(1, 0.5) == b"x"              # has_data() hat nichts verbraucht
    theirs.close()
    assert conn.has_data() is True                      # Verbindungsende zählt als "lesbar"


def test_has_data_without_poll_treats_a_broken_socket_as_readable(yp, monkeypatch):
    import select

    class BrokenSocket:
        timeouts = []

        def setblocking(self, flag):
            pass

        def recv(self, size, flags=0):
            raise ConnectionResetError("Verbindung zurückgesetzt")

        def settimeout(self, value):
            self.timeouts.append(value)

        def close(self):
            pass

    if hasattr(select, "poll"):
        monkeypatch.delattr(select, "poll")
    sock = BrokenSocket()
    conn = yp.DiscordIPCConnection.from_socket(sock, timeout=1.5)
    assert conn.has_data() is True
    assert sock.timeouts == [1.5]


class FakePipe:
    def __init__(self, available):
        self.available = available
        self.reads = []

    def bytes_available(self):
        return self.available

    def read(self, size):
        self.reads.append(size)
        return b"x" * size

    def close(self):
        pass


def _win_conn(yp, pipe):
    conn = yp.DiscordIPCConnection.from_socket(None, timeout=1.0)
    conn.is_win = True
    conn.handle = pipe
    return conn


def test_windows_pipe_without_pending_bytes_is_never_read(yp):
    pipe = FakePipe(0)
    conn = _win_conn(yp, pipe)
    assert conn.has_data() is False
    assert conn._recv_some(8, 0.0) is None
    assert pipe.reads == []


def test_windows_pipe_reads_only_what_is_available(yp):
    pipe = FakePipe(1)
    conn = _win_conn(yp, pipe)
    assert conn.has_data() is True
    assert conn._recv_some(8, 0.0) == b"x"
    assert pipe.reads == [1]


# ----------------------------------------------------------------------------
# Socket-Suche
# ----------------------------------------------------------------------------
def test_windows_pipe_search_checks_exactly_ten_names_in_order(yp, real_find, monkeypatch):
    probed = []

    def exists(path):
        probed.append(path)
        return path.endswith(("-0", "-3", "-9"))

    monkeypatch.setattr(yp.sys, "platform", "win32")
    monkeypatch.setattr(yp.os.path, "exists", exists)
    found = real_find()
    assert probed == [rf"\\.\pipe\discord-ipc-{i}" for i in range(10)]
    assert found == [r"\\.\pipe\discord-ipc-0", r"\\.\pipe\discord-ipc-3", r"\\.\pipe\discord-ipc-9"]


def test_posix_socket_search_covers_runtime_and_temp_dirs_for_ten_slots(yp, real_find, monkeypatch, tmp_path):
    # Die Besitzprüfung ist ersetzt: es wird nichts angefasst, nur die Kandidatenliste geprüft
    probed = []
    monkeypatch.setattr(yp, "_is_own_discord_socket", lambda path: probed.append(path) or path.endswith("-9"))
    monkeypatch.setattr(yp.sys, "platform", "linux")
    runtime = str(tmp_path / "run")
    monkeypatch.setenv("XDG_RUNTIME_DIR", runtime)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "t1"))
    monkeypatch.setenv("TMP", str(tmp_path / "t2"))
    monkeypatch.setenv("TEMP", str(tmp_path / "t3"))
    found = real_find()
    dirs = [os.path.dirname(p) for p in probed if p.endswith("discord-ipc-0")]
    assert dirs == [
        runtime,
        os.path.join(runtime, "app", "com.discordapp.Discord"),
        os.path.join(runtime, "snap.discord"),
        os.path.expanduser("~/.var/app/com.discordapp.Discord/sandbox"),
        os.path.join(runtime, "app", "dev.vencord.Vesktop"),
        os.path.join(runtime, "app", "io.github.spacingbat3.webcord"),
        str(tmp_path / "t1"), str(tmp_path / "t2"), str(tmp_path / "t3"),
        "/tmp",
    ]
    assert sorted({os.path.basename(p) for p in probed}) == [f"discord-ipc-{i}" for i in range(10)]
    assert found == [os.path.join(d, "discord-ipc-9") for d in dirs]


# ----------------------------------------------------------------------------
# Verbindungsaufbau
# ----------------------------------------------------------------------------
class FakeConnection:
    instances = []
    error = None

    def __init__(self, path, cancel_event=None):
        self.path = path
        self.closed = False
        type(self).instances.append(self)

    def handshake(self, client_id):
        raise type(self).error

    def close(self):
        self.closed = True


@pytest.fixture
def fake_conn(yp, monkeypatch):
    FakeConnection.instances = []
    FakeConnection.error = OSError("kaputt")
    monkeypatch.setattr(yp, "DiscordIPCConnection", FakeConnection)
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: ["/x/discord-ipc-0", "/x/discord-ipc-1"])
    return FakeConnection


def test_cancelled_connect_does_not_touch_any_socket(yp, fake_conn):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(yp.DiscordIPCError, match="Abgebrochen"):
        yp.open_discord_connection("1", cancel_event=cancel)
    assert fake_conn.instances == []


def test_failed_handshakes_close_every_connection_and_raise_ipc_error(yp, fake_conn):
    with pytest.raises(yp.DiscordIPCError, match="kaputt") as exc:
        yp.open_discord_connection("1")
    assert [c.path for c in fake_conn.instances] == ["/x/discord-ipc-0", "/x/discord-ipc-1"]
    assert all(c.closed for c in fake_conn.instances)
    assert isinstance(exc.value.__cause__, OSError)


def test_no_socket_at_all_yields_none(yp, monkeypatch):
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [])
    assert yp.open_discord_connection("1") is None


# ----------------------------------------------------------------------------
# Zweite Runde
# ----------------------------------------------------------------------------
def test_activity_position_defaults_and_unreadable_values(yp):
    start = yp.build_discord_activity(TRACK, True, position_ms=0, duration_ms=0, now=1000)["timestamps"]
    assert start == {"start": 1000}
    odd = yp.build_discord_activity(TRACK, True, position_ms="abc", duration_ms=None, now=1000)["timestamps"]
    assert odd == {"start": 1000}
    assert yp._safe_int("abc") == 0 and yp._safe_int(None) == 0 and yp._safe_int(float("inf")) == 0
    assert yp._safe_int("abc", 7) == 7


def test_playing_activity_assets_are_complete(yp):
    assets = yp.build_discord_activity(TRACK, True, now=1000)["assets"]
    assert assets == {"large_image": TRACK["thumbnail"], "large_text": "YPlayer",
                      "small_image": "play", "small_text": "Wiedergabe"}


def test_image_key_and_button_url_limits_are_inclusive(yp):
    base = "https://i.ytimg.com/vi/"
    at_limit = base + "a" * (yp.DISCORD_IMAGE_KEY_MAX - len(base))
    assert len(at_limit) == 256
    assert yp._is_discord_image_url(at_limit) is True
    assert yp._is_discord_image_url(at_limit + "a") is False

    prefix = "https://www.youtube.com/watch?v="
    fits = "a" * (yp.DISCORD_URL_MAX - len(prefix))
    activity = yp.build_discord_activity({"id": fits, "title": "Lied"}, True, now=1000)
    assert activity["buttons"] == [{"label": "Auf YouTube anhören", "url": prefix + fits}]
    assert "buttons" not in yp.build_discord_activity({"id": fits + "a", "title": "Lied"}, True, now=1000)


def test_getpeereid_failure_never_looks_like_root(yp):
    class Raising:
        argtypes = restype = None

        def __call__(self, *args):
            raise OSError("kaputt")

    class Libc:
        getpeereid = Raising()

    # ohne die Fehlerbehandlung käme der Startwert 0 zurück – die UID von root
    assert yp._getpeereid_uid(7, libc=Libc()) is None


def test_windows_connection_uses_the_checked_pipe_and_no_socket(yp, monkeypatch):
    made = []

    class Pipe:
        def __init__(self, path, timeout=None, cancel_event=None):
            made.append((path, timeout, cancel_event))

        def close(self):
            made.append("close")

    cancel = threading.Event()
    monkeypatch.setattr(yp.sys, "platform", "win32")
    monkeypatch.setattr(yp, "_WinPipe", Pipe)
    monkeypatch.setattr(yp.socket, "socket", lambda *a, **k: pytest.fail("unter Windows wird kein Socket geöffnet"))
    conn = yp.DiscordIPCConnection(r"\\.\pipe\discord-ipc-0", timeout=2.5, cancel_event=cancel)
    assert conn.is_win is True and isinstance(conn.handle, Pipe) and conn.sock is None
    assert made == [(r"\\.\pipe\discord-ipc-0", 2.5, cancel)]
    conn.close()
    assert made[-1] == "close"


def test_posix_connection_sets_the_timeout_before_connecting(yp, monkeypatch):
    calls = []

    class Sock:
        def __init__(self, family, kind):
            calls.append(("socket", family, kind))

        def settimeout(self, value):
            calls.append(("settimeout", value))

        def connect(self, path):
            calls.append(("connect", path))

        def close(self):
            calls.append(("close",))

    monkeypatch.setattr(yp.sys, "platform", "linux")
    monkeypatch.setattr(yp.socket, "socket", Sock)
    monkeypatch.setattr(yp.DiscordIPCConnection, "_verify_peer", lambda self: calls.append(("verify",)))
    conn = yp.DiscordIPCConnection("/run/user/1000/discord-ipc-0", timeout=2.5)
    assert calls == [("socket", socket.AF_UNIX, socket.SOCK_STREAM), ("settimeout", 2.5),
                     ("connect", "/run/user/1000/discord-ipc-0"), ("verify",)]
    assert conn.is_win is False and conn.handle is None


@pytest.mark.parametrize("wait,slept", [(5, 0.02), (0.005, 0.005), (0, 0), (-1, 0)])
def test_idle_windows_pipe_waits_briefly_instead_of_spinning(yp, monkeypatch, wait, slept):
    naps = []
    monkeypatch.setattr(yp.time, "sleep", naps.append)
    conn = _win_conn(yp, FakePipe(0))
    assert conn._recv_some(8, wait) is None
    assert naps == [slept]


def test_sendall_is_cancellable_by_default_but_not_for_the_farewell(yp, pair):
    conn, theirs = pair
    conn.cancel_event = threading.Event()
    conn.cancel_event.set()
    with pytest.raises(yp.DiscordIPCError, match="Abgebrochen"):
        conn.sendall(b"abc")
    assert theirs.gettimeout() is None
    theirs.settimeout(0.05)
    with pytest.raises(socket.timeout):
        theirs.recv(10)
    conn.sendall(b"abc", cancellable=False)
    assert theirs.recv(10) == b"abc"


def test_windows_pipe_that_accepts_no_bytes_fails_immediately(yp):
    class StuckPipe(FakePipe):
        writes = 0

        def write(self, view, timeout=None, cancellable=True):
            self.writes += 1
            return 0

    pipe = StuckPipe(0)
    conn = _win_conn(yp, pipe)
    with pytest.raises(yp.DiscordIPCError, match="Schreiben auf die Discord-Pipe fehlgeschlagen"):
        conn.sendall(b"abc")
    assert pipe.writes == 1


def test_windows_pipe_partial_writes_are_continued(yp):
    class SlowPipe(FakePipe):
        def __init__(self):
            super().__init__(0)
            self.written = []

        def write(self, view, timeout=None, cancellable=True):
            self.written.append(bytes(view[:2]))
            return len(self.written[-1])

    pipe = SlowPipe()
    _win_conn(yp, pipe).sendall(b"abcde")
    assert pipe.written == [b"ab", b"cd", b"e"]


def test_close_reason_from_discord_is_cleaned_and_limited(yp, pair):
    conn, theirs = pair
    theirs.sendall(frame(yp.DISCORD_OP_CLOSE, {"code": 4000, "message": "x" * 500 + "\nzweite Zeile"}))
    with pytest.raises(yp.DiscordIPCError) as exc:
        conn.read_response()
    assert str(exc.value) == "Discord hat die Verbindung beendet (" + "x" * 119 + "…)."
    theirs.sendall(frame(yp.DISCORD_OP_CLOSE, {"code": 4000}))
    with pytest.raises(yp.DiscordIPCError, match=r"beendet \(ohne Angabe\)"):
        conn.read_response()


def test_read_response_honours_its_own_shorter_timeout(yp, pair):
    conn, theirs = pair
    closer = threading.Timer(1.5, theirs.close)         # Sicherung: der Test hängt nie
    closer.start()
    start = time.monotonic()
    try:
        with pytest.raises(yp.DiscordIPCError, match="Zeitüberschreitung"):
            conn.read_response(timeout=0.15)
        assert time.monotonic() - start < 0.9
    finally:
        closer.cancel()


def test_drain_handles_at_most_32_frames_per_call(yp, pair):
    conn, theirs = pair
    for i in range(40):
        theirs.sendall(frame(yp.DISCORD_OP_PING, {"n": i}))
    conn.drain()

    def pongs():
        theirs.settimeout(0.2)
        data = b""
        try:
            while True:
                chunk = theirs.recv(65536)
                if not chunk:
                    break
                data += chunk
        except socket.timeout:
            pass
        return data.count(struct.pack("<I", yp.DISCORD_OP_PONG))

    assert pongs() == 32
    conn.drain(max_frames=3)
    assert pongs() == 3
