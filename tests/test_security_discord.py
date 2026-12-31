"""Sicherheits-Tests für die Discord-Anbindung, die ohne Fake-Server auskommen.

Der Windows-Zweig (Named Pipe) lässt sich hier nicht echt ausführen; getestet
wird seine Logik über nachgebildete _winapi-/kernel32-/advapi32-Objekte.
"""
import ctypes
import json
import os
import struct
import sys
import threading
import time

import pytest

USER = {
    "id": "123456789012345678",
    "username": "tester",
    "global_name": "Test Er",
    "avatar": "0123456789abcdef0123456789abcdef",
}


# -----------------------------------------------------------------------------
# Sitzungsdatei
# -----------------------------------------------------------------------------
@pytest.fixture
def session_file(yp, monkeypatch, tmp_path):
    path = tmp_path / "discord_session.json"
    monkeypatch.setattr(yp, "DISCORD_SESSION_FILE", path)
    return path


def test_load_session_returns_only_validated_fields(yp, session_file):
    session_file.write_text(json.dumps(dict(
        USER,
        username="<b>te\u202est\x00er</b>\n",
        global_name="<img src=x>\u2066Name",
        avatar="../../etc/passwd",
        avatar_path="/etc/passwd",
        token="geheim",
        logged_in_at=1700000000,
    )), encoding="utf-8")
    user = yp.load_discord_session()
    assert set(user) == {"id", "username", "global_name", "avatar", "logged_in_at"}
    assert user["id"] == USER["id"]
    assert user["avatar"] is None
    assert user["logged_in_at"] == 1700000000
    for text in (user["username"], user["global_name"]):
        assert text.isprintable()
        assert not any(ch in text for ch in "\u202e\u2066\x00\n")


@pytest.mark.parametrize("stamp", ["gestern", True, -5, 1.5, None, 10 ** 30, [1]])
def test_load_session_drops_invalid_login_time(yp, session_file, stamp):
    session_file.write_text(json.dumps(dict(USER, logged_in_at=stamp)), encoding="utf-8")
    assert yp.load_discord_session() == USER


@pytest.mark.parametrize("username", [None, 5, "", "   ", ["x"]])
def test_load_session_requires_text_username(yp, session_file, username):
    session_file.write_text(json.dumps(dict(USER, username=username)), encoding="utf-8")
    assert yp.load_discord_session() is None


@pytest.mark.parametrize("text", ["a\u202eb", "a\u2067b", "a\u200fb", "a\x1b[31mb", "a\r\nb", "a\x7fb"])
def test_sanitize_discord_user_strips_control_and_bidi(yp, text):
    clean = yp.sanitize_discord_user(dict(USER, username=text, global_name=text))
    for value in (clean["username"], clean["global_name"]):
        assert value.isprintable()
        assert value.startswith("a") and value.endswith("b")


# -----------------------------------------------------------------------------
# Rich Presence: Bildadresse
# -----------------------------------------------------------------------------
@pytest.mark.parametrize("url", [
    "https://i.ytimg.com/vi/abc/hqdefault.jpg",
    "https://i9.ytimg.com/vi/abc/hq.jpg?sqp=x&rs=y",
    "https://lh3.googleusercontent.com/abc=w544-h544-l90-rj",
    "https://yt3.ggpht.com/abc=s88",
    "https://I.YTIMG.com/vi/abc/1.jpg",
    "https://i.ytimg.com:443/vi/abc/1.jpg",
])
def test_activity_image_accepts_youtube_hosts(yp, url):
    act = yp.build_discord_activity({"id": "x", "title": "Song", "thumbnail": url}, True)
    assert act["assets"]["large_image"] == url


@pytest.mark.parametrize("url", [
    "http://i.ytimg.com/vi/abc/1.jpg",                    # kein https
    "https://evil.example/i.ytimg.com/1.jpg",             # Host nur im Pfad
    "https://i.ytimg.com.evil.example/1.jpg",             # Host nur als Präfix
    "https://evilytimg.com/1.jpg",                        # kein Punkt vor dem Suffix
    "https://ytimg.com.evil.example/?x=.ggpht.com",
    "https://i.ytimg.com@evil.example/1.jpg",             # Benutzerteil
    "https://user:pw@i.ytimg.com/1.jpg",
    "https://evil.example\\@i.ytimg.com/1.jpg",
    "https://i.ytimg.com:8443/1.jpg",
    "https://i.ytimg.com:x/1.jpg",
    "https://[::1]/i.ytimg.com",
    "https://googleusercontent.com/x",                    # nur Subdomains sind erlaubt
    "https://i.ytimg.com/a b.jpg",
    "https://i.ytimg.com/" + "a" * 300,
    "https://i.ytimg.com/\u202e.jpg",
    "HTTPS://i.ytimg.com/1.jpg",
    "javascript:alert(1)",
    "file:///etc/passwd",
    "",
    None,
    5,
    ["https://i.ytimg.com/1.jpg"],
])
def test_activity_image_rejects_everything_else(yp, url):
    act = yp.build_discord_activity({"id": "x", "title": "Song", "thumbnail": url}, True)
    assert act["assets"]["large_image"] == "youtube_music"


