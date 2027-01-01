"""Tests für die Discord-Anbindung (IPC-Protokoll, Rich Presence, Login, UI).

Es wird nie ein echtes Discord angesprochen: Ein kleiner Fake-Server spricht das
Frame-Protokoll über einen temporären AF_UNIX-Socket bzw. ein socketpair.
"""
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Fake-Server nutzt AF_UNIX")

USER = {
    "id": "123456789012345678",
    "username": "tester",
    "global_name": "Test Er",
    "avatar": "0123456789abcdef0123456789abcdef",
}


def frame(op, payload):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    return struct.pack("<II", op, len(data)) + data


def read_frame(sock):
    def exact(n):
        buf = b""
        while len(buf) < n:
            chunk = sock.recv(n - len(buf))
            if not chunk:
                raise EOFError
            buf += chunk
        return buf

    op, length = struct.unpack("<II", exact(8))
    return op, json.loads(exact(length).decode("utf-8")) if length else {}


def wait_for(cond, timeout=10.0):
    """Wartet, bis die Bedingung gilt. Die Frist ist nur ein Sicherheitsnetz für einen
    kaputten Test - auf einem ausgelasteten Rechner darf es dauern."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if cond():
            return True
        time.sleep(0.01)
    return cond()


# Ein AF_UNIX-Pfad fasst höchstens ~104 Bytes (macOS; Linux 108). Der längste hier benutzte
# Pfad hängt 53 Zeichen an das Basisverzeichnis an: "/ypXXXXXXXXX" (12) +
# "/app/com.discordapp.Discord/discord-ipc-0" (41).
_SOCKET_BASE_MAX = 103 - 53


def short_tmpdir(prefix):
    """Privates Verzeichnis (0700, zufälliger Name) mit einem Pfad, der kurz genug für AF_UNIX ist.

    tempfile.mkdtemp() allein genügt nicht: $TMPDIR ist oft lang (macOS, CI, Sandboxes), und
    bind() scheitert dann mit "AF_UNIX path too long".
    """
    candidates = [tempfile.gettempdir(), "/tmp", "/var/tmp", "/dev/shm"]
    for base in candidates:
        if len(os.fsencode(base)) > _SOCKET_BASE_MAX or not os.path.isdir(base):
            continue
        try:
            return tempfile.mkdtemp(prefix=prefix, dir=base)
        except OSError:
            continue
    pytest.skip("kein beschreibbares temporäres Verzeichnis mit ausreichend kurzem Pfad für AF_UNIX")


@pytest.fixture
def socket_dir():
    """Kurzes, privates Verzeichnis für Sockets; wird auch nach einem fehlgeschlagenen Test entfernt."""
    path = short_tmpdir("ypt")
    yield path
    shutil.rmtree(path, ignore_errors=True)


class CountingEvent(threading.Event):
    """Weck-Ereignis eines Workers, das mitzählt, wie oft er sich schlafen gelegt hat.

    Damit warten Tests auf "der Worker hat seine Runde beendet", statt eine feste Zeit zu schlafen.
    """

    def __init__(self):
        super().__init__()
        self.waits = 0

    def wait(self, timeout=None):
        self.waits += 1
        return super().wait(timeout)


def observe_rounds(worker):
    """Tauscht (vor dem Start) das Weck-Ereignis des RPC-Workers gegen ein zählendes."""
    worker._wake_event = CountingEvent()
    return worker._wake_event


def wait_for_idle(worker, rounds=1):
    """Wartet, bis der Worker `rounds` weitere Runden vollständig beendet hat und wieder schläft."""
    event = worker._wake_event
    target = event.waits + rounds

    def idle():
        if event.waits >= target:
            return True
        event.set()
        return False

    return wait_for(idle)


class Entered:
    """Meldet, sobald eine Methode einer Klasse betreten wurde (ersetzt "kurz schlafen, dann hängt er")."""

    def __init__(self, monkeypatch, owner, name, when=None):
        self.event = threading.Event()
        original = getattr(owner, name)

        def wrapper(obj, *args, **kwargs):
            if when is None or when(*args, **kwargs):
                self.event.set()
            return original(obj, *args, **kwargs)

        monkeypatch.setattr(owner, name, wrapper)

    def wait(self, timeout=10.0):
        return self.event.wait(timeout)


class Results:
    """Sammelt die Argumente eines Signals (Slot ist eine gebundene Methode)."""

    def __init__(self):
        self.calls = []

    def add(self, *args):
        self.calls.append(args)


class FakeDiscord:
    """Minimaler Discord-IPC-Server auf einem temporären Unix-Socket."""

    def __init__(self, user=USER, reply=True, error_reply=False):
        self.dir = short_tmpdir("ypd")
        self.path = os.path.join(self.dir, "discord-ipc-0")
        self.user = user
        self.reply = reply
        self.error_reply = error_reply
        self.frames = []
        self.handshakes = 0
        self.conns = []
        self._closed = False
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen(4)
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    def _accept(self):
        while not self._closed:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            self.conns.append(conn)
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        try:
            while True:
                op, payload = read_frame(conn)
                if op == 0:
                    self.handshakes += 1
                    conn.sendall(frame(1, {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1, "user": self.user}}))
                else:
                    self.frames.append((op, payload))
                    if op == 1 and self.reply:
                        resp = {"cmd": payload.get("cmd"), "nonce": payload.get("nonce"), "data": {}}
                        if self.error_reply:
                            resp["evt"] = "ERROR"
                            resp["data"] = {"code": 4000, "message": "invalid activity"}
                        conn.sendall(frame(1, resp))
        except (EOFError, OSError, ValueError):
            pass

    def activities(self):
        return [p["args"]["activity"] for op, p in list(self.frames) if op == 1 and p.get("cmd") == "SET_ACTIVITY"]

    def drop_clients(self):
        for c in self.conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()
        self.conns = []

    def close(self):
        self._closed = True
        self.drop_clients()
        self.server.close()
        shutil.rmtree(self.dir, ignore_errors=True)


@pytest.fixture
def fake_discord():
    server = FakeDiscord()
    yield server
    server.close()


@pytest.fixture
def pair(yp):
    a, b = socket.socketpair()
    conn = yp.DiscordIPCConnection.from_socket(a, timeout=1.0)
    yield conn, b
    conn.close()
    b.close()


@pytest.fixture(autouse=True)
def _isolate_discord_state(yp, monkeypatch):
    """Kein Netzwerk, keine echten Sockets und keine Reste zwischen Tests."""
    monkeypatch.setattr(yp, "download_discord_avatar", lambda uid, av: None)
    yield
    for path in (yp.DISCORD_SESSION_FILE, yp.SETTINGS_FILE):
        if path.exists():
            path.unlink()


@pytest.fixture
def win(yp, qapp, monkeypatch):
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [])
    w = yp.YPlayerWindow()
    yield w
    w._stop_discord_login_workers()
    w.close()


# -----------------------------------------------------------------------------
# IPC-Framing
# -----------------------------------------------------------------------------
def test_recv_frame_reassembles_partial_reads(yp, pair):
    conn, peer = pair
    data = frame(1, {"evt": "READY", "text": "ä" * 500})

    def dribble():
        for i in range(0, len(data), 7):
            peer.sendall(data[i:i + 7])
            time.sleep(0.0005)

    t = threading.Thread(target=dribble, daemon=True)
    t.start()
    op, payload = conn.recv_frame(timeout=3.0)
    t.join()
    assert op == 1 and payload["text"] == "ä" * 500


def test_recv_frame_rejects_oversized_length(yp, pair):
    conn, peer = pair
    peer.sendall(struct.pack("<II", 1, 0xFFFFFFF0))
    # Abgelehnt wird anhand des Kopfs - nicht, weil das Warten auf die Nutzlast in die Frist läuft
    with pytest.raises(yp.DiscordIPCError, match=r"^Discord-Frame zu groß \(4294967280 Bytes\)\.$"):
        conn.recv_frame(timeout=60.0)


def test_recv_frame_times_out(yp, pair):
    conn, peer = pair
    peer.sendall(b"\x01\x00")  # unvollständiger Header
    start = time.monotonic()
    with pytest.raises(yp.DiscordIPCError, match="^Zeitüberschreitung beim Warten auf Discord"):
        conn.recv_frame(timeout=0.2)
    # nicht vor der Frist; dass der Aufruf überhaupt endet, zeigt die Ausnahme (Verbindungsfrist: 1 s)
    assert time.monotonic() - start > 0.15


def test_recv_frame_detects_closed_peer_and_bad_json(yp, pair):
    conn, peer = pair
    peer.sendall(frame(1, b"{not json"))
    with pytest.raises(yp.DiscordIPCError):
        conn.recv_frame()
    peer.sendall(frame(1, b"[1, 2]"))
    with pytest.raises(yp.DiscordIPCError):
        conn.recv_frame()
    peer.sendall(frame(1, b"\xff\xfe"))
    with pytest.raises(yp.DiscordIPCError):
        conn.recv_frame()
    peer.close()
    with pytest.raises(yp.DiscordIPCError):
        conn.recv_frame()


def test_cancel_event_interrupts_read(yp, monkeypatch):
    a, b = socket.socketpair()
    cancel = threading.Event()
    conn = yp.DiscordIPCConnection.from_socket(a, timeout=30.0, cancel_event=cancel)
    entered = Entered(monkeypatch, yp.DiscordIPCConnection, "_recv_some")
    errors = []

    def read():
        try:
            conn.recv_frame()
        except yp.DiscordIPCError as e:
            errors.append(str(e))

    reader = threading.Thread(target=read, daemon=True)
    try:
        reader.start()
        assert entered.wait()               # der Lesevorgang wartet jetzt auf Daten
        cancel.set()
        reader.join(10.0)
        # beendet durch den Abbruch - die Frist (30 s) ist noch lange nicht erreicht
        assert not reader.is_alive() and errors == ["Abgebrochen."]
    finally:
        cancel.set()
        conn.close()
        b.close()


def test_read_response_answers_ping_and_matches_nonce(yp, pair):
    conn, peer = pair
    peer.sendall(
        frame(3, {"seq": 7})
        + frame(1, {"cmd": "DISPATCH", "evt": "OTHER", "nonce": None})
        + frame(1, {"cmd": "SET_ACTIVITY", "nonce": "abc"})
    )
    resp = conn.read_response(nonce="abc")
    assert resp["cmd"] == "SET_ACTIVITY"
    peer.settimeout(1.0)
    assert read_frame(peer) == (4, {"seq": 7})


def test_read_response_raises_on_close_frame(yp, pair):
    conn, peer = pair
    peer.sendall(frame(2, {"code": 4000, "message": "Invalid Client ID"}))
    with pytest.raises(yp.DiscordIPCError, match="Invalid Client ID"):
        conn.read_response()


def test_drain_handles_pending_frames_without_blocking(yp, pair):
    conn, peer = pair
    reads = []
    real_recv_frame = conn.recv_frame
    conn.recv_frame = lambda *a, **k: reads.append(1) or real_recv_frame(*a, **k)
    conn.drain()  # nichts anstehend -> kehrt zurück, ohne einen (blockierenden) Lesevorgang zu beginnen
    assert reads == []
    peer.sendall(frame(3, {}))
    assert wait_for(conn.has_data)
    conn.drain()
    peer.settimeout(1.0)
    assert read_frame(peer)[0] == 4
    assert reads == [1]
    peer.close()
    with pytest.raises(yp.DiscordIPCError):
        conn.drain()


def test_handshake_returns_user_and_rejects_non_ready(yp, pair):
    conn, peer = pair
    peer.sendall(frame(1, {"cmd": "DISPATCH", "evt": "READY", "data": {"user": USER}}))
    assert conn.handshake("42") == USER
    peer.settimeout(1.0)
    assert read_frame(peer) == (0, {"v": 1, "client_id": "42"})
    peer.sendall(frame(1, {"cmd": "DISPATCH", "evt": "ERROR", "data": {}}))
    with pytest.raises(yp.DiscordIPCError):
        conn.handshake("42")


class FakePipe:
    """Simuliert eine Windows-Pipe: Teil-Schreibvorgänge, Daten kommen häppchenweise."""

    def __init__(self, incoming):
        self.incoming = bytearray(incoming)
        self.written = bytearray()
        self.closed = False

    def write(self, data, timeout=None, cancellable=True):
        chunk = bytes(data[:3])
        self.written += chunk
        return len(chunk)

    def read(self, size):
        out = bytes(self.incoming[:size])
        del self.incoming[:size]
        return out

    def close(self):
        self.closed = True


def make_pipe_conn(yp, pipe, available, timeout=1.0):
    conn = yp.DiscordIPCConnection.from_socket(None, timeout=timeout)
    conn.is_win = True
    conn.handle = pipe
    conn._win_bytes_available = available
    return conn


def test_windows_pipe_partial_io(yp):
    pipe = FakePipe(frame(1, {"evt": "READY"}))
    conn = make_pipe_conn(yp, pipe, lambda: min(len(pipe.incoming), 5))
    conn.send_frame(1, {"hello": "welt"})
    assert bytes(pipe.written) == frame(1, {"hello": "welt"})
    assert conn.recv_frame() == (1, {"evt": "READY"})
    conn.close()
    assert pipe.closed


def test_windows_pipe_read_times_out_instead_of_blocking(yp):
    pipe = FakePipe(b"")
    conn = make_pipe_conn(yp, pipe, lambda: 0, timeout=0.2)
    reads = []
    pipe.read = lambda size: reads.append(size) or b""
    with pytest.raises(yp.DiscordIPCError, match="^Zeitüberschreitung beim Warten auf Discord"):
        conn.recv_frame()
    assert reads == []                  # ohne anliegende Daten wird das blockierende read() nie gerufen
    assert conn.has_data() is False


# -----------------------------------------------------------------------------
# Socket-Suche & Sicherheit
# -----------------------------------------------------------------------------
def _bind(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.bind(path)
    return s


@pytest.fixture
def runtime_dir(monkeypatch):
    d = short_tmpdir("ypr")
    monkeypatch.setenv("XDG_RUNTIME_DIR", d)
    for var in ("TMPDIR", "TMP", "TEMP"):
        monkeypatch.delenv(var, raising=False)
    yield d
    shutil.rmtree(d, ignore_errors=True)


def test_find_discord_sockets_locations(yp, runtime_dir, socket_dir, monkeypatch):
    tmpdir = socket_dir
    monkeypatch.setenv("TMPDIR", tmpdir)
    paths = [
        os.path.join(runtime_dir, "discord-ipc-1"),
        os.path.join(runtime_dir, "app", "com.discordapp.Discord", "discord-ipc-0"),
        os.path.join(runtime_dir, "snap.discord", "discord-ipc-0"),
        os.path.join(tmpdir, "discord-ipc-9"),
    ]
    socks = []
    try:
        for path in paths:
            socks.append(_bind(path))
        # Eine normale Datei ist kein Socket und wird ignoriert
        with open(os.path.join(runtime_dir, "discord-ipc-0"), "w") as f:
            f.write("x")
        found = [p for p in yp.find_discord_sockets() if p.startswith((runtime_dir, tmpdir))]
        assert set(found) == set(paths)
        assert found.index(paths[1]) < found.index(paths[0])  # ipc-0 vor ipc-1
        assert yp.find_discord_socket() in paths
    finally:
        for s in socks:
            s.close()


def test_short_tmpdir_fits_the_longest_socket_path_even_with_a_long_tmpdir(yp, monkeypatch, tmp_path):
    # $TMPDIR ab ~55 Zeichen sprengt sonst die Grenze für AF_UNIX-Pfade ("AF_UNIX path too long")
    long_base = tmp_path / ("x" * 60)
    long_base.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(long_base))
    assert tempfile.gettempdir() == str(long_base)
    d = short_tmpdir("ypt")
    try:
        assert not d.startswith(str(long_base))
        assert os.stat(d).st_mode & 0o777 == 0o700
        path = os.path.join(d, "app", "com.discordapp.Discord", "discord-ipc-0")
        assert len(os.fsencode(path)) <= 103
        _bind(path).close()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_find_discord_sockets_ignores_foreign_owner(yp, runtime_dir, monkeypatch):
    s = _bind(os.path.join(runtime_dir, "discord-ipc-0"))
    try:
        assert os.path.join(runtime_dir, "discord-ipc-0") in yp.find_discord_sockets()
        real_uid = os.getuid()
        monkeypatch.setattr(yp.os, "getuid", lambda: real_uid + 1)
        assert not [p for p in yp.find_discord_sockets() if p.startswith(runtime_dir)]
    finally:
        s.close()


def test_connection_rejects_foreign_peer_and_closes_socket(yp, fake_discord, monkeypatch):
    created = []
    orig = yp.DiscordIPCConnection._peer_uid

    def foreign(self):
        created.append(self.sock)
        return orig(self) + 1

    monkeypatch.setattr(yp.DiscordIPCConnection, "_peer_uid", foreign)
    with pytest.raises(yp.DiscordIPCError):
        yp.DiscordIPCConnection(fake_discord.path)
    assert created and created[0].fileno() == -1
    assert fake_discord.handshakes == 0  # es wurde nichts gesendet


def test_find_discord_sockets_ignores_symlinks(yp, runtime_dir, socket_dir, monkeypatch):
    """Ein Symlink namens discord-ipc-N (in /tmp kann ihn jeder anlegen) zählt nicht."""
    target = os.path.join(runtime_dir, "anderer-dienst.sock")
    s = _bind(target)
    tmpdir = socket_dir
    monkeypatch.setenv("TMPDIR", tmpdir)
    link = os.path.join(tmpdir, "discord-ipc-0")
    os.symlink(target, link)
    try:
        assert yp._is_own_discord_socket(target)
        assert not yp._is_own_discord_socket(link)
        assert link not in yp.find_discord_sockets()
        os.symlink(os.path.join(tmpdir, "fehlt"), os.path.join(tmpdir, "discord-ipc-1"))
        assert not yp._is_own_discord_socket(os.path.join(tmpdir, "discord-ipc-1"))
    finally:
        s.close()


def test_unverifiable_peer_only_accepted_in_private_directory(yp, fake_discord, monkeypatch):
    """Ohne Peer-Credentials (z. B. kein SO_PEERCRED) entscheidet das Verzeichnis."""
    created = []

    def unknown(self):
        created.append(self.sock)
        return None

    monkeypatch.setattr(yp.DiscordIPCConnection, "_peer_uid", unknown)
    # mkdtemp legt das Verzeichnis mit 0700 an: nur der eigene Benutzer kann dort Sockets ablegen
    conn = yp.DiscordIPCConnection(fake_discord.path)
    try:
        assert conn.handshake("42") == USER
    finally:
        conn.close()
    assert fake_discord.handshakes == 1

    os.chmod(fake_discord.dir, 0o1777)  # wie /tmp
    try:
        with pytest.raises(yp.DiscordIPCError):
            yp.DiscordIPCConnection(fake_discord.path)
    finally:
        os.chmod(fake_discord.dir, 0o700)
    assert created[-1].fileno() == -1  # Socket wurde geschlossen
    assert fake_discord.handshakes == 1  # und nichts gesendet


def test_has_data_works_with_high_file_descriptors(yp):
    """select.select() scheitert ab fd 1024 mit ValueError; has_data darf das nicht."""
    import fcntl
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    wanted = 1300
    if soft != resource.RLIM_INFINITY and soft < wanted:
        if hard != resource.RLIM_INFINITY and hard < wanted:
            pytest.skip("Limit für offene Dateien zu niedrig")
        resource.setrlimit(resource.RLIMIT_NOFILE, (wanted, hard))
    a, b = socket.socketpair()
    try:
        high = socket.socket(fileno=fcntl.fcntl(a.fileno(), fcntl.F_DUPFD, 1100))
        assert high.fileno() >= 1100
        conn = yp.DiscordIPCConnection.from_socket(high, timeout=1.0)
        try:
            assert conn.has_data() is False
            b.sendall(frame(3, {"n": 1}))
            assert wait_for(conn.has_data)
            conn.drain()
            assert read_frame(b) == (4, {"n": 1})
            assert conn.has_data() is False
            b.close()
            assert wait_for(conn.has_data)  # Verbindungsende zählt als "lesbar"
        finally:
            conn.close()
    finally:
        a.close()
        b.close()
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


def test_has_data_without_poll_uses_nonblocking_peek(yp, pair, monkeypatch):
    import select

    conn, peer = pair
    monkeypatch.delattr(select, "poll")
    monkeypatch.setattr(select, "select", lambda *a: pytest.fail("select.select darf nicht benutzt werden"))
    assert conn.has_data() is False
    peer.sendall(frame(1, {"a": 1}))
    assert wait_for(conn.has_data)
    assert conn.sock.gettimeout() == 1.0  # der Socket blockiert danach wieder mit Timeout
    assert conn.recv_frame() == (1, {"a": 1})  # der Blick in den Puffer verbraucht nichts
    peer.close()
    assert wait_for(conn.has_data)


def test_connect_failure_does_not_leak_socket(yp, runtime_dir):
    path = os.path.join(runtime_dir, "discord-ipc-0")
    _bind(path).close()  # verwaister Socket: Datei existiert, niemand hört zu
    with pytest.raises(OSError):
        yp.DiscordIPCConnection(path)


def test_open_discord_connection_skips_stale_socket(yp, fake_discord, runtime_dir, monkeypatch):
    stale = os.path.join(runtime_dir, "discord-ipc-0")
    _bind(stale).close()
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [stale, fake_discord.path])
    conn, user = yp.open_discord_connection("42")
    try:
        assert user == USER
    finally:
        conn.close()

    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [stale])
    with pytest.raises(yp.DiscordIPCError):
        yp.open_discord_connection("42")
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [])
    assert yp.open_discord_connection("42") is None


# -----------------------------------------------------------------------------
# Discord starten
# -----------------------------------------------------------------------------
def _patch_launch(yp, monkeypatch, which, flatpak_installed):
    calls = []

    def fake_popen(args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(shutil, "which", lambda name: which.get(name))
    monkeypatch.setattr(yp.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(yp.subprocess, "run", lambda *a, **k: pytest.fail("kein blockierender Aufruf erwartet"))
    monkeypatch.setattr(yp, "_flatpak_discord_installed", lambda: flatpak_installed)
    return calls


def test_launch_prefers_native_when_flatpak_app_missing(yp, monkeypatch):
    calls = _patch_launch(yp, monkeypatch, {"flatpak": "/usr/bin/flatpak", "discord": "/usr/bin/discord"}, False)
    assert yp.launch_discord_app() is True
    assert len(calls) == 1
    args, kwargs = calls[0]
    assert args == ["/usr/bin/discord"]
    assert not kwargs.get("shell")
    assert kwargs["start_new_session"] is True
    assert kwargs["stdin"] == yp.subprocess.DEVNULL


def test_launch_uses_flatpak_when_installed(yp, monkeypatch):
    calls = _patch_launch(yp, monkeypatch, {"flatpak": "/usr/bin/flatpak"}, True)
    assert yp.launch_discord_app() is True
    assert calls[0][0] == ["/usr/bin/flatpak", "run", "com.discordapp.Discord"]


def test_launch_returns_false_without_discord(yp, monkeypatch):
    calls = _patch_launch(yp, monkeypatch, {"flatpak": "/usr/bin/flatpak"}, False)
    assert yp.launch_discord_app() is False
    assert calls == []


# -----------------------------------------------------------------------------
# Activity-Payload
# -----------------------------------------------------------------------------
def u16(text):
    return len(text.encode("utf-16-le")) // 2


def test_activity_playing_timestamps_are_epoch_seconds(yp):
    track = {"id": "dQw4w9WgXcQ", "title": "Song", "uploader": "Artist", "thumbnail": "https://i.ytimg.com/x.jpg"}
    act = yp.build_discord_activity(track, True, position_ms=30_500, duration_ms=200_900, now=1_000_000)
    assert act["details"] == "Song"
    assert act["state"] == "von Artist"
    assert act["timestamps"] == {"start": 1_000_000 - 30, "end": 1_000_000 - 30 + 200}
    assert all(isinstance(v, int) for v in act["timestamps"].values())
    assert act["assets"]["large_image"] == "https://i.ytimg.com/x.jpg"
    assert act["buttons"] == [{"label": "Auf YouTube anhören", "url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}]


def test_activity_without_duration_or_paused(yp):
    track = {"id": "abc", "title": "Song", "uploader": "Artist"}
    act = yp.build_discord_activity(track, True, position_ms=5000, duration_ms=0, now=100)
    assert act["timestamps"] == {"start": 95}
    # Position hinter dem Ende darf kein "end" in der Vergangenheit erzeugen
    act = yp.build_discord_activity(track, True, position_ms=90_000, duration_ms=60_000, now=1000)
    assert act["timestamps"]["end"] == 1000
    paused = yp.build_discord_activity(track, False, position_ms=5000, duration_ms=60_000, now=100)
    assert "timestamps" not in paused
    assert paused["state"] == "Pausiert • Artist"
    assert paused["assets"]["large_image"] == "youtube_music"


@pytest.mark.parametrize("is_playing", [True, False])
@pytest.mark.parametrize("track", [
    {"id": "x", "title": "", "uploader": ""},
    {"id": "x", "title": None, "uploader": None},
    {"id": "x"},
    {"id": "x", "title": "A", "uploader": "B"},
    {"id": "x", "title": "T" * 5000, "uploader": "U" * 5000},
    {"id": "x", "title": "😀" * 200, "uploader": "🎵" * 200},
    {"id": "x", "title": "Zeile1\nZeile2\x00", "uploader": 12345},
    {"id": "x" * 2000, "title": "ok", "uploader": "ok", "thumbnail": "https://e.x/" + "a" * 600},
    {"id": 'a&b=c "<>', "title": "ok", "uploader": "ok", "thumbnail": "javascript:alert(1)"},
])
def test_activity_always_within_discord_limits(yp, track, is_playing):
    act = yp.build_discord_activity(track, is_playing, position_ms=None, duration_ms="kaputt")
    for key in ("details", "state"):
        assert 2 <= u16(act[key]) <= 128, (key, act[key])
        assert "\n" not in act[key] and "\x00" not in act[key]
    assert len(act["assets"]["large_image"]) <= 256
    assert act["assets"]["large_image"] == "youtube_music" or act["assets"]["large_image"].startswith("http")
    buttons = act.get("buttons", [])
    assert len(buttons) <= 2
    for b in buttons:
        assert 1 <= len(b["label"]) <= 32
        assert b["url"].startswith("https://www.youtube.com/watch?v=") and len(b["url"]) <= 512
        assert not set(b["url"]) & set(' "<>&')
    json.dumps(act)


def test_activity_short_title_is_padded_not_dropped(yp):
    act = yp.build_discord_activity({"id": "x", "title": "A", "uploader": ""}, True)
    assert act["details"].startswith("A") and u16(act["details"]) == 2
    assert act["state"] == "YPlayer"
    assert yp.build_discord_activity(None, True) is None
    assert yp.build_discord_activity("kein dict", True) is None


def test_activity_button_url_is_encoded(yp):
    act = yp.build_discord_activity({"id": "a&list=evil#x", "title": "ok"}, True)
    assert act["buttons"][0]["url"] == "https://www.youtube.com/watch?v=a%26list%3Devil%23x"


# -----------------------------------------------------------------------------
# Benutzerdaten aus dem Handshake
# -----------------------------------------------------------------------------
def test_sanitize_discord_user_whitelists_fields(yp):
    raw = dict(USER, token="geheim", flags=64, premium_type=2, avatar_path="/etc/passwd")
    assert yp.sanitize_discord_user(raw) == USER
    assert yp.sanitize_discord_user(dict(USER, id=123))["id"] == "123"
    clean = yp.sanitize_discord_user({"id": "1", "username": "x" * 500, "global_name": 5, "avatar": "../../evil"})
    assert len(clean["username"]) <= 64
    assert clean["global_name"] is None and clean["avatar"] is None
    assert yp.sanitize_discord_user({"id": "1"})["username"] == "Benutzer"


@pytest.mark.parametrize("bad", [
    None, [], "x", {}, {"id": ""}, {"id": None}, {"id": True}, {"id": "../../etc/passwd"},
    {"id": "12/34"}, {"id": "12 34"}, {"id": "1" * 40}, {"id": "١٢٣"}, {"id": 1.5},
])
def test_sanitize_discord_user_rejects_bad_ids(yp, bad):
    assert yp.sanitize_discord_user(bad) is None


def test_avatar_cache_path_is_path_safe(yp):
    assert yp.discord_avatar_cache_path("../../x") is None
    assert yp.discord_avatar_cache_path(None) is None
    assert yp.discord_avatar_cache_path("42") == yp.CACHE_THUMBS / "discord_avatar_42.png"


# -----------------------------------------------------------------------------
# DiscordRPCWorker
# -----------------------------------------------------------------------------
@pytest.fixture
def rpc(yp, qapp, fake_discord, monkeypatch):
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [fake_discord.path])
    monkeypatch.setattr(yp, "DISCORD_RECONNECT_MIN", 0.05)
    worker = yp.DiscordRPCWorker(client_id="42")
    observe_rounds(worker)
    yield worker
    worker.stop()
    assert worker.wait(10000)


TRACK = {"id": "abc", "title": "Song", "uploader": "Artist"}


def test_rpc_worker_sends_and_clears_activity(yp, rpc, fake_discord):
    users, states = [], []
    rpc.user_authenticated.connect(users.append, type=yp.Qt.ConnectionType.DirectConnection)
    rpc.connection_changed.connect(states.append, type=yp.Qt.ConnectionType.DirectConnection)
    rpc.update_track(TRACK, True, 1000, 60_000)
    rpc.start()
    assert wait_for(lambda: len(fake_discord.activities()) == 1)
    act = fake_discord.activities()[0]
    assert act["details"] == "Song" and act["state"] == "von Artist"
    assert fake_discord.frames[0][1]["args"]["pid"] == os.getpid()
    assert users == [USER] and states == [True] and rpc.is_connected

    rpc.update_track(TRACK, False)
    assert wait_for(lambda: len(fake_discord.activities()) == 2)
    assert fake_discord.activities()[1]["state"] == "Pausiert • Artist"

    rpc.clear_track()
    assert wait_for(lambda: len(fake_discord.activities()) == 3)
    assert fake_discord.activities()[2] is None


def test_rpc_worker_disable_clears_and_disconnects(yp, rpc, fake_discord):
    rpc.update_track(TRACK, True)
    rpc.start()
    assert wait_for(lambda: len(fake_discord.activities()) == 1)
    rpc.set_enabled(False)
    assert wait_for(lambda: not rpc.is_connected)
    assert fake_discord.activities()[-1] is None
    assert rpc.sock is None

    rpc.set_enabled(True)
    assert wait_for(lambda: len(fake_discord.activities()) == 3)
    assert fake_discord.activities()[-1]["details"] == "Song"
    assert fake_discord.handshakes == 2


def test_rpc_worker_stop_clears_activity_and_closes_socket(yp, rpc, fake_discord):
    rpc.update_track(TRACK, True)
    rpc.start()
    # Erst wenn der Worker die Antwort auf seine Aktivität verarbeitet hat und schläft, ist der
    # Ablauf eindeutig. Vorher (Aktivität beim Server, Antwort noch unterwegs) bräche stop() das
    # Warten auf die Antwort ab, die Verbindung gälte als verloren - und es gäbe nichts zu löschen.
    assert wait_for_idle(rpc)
    assert len(fake_discord.activities()) == 1 and rpc.is_connected
    rpc.stop()
    assert rpc.isFinished()             # stop() wartet selbst höchstens 2 s
    assert rpc.sock is None and not rpc.is_connected
    assert wait_for(lambda: len(fake_discord.activities()) == 2)
    assert fake_discord.activities()[-1] is None


def test_rpc_worker_stop_is_prompt_when_discord_hangs(yp, qapp, monkeypatch):
    server = FakeDiscord(reply=False)  # Handshake ok, danach keine Antworten mehr
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [server.path])
    waiting = Entered(monkeypatch, yp.DiscordIPCConnection, "read_response",
                      when=lambda nonce=None, timeout=None: nonce is not None)
    worker = yp.DiscordRPCWorker()
    try:
        worker.update_track(TRACK, True)
        worker.start()
        assert wait_for(lambda: len(server.activities()) == 1)
        assert waiting.wait()               # Worker wartet jetzt auf die Antwort, die nie kommt
        start = time.monotonic()
        worker.stop()
        # stop() bricht das Warten ab, statt die Frist für die Antwort auszusitzen
        assert time.monotonic() - start < yp.DISCORD_IPC_TIMEOUT
        assert worker.isFinished()
    finally:
        worker.stop()
        worker.wait(10000)
        server.close()


class HungDiscord:
    """Hängendes Discord: nimmt Verbindungen an und antwortet bzw. liest dann nie mehr.

    handshake=False: nach accept() passiert gar nichts (kein READY).
    handshake=True:  der Handshake gelingt, danach wird nie wieder gelesen – der
                     Sendepuffer des Clients läuft voll und send() blockiert.
    """

    def __init__(self, handshake=False):
        self.dir = short_tmpdir("yph")
        self.path = os.path.join(self.dir, "discord-ipc-0")
        self.handshake = handshake
        self.conns = []
        self.ready = 0
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(self.path)
        self.server.listen(4)
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self.server.accept()
            except OSError:
                return
            self.conns.append(conn)
            if self.handshake:
                try:
                    read_frame(conn)
                    conn.sendall(frame(1, {"cmd": "DISPATCH", "evt": "READY", "data": {"v": 1, "user": USER}}))
                    self.ready += 1
                except (EOFError, OSError):
                    pass

    def close(self):
        self.server.close()
        for c in self.conns:
            c.close()
        shutil.rmtree(self.dir, ignore_errors=True)


def fill_send_buffer(sock):
    """Schreibt, bis der Kernel nichts mehr annimmt (Gegenstelle liest nicht)."""
    sock.setblocking(False)
    try:
        while True:
            sock.send(b"\0" * 65536)
    except BlockingIOError:
        pass


def test_sendall_times_out_when_peer_never_reads(yp, pair):
    conn, _peer = pair
    conn.timeout = 0.2
    fill_send_buffer(conn.sock)
    start = time.monotonic()
    with pytest.raises(yp.DiscordIPCError, match="^Zeitüberschreitung beim Schreiben an Discord"):
        conn.send_frame(1, {"x": "y"})
    assert time.monotonic() - start > 0.15      # nicht vor der Frist


def test_cancel_event_interrupts_blocked_send(yp, monkeypatch):
    a, b = socket.socketpair()
    cancel = threading.Event()
    conn = yp.DiscordIPCConnection.from_socket(a, timeout=30.0, cancel_event=cancel)
    errors = []

    def send():
        try:
            conn.send_frame(1, {"x": "y"})
        except yp.DiscordIPCError as e:
            errors.append(str(e))

    try:
        fill_send_buffer(a)
        entered = Entered(monkeypatch, yp.DiscordIPCConnection, "sendall")
        sender = threading.Thread(target=send, daemon=True)
        sender.start()
        assert entered.wait()               # der Schreibvorgang hängt jetzt am vollen Puffer
        cancel.set()
        sender.join(10.0)
        # beendet durch den Abbruch - die Frist (30 s) ist noch lange nicht erreicht
        assert not sender.is_alive() and errors == ["Abgebrochen."]
        # Ohne Abbruchmöglichkeit zählt allein die (kurze) Frist - trotz gesetztem Abbruch
        start = time.monotonic()
        with pytest.raises(yp.DiscordIPCError, match="^Zeitüberschreitung beim Schreiben an Discord"):
            conn.send_frame(1, {"x": "y"}, timeout=0.1, cancellable=False)
        assert time.monotonic() - start > 0.08
    finally:
        cancel.set()
        conn.close()
        b.close()


def test_uncancellable_send_still_delivers_after_cancel(yp):
    a, b = socket.socketpair()
    cancel = threading.Event()
    cancel.set()
    conn = yp.DiscordIPCConnection.from_socket(a, timeout=1.0, cancel_event=cancel)
    try:
        with pytest.raises(yp.DiscordIPCError):
            conn.send_frame(1, {"x": 1})
        conn.send_frame(1, {"bye": True}, timeout=0.2, cancellable=False)
        assert read_frame(b) == (1, {"bye": True})
    finally:
        conn.close()
        b.close()


def _entered_hung_call(yp, monkeypatch, handshake):
    """Ereignis: Der Worker hat den Aufruf begonnen, der bei HungDiscord nie fertig wird.

    Ohne Handshake ist das das Warten auf READY, mit Handshake das Senden der (riesigen) Aktivität.
    """
    if handshake:
        return Entered(monkeypatch, yp.DiscordIPCConnection, "sendall", when=lambda data, **k: len(data) > 1_000_000)
    return Entered(monkeypatch, yp.DiscordIPCConnection, "read_response")


@pytest.mark.parametrize("handshake", [False, True])
def test_rpc_worker_stop_is_prompt_with_hung_peer(yp, qapp, monkeypatch, handshake):
    server = HungDiscord(handshake=handshake)
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [server.path])
    if handshake:
        # Große Nutzlast: der Sendepuffer läuft voll, der Worker hängt mitten im Senden
        monkeypatch.setattr(yp, "build_discord_activity", lambda *a, **k: {"details": "y" * 2_000_000})
    hung = _entered_hung_call(yp, monkeypatch, handshake)
    worker = yp.DiscordRPCWorker()
    try:
        worker.update_track(TRACK, True)
        worker.start()
        assert wait_for(lambda: len(server.conns) == 1 and (server.ready or not handshake))
        assert hung.wait()                  # Worker wartet jetzt auf READY bzw. hängt in send()
        assert worker.isRunning()
        start = time.monotonic()
        worker.stop()
        # stop() bricht den hängenden Aufruf ab, statt dessen Frist auszusitzen
        assert time.monotonic() - start < yp.DISCORD_IPC_TIMEOUT
        assert worker.isFinished()
        assert worker.sock is None and not worker.is_connected
    finally:
        worker.stop()
        worker.wait(10000)
        server.close()


def _record_set_activity(worker):
    """Zeichnet jeden Aufruf von _set_activity auf: (Aktivität, Schlüsselwörter, Ergebnis, Dauer)."""
    calls = []
    real_set_activity = worker._set_activity

    def set_activity(activity, **kwargs):
        started = time.monotonic()
        result = real_set_activity(activity, **kwargs)
        calls.append((activity, kwargs, result, time.monotonic() - started))
        return result

    worker._set_activity = set_activity
    return calls


def test_rpc_worker_stop_clears_activity_while_the_reply_is_still_pending(yp, qapp, monkeypatch):
    """stop() trifft den Worker beim Warten auf die Antwort zu SET_ACTIVITY: die Aktivität wird trotzdem
    ausdrücklich gelöscht (die Nachricht war vollständig gesendet, die Verbindung steht noch)."""
    server = FakeDiscord(reply=False)   # Handshake ok, danach keine Antworten mehr
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [server.path])
    waiting = Entered(monkeypatch, yp.DiscordIPCConnection, "read_response",
                      when=lambda nonce=None, timeout=None: nonce is not None)
    worker = yp.DiscordRPCWorker()
    calls = _record_set_activity(worker)
    states = Results()
    worker.connection_changed.connect(states.add, type=yp.Qt.ConnectionType.DirectConnection)
    try:
        worker.update_track(TRACK, True)
        worker.start()
        assert wait_for(lambda: len(server.activities()) == 1)
        assert waiting.wait()               # Worker wartet jetzt auf die Antwort, die nie kommt
        assert worker._mid_frame is False
        start = time.monotonic()
        worker.stop()
        elapsed = time.monotonic() - start
        assert worker.isFinished()
        # nicht die Frist der Antwort, höchstens die knappe Frist des Abschieds
        assert elapsed < yp.DISCORD_IPC_TIMEOUT
        (sent, sent_kwargs, sent_ok, _), (farewell, kwargs, farewell_ok, took) = calls
        assert sent["details"] == "Song" and sent_kwargs == {} and sent_ok is False     # Warten abgebrochen
        assert farewell is None and farewell_ok is True
        assert kwargs == {"wait_reply": False, "timeout": yp.DISCORD_IPC_EXIT_TIMEOUT, "cancellable": False}
        assert took < yp.DISCORD_IPC_EXIT_TIMEOUT + 1.0
        # Discord hat das Löschen wirklich erhalten, als eigene, vollständige Nachricht
        assert wait_for(lambda: len(server.activities()) == 2)
        assert server.activities()[-1] is None
        assert [op for op, _payload in server.frames] == [1, 1]
        assert worker.sock is None and not worker.is_connected
        assert states.calls == [(True,), (False,)]      # genau eine Verbindung, kein Neuaufbau dazwischen
        assert server.handshakes == 1
    finally:
        worker.stop()
        worker.wait(10000)
        server.close()


def test_rpc_worker_sends_no_farewell_into_a_half_written_message(yp, qapp, monkeypatch):
    """stop() trifft den Worker mitten im Senden: ein Abschied würde den Nachrichtenrahmen zerstören."""
    server = HungDiscord(handshake=True)
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [server.path])
    monkeypatch.setattr(yp, "build_discord_activity", lambda *a, **k: {"details": "y" * 2_000_000})
    hung = _entered_hung_call(yp, monkeypatch, True)
    worker = yp.DiscordRPCWorker()
    calls = _record_set_activity(worker)
    try:
        worker.update_track(TRACK, True)
        worker.start()
        assert wait_for(lambda: len(server.conns) == 1 and server.ready)
        assert hung.wait()                  # Worker hängt in send()
        assert worker._mid_frame is True
        worker.stop()
        assert worker.isFinished()
        (activity, kwargs, result, _), = calls          # kein zweiter Aufruf mit None
        assert activity == {"details": "y" * 2_000_000} and kwargs == {} and result is False
        assert worker._mid_frame is True and worker.sock is None and not worker.is_connected
    finally:
        worker.stop()
        worker.wait(10000)
        server.close()


def test_rpc_worker_lost_connection_without_stop_reconnects_instead_of_ending(yp, rpc, fake_discord):
    """Der vorzeitige Ausstieg aus der Schleife gilt nur für stop(): sonst wird neu verbunden."""
    rpc.update_track(TRACK, True)
    rpc.start()
    assert wait_for_idle(rpc)
    assert len(fake_discord.activities()) == 1
    fake_discord.drop_clients()
    assert wait_for(lambda: fake_discord.handshakes == 2 and len(fake_discord.activities()) == 2, timeout=20)
    assert rpc.isRunning() and fake_discord.activities()[-1]["details"] == "Song"


def test_rpc_worker_skips_exit_clear_when_discord_does_not_take_it(yp, qapp, monkeypatch):
    # Verbunden und untätig, aber Discord liest nicht mehr: das Löschen der Aktivität
    # beim Beenden darf höchstens DISCORD_IPC_EXIT_TIMEOUT kosten.
    server = HungDiscord(handshake=True)
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [server.path])
    worker = yp.DiscordRPCWorker()
    rounds = observe_rounds(worker)
    farewell = []
    real_set_activity = worker._set_activity

    def set_activity(activity, **kwargs):
        started = time.monotonic()
        result = real_set_activity(activity, **kwargs)
        farewell.append((activity, kwargs, result, time.monotonic() - started))
        return result

    worker._set_activity = set_activity
    try:
        worker.start()
        assert wait_for(lambda: rounds.waits >= 1)      # verbunden, nichts zu senden: Worker schläft
        assert worker.is_connected and worker.sock is not None and farewell == []
        fill_send_buffer(worker.sock.sock)
        worker.stop()
        assert worker.isFinished() and worker.sock is None
        # genau ein Versuch: ohne Warten auf Antwort, nicht abbrechbar, mit der knappen Frist
        (activity, kwargs, result, elapsed), = farewell
        assert activity is None and result is False
        assert kwargs == {"wait_reply": False, "timeout": yp.DISCORD_IPC_EXIT_TIMEOUT, "cancellable": False}
        assert elapsed >= yp.DISCORD_IPC_EXIT_TIMEOUT * 0.9     # gescheitert an der Frist, nicht sofort
    finally:
        worker.stop()
        worker.wait(10000)
        server.close()


@pytest.mark.parametrize("handshake", [False, True])
def test_close_event_is_prompt_when_discord_hangs(yp, qapp, monkeypatch, handshake):
    server = HungDiscord(handshake=handshake)
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [server.path])
    if handshake:
        monkeypatch.setattr(yp, "build_discord_activity", lambda *a, **k: {"details": "y" * 2_000_000})
    assert yp.save_discord_session(dict(USER, logged_in_at=1)) is not False
    hung = _entered_hung_call(yp, monkeypatch, handshake)
    window = yp.YPlayerWindow()
    worker = window.discord_worker
    orphans_before = set(yp._ORPHANED_THREADS)
    try:
        assert worker.isRunning() and worker.enabled
        worker.update_track(TRACK, True)
        assert wait_for(lambda: len(server.conns) == 1 and (server.ready or not handshake))
        assert hung.wait()                  # Worker wartet jetzt auf READY bzw. hängt in send()
        start = time.monotonic()
        window.close()
        elapsed = time.monotonic() - start
        # Der hängende Aufruf wird abgebrochen, statt seine Frist auszusitzen
        assert elapsed < yp.DISCORD_IPC_TIMEOUT, f"closeEvent brauchte {elapsed:.2f}s"
        # Der Thread ist wirklich beendet und nicht nur als "verwaist" abgelegt
        assert worker.isFinished()
        assert set(yp._ORPHANED_THREADS) == orphans_before
    finally:
        worker.stop()
        worker.wait(3000)
        window.thread_pool.waitForDone(5000)
        server.close()


def test_rpc_worker_reconnects_after_discord_restart(yp, rpc, fake_discord):
    rpc.update_track(TRACK, True)
    rpc.start()
    assert wait_for(lambda: len(fake_discord.activities()) == 1)
    fake_discord.drop_clients()
    rpc.update_track(dict(TRACK, title="Neu"), True)
    assert wait_for(lambda: fake_discord.handshakes == 2, timeout=6.0)
    assert wait_for(lambda: fake_discord.activities()[-1]["details"] == "Neu", timeout=6.0)


def test_rpc_worker_notices_closed_connection_while_idle(yp, rpc, fake_discord):
    states = []
    rpc.connection_changed.connect(states.append, type=yp.Qt.ConnectionType.DirectConnection)
    rpc.start()
    assert wait_for(lambda: rpc.is_connected)
    fake_discord.drop_clients()
    rpc._wake_event.set()
    assert wait_for(lambda: False in states)


def test_rpc_worker_rejected_activity_is_not_resent(yp, qapp, monkeypatch):
    server = FakeDiscord(error_reply=True)
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [server.path])
    worker = yp.DiscordRPCWorker()
    observe_rounds(worker)
    try:
        worker.update_track(TRACK, True)
        worker.start()
        assert wait_for_idle(worker)
        assert len(server.activities()) == 1
        # drei weitere vollständige Runden: die abgelehnte Aktivität wird in keiner erneut gesendet
        assert wait_for_idle(worker, rounds=3)
        assert len(server.activities()) == 1 and server.handshakes == 1
        assert worker.is_connected
    finally:
        worker.stop()
        worker.wait(10000)
        server.close()


def test_rpc_worker_without_discord_does_not_spin(yp, qapp, monkeypatch):
    calls = []
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: calls.append(1) or [])
    worker = yp.DiscordRPCWorker()
    rounds = observe_rounds(worker)
    try:
        worker.start()
        assert wait_for(lambda: rounds.waits >= 1)
        for n in range(20):
            target = rounds.waits + 1
            worker.update_track(dict(TRACK, title=f"Song {n}"), True)  # weckt den Worker jedes Mal
            assert wait_for(lambda target=target: rounds.waits >= target)   # ... und er dreht eine volle Runde
        assert len(calls) == 1  # Verbindungsversuche sind gedrosselt
    finally:
        worker.stop()
        assert worker.isFinished()      # stop() wartet selbst höchstens 2 s


def test_rpc_worker_ignores_malicious_user(yp, qapp, monkeypatch):
    server = FakeDiscord(user={"id": "../../etc/passwd", "username": "x"})
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [server.path])
    worker = yp.DiscordRPCWorker()
    users = []
    worker.user_authenticated.connect(users.append, type=yp.Qt.ConnectionType.DirectConnection)
    try:
        worker.start()
        assert wait_for(lambda: worker.is_connected)
        assert users == []
    finally:
        worker.stop()
        server.close()


def test_request_avatar_runs_off_thread(yp, qapp, monkeypatch):
    seen = []

    def fake_download(uid, av):
        seen.append((uid, av, threading.current_thread() is threading.main_thread()))
        return "/cache/avatar.png"

    monkeypatch.setattr(yp, "download_discord_avatar", fake_download)
    worker = yp.DiscordRPCWorker()
    users = []
    worker.user_authenticated.connect(users.append, type=yp.Qt.ConnectionType.DirectConnection)
    thread = worker.request_avatar(USER)
    thread.join(3)
    assert seen == [(USER["id"], USER["avatar"], False)]
    assert users == [dict(USER, avatar_path="/cache/avatar.png")]
    assert worker.request_avatar({"id": "../x"}) is None


# -----------------------------------------------------------------------------
# DiscordLoginWorker
# -----------------------------------------------------------------------------
def run_login(yp, worker):
    results, statuses = [], []
    worker.finished.connect(lambda *a: results.append(a), type=yp.Qt.ConnectionType.DirectConnection)
    worker.status_updated.connect(statuses.append, type=yp.Qt.ConnectionType.DirectConnection)
    worker.run()
    assert len(results) == 1
    return results[0], statuses


def test_login_worker_success_does_not_write_session(yp, qapp, fake_discord, monkeypatch):
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [fake_discord.path])
    monkeypatch.setattr(yp, "download_discord_avatar", lambda uid, av: f"/cache/{uid}.png")
    (ok, user, message), statuses = run_login(yp, yp.DiscordLoginWorker("42"))
    assert ok is True
    assert user["id"] == USER["id"] and user["username"] == "tester"
    assert user["avatar_path"] == f"/cache/{USER['id']}.png"
    assert isinstance(user["logged_in_at"], int)
    assert "Test Er" in message
    assert not yp.DISCORD_SESSION_FILE.exists()


def test_login_worker_rejects_invalid_user(yp, qapp, monkeypatch):
    server = FakeDiscord(user={"id": "../../../tmp/x", "username": "evil"})
    downloads = []
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [server.path])
    monkeypatch.setattr(yp, "download_discord_avatar", lambda uid, av: downloads.append(uid))
    try:
        (ok, user, message), _ = run_login(yp, yp.DiscordLoginWorker())
    finally:
        server.close()
    assert ok is False and user == {} and "Handshake" in message
    assert downloads == []


def test_login_worker_reports_launch_failure(yp, qapp, monkeypatch):
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [])
    monkeypatch.setattr(yp, "launch_discord_app", lambda: False)
    (ok, user, message), _ = run_login(yp, yp.DiscordLoginWorker())
    assert ok is False and "manuell" in message


def test_login_worker_reports_connection_error(yp, qapp, runtime_dir, monkeypatch):
    stale = os.path.join(runtime_dir, "discord-ipc-0")
    _bind(stale).close()
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [stale])
    (ok, user, message), _ = run_login(yp, yp.DiscordLoginWorker())
    assert ok is False and message.startswith("Verbindungsfehler")


def test_login_worker_cancel_interrupts_launch_wait(yp, qapp, monkeypatch):
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [])
    monkeypatch.setattr(yp, "launch_discord_app", lambda: True)
    launched = threading.Event()
    monkeypatch.setattr(yp, "launch_discord_app", lambda: launched.set() or True)
    worker = yp.DiscordLoginWorker()
    results = Results()
    worker.finished.connect(results.add, type=yp.Qt.ConnectionType.DirectConnection)
    worker.start()
    assert launched.wait(10.0)          # der Worker wartet jetzt darauf, dass Discord erscheint
    # Abbruch beendet das Warten weit vor dessen Ende (LAUNCH_WAIT_SECONDS)
    assert worker.LAUNCH_WAIT_SECONDS > 3 * 3.0
    assert worker.stop(3000)
    assert results.calls == [(False, {}, "Anmeldung abgebrochen.")]


# -----------------------------------------------------------------------------
# UI-Handler im Hauptfenster
# -----------------------------------------------------------------------------
class RecordingWorker:
    """Ersetzt den RPC-Worker im Fenster und protokolliert Aufrufe."""

    def __init__(self):
        self.is_connected = False
        self.calls = []

    def set_enabled(self, enabled):
        self.calls.append(("set_enabled", enabled))

    def update_track(self, track, is_playing, position_ms=0, duration_ms=0):
        self.calls.append(("update_track", track, is_playing))

    def clear_track(self):
        self.calls.append(("clear_track",))

    def request_avatar(self, user):
        self.calls.append(("request_avatar", user["id"]))

    def stop(self):
        pass


@pytest.fixture
def rec(win):
    win.discord_worker.stop()
    recorder = RecordingWorker()
    win.discord_worker = recorder
    return recorder


def test_guest_mode_never_contacts_discord(yp, qapp, win, monkeypatch):
    """Ohne Discord-Anmeldung bleibt der RPC-Worker aus – trotz discord_rpc=True."""
    assert win.settings.get("discord_rpc", True) is True
    assert win.discord_user is None
    assert win.discord_worker.enabled is False

    # Mit gespeicherter Sitzung läuft er dagegen sofort
    yp.save_discord_session(dict(USER, logged_in_at=5))
    other = yp.YPlayerWindow()
    try:
        assert other.discord_user["id"] == USER["id"]
        assert other.discord_worker.enabled is True
    finally:
        other.close()

    # ... außer Rich Presence ist ausgeschaltet
    yp.save_json(yp.SETTINGS_FILE, {"discord_rpc": False})
    muted = yp.YPlayerWindow()
    try:
        assert muted.discord_user and muted.discord_worker.enabled is False
    finally:
        muted.close()


def test_guest_mode_worker_does_not_connect(yp, qapp, fake_discord, monkeypatch):
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [fake_discord.path])
    attempts = []
    monkeypatch.setattr(yp, "open_discord_connection", lambda *a, **k: attempts.append(a))

    class ObservedWorker(yp.DiscordRPCWorker):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            observe_rounds(self)

    monkeypatch.setattr(yp, "DiscordRPCWorker", ObservedWorker)
    w = yp.YPlayerWindow()
    try:
        assert w.discord_user is None
        assert w.discord_worker.isRunning() and w.discord_worker.enabled is False
        # mehrere vollständige Runden des Workers: in keiner sucht er eine Verbindung
        assert wait_for_idle(w.discord_worker, rounds=3)
        assert attempts == [] and fake_discord.handshakes == 0
        assert w.discord_worker.is_connected is False
    finally:
        w.close()


def test_discord_labels_render_plain_text(yp, win, rec):
    plain = yp.Qt.TextFormat.PlainText
    for label in (win.lbl_discord_username, win.lbl_discord_handle, win.lbl_login_status):
        assert label.textFormat() == plain
    win.discord_user = dict(USER, username="<b>x</b>", global_name="<i>y</i>")
    win.update_discord_account_ui()
    assert win.lbl_discord_username.text() == "<i>y</i>"
    assert win.lbl_discord_handle.text() == "@<b>x</b>"
    win.on_discord_login_finished(False, {}, "<img src=x> Fehler")
    assert win.lbl_login_status.text() == "<img src=x> Fehler"
    assert win.lbl_login_status.textFormat() == plain


def test_window_loads_only_sanitized_session(yp, qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [])
    bild = tmp_path / "fremd.png"
    pix = yp.QPixmap(8, 8)
    pix.fill(yp.Qt.GlobalColor.red)
    assert pix.save(str(bild), "PNG")
    yp.save_json(yp.DISCORD_SESSION_FILE, dict(USER, avatar_path=str(bild), token="geheim", username="te\u202est"))
    w = yp.YPlayerWindow()
    try:
        assert set(w.discord_user) <= {"id", "username", "global_name", "avatar", "logged_in_at"}
        assert "\u202e" not in w.discord_user["username"]
        # Ein gespeicherter (oder von Discord gemeldeter) Pfad wird nie geladen
        assert w.get_discord_avatar_pixmap(dict(USER, avatar_path=str(bild))) is None
    finally:
        w.close()


def test_guest_mode_is_not_silently_logged_in(yp, win, rec):
    assert win.discord_user is None
    win.on_discord_user_authenticated(dict(USER))
    assert win.discord_user is None
    assert not yp.DISCORD_SESSION_FILE.exists()
    assert rec.calls == []


def test_user_authenticated_refreshes_session_without_blocking(yp, win, rec, monkeypatch):
    monkeypatch.setattr(yp, "download_discord_avatar", lambda *a: pytest.fail("Download im UI-Thread"))
    win.discord_user = {"id": USER["id"], "username": "alt", "logged_in_at": 111}
    win.on_discord_user_authenticated(dict(USER, token="geheim"))
    assert win.discord_user["username"] == "tester"
    assert win.discord_user["logged_in_at"] == 111
    saved = json.loads(yp.DISCORD_SESSION_FILE.read_text(encoding="utf-8"))
    assert saved == win.discord_user and "token" not in saved
    assert rec.calls == [("request_avatar", USER["id"])]
    assert win.lbl_discord_username.text() == "Test Er"
    assert win.lbl_discord_handle.text() == "@tester"

    # Zweite Meldung (mit Avatar) löst keinen weiteren Download aus
    win.on_discord_user_authenticated(dict(USER, avatar_path="/irgendwo.png"))
    assert rec.calls == [("request_avatar", USER["id"])]
    assert "avatar_path" not in win.discord_user  # Pfad wird nicht ungeprüft übernommen

    win.on_discord_user_authenticated({"id": "../x", "username": "evil"})
    assert win.discord_user["id"] == USER["id"]


def test_avatar_pixmap_handles_missing_and_corrupt_files(yp, win):
    assert win.get_discord_avatar_pixmap(None) is None
    assert win.get_discord_avatar_pixmap({"id": "../../x", "avatar_path": 5}) is None
    assert win.get_discord_avatar_pixmap({"id": "42", "avatar_path": "/gibt/es/nicht.png"}) is None
    cache = yp.discord_avatar_cache_path("42")
    cache.write_bytes(b"kein bild")
    try:
        assert win.get_discord_avatar_pixmap({"id": "42"}) is None
        pix = yp.QPixmap(8, 8)
        pix.fill(yp.Qt.GlobalColor.red)
        assert pix.save(str(cache), "PNG")
        result = win.get_discord_avatar_pixmap({"id": "42", "avatar_path": "/gibt/es/nicht.png"}, size=32)
        assert result is not None and result.width() == 32
    finally:
        cache.unlink(missing_ok=True)


def test_avatar_pixmap_uses_hardened_decoder(yp, win, monkeypatch):
    cache = yp.discord_avatar_cache_path("42")
    pix = yp.QPixmap(8, 8)
    pix.fill(yp.Qt.GlobalColor.red)
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><rect width="8" height="8"/></svg>'
    try:
        # Nicht erlaubtes Format (SVG) und übergroße Datei: kein Bild, Datei wird verworfen
        cache.write_bytes(svg)
        assert win.get_discord_avatar_pixmap({"id": "42"}) is None
        assert not cache.exists()
        assert pix.save(str(cache), "PNG")
        monkeypatch.setattr(yp, "IMAGE_MAX_BYTES", 16)
        assert win.get_discord_avatar_pixmap({"id": "42"}) is None
        monkeypatch.undo()

        # Der Weg führt über _decode_image und nicht über QPixmap(Pfad)
        assert pix.save(str(cache), "PNG")
        seen = []
        real_decode = yp._decode_image

        def spy(data, max_edge=None):
            seen.append(max_edge)
            return real_decode(data, max_edge=max_edge)

        monkeypatch.setattr(yp, "_decode_image", spy)
        assert win.get_discord_avatar_pixmap({"id": "42"}, size=32) is not None
        assert seen and seen[-1] and seen[-1] <= yp.IMAGE_MAX_DIMENSION
    finally:
        cache.unlink(missing_ok=True)


def test_account_ui_tolerates_odd_session_data(yp, win, rec):
    win.discord_user = {"id": 5, "username": None, "global_name": 123}
    win.update_discord_account_ui()
    assert win.lbl_discord_username.text() == "123"
    assert win.btn_discord_auth.text() == "Abmelden"


def test_toggle_persists_and_only_enables_when_logged_in(yp, win, rec):
    win.discord_user = dict(USER)
    win.settings["discord_rpc"] = True
    win.toggle_discord_rpc()
    assert json.loads(yp.SETTINGS_FILE.read_text(encoding="utf-8"))["discord_rpc"] is False
    assert rec.calls[0] == ("set_enabled", False)
    assert win.btn_discord_toggle.text() == "AUS"
    rec.calls.clear()
    win.toggle_discord_rpc()
    assert json.loads(yp.SETTINGS_FILE.read_text(encoding="utf-8"))["discord_rpc"] is True
    assert rec.calls[0] == ("set_enabled", True)

    win.discord_user = None
    win.settings["discord_rpc"] = False
    rec.calls.clear()
    win.toggle_discord_rpc()
    assert ("set_enabled", False) in rec.calls and ("set_enabled", True) not in rec.calls


def test_update_status_requires_login_and_enabled(yp, win, rec):
    win.queue = [dict(TRACK)]
    win.current_index = 0
    win.settings["discord_rpc"] = True
    win.discord_user = None
    win.update_discord_status(True)
    assert rec.calls == [("clear_track",)]
    rec.calls.clear()
    win.discord_user = dict(USER)
    win.update_discord_status(False)
    assert rec.calls == [("update_track", win.queue[0], False)]
    rec.calls.clear()
    win.settings["discord_rpc"] = False
    win.update_discord_status(True)
    assert rec.calls == [("clear_track",)]


def test_login_finished_saves_session_and_respects_mute(yp, win, rec):
    win.settings["discord_rpc"] = False
    win.on_discord_login_finished(True, dict(USER, avatar_path="/x.png", extra="y"), "ok")
    assert win.discord_user["id"] == USER["id"]
    saved = json.loads(yp.DISCORD_SESSION_FILE.read_text(encoding="utf-8"))
    assert saved["username"] == "tester" and "extra" not in saved and "avatar_path" not in saved
    assert yp.load_discord_session() == saved
    assert ("set_enabled", False) in rec.calls and ("set_enabled", True) not in rec.calls
    assert win.content_stack.currentIndex() == yp.PAGE_HOME
    assert win.btn_login_discord.isEnabled()


def test_login_finished_failure_and_invalid_user(yp, win, rec):
    win.on_discord_login_finished(False, {}, "Fehler X")
    assert win.discord_user is None and win.lbl_login_status.text() == "Fehler X"
    win.on_discord_login_finished(True, {"id": "../x"}, "ok")
    assert win.discord_user is None
    assert not yp.DISCORD_SESSION_FILE.exists()


def test_logout_clears_everything(yp, win, rec):
    user = dict(USER)
    yp.save_discord_session(user)
    cache = yp.discord_avatar_cache_path(USER["id"])
    cache.write_bytes(b"x")
    win.discord_user = user
    win.settings["discord_rpc"] = True
    win.logout_discord()
    assert win.discord_user is None
    assert not yp.DISCORD_SESSION_FILE.exists()
    assert not cache.exists()
    assert ("clear_track",) in rec.calls and rec.calls[-1] == ("set_enabled", False)
    assert win.content_stack.currentIndex() == yp.PAGE_DISCORD_LOGIN
    assert win.lbl_discord_handle.text() == "Nicht angemeldet"
    # Auch ein späteres READY des RPC-Workers meldet nicht wieder an
    win.on_discord_user_authenticated(dict(USER))
    assert win.discord_user is None and not yp.DISCORD_SESSION_FILE.exists()


def test_skip_cancels_running_login_and_ignores_late_result(yp, qapp, win, rec, monkeypatch):
    monkeypatch.setattr(yp, "launch_discord_app", lambda: True)  # Sockets gibt es keine -> Worker wartet
    win.start_discord_login()
    first = win.discord_login_worker
    assert first is not None and not win.btn_login_discord.isEnabled()
    win.start_discord_login()  # Doppelklick startet keinen zweiten Worker
    assert win.discord_login_worker is first

    win.skip_discord_login()
    assert first.is_cancelled()
    assert win.discord_login_worker is None
    assert first in win._discord_login_retired or first.isFinished()
    assert win.btn_login_discord.isEnabled()
    assert win.content_stack.currentIndex() == yp.PAGE_HOME
    assert first.wait(3000)
    qapp.processEvents()  # verspätetes "abgebrochen"-Signal zustellen
    assert win.lbl_login_status.text() == "Bereit zur Anmeldung"
    assert win.discord_user is None

    # Danach ist eine neue Anmeldung sofort wieder möglich
    win.start_discord_login()
    second = win.discord_login_worker
    assert second is not None and second is not first
    win._stop_discord_login_workers()
    assert second.isFinished()


def test_login_flow_end_to_end_through_window(yp, qapp, win, rec, fake_discord, monkeypatch):
    monkeypatch.setattr(yp, "find_discord_sockets", lambda: [fake_discord.path])
    win.start_discord_login()
    worker = win.discord_login_worker
    assert worker.wait(5000)
    assert wait_for(lambda: qapp.processEvents() or win.discord_user is not None)
    assert win.discord_user["id"] == USER["id"]
    assert yp.DISCORD_SESSION_FILE.exists()
    assert win.content_stack.currentIndex() == yp.PAGE_HOME


def test_client_id_is_public_application_id(yp):
    assert yp.DISCORD_CLIENT_ID.isdigit()  # öffentliche Application-ID, kein Geheimnis
