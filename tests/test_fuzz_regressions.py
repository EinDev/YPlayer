"""Regressionstests aus der Fuzzing-Kampagne (feste Eingaben, feste Seeds, keine Zusatzpakete).

Teil A: konkrete Eingaben, die in der Kampagne einen Fehler ausgelöst haben. Alle Befunde
        sind behoben; ein neuer, noch offener Befund bekäme die Markierung bug() (strenges
        xfail), bis er behoben ist.
Teil B: kleine, deterministische Ausgaben der ergiebigsten Eigenschaftsprüfungen.

Die großen Kampagnen (Millionen Fälle, hypothesis, Subprozesse) liegen nicht im Repository.
"""
import http.cookiejar
import io
import json
import logging
import random
import re
import socket
import struct
import sys
import threading
import time
import urllib.parse
import urllib.request
import zlib
from email.message import Message

import pytest

from conftest import close_window

B64U = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
SAPISID = "CEUsnkxekIt4N_aQ/cuaGmxOSFUC_uU5sD"        # Form eines echten SAPISID-Werts (16 + "/" + 17)
SURROGATE = "\ud83d"                                  # halbes Emoji, wie es abgeschnittene Titel enthalten
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="nutzt ein AF_UNIX-Socketpaar")


def bug(reason):
    """Markiert einen noch offenen Befund: die Suite bleibt grün und meldet sich, sobald er behoben ist."""
    return pytest.mark.xfail(strict=True, reason=reason)


def rs(rng, alphabet, n):
    return "".join(rng.choice(alphabet) for _ in range(n))


# =============================================================================
# Teil A - Schwärzung: Lecks
# =============================================================================
UNKEYED_CARRIERS = [
    "Cookie(version=0, name='SAPISID', value='{s}', port=None, domain='.youtube.com')",      # repr(http.cookiejar.Cookie)
    ".youtube.com\tTRUE\t/\tTRUE\t1790000000\tSAPISID\t{s}",                                   # Zeile aus cookies.txt
    "row=('.youtube.com', 'SAPISID', '{s}', '/', 13350000000000000)",                         # Zeile der Cookie-Datenbank
    "KeyError: '{s}'",
    "<SAPISID>{s}</SAPISID>",
    "SAPISID\uff1a{s}",                                                                        # vollbreiter Doppelpunkt
    "SAPISID => {s}",
]


@pytest.mark.parametrize("carrier", UNKEYED_CARRIERS)
def test_redact_sapisid_without_key_value_syntax(yp, carrier):
    assert SAPISID not in yp.redact_log_text(carrier.format(s=SAPISID))


def test_redact_secret_in_json_inside_json(yp):
    text = json.dumps({"body": json.dumps({"SAPISID": SAPISID, "x": 1}), "status": 400})
    assert SAPISID not in yp.redact_log_text(text)


def test_redact_percent_encoded_pair(yp):
    out = yp.redact_log_text("body: " + urllib.parse.quote(f"SAPISID={SAPISID}", safe=""))
    assert SAPISID not in urllib.parse.unquote(out)


@pytest.mark.parametrize("text, tail", [
    (f"SAPISID={SAPISID[:17]}\n{SAPISID[17:]}", SAPISID[17:]),
    ("access_token=oV8MYLqYcqfam\nBWtCPsuh3Uh952cpc", "BWtCPsuh3Uh952cpc"),
    ("Authorization: Basic dXNlcjpodW50ZXIy\n c2VjcmV0cGFzcw==", "c2VjcmV0cGFzcw"),
])
def test_redact_secret_wrapped_over_two_lines(yp, text, tail):
    assert tail not in yp.redact_log_text(text)


def test_redact_base64url_token_tail_without_digit(yp):
    token = "AOq0QJ8wRgIh6Qb3vMKRtGWpysxivRxm2BIDgWuMSZI5s8H_w-jHhrTAiEAnHUZMd_FkbZTgspGqukUXaXhLXPvTtO_kVuWGBZMAal"
    out = yp.redact_log_text(f"sig \u2192 {token}")
    assert "jHhrTAiEAnHUZMd_FkbZTgspGqukUXaXhLXPvTtO" not in out


@pytest.mark.parametrize("text", ["argv: --password hunter2Secret! --debug", "['--username', 'me', '--password', 'hunter2Secret!']"])
def test_redact_password_command_line(yp, text):
    assert "hunter2Secret!" not in yp.redact_log_text(text)


@pytest.mark.parametrize("esc", ["\x1b(B", "\x1b[?25h", "\x1b]0;t\x07", "\x9b1m", "\x1b[38:5:1m"])
def test_redact_survives_non_sgr_escape_sequences(yp, esc):
    out = yp.redact_log_text(f"SAPIS{esc}ID={SAPISID}")
    assert SAPISID not in out and "\x1b" not in out and "\x9b" not in out


def test_filter_output_has_no_control_characters(yp):
    record = logging.LogRecord("t", logging.WARNING, __file__, 1, "Fehler: %s", ("a\x1b]0;titel\x07b\x00c\x85d\u2028e\x0bf",), None)
    yp.RedactingFilter().filter(record)
    assert not re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u2028\u2029]", record.getMessage())


def test_redact_adjacent_email_addresses(yp):
    assert "x@y.de" not in yp.redact_log_text("von x@y.de_x@y.de")


def test_redaction_is_idempotent_after_escape_character(yp):
    once = yp.redact_log_text("\x1b" + "aB3" * 9)
    assert yp.redact_log_text(once) == once