# -----------------------------------------------------------------------------
# Umgebung für gestartete Programme (AppImage / PyInstaller)
# -----------------------------------------------------------------------------
posix_only = pytest.mark.skipif(os.name != "posix", reason="LD_LIBRARY_PATH gibt es nur unter POSIX")


@posix_only
def test_child_env_is_inherited_when_not_bundled(yp):
    assert yp._child_process_env({"LD_LIBRARY_PATH": "/opt/lib", "PATH": "/bin"}, frozen=False) is None


@posix_only
def test_child_env_restores_original_library_path(yp):
    env = yp._child_process_env({
        "LD_LIBRARY_PATH": "/tmp/_MEIabc:/opt/lib",
        "LD_LIBRARY_PATH_ORIG": "/opt/lib:/usr/local/lib",
        "PATH": "/bin",
    }, frozen=True)
    assert env["LD_LIBRARY_PATH"] == "/opt/lib:/usr/local/lib"
    assert env["PATH"] == "/bin"


@posix_only
def test_child_env_removes_library_path_without_original(yp):
    source = {"LD_LIBRARY_PATH": "/tmp/_MEIabc", "PATH": "/bin"}
    env = yp._child_process_env(source, frozen=True)
    assert "LD_LIBRARY_PATH" not in env
    assert source["LD_LIBRARY_PATH"] == "/tmp/_MEIabc"  # das Original bleibt unverändert


@posix_only
def test_child_env_strips_appdir_and_empty_entries(yp, tmp_path):
    appdir = tmp_path / "squashfs-root"
    internal = appdir / "usr" / "bin" / "_internal"
    internal.mkdir(parents=True)
    sibling = tmp_path / "squashfs-root-anders"
    sibling.mkdir()
    env = yp._child_process_env({
        "APPDIR": str(appdir),
        "LD_LIBRARY_PATH": f"{internal}:{internal}",
        "LD_LIBRARY_PATH_ORIG": f"{internal}::{sibling}:/opt/lib:{appdir}/usr/lib/",
    }, frozen=True)
    assert env["LD_LIBRARY_PATH"] == f"{sibling}:/opt/lib"

    # Nur AppRun-Anteile vorhanden -> Variable verschwindet ganz
    env = yp._child_process_env({
        "APPDIR": str(appdir), "LD_LIBRARY_PATH": str(internal), "LD_LIBRARY_PATH_ORIG": str(internal),
    }, frozen=True)
    assert "LD_LIBRARY_PATH" not in env

    # Auch ohne "frozen" (z. B. Start aus einem fremden AppImage heraus)
    env = yp._child_process_env({"APPDIR": str(appdir), "LD_LIBRARY_PATH": f"{internal}:/opt/lib"}, frozen=False)
    assert env["LD_LIBRARY_PATH"] == "/opt/lib"


@posix_only
def test_spawn_detached_passes_clean_env_only_when_bundled(yp, monkeypatch):
    calls = []
    monkeypatch.setattr(yp.subprocess, "Popen", lambda args, **kw: calls.append(kw))
    monkeypatch.delenv("APPDIR", raising=False)
    yp._spawn_detached(["/usr/bin/discord"])
    assert "env" not in calls[0]

    monkeypatch.setattr(yp.sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/tmp/_MEIabc")
    monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", "/opt/lib")
    yp._spawn_detached(["/usr/bin/discord"])
    assert calls[1]["env"]["LD_LIBRARY_PATH"] == "/opt/lib"
    assert calls[1]["start_new_session"] is True


# -----------------------------------------------------------------------------
# POSIX: Besitzer der Gegenstelle
# -----------------------------------------------------------------------------
class _CredSocket:
    def __init__(self, creds):
        self.creds = creds

    def getsockopt(self, level, option, size):
        assert size == len(self.creds)
        return self.creds

    def fileno(self):
        return 5


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="struct ucred ist Linux-spezifisch")
@pytest.mark.parametrize("uid", [0, 1000, 2 ** 31, 4000000000, 2 ** 32 - 2])
def test_peer_uid_is_unsigned(yp, uid):
    conn = yp.DiscordIPCConnection.from_socket(_CredSocket(struct.pack("iII", 4711, uid, 100)))
    assert conn._peer_uid() == uid


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="struct ucred ist Linux-spezifisch")
def test_peer_uid_unknown_when_getsockopt_fails(yp):
    class Broken(_CredSocket):
        def getsockopt(self, level, option, size):
            raise OSError("nicht unterstützt")

    assert yp.DiscordIPCConnection.from_socket(Broken(b""))._peer_uid() is None


def test_peer_uid_uses_getpeereid_outside_linux(yp, monkeypatch):
    seen = []
    monkeypatch.setattr(yp.sys, "platform", "darwin")
    monkeypatch.setattr(yp, "_getpeereid_uid", lambda fd: seen.append(fd) or 501)
    assert yp.DiscordIPCConnection.from_socket(_CredSocket(b""))._peer_uid() == 501
    assert seen == [5]


class _FakeLibc:
    def __init__(self, rc=0, uid=501):
        self.calls = []

        def getpeereid(fd, uid_ref, gid_ref):
            self.calls.append(fd)
            uid_ref._obj.value = uid
            gid_ref._obj.value = 20
            return rc

        self.getpeereid = getpeereid


def test_getpeereid_uid(yp):
    libc = _FakeLibc(uid=3000000000)
    assert yp._getpeereid_uid(7, libc=libc) == 3000000000
    assert libc.calls == [7]
    assert yp._getpeereid_uid(7, libc=_FakeLibc(rc=-1)) is None
    assert yp._getpeereid_uid(7, libc=object()) is None  # Funktion fehlt (z. B. glibc)


@pytest.mark.skipif(os.name != "posix", reason="POSIX-Dateirechte")
def test_is_private_directory(yp, tmp_path, monkeypatch):
    private = tmp_path / "privat"
    private.mkdir(mode=0o700)
    assert yp._is_private_directory(str(private))
    for mode in (0o777, 0o1777, 0o770, 0o720, 0o702):
        private.chmod(mode)
        assert not yp._is_private_directory(str(private)), oct(mode)
    private.chmod(0o755)
    assert yp._is_private_directory(str(private))
    assert not yp._is_private_directory(str(tmp_path / "fehlt"))
    datei = tmp_path / "datei"
    datei.write_text("x")
    assert not yp._is_private_directory(str(datei))
    real_uid = os.getuid()
    monkeypatch.setattr(yp.os, "getuid", lambda: real_uid + 1)
    assert not yp._is_private_directory(str(private))


# -----------------------------------------------------------------------------
# Windows: Named Pipe über nachgebildetes _winapi
# -----------------------------------------------------------------------------
class FakeOverlapped:
    def __init__(self, api, transferred, data=None, pending=False, completes=True):
        self.api = api
        self.event = object()
        self.transferred = transferred
        self.data = data
        self.pending = pending
        self.completes = completes
        self.cancelled = False
        self.result_calls = []

    def cancel(self):
        self.cancelled = True

    def GetOverlappedResult(self, wait):
        self.result_calls.append(wait)
        if self.pending and not self.completes:
            assert self.cancelled, "auf eine hängende Operation darf nie endlos gewartet werden"
            return 0, 995  # ERROR_OPERATION_ABORTED
        return self.transferred, 0

    def getbuffer(self):
        return self.data