def test_redact_cookie_run_regex_is_linear(yp):
    def best(n):
        text = "a=" * (n // 2)
        times = []
        for _ in range(5):
            start = time.perf_counter()
            yp.redact_log_text(text)
            times.append(time.perf_counter() - start)
        return min(times)

    # 4x so viel Text: linear ~4x, quadratisch ~16x (gemessen: 14-16x; 20000 Zeichen brauchen ~0,6 s)
    assert best(8000) / max(best(2000), 1e-6) < 8


def test_filter_never_raises_for_unprintable_message(yp):
    class Unprintable:
        def __str__(self):
            raise RuntimeError("kein Text")

    record = logging.LogRecord("t", logging.WARNING, __file__, 1, Unprintable(), None, None)
    assert yp.RedactingFilter().filter(record) is True


# =============================================================================
# Teil A - übrige Befunde
# =============================================================================
@pytest.mark.parametrize("url", [
    "https://evil.example%2Fi.ytimg.com/",
    "https://evil.example%40i.ytimg.com/",
    "https://evil.example%23.i.ytimg.com/",
    "https://evil.example%3A443%20.i.ytimg.com:443/",
])
def test_image_url_with_percent_encoded_host_is_rejected(yp, url):
    # Tatsächliches Verbindungsziel laut urllib: "evil.example/i.ytimg.com" usw. (über einen
    # HTTP-Proxy geht genau das als "CONNECT evil.example/i.ytimg.com:443" hinaus).
    assert urllib.request.Request(url).host != urllib.parse.urlsplit(url).hostname
    assert yp._normalize_image_url(url) == ""


def test_cache_file_stem_accepts_lone_surrogate(yp):
    assert re.fullmatch(r"[A-Za-z0-9_-]+", yp._cache_file_stem("abc" + SURROGATE))


def test_favorites_with_lone_surrogate_survive_load_save_load(yp, tmp_path):
    path = tmp_path / "favorites.json"
    path.write_text('[{"id": "dQw4w9WgXcQ", "title": "Lied \\ud83d"}]', encoding="utf-8")
    tracks = yp.YPlayerWindow._sanitize_tracks(yp.load_json(path, []))
    assert len(tracks) == 1
    assert yp.save_json(path, tracks) is True
    assert yp.YPlayerWindow._sanitize_tracks(yp.load_json(path, [])) == tracks


def test_discord_activity_with_lone_surrogate_id(yp):
    activity = yp.build_discord_activity({"id": SURROGATE, "title": "x"}, True)
    json.dumps(activity).encode("utf-8")


def test_discord_id_zero_is_handled_consistently(yp):
    assert yp.is_valid_discord_id(0) == (yp.discord_avatar_cache_path(0) is not None)


@pytest.mark.parametrize("value", [1, b"youtube.com", ["youtube.com"]])
def test_is_youtube_domain_rejects_non_strings(yp, value):
    assert yp._is_youtube_domain(value) is False


def test_expand_profile_path_with_lone_surrogate(yp):
    profile = yp.sanitize_google_browser_profile("~" + SURROGATE + "/profil")
    assert isinstance(yp._expand_profile_path(profile), str)


def _ipc_pair(yp, timeout=0.5):
    ours, peer = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    return yp.DiscordIPCConnection.from_socket(ours, timeout=timeout), peer


def _frame(opcode, payload):
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode("utf-8")
    return struct.pack("<II", opcode, len(data)) + data


@posix_only
def test_ipc_deeply_nested_json_is_a_protocol_error(yp):
    conn, peer = _ipc_pair(yp)
    try:
        peer.sendall(_frame(1, b"[" * 100_000))
        with pytest.raises(yp.DiscordIPCError):
            conn.recv_frame()
    finally:
        conn.close()
        peer.close()


@posix_only
def test_ipc_broken_pipe_is_reported_as_ipc_error(yp):
    conn, peer = _ipc_pair(yp)
    peer.close()
    try:
        with pytest.raises(yp.DiscordIPCError):
            conn.send_frame(1, {"cmd": "SET_ACTIVITY"})
    finally:
        conn.close()


def test_populate_list_with_unhashable_id(yp, qapp):
    win = yp.YPlayerWindow()
    try:
        win.populate_list(win.list_search, [{"id": {"a": 1}, "title": "x"}, {"id": ["y"]}])
        assert win.list_search.count() == 2
    finally:
        close_window(win)


# =============================================================================
# Teil A - tief verschachteltes und übergroßes JSON (Befunde 1 und 12)
# =============================================================================
DEEP_JSON = [b"[" * 100_000, b'{"a":' * 50_000, b"[" * 4100 + b"]" * 4100, b"[" * 33 + b"]" * 33,
             b'[{"a":' * 17 + b"1" + b"}]" * 17]


def _in_small_thread(function, stack_kb=256):
    """Führt `function` in einem Thread mit kleinem Stack aus (QThread unter macOS: 512 kB)."""
    result = []
    previous = threading.stack_size(stack_kb * 1024)
    try:
        thread = threading.Thread(target=lambda: result.append(function()))
        thread.start()
        thread.join(30)
    finally:
        threading.stack_size(previous)
    assert result, "Thread hat kein Ergebnis geliefert"
    return result[0]


def test_deep_json_is_rejected_before_the_parser_sees_it(yp, monkeypatch):
    """CPython 3.12/3.13 stürzen bei '[' * 4100 in einem 512-kB-Thread ab (Exit 139) - der Parser darf nie anlaufen."""
    def outcomes():
        seen = []
        for raw in DEEP_JSON:
            for data in (raw, raw.decode("ascii")):
                try:
                    yp._json_loads(data)
                    seen.append("ok")
                except ValueError as e:
                    seen.append(type(e).__name__ + ": " + str(e))
        return seen

    parsed = []
    real_loads = json.loads
    monkeypatch.setattr(yp.json, "loads", lambda text: parsed.append(len(text)) or real_loads(text))
    for stack_kb in (256, 512, 1024):
        seen = _in_small_thread(outcomes, stack_kb)
        assert len(seen) == 2 * len(DEEP_JSON) and all("verschachtelt" in item for item in seen), seen
    assert parsed == []
    # Genau an der Grenze, Klammern in Zeichenketten, maskierte Anführungszeichen: zulässig
    nested = "[" * yp.JSON_MAX_DEPTH + "]" * yp.JSON_MAX_DEPTH
    assert yp._json_loads(nested) == real_loads(nested)
    titles = [{"title": "Lied [Live {" * 20, "x": '\\"[[[' * 50}] * 500
    assert yp._json_loads(json.dumps(titles).encode("utf-8")) == titles
    assert yp._json_structure_problem(b'"' + b'\\"[,' * 200_000) is None         # ohne Ende: Sache des Parsers
    # RecursionError des Parsers selbst (falls die Prüfung je umgangen würde) wird zum ValueError
    monkeypatch.setattr(yp.json, "loads", lambda text: (_ for _ in ()).throw(RecursionError("tief")))
    with pytest.raises(ValueError):
        yp._json_loads("[1]")


def test_json_prescan_is_linear_and_bounds_the_number_of_entries(yp):
    megabytes = 8 * 1024 * 1024
    hostile = [b"[" * megabytes, b"[]," * (megabytes // 3), b'"' + b'\\"' * (megabytes // 2), b'"' * megabytes, b"\\" * megabytes,
               b"[" + b'{"a":1},' * (megabytes // 8), b"[" + b'"",' * (megabytes // 3), b"[" * 40 + b'"[",' * 30_000]
    for raw in hostile:
        start = time.perf_counter()
        problem = yp._json_structure_problem(raw)
        assert time.perf_counter() - start < 1.0, raw[:12]
        assert problem is None or any(word in problem for word in ("Einträge", "Zeichenketten", "verschachtelt"))
    # 8 MB aus kleinen Einträgen würden zu Hunderten MB an Objekten: abgelehnt, bevor sie entstehen
    assert "Einträge" in yp._json_structure_problem(b"[" + b"{}," * 1_000_000 + b"{}]")
    assert "Zeichenketten" in yp._json_structure_problem(b"[" * 40 + b'""' * 500_000)
    favorites = [{"id": "dQw4w9WgXcQ", "title": '[, "' * 75, "uploader": "u" * 300, "duration": "3:45",
                  "thumbnail": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"}] * yp.FAVORITES_MAX
    assert yp._json_structure_problem(json.dumps(favorites, indent=2).encode("utf-8")) is None


@pytest.mark.parametrize("raw", DEEP_JSON + [b"[" + b"0," * 200_000 + b"0]"])
def test_json_files_and_session_reject_deep_or_huge_documents(yp, tmp_path, capsys, raw):
    path = tmp_path / "favorites.json"
    path.write_bytes(raw)
    assert _in_small_thread(lambda: yp.load_json(path, [])) == []
    assert not path.exists() and (tmp_path / "favorites.json.corrupt").read_bytes() == raw
    assert _in_small_thread(lambda: yp._decode_session(raw.decode("ascii"))) is None
    capsys.readouterr()


def test_json_file_with_utf8_bom_is_accepted(yp, tmp_path):
    path = tmp_path / "settings.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps({"discord_rpc": True, "titel": "Käse"}).encode("utf-8"))
    assert yp.load_json(path, {}) == {"discord_rpc": True, "titel": "Käse"}
    assert path.exists() and not (tmp_path / "settings.json.corrupt").exists()
    assert yp._decode_session('\ufeff{"cookie": "a=b"}') == yp._decode_session('{"cookie": "a=b"}')


def test_save_json_keeps_the_file_when_one_string_has_a_lone_surrogate(yp, tmp_path):
    path = tmp_path / "data.json"
    data = {"titel": "Lied " + SURROGATE, "pfad": "/home/x/\udcff.default", "ok": "Käse \U0001f600"}
    assert yp.save_json(path, data) is True
    path.read_bytes().decode("utf-8")                               # gültiges UTF-8 auf der Platte
    assert yp.load_json(path, {}) == data
    assert yp.save_json(path, {"ok": "Käse"}) and "Käse" in path.read_text(encoding="utf-8")      # sonst unverändert lesbar


def test_worker_threads_get_a_larger_stack(yp, qapp):
    assert yp.WORKER_STACK_BYTES >= 4 * 1024 * 1024
    for worker in (yp.DiscordLoginWorker(), yp.DiscordRPCWorker()):
        assert worker.stackSize() == yp.WORKER_STACK_BYTES
    ran = []

    class Probe(yp._WorkerThread):
        def run(self):
            ran.append(threading.current_thread().name)

    probe = Probe()
    probe.start()
    assert probe.wait(5000) and ran and probe.stackSize() == yp.WORKER_STACK_BYTES
    pool = yp.QThreadPool()
    yp._use_worker_stack(pool)
    assert pool.stackSize() == yp.WORKER_STACK_BYTES


# =============================================================================
# Teil A - weitere Eingänge für einzelne Surrogate und fremde Typen
# =============================================================================
def test_lone_surrogates_at_every_text_entry_point(yp, tmp_path, monkeypatch):
    text = "a" + SURROGATE + "b\udfff"
    track = yp.normalize_track({"id": "dQw4w9WgXcQ", "title": text, "uploader": text, "thumbnail": text})
    json.dumps(track, ensure_ascii=False).encode("utf-8")
    for function in (yp.clean_text, yp.dialog_text, yp._short_error, yp._text, yp._discord_clean_text, yp.redact_log_text,
                     yp.sanitize_google_browser_profile, yp.sanitize_google_browser, yp.log_id, yp._cache_file_stem):
        result = function(text)
        assert isinstance(result, str)
    assert yp._cache_file_stem("a/b") == "a_b_" + __import__("uuid").uuid5(__import__("uuid").NAMESPACE_URL, "a/b").hex   # unverändert
    assert yp._cache_file_stem(text) != yp._cache_file_stem("a" + SURROGATE + "b\udffe")
    assert yp.thumb_cache_path("track", text, "https://i.ytimg.com/vi/x/hq.jpg").parent == yp.CACHE_THUMBS
    assert yp.discord_avatar_cache_path(text) is None and yp.get_cached_audio_path(text) is None
    assert yp._normalize_image_url("https://i.ytimg.com/" + text) in ("", "https://i.ytimg.com/" + text)
    assert yp._extract_youtube_video_id("https://youtu.be/" + text) is None
    yp.log_exc(ValueError(text), hide=(text,)).encode("utf-8")
    user = yp.sanitize_discord_user({"id": "1", "username": text, "global_name": text})
    monkeypatch.setattr(yp, "DISCORD_SESSION_FILE", tmp_path / "discord_session.json")
    assert yp.save_discord_session(user) and yp.load_discord_session() == user
    for profile in ("~" + SURROGATE, "~" + SURROGATE + "/x", "~\x00", "$" + SURROGATE, "%" + SURROGATE + "%"):
        assert isinstance(yp._expand_profile_path(profile), str)
        assert isinstance(yp._is_profile_path(profile), bool)
    activity = yp.build_discord_activity({"id": text, "title": text, "uploader": text, "thumbnail": text}, False)
    json.dumps(activity).encode("utf-8")


@posix_only
def test_ipc_os_errors_never_escape_unwrapped(yp):
    for action in ("recv_frame", "read_response", "drain", "send_frame", "handshake"):
        conn, peer = _ipc_pair(yp)
        peer.close()
        conn.sock.close()                                           # EBADF bei jedem weiteren Zugriff
        try:
            with pytest.raises(yp.DiscordIPCError):
                if action == "send_frame":
                    conn.send_frame(1, {"cmd": "x"})
                elif action == "handshake":
                    conn.handshake("123")
                else:
                    getattr(conn, action)()
        finally:
            conn.close()
    conn, peer = _ipc_pair(yp)
    try:
        with pytest.raises(yp.DiscordIPCError):
            conn.send_frame(1, {"kaputt": {1, 2}})                  # nicht als JSON darstellbar
    finally:
        conn.close()
        peer.close()


def test_populate_list_with_tracks_that_are_not_a_list(yp, qapp):
    win = yp.YPlayerWindow()
    try:
        for tracks in (5, True, "abc", {"id": "x"}, None, b"x"):
            win.populate_list(win.list_search, tracks)
            assert win.list_search.count() == 0
        win.favorites = [{"id": ["x"]}, {"id": "dQw4w9WgXcQ"}, "kaputt"]
        win.populate_list(win.list_search, ({"id": "dQw4w9WgXcQ", "title": "a"}, {"id": 5}))
        assert win.list_search.count() == 2
    finally:
        close_window(win)


def test_accepted_image_url_is_rebuilt_from_checked_parts(yp):
    assert yp._normalize_image_url("HTTPS://I.YTIMG.COM:443/vi/x/hq.jpg?a=b#frag") == "https://i.ytimg.com:443/vi/x/hq.jpg?a=b"
    assert yp._normalize_image_url("//i.ytimg.com/vi/x/hq.jpg") == "https://i.ytimg.com/vi/x/hq.jpg"
    for host in ("i.ytimg.com.", ".i.ytimg.com", "i..ytimg.com", "-i.ytimg.com", "i-.ytimg.com", "i_x.ytimg.com", "a" * 64 + ".ytimg.com",
                 "i.ytimg.com%2e", "%69.ytimg.com", "i.ytimg.com%00", "xn--%2f.ytimg.com", "i.ytimg.com%2F.evil.example"):
        assert yp._normalize_image_url(f"https://{host}/x.jpg") == "", host
    for value in (None, 5, b"i.ytimg.com", "", "I.YTIMG.COM", "i.ytimg.com:443", "a" * 254):
        assert yp._is_plain_hostname(value) is False
    assert yp._is_plain_hostname("i9.ytimg.com") and yp._is_plain_hostname("xn--mnchen-3ya.de")


# =============================================================================
# Teil B - Schwärzung (fester Seed)
# =============================================================================
def _secrets(rng):
    return {
        "SAPISID": rs(rng, B64U, 16) + "/" + rs(rng, B64U, 17),
        "__Secure-3PSID": "g.a000" + rs(rng, B64U, 140),
        "HSID": "A" + rs(rng, B64U, 16),
        "SIDCC": "AKEyXz" + rs(rng, B64U, 70),
        "LOGIN_INFO": "AFmmF2swRQIh" + rs(rng, B64U, 60) + ":QUQ3Mj" + rs(rng, B64U, 120),
        "access_token": "ya29.a0A" + rs(rng, B64U, 120),
        "token": f"{rs(rng, B64U, 26)}.{rs(rng, B64U, 6)}.{rs(rng, B64U, 38)}",
        "password": rs(rng, B64U, 8) + "9!",
    }


def _keyed_carriers(rng, name, secret):
    others = [f"PREF={rs(rng, B64U, 8)}", f"YSC={rs(rng, B64U, 11)}"]
    cookie = "; ".join(others[:1] + [f"{name}={secret}"] + others[1:])
    quoted = urllib.parse.quote(secret, safe="")
    return [
        f"Cookie: {cookie}",
        f"cookie:{cookie}",
        f"COOKIE = '{cookie}' rest",
        f"Set-Cookie: {name}={secret}; Domain=.youtube.com; Path=/; Secure",
        f"headers={ {'user-agent': 'x', 'cookie': cookie}!r}",
        json.dumps({"accept": "*/*", "Cookie": cookie}, indent=2),
        json.dumps({"request": json.dumps({"headers": {"Cookie": cookie}})}),
        json.dumps({"a": 1, name: secret}),
        repr([("User-Agent", "x"), ("Cookie", cookie)]),
        "send: " + repr(f"POST / HTTP/1.1\r\nHost: music.youtube.com\r\nCookie: {cookie}\r\n\r\n".encode()),
        f"GET https://music.youtube.com/youtubei/v1/browse?{name}={quoted}&alt=json failed",
        f"redirect to https://example.org/cb#{name}={quoted}&token_type=Bearer",
        f"proxy http://user:{quoted}@proxy.example.org:8080/ unreachable",
        f"Authorization: Bearer {secret}",
        f"Proxy-Authorization: Basic {secret}",
        f"sending SAPISIDHASH {secret} to server",
        f"\x1b[0;31mERROR:\x1b[0m {name}=\x1b[1m{secret}\x1b[0m rejected",
        f"{name}:\n    {secret}\nnext: 1",
        f"<Cookie {name}={secret} for .youtube.com/>",
        "x" * 19_950 + f" {name}={secret}",                         # über die Kürzungsgrenze hinweg
        f"Traceback (most recent call last):\n  File \"a.py\", line 1, in f\n    {name.lower().replace('-', '_')} = {secret!r}\nRuntimeError",
    ]


def _leaks(secret, out):
    half = max(12, (len(secret) + 1) // 2)
    views = [out, urllib.parse.unquote(out)]
    return any(secret[i:i + half] in view for view in views for i in range(0, len(secret) - half + 1))


def test_redaction_removes_secrets_from_keyed_carriers(yp):
    rng = random.Random(20261231)
    cases = 0
    for _ in range(2):
        for name, secret in _secrets(rng).items():
            for text in _keyed_carriers(rng, name, secret):
                cases += 1
                out = yp.redact_log_text(text)
                assert not _leaks(secret, out), (text[:200], out[:200])
                if len(text) <= yp.LOG_TEXT_MAX_LEN and len(out) <= yp.LOG_TEXT_MAX_LEN:
                    assert yp.redact_log_text(out) == out
                assert not _leaks(secret, yp.log_exc(RuntimeError(text)))
    assert cases > 300


def test_redacting_filter_covers_message_arguments_and_traceback(yp):
    rng = random.Random(7)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    logger = logging.getLogger("yplayer.fuzz.regression")
    logger.propagate = False
    logger.setLevel(logging.DEBUG)
    logger.addHandler(handler)
    logger.addFilter(yp.RedactingFilter())
    try:
        planted = []
        for name, secret in _secrets(rng).items():
            planted.append(secret)
            logger.warning("Fehler: %s", f"Cookie: {name}={secret}; PREF=1")
            logger.warning(f"{name}={secret} %d%%", 5)
            try:
                raise ValueError(f"bad header Cookie: {name}={secret}")
            except ValueError:
                logger.exception("fehlgeschlagen")
    finally:
        logger.removeHandler(handler)
    text = stream.getvalue()
    assert text.count("\n") >= 3 * len(planted)
    for secret in planted:
        assert not _leaks(secret, text)


VIDEO_ID_LINES = [
    "Wiedergabe gestartet: id={v}",
    "Wiedergabe fehlgeschlagen: id={v}: Datei nicht gefunden",
    "ERROR: [youtube] {v}: Video unavailable",
    "[download] Destination: /tmp/cache/audio/{v}.webm",
    "https://www.youtube.com/watch?v={v}&list=PLabcdefghijklmnop&index=3",
    "https://music.youtube.com/watch?list=PLabcdefghijklmnop&v={v}",
    "https://youtu.be/{v}?t=42",
    "https://www.youtube.com/shorts/{v}",
    "https://i.ytimg.com/vi/{v}/hqdefault.jpg?sqp=-oaymwEcCNACELwBSFXyq4qpAw4IARUAAIhCGAFwAcABBg==&rs=AOn4CLDabc",
    "HTTP Error 403 für https://www.youtube.com:443/watch?v={v}#t=1",
    "(siehe https://www.youtube.com/watch?feature=share&v={v}).",
]


def test_video_ids_survive_redaction(yp):
    rng = random.Random(11)
    for _ in range(40):
        video_id = rs(rng, B64U, 11)
        assert yp.log_id(video_id) == video_id
        for line in VIDEO_ID_LINES:
            assert video_id in yp.redact_log_text(line.format(v=video_id)), line
    for bad in ("", "abc", "dQw4w9WgXcQ\n", "dQw4w9WgXc/", None, 5, "../../etc/pw", "a" * 12):
        assert yp.log_id(bad) == "<ungültige ID>"


REDACT_ATOMS = ["cookie", "Cookie: ", "authorization", "Bearer ", "sid", "SID=", "token", "__Secure-", "=", ":", ";", "; ", "'", '"', "\\", "\n",
                "\r\n", " ", "://", "https://", "?", "&", "#", "@", "/", ".", "-", "_", "%3D", "\x1b[0m", "[geschwärzt]", "geschwärzt]",
                "[E-Mail]", "…", "~", "v=", "youtube.com", "a", "Z", "0", "é", "\u202e", "\ud800", "\x00", "\U0001f600", "İ", "ſ", "[", "]",
                "{", "}", "(", ")", "<", ">", ",", "0123456789abcdef" * 2, "aB3" * 9, "x@y.de", "==", "g.a000"]


def test_redaction_never_raises_and_is_idempotent_on_token_soup(yp):
    rng = random.Random(3)
    for _ in range(1500):
        text = "".join(rng.choice(REDACT_ATOMS) for _ in range(rng.randint(1, 14)))
        out = yp.redact_log_text(text)
        assert isinstance(out, str)
        assert yp.redact_log_text(out) == out, text
        line = yp.log_exc(KeyError(text), hide=(text[:3],))
        assert "\n" not in line and "\r" not in line and len(line) <= yp.LOG_EXC_MAX_LEN + 20


def test_redaction_time_is_bounded_for_megabyte_inputs(yp):
    for text in ("x" * 1_000_000, "Cookie: " + "a=1; " * 200_000, "https://a.example/?" + "k=v&" * 250_000, "\x1b[31m" * 200_000,
                 "aB3" * 333_333, '"' * 1_000_000, "sid=" + "A1b" * 300_000):
        start = time.perf_counter()
        out = yp.redact_log_text(text)
        assert time.perf_counter() - start < 1.0
        assert len(out) < 8 * yp.LOG_TEXT_MAX_LEN


# =============================================================================
# Teil B - URLs
# =============================================================================
URL_HOSTS = ["i.ytimg.com", "ytimg.com", "yt3.ggpht.com", "lh3.googleusercontent.com", "www.youtube.com", "www.gstatic.com", "evil.example",
             "127.0.0.1", "localhost", "[::1]", "169.254.169.254", "ytimg.com.evil.example", "notytimg.com", "ytimg.com.", "YTIMG.COM",
             "\uff59\uff54\uff49\uff4d\uff47.com", "cdn.discordapp.com"]
URL_SEPS = ["", ".", "@", ":", "/", "\\", "#", "?", ";", "&", "\t", "\n", " ", "\x00", "..", "[", "]", "\u3002", "\uff0f", "\uff20", "\u00ad",
            ":443", ":80", ":443@", ":0443", ":"]
URL_SCHEMES = ["https://", "https://", "http://", "HTTPS://", "https:/", "https:", "//", "", "ftp://", "file://", "data:", "javascript:",
               "https:\\\\", " https://", "h\tttps://", "blob:https://"]
URL_PATHS = ["", "/", "/vi/abc/hq.jpg", "?q=@evil.example", "/@evil.example", "//evil.example/", "#@evil.example/", "/a b", "/\x00", ":8443/"]


def _hostile_url(rng):
    parts = [rng.choice(URL_HOSTS) for _ in range(rng.randint(1, 3))]
    host = "".join(part + rng.choice(URL_SEPS) for part in parts[:-1]) + parts[-1]
    return rng.choice(URL_SCHEMES) + host + rng.choice(["", "", ":443", ":80", ":8443", ":abc", ":-1"]) + rng.choice(URL_PATHS)


def _is_listed(host, suffixes):
    return any(host == suffix or host.endswith("." + suffix) for suffix in suffixes)


class _RecordingOpener:
    def __init__(self):
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)


def _follow_redirect(yp, location):
    handler = yp._ImageRedirectHandler()
    handler.parent = _RecordingOpener()
    request = urllib.request.Request("https://i.ytimg.com/vi/x/hq.jpg")
    request.timeout = 1
    headers = Message()
    try:
        headers["Location"] = location
        handler.http_error_302(request, io.BytesIO(b""), 302, "Found", headers)
    except Exception:
        return None
    return handler.parent.requests[0] if handler.parent.requests else None


def test_accepted_image_urls_and_redirects_stay_on_the_allowlist(yp):
    rng = random.Random(5)
    accepted = followed = 0
    for _ in range(4000):
        url = _hostile_url(rng)
        result = yp._normalize_image_url(url)
        if result:
            accepted += 1
            parts = urllib.parse.urlsplit(result)
            assert parts.scheme.lower() == "https" and parts.port in (None, 443) and "@" not in parts.netloc, url
            assert _is_listed((parts.hostname or "").lower(), yp.IMAGE_HOST_SUFFIXES), url
            # Ohne %-Folgen im Host verbindet sich urllib genau mit dem geprüften Namen
            assert urllib.request.Request(result).host.lower().rsplit(":", 1)[0] == parts.hostname
            assert not _is_listed(parts.hostname, yp.DISCORD_AVATAR_HOSTS)
        redirected = _follow_redirect(yp, url)
        if redirected is not None:
            followed += 1
            assert redirected.type == "https", url
            assert _is_listed(urllib.parse.urlsplit(redirected.full_url).hostname or "", yp.IMAGE_HOST_SUFFIXES), url
        video_id = yp._extract_youtube_video_id(url)
        assert video_id is None or re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id)
        assert isinstance(yp._is_discord_image_url(url), bool)
    assert accepted > 50 and followed > 50
    for value in (None, 5, b"https://i.ytimg.com/", ["https://i.ytimg.com/"], ""):
        assert yp._normalize_image_url(value) == "" and yp._is_allowed_image_host(value) is False
        assert yp._extract_youtube_video_id(value) is None and yp._is_discord_image_url(value) is False


@pytest.mark.parametrize("query, expected", [
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=1", "dQw4w9WgXcQ"),
    ("youtu.be/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://youtube.com@evil.example/watch?v=dQw4w9WgXcQ", None),
    ("https://evil.example/watch?v=dQw4w9WgXcQ#youtube.com", None),
    ("https://youtube.com.evil.example/watch?v=dQw4w9WgXcQ", None),
    ("https://youtu.be\\@evil.example/dQw4w9WgXcQ", None),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ%00", None),
    ("https://youtu.be/dQw4w9WgXcQ/../../x", "dQw4w9WgXcQ"),
    ("https://www.youtube.com/watch?v=../../../etc", None),
    ("file:///etc/passwd?v=dQw4w9WgXcQ", None),
])
def test_video_id_extraction_from_pasted_text(yp, query, expected):
    assert yp._extract_youtube_video_id(query) == expected


# =============================================================================
# Teil B - Pfade
# =============================================================================
PATH_ATOMS = ["/", "\\", "..", "../", "..\\", ".", "~", ":", "\x00", "%2e%2e%2f", "CON", "NUL", "aux.jpg", "COM1", " ", "\n", "\u202e", "é",
              "\U0001f600", "a", "dQw4w9WgXcQ", "google_avatar_", "x" * 150, "*", "?", "[", "]", "$HOME", "%APPDATA%", "0", "123456789012345678"]


def test_untrusted_ids_never_leave_the_cache_directories(yp):
    rng = random.Random(9)
    thumbs, audio = yp.CACHE_THUMBS.resolve(), yp.CACHE_AUDIO.resolve()
    stems = {}
    for _ in range(1500):
        raw = "".join(rng.choice(PATH_ATOMS) for _ in range(rng.randint(0, 6)))
        stem = yp._cache_file_stem(raw)
        assert re.fullmatch(r"[A-Za-z0-9_-]*", stem) and len(stem) <= 120
        assert stems.setdefault(stem, raw) == raw                       # keine zwei IDs teilen sich eine Datei
        for name in (f"{stem}.jpg", f"google_avatar_{stem}.png"):
            assert (yp.CACHE_THUMBS / name).resolve().parent == thumbs
        avatar = yp.discord_avatar_cache_path(raw)
        assert avatar is None or (avatar.resolve().parent == thumbs and re.fullmatch(r"discord_avatar_[0-9]{1,20}\.png", avatar.name))
        if yp.is_valid_track_id(raw):
            assert re.fullmatch(r"[A-Za-z0-9_-]{11}", raw)
            assert (yp.CACHE_AUDIO / f"{raw}.webm").resolve().parent == audio
        cached = yp.get_cached_audio_path(raw)
        assert cached is None or raw == "dQw4w9WgXcQ"
        yp._remove_partial_audio(raw)
        for candidate in (raw, str(yp.CACHE_THUMBS / raw), str(yp.CACHE_THUMBS / ("google_avatar_" + raw.replace("\x00", "")))):
            safe = yp._safe_google_avatar_path(candidate)
            assert safe is None or (safe.resolve().parent == thumbs and safe.name.startswith("google_avatar_"))
    for value in (None, 1.5, True, ["1"], "１２３", "٣", "1" * 21, "-1", " 1", "1\n", "", "1/../2"):
        assert yp.discord_avatar_cache_path(value) is None and not yp.is_valid_track_id(value)
        assert not yp.is_valid_discord_id(value)


# =============================================================================
# Teil B - JSON-Dateien und Bereinigung
# =============================================================================
JSON_STRINGS = ["", " ", "a", "dQw4w9WgXcQ", "../../etc/passwd", "a\x00b", "\x1b[31mrot\x1b[0m", "<b>fett</b>", "<img src=x onerror=alert(1)>",
                "\u202eRTL\u202c", "\U0001f600" * 70, "é" * 200, "zeile\nzwei", "%s %d {0}", "https://i.ytimg.com/vi/x/hq.jpg",
                "http://127.0.0.1:8080/x", "file:///etc/passwd", "true", "0", "1e999", "3:45", "123456789012345678", "0" * 21, "auto", "firefox",
                "Firefox ", "/home/x/.mozilla/firefox/abc.default", "a" * 5000, "0123456789abcdef0123456789abcdef", "READY"]
JSON_NUMBERS = [0, 1, -1, 2 ** 63, -2 ** 63, 10 ** 30, 0.5, 1e308, float("nan"), float("inf"), float("-inf"), 3599, 3600, 10 ** 11, 125.7]
JSON_KEYS = ["id", "title", "uploader", "duration", "duration_sec", "thumbnail", "thumbnails", "videoId", "artists", "name", "url", "username",
             "global_name", "avatar", "avatar_path", "logged_in_at", "discord_rpc", "google_auto_login", "google_browser", "google_browser_last",
             "google_browser_profile", "cookie", "tracks", "playlistId", "count", "is_live", "live_status", "evt", "data", "user", "message", ""]


def _hostile_value(rng, depth=0):
    choice = rng.random()
    if choice < 0.3:
        return rng.choice(JSON_STRINGS)
    if choice < 0.42:
        return rng.choice(JSON_NUMBERS)
    if choice < 0.5:
        return rng.choice([True, False, None])
    if depth > 3:
        return None
    if choice < 0.78:
        return {rng.choice(JSON_KEYS): _hostile_value(rng, depth + 1) for _ in range(rng.choice([0, 1, 2, 4, 8]))}
    return [_hostile_value(rng, depth + 1) for _ in range(rng.choice([0, 1, 2, 5]))]


def _hostile_tracks(rng):
    tracks = []
    for _ in range(rng.choice([0, 1, 2, 6])):
        track = {key: _hostile_value(rng, 2) for key in ("id", "title", "uploader", "duration", "thumbnail") if rng.random() < 0.85}
        if rng.random() < 0.6:
            track["id"] = rng.choice(["dQw4w9WgXcQ", "aaaaaaaaaaa", "-_-_-_-_-_-", "../x", "CON"])
        tracks.append(track if rng.random() < 0.9 else _hostile_value(rng, 2))
    return tracks + tracks[:1]


def _same(left, right):
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)     # NaN == NaN


def _check_tracks(tracks):
    assert isinstance(tracks, list)
    for track in tracks:
        assert isinstance(track, dict) and isinstance(track["id"], str) and track["id"].strip()
        assert all(isinstance(track[key], str) and track[key] for key in ("title", "uploader", "duration"))
        assert isinstance(track["thumbnail"], str)


def _check_discord_user(yp, user):
    if user is None:
        return
    assert set(user) <= {"id", "username", "global_name", "avatar", "logged_in_at"}
    assert re.fullmatch(r"[0-9]{1,20}", user["id"]) and user["username"].strip() and yp._utf16_len(user["username"]) <= 64
    assert user.get("global_name") is None or (user["global_name"] and yp._utf16_len(user["global_name"]) <= 64)
    assert user.get("avatar") is None or re.fullmatch(r"[A-Za-z0-9_]{1,64}", user["avatar"])


def test_sanitizers_hold_their_type_invariants(yp):
    rng = random.Random(13)
    window = yp.YPlayerWindow
    for _ in range(1200):
        value = _hostile_tracks(rng) if rng.random() < 0.5 else _hostile_value(rng)
        for dedupe in (True, False):
            tracks = window._sanitize_tracks(value, dedupe=dedupe)
            _check_tracks(tracks)
            assert _same(window._sanitize_tracks(tracks, dedupe=dedupe), tracks)
        settings = window._sanitize_settings(value)
        assert isinstance(settings["discord_rpc"], bool) and isinstance(settings["google_auto_login"], bool)
        assert settings.get("google_browser", "auto") in set(yp.GOOGLE_BROWSERS) | {"auto"}
        profile = settings.get("google_browser_profile", "")
        assert isinstance(profile, str) and len(profile) <= yp.GOOGLE_BROWSER_PROFILE_MAX_LEN and not re.search(r"[\x00-\x1f\x7f]", profile)
        account = window._sanitize_google_account(value)
        assert account is None or "avatar_path" not in account or yp._safe_google_avatar_path(account["avatar_path"]) is not None
        _check_discord_user(yp, yp.sanitize_discord_user(value))
        for track in yp._clean_ytm_tracks(value if isinstance(value, list) else [value]):
            assert yp.is_valid_track_id(track["videoId"]) and track["title"].strip()
            assert all(thumb["url"].startswith("https://") for thumb in track["thumbnails"])
        entry = yp.SearchWorker._normalize_entry(value)
        assert entry is None or (yp.is_valid_track_id(entry["id"]) and yp._normalize_image_url(entry["thumbnail"]))
        assert re.fullmatch(r"--:--|\d+:[0-5]\d(:[0-5]\d)?", yp.format_duration(value))
        assert yp._as_seconds(value) >= 0 and isinstance(yp._safe_int(value), int) and isinstance(yp._text(value), str)
        assert yp.audio_reject_reason(value) is None or isinstance(yp.audio_reject_reason(value), str)
        assert len(yp._short_error(value, limit=40)) <= 40 and not re.search(r"[\x00-\x1f\x7f]", yp._short_error(value))
        activity = yp.build_discord_activity(value if isinstance(value, dict) else {"title": value, "uploader": value},
                                             rng.random() < 0.5, rng.choice(JSON_NUMBERS + [None, "x"]), rng.choice(JSON_NUMBERS + [None]), now=1_800_000_000)
        assert all(2 <= yp._utf16_len(activity[key]) <= 128 for key in ("details", "state"))
        assert len(json.dumps(activity)) < 4096


def test_json_files_survive_damage_and_a_load_save_load_cycle(yp, tmp_path, monkeypatch, capsys):
    rng = random.Random(17)
    window = yp.YPlayerWindow
    path = tmp_path / "data.json"
    monkeypatch.setattr(yp, "DISCORD_SESSION_FILE", tmp_path / "discord_session.json")
    for index in range(36):
        value = _hostile_tracks(rng) if index % 2 else _hostile_value(rng)
        raw = json.dumps(value).encode("utf-8")
        mode = index % 6
        if mode == 1:
            raw = raw[:rng.randrange(len(raw) + 1)]                     # abgeschnitten
        elif mode == 2 and raw:
            damaged = bytearray(raw)
            damaged[rng.randrange(len(damaged))] = rng.randrange(256)   # ein Byte verfälscht
            raw = bytes(damaged)
        elif mode == 3:
            raw = rng.choice([b"", b"\xff\xfe", b"[" * 50_000, b'{"a":' * 50_000, b"9" * 5000, b"\x00" * 10, b'{"a":1,"a":2}', b"NaN"])
        for default, sanitize in (([], window._sanitize_tracks), (None, window._sanitize_settings), (None, window._sanitize_google_account)):
            path.write_bytes(raw)
            loaded = yp.load_json(path, default)
            assert default is None or isinstance(loaded, list)
            first = sanitize(loaded)
            if first is None:
                continue
            assert yp.save_json(path, first) is True
            assert _same(sanitize(yp.load_json(path, default)), first)
        yp.DISCORD_SESSION_FILE.write_bytes(raw)
        user = yp.load_discord_session()
        _check_discord_user(yp, user)
        if user is not None:
            assert yp.save_discord_session(user) and _same(yp.load_discord_session(), user)
    capsys.readouterr()


# =============================================================================
# Teil B - Discord-IPC gegen eine feindliche Gegenstelle
# =============================================================================
MAX_PAYLOAD = 1024 * 1024
IPC_STREAMS = [
    b"",
    b"\x01",
    b"\x01\x00\x00\x00\x05\x00\x00",                                             # halber Kopf
    struct.pack("<II", 1, 100) + b'{"a":',                                         # weniger Daten als angekündigt
    struct.pack("<II", 1, MAX_PAYLOAD + 1),
    struct.pack("<II", 1, 0xFFFFFFFF) + b"A" * 64,
    struct.pack("<II", 1, 0x80000000),
    struct.pack(">II", 1, 2) + b"{}",                                             # falsche Byte-Reihenfolge
    _frame(1, b"\xff\xfe\x00"),
    _frame(1, b"{"),
    _frame(1, b"[]"),
    _frame(1, b"null"),
    _frame(1, b'"text"'),
    _frame(1, b"9" * 5000),
    _frame(1, b'{"evt":"READY","data":"text"}'),
    _frame(1, b'{"evt":["READY"],"data":{"user":[1]}}'),
    _frame(1, {"evt": "READY", "data": {"user": {"id": "../../x", "username": "<b>x</b>" * 1000, "avatar": "../.."}}}),
    _frame(1, {"evt": "READY", "data": {"user": {"id": 5, "username": None}}}),
    _frame(1, b'{"k":"' + b"A" * (MAX_PAYLOAD - 9) + b'"}'),
    _frame(2, {"code": 4000, "message": {"x": ["y"] * 50}}),
    _frame(2, {"code": 4000, "message": "\x1b]0;x\x07" + "A" * 5000}),
    _frame(2, b""),
    _frame(3, {"ping": "x" * 1000}) * 40,
    _frame(4, {}) * 100,
    _frame(0xFFFFFFFF, {"a": 1}) * 10,
    _frame(1, {"cmd": "DISPATCH", "evt": "X", "nonce": "other"}) * 50,
]


@posix_only
def test_ipc_parser_against_hostile_peer(yp):
    rng = random.Random(23)
    actions = ("recv_frame", "read_response", "handshake", "drain")
    outcomes = set()
    for index, stream in enumerate(IPC_STREAMS * 2):
        conn, peer = _ipc_pair(yp, timeout=0.5)

        def feed(peer=peer, stream=stream):
            try:
                peer.sendall(stream)
                peer.shutdown(socket.SHUT_WR)
                while peer.recv(65536):         # PONGs abnehmen, bis die App schließt
                    pass
            except OSError:
                pass

        feeder = threading.Thread(target=feed, daemon=True)
        feeder.start()
        action = actions[(index + index // len(IPC_STREAMS)) % len(actions)]
        start = time.monotonic()
        try:
            if action == "recv_frame":
                opcode, data = conn.recv_frame()
                assert isinstance(opcode, int) and isinstance(data, dict)
            elif action == "read_response":
                assert isinstance(conn.read_response(nonce=rng.choice([None, "n"])), dict)
            elif action == "handshake":
                user = yp.sanitize_discord_user(conn.handshake("123"))
                _check_discord_user(yp, user)
            else:
                conn.drain()
            outcomes.add("ok")
        except yp.DiscordIPCError:
            outcomes.add("error")           # nie ein nackter OSError, ValueError oder RecursionError
        assert time.monotonic() - start < 2.0, (action, stream[:16])
        conn.close()
        assert conn.sock.fileno() == -1
        peer.close()
        feeder.join(2)
    assert {"ok", "error"} <= outcomes


# =============================================================================
# Teil B - Bilder
# =============================================================================
def _png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _png(width, height, rows=None):
    """Gültiges 1-Bit-PNG; mit rows < height ein PNG, das mehr Zeilen ankündigt, als es enthält."""
    line = b"\x00" + b"\x00" * min((width + 7) // 8, 1 << 16)
    body = zlib.compress(line * (height if rows is None else rows), 9)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 1, 0, 0, 0, 0))
            + _png_chunk(b"IDAT", body) + _png_chunk(b"IEND", b""))


def _gif(width, height, frames=1):
    """Kleinstes gültiges GIF89a (zwei Farben, unkomprimierte LZW-Codes), wahlweise animiert."""
    out = bytearray(b"GIF89a" + struct.pack("<HHBBB", width, height, 0x80, 0, 0) + b"\x00\x00\x00\xff\xff\xff")
    bits = []
    for pixel in range(min(width, 8) * min(height, 8)):
        for code in (4, pixel & 1):
            bits.extend((code >> shift) & 1 for shift in range(3))
    bits.extend([1, 0, 1])
    bits.extend([0] * (-len(bits) % 8))
    data = bytes(sum(bits[i + j] << j for j in range(8)) for i in range(0, len(bits), 8))
    image = b"\x2c" + struct.pack("<HHHHB", 0, 0, min(width, 8), min(height, 8), 0) + b"\x02" + bytes([len(data)]) + data + b"\x00"
    for _ in range(frames):
        out += b"\x21\xf9\x04\x00\x01\x00\x00\x00" + image
    return bytes(out + b"\x3b")


def _encoded(qimage, fmt):
    from PyQt6.QtCore import QBuffer, QByteArray, QIODevice

    raw = QByteArray()
    buffer = QBuffer(raw)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert qimage.save(buffer, fmt)
    return bytes(raw)


def test_image_decoder_limits_and_mutated_images(yp, qapp):
    from PyQt6.QtGui import QColor, QImage

    picture = QImage(96, 54, QImage.Format.Format_RGB32)
    picture.fill(QColor(30, 120, 200))
    seeds = {fmt: _encoded(picture, fmt) for fmt in ("png", "jpg", "webp")}
    seeds["gif"] = _gif(32, 32)
    for fmt, data in seeds.items():
        image = yp._decode_image(data)
        assert image is not None and (image.width(), image.height()) == ((32, 32) if fmt == "gif" else (96, 54)), fmt
        small = yp._decode_image(data, max_edge=16)
        assert small is not None and max(small.width(), small.height()) <= 16
    # Nicht erlaubte Formate, die Qt lesen könnte
    for fmt in ("bmp", "ppm", "xpm", "tiff", "ico"):
        assert yp._decode_image(_encoded(picture, fmt)) is None, fmt
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="9" height="9"><image href="file:///etc/passwd"/></svg>'
    for data in (svg, b"", b"\x00", b"GIF89a", b"\x89PNG\r\n\x1a\n", b"RIFF\x00\x00\x00\x00WEBP", b"\xff\xd8\xff", b"<html>", b"P4\n4096 4096\n" + b"\x00" * 64):
        assert yp._decode_image(data) is None and not yp._is_valid_image(data)
    # Größenangaben: genau am Limit erlaubt, darüber abgelehnt, ohne Pixel zu dekodieren
    assert yp._decode_image(_png(4096, 4096), max_edge=64) is not None
    for width, height in ((4097, 1), (1, 4097), (65535, 65535), (2 ** 31 - 1, 2 ** 31 - 1), (0, 0), (100_000, 1)):
        start = time.perf_counter()
        assert yp._decode_image(_png(width, height, rows=1)) is None, (width, height)
        assert time.perf_counter() - start < 0.5
    assert yp._decode_image(_gif(4097, 1)) is None and yp._decode_image(_gif(65535, 65535)) is None
    assert yp._decode_image(_png(4096, 4096, rows=1)) is None                   # kündigt mehr Zeilen an, als da sind
    assert yp._decode_image(b"\x00" * (yp.IMAGE_MAX_BYTES + 1)) is None
    animated = _gif(16, 16, frames=3000)
    start = time.perf_counter()
    first = yp._decode_image(animated)
    assert first is not None and first.width() == 16 and time.perf_counter() - start < 0.5
    # Abgeschnittene und verfälschte Bilder: kein Absturz, Ergebnis None oder ein Bild innerhalb der Grenzen
    rng = random.Random(29)
    decoded = 0
    for index in range(400):
        data = bytearray(seeds[("png", "jpg", "webp", "gif")[index % 4]])
        if index % 3 == 0:
            del data[rng.randrange(len(data)):]
        else:
            for _ in range(rng.choice([1, 1, 2, 8])):
                data[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
        image = yp._decode_image(bytes(data), max_edge=rng.choice([None, 64, 240]))
        if image is not None:
            decoded += 1
            assert not image.isNull() and 1 <= image.width() <= yp.IMAGE_MAX_DIMENSION and 1 <= image.height() <= yp.IMAGE_MAX_DIMENSION
    assert decoded > 20


# =============================================================================
# Teil B - Cookies, Fehlerklassen, Profilpfade
# =============================================================================
def _cookie(name, value, expires):
    return http.cookiejar.Cookie(0, name, value, None, False, ".youtube.com", True, True, "/", True, True, expires, False, None, None, {})


def test_cookie_filter_and_expiry_units(yp):
    now = time.time()
    chromium_epoch = 11644473600
    expectations = [
        (None, True), (now + 3600, True), (now - 3600, False), (1, False),
        ((now + 3600) * 1e3, True), ((now - 3600) * 1e3, False),                                       # Millisekunden
        ((now + 3600 + chromium_epoch) * 1e6, True), ((now - 3600 + chromium_epoch) * 1e6, False),     # Chromium: µs seit 1601
        (2 ** 63 - 1, True), (10 ** 300, True), (0, False), (-5, False), (True, False),
        (str(int(now + 3600)), True), (str(int(now - 3600)), False),
    ]
    for expires, expected in expectations:
        assert yp._is_safe_cookie(_cookie("SID", "wert", expires)) is expected, expires
    for name, value in (("", "x"), ("a;b", "x"), ("a", "x\r\nSet-Cookie: y"), ("a", "x\x00"), ("a\n", "x"), (None, "x"), ("a", "x;y")):
        assert yp._is_safe_cookie(_cookie(name, value, None)) is False
    assert yp._is_safe_cookie(_cookie("a", None, None)) is True
    rng = random.Random(31)
    for _ in range(500):
        expires = rng.choice([None, rng.randrange(-10 ** 20, 10 ** 20), rng.random() * 10 ** rng.randrange(0, 20), 10 ** rng.randrange(0, 300)])
        cookie = _cookie(rs(rng, "ab;\r\n\x00=", rng.randrange(0, 4)), rs(rng, "ab;\r\n\x00= ", rng.randrange(0, 6)), expires)
        safe = yp._is_safe_cookie(cookie)
        assert isinstance(safe, bool)
        if safe:
            assert cookie.name and not any(ch in ";\r\n\x00" for ch in cookie.name + (cookie.value or ""))
            assert cookie.expires is None or not 0 < cookie.expires < now


def test_browser_failure_texts_never_echo_foreign_text(yp):
    import sqlite3

    rng = random.Random(37)
    classes = (Exception, ValueError, FileNotFoundError, PermissionError, OSError, sqlite3.OperationalError, sqlite3.DatabaseError, KeyError)
    texts = JSON_STRINGS + ["could not copy chrome cookie database", "Failed to decrypt with DPAPI", "database is locked", "unknown browser x"]
    for _ in range(600):
        text = rng.choice(texts)
        code = yp._classify_cookie_exception(rng.choice(classes)(text))
        assert code in yp._BROWSER_FAILURE_TEXT
        browser = rng.choice(list(yp.GOOGLE_BROWSERS) + ["auto", "", "<b>x</b>", None])
        message = yp.describe_browser_failure(browser, code, text)
        assert message and (len(text) < 12 or text not in message or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", text))
        assert isinstance(yp._describe_auto_failure([("firefox", code, text)] * 4), str)
        profile = yp.sanitize_google_browser_profile(text)
        assert len(profile) <= yp.GOOGLE_BROWSER_PROFILE_MAX_LEN and not re.search(r"[\x00-\x1f\x7f]", profile)
        assert isinstance(yp._expand_profile_path(profile), str) and isinstance(yp._is_profile_path(profile), bool)
        assert yp.google_browser_order(text, text) and yp.sanitize_google_browser(text) in set(yp.GOOGLE_BROWSERS) | {"auto"}


# =============================================================================
# Teil B - feindliche Titel in der Oberfläche
# =============================================================================
UI_STRINGS = ["<b>fett</b>", "<img src=x onerror=alert(1)>", "<a href='file:///etc/passwd'>x</a>", "<html><table><tr><td>x", "<qt>rich</qt>",
              "&lt;b&gt;", "\u202eRTL\u202c", "\u2066x\u2069", "a\x00b", "\x1b[31mrot", "zeile\nzwei\r\ndrei", "\u2028", "\U0001f600" * 50,
              "\ud83d", "<i>" + "A" * 200_000, "", " ", 5, None, 1.5, ["x"], {"a": 1}, True]


def test_hostile_tracks_stay_plain_text_in_the_ui(yp, qapp, monkeypatch):
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QLabel, QWidget

    monkeypatch.setattr(yp, "_fetch_image_bytes", lambda *args, **kwargs: None)       # kein Netz
    rng = random.Random(41)
    win = yp.YPlayerWindow()
    try:
        known = {label.text() for label in win.findChildren(QLabel)}

        def tracks(count):
            raw = [{key: rng.choice(UI_STRINGS) for key in ("id", "title", "uploader", "duration", "thumbnail") if rng.random() < 0.9}
                   for _ in range(count)]
            for track in raw[::2]:
                track["id"] = rs(rng, B64U, 11)
            return raw

        win.on_search_finished(tracks(16))
        win.favorites = yp.YPlayerWindow._sanitize_tracks(tracks(16))
        win.refresh_favs_view()
        win.queue = yp.YPlayerWindow._sanitize_tracks(tracks(16))
        win.current_index = 0
        win.refresh_queue_view()
        win.history = yp.YPlayerWindow._sanitize_tracks(tracks(16))
        win.refresh_hist_view()
        win.refresh_home_recent()
        win.on_playlists_loaded([{"playlistId": rng.choice(UI_STRINGS[:14]) or "PL1", "title": rng.choice(UI_STRINGS), "count": rng.choice(UI_STRINGS)}
                                 for _ in range(15)])
        win.on_playlist_detail_loaded({"title": "<b>x</b>", "tracks": [
            {"videoId": "dQw4w9WgXcQ", "title": rng.choice(UI_STRINGS), "artists": [{"name": rng.choice(UI_STRINGS)}], "duration": rng.choice(UI_STRINGS)}
            for _ in range(15)]})
        win.on_album_detail_loaded({"title": ["<b>x</b>"], "tracks": "kaputt"})
        win._handle_track_failure("<b>Fehler</b>\x1b[0m\nzweite Zeile")
        win._on_google_view_error(win.lbl_pdetail_title, "<h1>kaputt</h1>")
        win.on_discord_login_status("<b>Status</b>")
        win.on_discord_login_finished(False, {}, "<img src=x> Verbindungsfehler")
        win.discord_user = yp.sanitize_discord_user({"id": "1", "username": "<b>u</b>", "global_name": "<i>g</i>"})
        win.update_discord_account_ui()
        qapp.processEvents()

        rows = sum(win_list.count() for win_list in (win.list_search, win.list_favs, win.list_queue, win.list_hist, win.list_playlists, win.list_pdetail))
        assert rows > 40
        foreign = 0
        for label in win.findChildren(QLabel):
            text = label.text()
            if label.textFormat() == Qt.TextFormat.PlainText:
                foreign += text not in known
                continue
            assert text in known or not Qt.mightBeRichText(text), text[:80]
        assert foreign > 60
        for widget in win.findChildren(QWidget):
            assert not Qt.mightBeRichText(widget.toolTip()), widget.toolTip()[:80]
    finally:
        close_window(win)


# =============================================================================
# Teil C - Funde der zweiten Kampagne (gegen den zusammengeführten Stand)
# =============================================================================
@pytest.mark.parametrize("url", [
    "https://evil.com%40yt3.ggpht.com/@evil.com",
    "https://evil.com%40$i.ytimg.com:443",
    "https://evil.com.*i.ggpht.com/%",
    "https://yt3.ggpht.com!i.ytimg.com/",
    "https://gstatic.com+i.ytimg.com:443/#frag",
    "https://evil.com`i.ggpht.com//evil.com/",
    "https://0'i.googleusercontent.com#frag",
    "https://`.ytimg.com/%zz",
    "https://a_b.ytimg.com/x.jpg",
    "https://-.ytimg.com/x.jpg",
])
def test_discord_image_url_needs_a_plain_hostname(yp, url):
    """Discord ruft die Adresse selbst ab - der Hostname darf nichts enthalten, was ein Parser umdeutet."""
    assert yp._is_discord_image_url(url) is False
    activity = yp.build_discord_activity({"id": "dQw4w9WgXcQ", "title": "t", "uploader": "u", "thumbnail": url}, True)
    assert url not in json.dumps(activity)
    assert yp._is_discord_image_url("https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg") is True
    assert yp._is_discord_image_url("https://lh3.googleusercontent.com:443/a/x=s96") is True


@pytest.mark.parametrize("entry", [
    {"id": "dQw4w9WgXcQ", "duration": 0.0, "duration_sec": 9223372036854775808},
    {"id": "dQw4w9WgXcQ", "duration": 0, "duration_sec": 123},
    {"id": "dQw4w9WgXcQ", "duration": -5, "duration_sec": "359999"},
    {"id": "dQw4w9WgXcQ", "duration": float("nan"), "duration_sec": 61},
    {"id": "dQw4w9WgXcQ", "duration": 1e300, "duration_sec": 5},
    {"id": "dQw4w9WgXcQ", "duration": 125.7},
    {"id": "dQw4w9WgXcQ", "duration": "3:45", "duration_sec": 999},
    {"id": "dQw4w9WgXcQ", "duration": "kaputt", "duration_sec": 999},
])
def test_normalize_track_is_idempotent_for_numeric_durations(yp, entry):
    """Sonst ändert sich favorites.json bei jedem Laden und Speichern noch einmal ('--:--' -> '2:03')."""
    track = yp.normalize_track(entry)
    assert yp.normalize_track(track) == track
    if not isinstance(entry["duration"], str) and yp._as_seconds(entry["duration"]) == 0 and "duration_sec" in entry:
        assert track["duration"] == yp.format_duration(track["duration_sec"]) != "--:--"
    assert yp.normalize_track({"id": "dQw4w9WgXcQ", "duration": 125.7})["duration"] == "2:05"
    assert yp.normalize_track({"id": "dQw4w9WgXcQ", "duration": "3:45", "duration_sec": 999})["duration"] == "3:45"


@pytest.mark.parametrize("tail", [SURROGATE, "\udc00=", "\ud800\udc00;~", "é", "日本", "\u2066x", "\u202ex", "\x85", "\xa0"])
def test_thumbnail_address_with_non_ascii_text_is_dropped(yp, tmp_path, tail):
    url = "https://i.ytimg.com/vi/x/hq" + tail + ".jpg"
    assert yp._normalize_image_url(url) == ""
    assert yp._normalize_image_url("https://i.ytimg.com/vi/x/hq.jpg?a=" + tail + "&b=1") == ""
    track = yp.normalize_track({"id": "dQw4w9WgXcQ", "thumbnail": url})
    assert track["thumbnail"] == ""
    json.dumps(track, ensure_ascii=False).encode("utf-8")
    assert yp._normalize_image_url("https://i.ytimg.com/vi/x/hq.jpg?sqp=-oaymwE%C3%A9&rs=AOn4~_x") != ""     # kodiert: bleibt


def test_image_redirect_fetches_the_checked_address(yp):
    import io
    import urllib.request
    handler = yp._ImageRedirectHandler()
    request = urllib.request.Request("https://i.ytimg.com/a.jpg")
    new = handler.redirect_request(request, io.BytesIO(b""), 302, "Found", {}, "HTTPS://I.YTIMG.COM:443/b.jpg?x=1#frag")
    assert new.full_url == "https://i.ytimg.com:443/b.jpg?x=1" and new.host == "i.ytimg.com:443"


def test_redaction_is_idempotent_when_a_marker_shortens_a_cookie_name(yp):
    """Erst die Marke machte aus 'cookie;<64 Hex>:v' einen Namen unter 64 Zeichen - und damit eine Cookie-Folge."""
    for text in ("v=cookiecookie;" + "0f" * 32 + ":v=", "a=bcdefghijk;" + "0f" * 40 + ":x=1; y=2", "k=v;" + "123e4567-e89b-42d3-a456-426614174000" * 2 + "=w"):
        once = yp.redact_log_text(text)
        assert yp.redact_log_text(once) == once, text
        assert "0f0f0f0f" not in once and "426614174000" not in once
    assert SAPISID not in yp.redact_log_text(f"SID=x; SAPISID={SAPISID}; HSID=y")


def test_find_helper_takes_a_bare_file_name_only(yp, tmp_path, monkeypatch):
    tool = tmp_path / "bin" / "deno"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    (tmp_path / "cwd").mkdir()
    monkeypatch.chdir(tmp_path / "cwd")
    monkeypatch.setattr(yp.sysconfig, "get_path", lambda name: None)
    environ = {"PATH": str(tool.parent)}
    assert yp.find_helper("deno", environ, platform="linux") == str(tool)
    for name in (str(tool), "/bin/sh", "../bin/deno", "bin/deno", "", ".", "..", None, 5, b"deno", "de\x00no", SURROGATE):
        assert yp.find_helper(name, environ, platform="linux") is None, name
    for path in ("", ".", "..", "../bin", "bin", "\x00", SURROGATE, '"', " "):
        assert yp.find_helper("deno", {"PATH": path}, platform="linux") is None, path
    for environ in ({}, {"PATH": None}, {"PATH": 5}, {"PATH": b"/bin"}):
        assert yp.find_helper("deno", environ, platform="linux") is None


@posix_only
def test_venv_check_reports_unusable_paths_instead_of_raising(yp, tmp_path):
    for path in (str(tmp_path / "venv" / "bin" / "python\x00"), str(tmp_path / "v\x00" / "bin" / "python"),
                 str(tmp_path / SURROGATE / "bin" / "python"), str(tmp_path / "fehlt" / "bin" / "python"), "\x00"):
        problem = yp._venv_trust_problem(path, require_marker=False)
        assert isinstance(problem, str) and problem, path