class FakeWinApi:
    """Bildet die von _WinPipe benutzten _winapi-Aufrufe nach."""

    HANDLE = 4242

    def __init__(self, incoming=b"", write_hangs=False, read_hangs=False, max_write=None, create_error=None):
        self.incoming = bytearray(incoming)
        self.written = bytearray()
        self.write_hangs = write_hangs
        self.read_hangs = read_hangs
        self.max_write = max_write
        self.create_error = create_error
        self.create_calls = []
        self.closed = []
        self.overlapped = []
        self.waits = []
        self.events = []

    def CreateFile(self, name, access, share, security, disposition, flags, template):
        self.create_calls.append((name, access, share, security, disposition, flags, template))
        if self.create_error is not None:
            raise self.create_error
        self.events.append("create")
        return self.HANDLE

    def CloseHandle(self, handle):
        self.closed.append(handle)

    def PeekNamedPipe(self, handle, size=0):
        assert handle == self.HANDLE
        if handle in self.closed:
            raise OSError("geschlossen")
        return len(self.incoming), len(self.incoming)

    def WriteFile(self, handle, data, overlapped=False):
        assert handle == self.HANDLE and overlapped is True
        assert isinstance(data, bytes)
        self.events.append("write")
        if self.write_hangs:
            ov = FakeOverlapped(self, 0, pending=True, completes=False)
            self.overlapped.append(ov)
            return ov, 997  # ERROR_IO_PENDING
        chunk = data if self.max_write is None else data[:self.max_write]
        self.written += chunk
        ov = FakeOverlapped(self, len(chunk), pending=True)
        self.overlapped.append(ov)
        return ov, 997

    def ReadFile(self, handle, size, overlapped=False):
        assert handle == self.HANDLE and overlapped is True
        if self.read_hangs:
            ov = FakeOverlapped(self, 0, pending=True, completes=False)
            self.overlapped.append(ov)
            return ov, 997
        chunk = bytes(self.incoming[:size])
        del self.incoming[:size]
        ov = FakeOverlapped(self, len(chunk), data=chunk)
        self.overlapped.append(ov)
        return ov, 0

    def WaitForMultipleObjects(self, handles, wait_all, milliseconds):
        assert wait_all is False and len(handles) == 1
        assert 0 < milliseconds <= 1000, "Wartezeit muss endlich sein"
        self.waits.append(milliseconds)
        ov = next(o for o in self.overlapped if o.event is handles[0])
        if ov.completes:
            return 0  # WAIT_OBJECT_0
        time.sleep(milliseconds / 1000)
        return 0x102  # WAIT_TIMEOUT


def open_pipe(yp, api, owner=True, timeout=1.0, cancel_event=None):
    checked = []

    def owner_check(handle):
        checked.append(handle)
        api.events.append("owner_check")
        return owner

    pipe = yp._WinPipe(r"\\.\pipe\discord-ipc-0", timeout=timeout, cancel_event=cancel_event,
                       winapi=api, owner_check=owner_check)
    assert checked == [api.HANDLE]
    return pipe


def pipe_conn(yp, pipe, timeout=1.0, cancel_event=None):
    conn = yp.DiscordIPCConnection.from_socket(None, timeout=timeout, cancel_event=cancel_event)
    conn.is_win = True
    conn.handle = pipe
    return conn


def frame(op, payload):
    data = json.dumps(payload).encode("utf-8")
    return struct.pack("<II", op, len(data)) + data


def test_win_pipe_opens_with_identification_level_and_overlapped(yp):
    api = FakeWinApi()
    pipe = open_pipe(yp, api)
    name, access, share, security, disposition, flags, template = api.create_calls[0]
    assert name == r"\\.\pipe\discord-ipc-0"
    assert access == 0x80000000 | 0x40000000          # GENERIC_READ | GENERIC_WRITE
    assert share == 0 and security == 0 and template == 0
    assert disposition == 3                           # OPEN_EXISTING
    assert flags & 0x00100000                         # SECURITY_SQOS_PRESENT
    assert flags & 0x00030000 == 0x00010000           # Stufe: genau SECURITY_IDENTIFICATION
    assert flags & 0x40000000                         # FILE_FLAG_OVERLAPPED
    # Der Besitzer wird geprüft, bevor irgendetwas gesendet wird
    assert api.events == ["create", "owner_check"]
    pipe.close()
    pipe.close()
    assert api.closed == [api.HANDLE]


def test_win_pipe_rejects_foreign_server_and_closes_handle(yp):
    api = FakeWinApi()
    with pytest.raises(yp.DiscordIPCError):
        open_pipe(yp, api, owner=False)
    assert api.closed == [api.HANDLE]
    assert "write" not in api.events


def test_win_pipe_closes_handle_when_owner_check_raises(yp):
    api = FakeWinApi()

    def boom(handle):
        raise RuntimeError("kaputt")

    with pytest.raises(RuntimeError):
        yp._WinPipe("pipe", winapi=api, owner_check=boom)
    assert api.closed == [api.HANDLE]


def test_win_pipe_open_error_propagates_without_handle(yp):
    api = FakeWinApi(create_error=FileNotFoundError(2, "keine Pipe"))
    with pytest.raises(OSError):
        open_pipe(yp, api)
    assert api.closed == []


def test_win_pipe_default_owner_check_fails_closed(yp, monkeypatch):
    """Ohne funktionierende Windows-API (hier: gar keine) wird die Pipe abgelehnt."""
    api = FakeWinApi()
    monkeypatch.setattr(yp, "_win_security_dlls", lambda: (_ for _ in ()).throw(OSError("keine DLL")))
    with pytest.raises(yp.DiscordIPCError):
        yp._WinPipe("pipe", winapi=api)
    assert api.closed == [api.HANDLE]


def test_win_pipe_frames_roundtrip_with_partial_writes(yp):
    api = FakeWinApi(incoming=frame(1, {"evt": "READY"}), max_write=5)
    conn = pipe_conn(yp, open_pipe(yp, api))
    conn.send_frame(1, {"hello": "welt"})
    assert bytes(api.written) == frame(1, {"hello": "welt"})
    assert conn.has_data() is True
    assert conn.recv_frame() == (1, {"evt": "READY"})
    assert conn.has_data() is False
    # Jede Operation wurde vollständig abgeholt (GetOverlappedResult mit wait=True)
    assert all(ov.result_calls == [True] for ov in api.overlapped)
    conn.close()
    assert api.closed == [api.HANDLE]
    with pytest.raises(yp.DiscordIPCError):
        conn.has_data()


def test_win_pipe_write_times_out_when_server_never_reads(yp):
    api = FakeWinApi(write_hangs=True)
    conn = pipe_conn(yp, open_pipe(yp, api, timeout=0.2), timeout=0.2)
    start = time.monotonic()
    with pytest.raises(yp.DiscordIPCError):
        conn.send_frame(1, {"x": "y"})
    assert time.monotonic() - start < 2.0
    assert len(api.overlapped) == 1 and api.overlapped[0].cancelled
    assert api.overlapped[0].result_calls == [True]


def test_win_pipe_read_times_out(yp):
    api = FakeWinApi(read_hangs=True)
    pipe = open_pipe(yp, api, timeout=0.2)
    start = time.monotonic()
    with pytest.raises(yp.DiscordIPCError):
        pipe.read(8)
    assert time.monotonic() - start < 2.0
    assert api.overlapped[0].cancelled


def test_win_pipe_cancel_event_interrupts_blocked_write(yp):
    api = FakeWinApi(write_hangs=True)
    cancel = threading.Event()
    pipe = open_pipe(yp, api, timeout=30.0, cancel_event=cancel)
    threading.Timer(0.1, cancel.set).start()
    start = time.monotonic()
    with pytest.raises(yp.DiscordIPCError):
        pipe.write(b"daten")
    assert time.monotonic() - start < 3.0
    assert api.overlapped[0].cancelled


def test_win_pipe_cancel_is_noticed_quickly(yp):
    # Das Abbruch-Ereignis wird in kurzen Abständen geprüft: kein Warten bis zur Frist.
    api = FakeWinApi(read_hangs=True)
    cancel = threading.Event()
    pipe = open_pipe(yp, api, timeout=30.0, cancel_event=cancel)
    threading.Timer(0.1, cancel.set).start()
    start = time.monotonic()
    with pytest.raises(yp.DiscordIPCError):
        pipe.read(8)
    assert time.monotonic() - start < 0.6
    assert api.overlapped[0].cancelled
    assert max(api.waits) <= yp.DISCORD_IPC_POLL_INTERVAL * 1000


def test_win_pipe_uncancellable_write_uses_only_its_short_deadline(yp):
    # Abschiedsnachricht beim Beenden: Abbruch ist bereits gesetzt, es zählt die Frist.
    cancel = threading.Event()
    cancel.set()

    api = FakeWinApi()
    conn = pipe_conn(yp, open_pipe(yp, api, cancel_event=cancel), cancel_event=cancel)
    with pytest.raises(yp.DiscordIPCError):
        conn.send_frame(1, {"x": 1})
    assert bytes(api.written) == b""
    conn.send_frame(1, {"bye": True}, timeout=0.2, cancellable=False)
    assert bytes(api.written) == frame(1, {"bye": True})

    api = FakeWinApi(write_hangs=True)
    conn = pipe_conn(yp, open_pipe(yp, api, timeout=30.0, cancel_event=cancel), timeout=30.0, cancel_event=cancel)
    start = time.monotonic()
    with pytest.raises(yp.DiscordIPCError):
        conn.send_frame(1, {"bye": True}, timeout=0.15, cancellable=False)
    assert 0.1 < time.monotonic() - start < 1.0
    assert api.overlapped[0].cancelled and api.overlapped[0].result_calls == [True]


def test_win_pipe_use_after_close_raises(yp):
    api = FakeWinApi()
    pipe = open_pipe(yp, api)
    pipe.close()
    for call in (lambda: pipe.write(b"x"), lambda: pipe.read(1), pipe.bytes_available):
        with pytest.raises(yp.DiscordIPCError):
            call()


# -----------------------------------------------------------------------------
# Windows: Besitzer des Pipe-Servers über nachgebildetes kernel32/advapi32
# -----------------------------------------------------------------------------
OWN_SID = 0x1000
OTHER_SID = 0x2000
PSEUDO_HANDLE = 0xFFFFFFFF


class FakeWinSecurity:
    """kernel32 und advapi32 in einem Objekt; führt Buch über offene Handles."""

    def __init__(self, server_pid=777, server_sid=OWN_SID, fail=None):
        self.server_pid = server_pid
        self.sids = {server_pid: server_sid, "self": OWN_SID}
        self.fail = fail
        self.open = {}
        self.closed = []
        self.next_handle = 100
        self.access = []

    def _new(self, kind):
        self.next_handle += 4
        self.open[self.next_handle] = kind
        return self.next_handle

    @staticmethod
    def _value(handle):
        return getattr(handle, "value", handle)

    # kernel32
    def GetNamedPipeServerProcessId(self, pipe, pid_ref):
        assert pipe == 4242
        if self.fail == "pid":
            return 0
        pid_ref._obj.value = self.server_pid
        return 1

    def OpenProcess(self, access, inherit, pid):
        self.access.append(access)
        assert inherit is False
        if self.fail == "open_process" or pid not in self.sids:
            return None
        return self._new(("process", pid))

    def GetCurrentProcess(self):
        return PSEUDO_HANDLE

    def CloseHandle(self, handle):
        handle = self._value(handle)
        assert handle != PSEUDO_HANDLE, "das Pseudo-Handle wird nicht geschlossen"
        assert handle in self.open, "Handle doppelt oder nie geöffnet"
        self.closed.append(self.open.pop(handle))
        return 1

    # advapi32
    def OpenProcessToken(self, process, access, token_ref):
        assert access == 0x0008  # TOKEN_QUERY
        process = self._value(process)
        if process == PSEUDO_HANDLE:
            owner = "self"
        else:
            owner = self.open[process][1]
        if self.fail == "open_token" or (self.fail == "open_own_token" and owner == "self"):
            return 0
        token_ref._obj.value = self._new(("token", owner))
        return 1

    def GetTokenInformation(self, token, info_class, buf, size, needed_ref):
        assert info_class == 1  # TokenUser
        assert size == len(buf) >= 84
        if self.fail == "token_info":
            return 0
        owner = self.open[self._value(token)][1]
        if self.fail == "explode":
            raise RuntimeError("unerwartet")
        ctypes.c_void_p.from_buffer(buf).value = self.sids[owner]
        needed_ref._obj.value = 44
        return 1

    def EqualSid(self, first, second):
        return 1 if first == second else 0


def check_owner(yp, sec):
    return yp._win_pipe_server_is_current_user(4242, kernel32=sec, advapi32=sec)


def test_win_owner_check_accepts_own_server_and_closes_handles(yp):
    sec = FakeWinSecurity()
    assert check_owner(yp, sec) is True
    assert sec.open == {}
    assert sorted(kind for kind, _ in sec.closed) == ["process", "token", "token"]
    assert sec.access == [0x1000]  # PROCESS_QUERY_LIMITED_INFORMATION


def test_win_owner_check_rejects_other_user(yp):
    sec = FakeWinSecurity(server_sid=OTHER_SID)
    assert check_owner(yp, sec) is False
    assert sec.open == {}


@pytest.mark.parametrize("fail", ["pid", "open_process", "open_token", "open_own_token", "token_info", "explode"])
def test_win_owner_check_fails_closed_and_leaks_nothing(yp, fail):
    sec = FakeWinSecurity(fail=fail)
    assert check_owner(yp, sec) is False
    assert sec.open == {}, "alle Handles müssen auf jedem Pfad geschlossen werden"


def test_win_owner_check_rejects_pid_zero(yp):
    assert check_owner(yp, FakeWinSecurity(server_pid=0)) is False


@pytest.mark.skipif(sys.platform == "win32", reason="prüft das Verhalten ohne Windows-API")
def test_win_owner_check_without_windows_api_is_false(yp):
    assert yp._win_pipe_server_is_current_user(4242) is False
