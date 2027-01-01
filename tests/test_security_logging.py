"""Sicherheitsprüfung des Diagnoseprotokolls: Lücken der Schwärzung, Laufzeit, Steuerzeichen, stderr.

Jeder Test hier ist eine Regression zu einem Befund der Sicherheitsprüfung. Alle
"Geheimnisse" sind erfunden, haben aber die Form echter Werte.
"""
import logging
import os
import re
import sys
import threading
import time
import types
import urllib.parse

import pytest

POSIX = os.name == "posix"

SAPISID = "hJ8_kLmN0pQrStUv/A1b2C3d4E5f6G7h8"      # 16 Zeichen, "/", 17 Zeichen - wie das echte Cookie
SHORT_SAPISID = "kR3xZ/AbCdEf12"
VISITOR = "CgtYbDNfQUJDREVGZyiA"
HSID = "AxKd3mqPLwzsTR-bc"                             # "A" + 16 Zeichen, die kürzeste Form eines Sitzungs-Cookies
VISITOR_SHORT = "cagushjZAnz"                          # 11 Zeichen ohne Ziffer: nur hinter dem Namen erkennbar
TITLE = "Mein privater Titel"


@pytest.fixture
def log_file(yp):
    def cleanup():
        yp.shutdown_logging()
        for path in yp.LOG_FILE.parent.glob(yp.LOG_FILE.name + "*"):
            if path.is_dir() and not path.is_symlink():
                path.rmdir()
            else:
                path.unlink()

    cleanup()
    yield yp.LOG_FILE
    cleanup()


def _log_text(yp):
    return yp.LOG_FILE.read_text(encoding="utf-8")


# -----------------------------------------------------------------------------
# Befund 2: Lücken der Schwärzung
# -----------------------------------------------------------------------------
LEAK_CASES = [
    # (Bezeichnung, Text, darf nicht vorkommen, muss vorkommen)
    ("sapisid-ohne-schluessel", f"bad value {SAPISID}", [SAPISID, "hJ8_kLmN", "A1b2C3d4"], ["bad value"]),
    ("sapisid-in-keyerror", f"KeyError({SAPISID!r})", [SAPISID, "hJ8_kLmN", "A1b2C3d4"], ["KeyError"]),
    ("sapisid-in-anfuehrungszeichen", f"bad cookie value '{SAPISID}'", [SAPISID, "A1b2C3d4"], ["bad cookie value"]),
    ("sapisid-kurz", f"value was {SHORT_SAPISID} for login", [SHORT_SAPISID, "kR3xZ"], ["value was", "for login"]),
    ("token-mit-leerzeichen", "token aBcD1234efgh5678 expired", ["aBcD1234efgh5678"], ["token", "expired"]),
    ("po-token-mit-leerzeichen", "po_token MnQabc-_defGHI123", ["MnQabc"], ["po_token"]),
    ("token-ist", "access_token is ab12; weiter", ["ab12"], ["access_token", "weiter"]),
    ("visitor-data-camelcase", f"visitorData={VISITOR} next", [VISITOR, "CgtYbDNf"], ["visitorData", "next"]),
    ("visitor-data-doppelpunkt", f"visitorData: {VISITOR}", [VISITOR], ["visitorData"]),
    ("oauth-code", "code=4/0AbCdEf-ghIJ and state", ["4/0AbCdEf", "ghIJ"], ["code=", "and state"]),
    ("prozent-kodiertes-paar", "SAPISID%3DabcDEF123%2F456xyzABCDEF; x", ["abcDEF123", "456xyzABCDEF"], []),
    ("doppelt-prozent-kodiert", "SAPISID%253DabcDEF123%252F456xyzABCDEF", ["abcDEF123", "456xyzABCDEF"], []),
    ("prozent-kodierter-token", "fehler bei access_token%3DaBcD1234efgh", ["aBcD1234efgh"], ["fehler bei"]),
    ("ipv4", "Connection to 203.0.113.7 timed out", ["203.0.113.7"], ["Connection to", "timed out"]),
    ("ipv4-privat", "from 192.168.1.23 via http://10.0.0.5:3128", ["192.168.1.23", "10.0.0.5"], [":3128"]),
    ("ipv6", "your IP 2001:db8::1 blocked", ["2001:db8::1"], ["your IP", "blocked"]),
    ("ipv6-lang", "peer 2001:0db8:85a3:0000:0000:8a2e:0370:7334 closed", ["8a2e", "7334"], ["peer", "closed"]),
    ("zugangsdaten-ohne-schema", "proxy max:Pa55wort@proxy.corp:3128 unreachable", ["Pa55wort", "max:"], ["unreachable"]),
    ("zugangsdaten-mit-schema", "http://max:Pa55wort@proxy.example:3128/ down", ["Pa55wort", "max:"], ["proxy.example"]),
    ("e-mail-idn", "account max@münchen.de not allowed", ["max@", "münchen.de"], ["account", "not allowed"]),
    ("e-mail-unicode-lokalteil", "konto jürgen.müller@example.org gesperrt", ["jürgen", "example.org"], ["gesperrt"]),
    ("fremdes-home-posix", "open /home/otheruser/secret/x.py failed", ["otheruser"], ["/secret/x.py", "failed"]),
    ("fremdes-home-macos", "open /Users/maxmustermann/Library/x failed", ["maxmustermann"], ["/Library/x"]),
    ("fremdes-home-windows", r"C:\Users\Max Mustermann\AppData\Roaming\x", ["Mustermann", "Max"], ["AppData"]),
    ("discord-benutzer",
     "{'id': '123456789012345678', 'username': 'maxmustermann', 'global_name': 'Max M', 'discriminator': '0'}",
     ["123456789012345678", "maxmustermann", "Max M"], ["'id'", "'username'"]),
    ("discord-kennung-frei", "user 123456789012345678 rejected", ["123456789012345678"], ["user", "rejected"]),
    ("avatar-hash", "'avatar': 'a_0123456789abcdef0123456789abcdef'", ["0123456789abcdef0123456789abcdef"], ["avatar"]),
    ("titel-im-dict", "{'title': 'Mein privater Titel', 'videoId': 'dQw4w9WgXcQ'}", [TITLE, "privater"], ["dQw4w9WgXcQ"]),
    ("kontoname-im-json", '{"accountName": "Max Mustermann", "channelHandle": "@maxm"}', ["Mustermann", "maxm"], []),
    ("kontoname-ohne-trenner", "channelHandle @JohnDoe accountName John Doe", ["John Doe"], []),
    ("url-pfad-signatur", "https://www.youtube.com/api/timedtext/signature/ABCDEF.123456/ip/1.2.3.4",
     ["ABCDEF.123456", "1.2.3.4"], ["https://www.youtube.com/api/timedtext"]),
    ("abfrage-ohne-schema", "with url: /youtubei/v1/browse?alt=json&key=AIzaSyC9XL3Zj (Caused by X)",
     ["AIzaSyC9XL3Zj", "alt=json"], ["/youtubei/v1/browse", "(Caused by X)"]),
    ("einzelnes-pref-cookie", "PREF=f6=40000000&tz=Europe.Berlin", ["40000000", "Europe.Berlin"], ["PREF="]),
    ("suchanfrage-hinter-praefix", "ERROR: [youtube:search] ytsearch5:mein geheimer suchbegriff: Unable to download",
     ["geheimer", "suchbegriff"], ["ytsearch5:"]),
    ("unsichtbare-trennzeichen", "token=aBcD\u200b1234\u200defgh5678", ["aBcD", "1234", "efgh5678"], ["token="]),
    ("anfuehrungszeichen-ohne-ende", "cookie: \"SID=abcDEF123456; weiter geht es ohne Ende",
     ["abcDEF123456", "weiter geht"], ["cookie:"]),
    # --- Fuzzing-Kampagne: Schlüssel und Wert ohne ":" oder "=" dazwischen (freie Zuordnung) ---
    ("cookie-objekt", f"Cookie(version=0, name='HSID', value='{HSID}', port=None, domain='.youtube.com')",
     [HSID], ["name='HSID'", "port=None", ".youtube.com"]),
    ("cookie-objekt-kurz", f"Cookie(version=0, name='VISITOR_INFO1_LIVE', value='{VISITOR_SHORT}', port=None)",
     [VISITOR_SHORT], ["VISITOR_INFO1_LIVE", "port=None"]),
    ("cookies-txt-zeile", f".youtube.com\tTRUE\t/\tTRUE\t1790000000\tHSID\t{HSID}", [HSID], [".youtube.com", "1790000000"]),
    ("cookies-txt-zeile-in-repr", f"bad line: '.youtube.com\\tTRUE\\t/\\tTRUE\\t1790000000\\tHSID\\t{HSID}'", [HSID], ["bad line"]),
    ("datenbankzeile", f"row=('.youtube.com', 'HSID', '{HSID}', '/', 13350000000000000)", [HSID], ["row=", ".youtube.com"]),
    ("json-cookie-export", f'{{"domain": ".youtube.com", "name": "HSID", "value": "{HSID}", "path": "/"}}', [HSID], ['"path"']),
    ("xml-element", f"<error><HSID>{HSID}</HSID><code>401</code></error>", [HSID], ["<error>"]),
    ("html-attribut", f'<input type="hidden" name="HSID" value="{HSID}">', [HSID], ["<input"]),
    ("argv-liste", "['--username', 'me', '--password', 'hunter2Secret!', '-f', 'bestaudio']", ["hunter2Secret"], ["--password", "bestaudio"]),
    ("argv-zeile", "argv: --password hunter2Secret! --debug", ["hunter2Secret"], ["--password", "--debug"]),
    ("pfeil", f"SAPISID => {SAPISID}", [SAPISID, "A1b2C3d4"], ["SAPISID"]),
    ("vollbreiter-doppelpunkt", f"HSID\uff1a{HSID}", [HSID], ["HSID"]),
    ("senkrechter-strich", f"HSID|{HSID}", [HSID], ["HSID"]),
    ("wert-in-naechster-zeile", f"HSID:\n    {HSID}\nnext: 1", [HSID], ["next: 1"]),
    ("yaml-block", f"config:\n  HSID: >-\n    {HSID}\n  debug: true", [HSID], ["debug: true"]),
    ("yaml-typ", f"password: !!str {HSID}", [HSID], ["password"]),
    ("umgebungsvariable", f"environ: YPLAYER_AUTHORIZATION={HSID}", [HSID], ["environ"]),
    ("url-pfad-cookie-name", f"GET https://api.example.org/v1/VISITOR_INFO1_LIVE/{VISITOR_SHORT}/info -> 404",
     [VISITOR_SHORT], ["api.example.org", "404"]),
    # --- ... Schlüsselnamen in anderen Schriften und Schreibweisen ---
    ("kyrillisches-c", f"\u0421ookie: SID={HSID}", [HSID], []),
    ("vollbreites-t", f"\uff54oken={HSID}", [HSID], []),
    ("kelvin-k", f"to\u212aen={HSID}", [HSID], []),
    ("camelcase-schluessel", "refreshToken: abc1 clientSecret=xyz2 sessionId=qrs3", ["abc1", "xyz2", "qrs3"], ["refreshToken"]),
    ("kurzformen", "pwd=geheim1 jwt=abc2", ["geheim1", "abc2"], ["pwd", "jwt"]),
    ("oauth-code-ohne-ziffer", '{"cmd": "AUTHORIZE", "data": {"code": "gMckQpAtmiNxWzLk"}}', ["gMckQpAtmiNxWzLk"], ["AUTHORIZE"]),
    # --- ... umbrochene Werte ---
    ("umbruch-im-wert", f"SAPISID={SAPISID[:17]}\n{SAPISID[17:]}", [SAPISID[17:]], ["SAPISID="]),
    ("umbruch-crlf", "access_token=oV8MYLqYcqfam\r\nBWtCPsuh3Uh952cpc", ["BWtCPsuh3Uh952cpc"], ["access_token="]),
    ("gefaltete-kopfzeile", "Authorization: Basic dXNlcjpodW50ZXIy\n c2VjcmV0cGFzcw==\nHost: music.youtube.com",
     ["c2VjcmV0cGFzcw", "dXNlcjpodW50"], ["Host: music.youtube.com"]),
    ("mime-umbruch", "id_token: eyJhbGciOiJSUzI1NiJ9\n eyJzdWIiOiIxMjM0NTY3ODkwIn0\n SflKxwRJSMeKKF2QT4fwpM\nweiter: ja",
     ["eyJzdWIiOiIx", "SflKxwRJSMeKKF2QT4fwpM"], ["weiter: ja"]),
    # --- ... Zufallswerte ohne Schlüssel (Sprachmodell) ---
    ("hsid-ohne-schluessel", f"unexpected: {HSID}.", [HSID], ["unexpected"]),
    ("hsid-ohne-ziffer", "got value AxKdmqPLwzsTRgbcN from keyring", ["AxKdmqPLwzsTRgbcN"], ["got value", "from keyring"]),
    ("sapisid-haelfte-wie-ein-wort", "x:Cdu-BTCrnefsicpB/oZBFK60WP8ttpihWb", ["Cdu-BTCrnefsicpB", "oZBFK60WP8ttpihWb"], []),
    ("uuid-hinter-hex-ziffer", "id3f2504e04-f89b-11d3-9a0c-0305e82c3301", ["2504e04-f89b", "0305e82c3301"], []),
    ("base64-mit-auffuellung", "==dXNlcjpodW50ZXIyc2VjcmV0cGFzcw====", ["dXNlcjpodW50"], []),
]


@pytest.mark.parametrize("text, forbidden, required", [c[1:] for c in LEAK_CASES], ids=[c[0] for c in LEAK_CASES])
def test_reported_leak_shapes_are_redacted(yp, text, forbidden, required):
    result = yp.redact_log_text(text)
    for secret in forbidden:
        assert secret not in result, f"{secret!r} blieb stehen in: {result}"
    for needed in required:
        assert needed in result, f"{needed!r} fehlt in: {result}"
    assert yp.redact_log_text(result) == result, "Schwärzung ist nicht idempotent"


# Was für die Fehlersuche gebraucht wird, muss lesbar bleiben - sonst ist das Protokoll wertlos.
KEEP_CASES = [
    "Download fertig: id=dQw4w9WgXcQ, 3482113 Bytes in 2.4 s nach ~/.cache/yplayer/audio/dQw4w9WgXcQ.webm",
    "id=dQw4w9WgXcQ id=-_abcDEF123 id=_9aBcD3fG-k",
    "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg",
    "Fehler bei https://www.youtube.com/watch?v=dQw4w9WgXcQ",
    "Bibliotheken: PyQt 6.8.1, Qt 6.8.2, yt-dlp 2026.12.01, ytmusicapi 1.10.3",
    "System: Linux-7.0.14-aarch64-with-glibc2.41, Python 3.11.18 (aarch64)",
    'File "/usr/lib/python3.11/site-packages/yt_dlp/YoutubeDL.py", line 1234, in extract_info',
    "PyQt6/QtMultimedia/libQt6Multimedia.so.6 QtMultimediaWidgets PyQt6.QtCore.QThread yt_dlp.utils.DownloadError",
    "qt.multimedia.ffmpeg: Using Qt multimedia with FFmpeg version 7.1 LGPL version 2.1 or later",
    "<PyQt6.QtWidgets.QPushButton object at 0x7f3a2b1c4d5e>",
    "HTTPSConnectionPool(host='music.youtube.com', port=443)",
    "cp311-cp311-manylinux_2_28_x86_64 x86_64-linux-gnu python-build-standalone",
    "Thread-12 (worker) QThreadPoolThread Dummy-3 yplayer-cookies-firefox",
    "Europe/Berlin application/json text/html; charset=utf-8",
    "duration 1:02:03 um 23:59:59 am 2026-12-31T23:59:59Z",
    "127.0.0.1:6463 localhost ::1",
    "Version 6.8.1.0 und v1.2.3.4",
    "MediaStatus.LoadedMedia PlaybackState.PlayingState QMediaPlayer.Error.ResourceError",
    "Sitzungsablage: keyring (Vorgabe YPLAYER_SESSION_STORE=auto)",
    "Kein Token gefunden; token expired; Token abgelaufen",
    "errno code=13 state=LoadedMedia key=Space",
    "WinError 10061 0x80070005 HRESULT",
    "musicResponsiveListItemRenderer playlistPanelVideoRenderer",
    "libavcodec.so.61 libpipewire-0.3.so.0 libxcb-cursor0",
    "google_session.json.corrupt favorites.json.a1b2.tmp",
    "x-goog-authuser: 0, X-Origin: https://music.youtube.com",
    "ERROR: [youtube] dQw4w9WgXcQ: Private video. Sign in if you've been granted access",
    "Größe 12 MB, Dauer 3:45, Lautstärke 80 %, Ümläute bleiben",
    # Die freie Zuordnung (Schlüssel ohne ":"/"=") und das Sprachmodell dürfen Prosa und Bezeichner nicht treffen
    "id=dQw4w9WgXcQ; ext=webm",
    "www.youtube.com/watch?v=dQw4w9WgXcQ",
    "Kein SAPISID-Cookie gefunden (SID, HSID und SSID fehlen)",
    "Token (HTTP 403) abgelehnt; Passwort falsch; password required",
    "Session-Token wiederhergestellt, Sitzung gültig",
    'File "/usr/lib/python3.11/site-packages/keyring/credentials.py", line 12, in get_password',
    "    raise PasswordSetError('nicht gespeichert')",
    "KeyError: 'access_token'",
    "QNetworkAccessManager QAbstractItemModel QSortFilterProxyModel NSApplicationDidChangeScreenParametersNotification",
    "AbortOnBase64DecodingErrors download_audio_to_cache AudioDownloadWorker.run GoogleSessionCheckWorker",
    "Zertifikatsfehler Verbindungsaufbau Zufallswiedergabe Wiederholungsmodus Arbeitsverzeichnisse",
    "api-ms-win-crt-runtime-l1-1-0.dll vcruntime140_1.dll libpulse-mainloop-glib.so.0 gstreamer1.0-plugins-bad",
    "YPLAYER_SESSION_STORE QT_QPA_PLATFORM XDG_RUNTIME_DIR WM_QUERYENDSESSION LOCALAPPDATA",
    "code=invalid_grant key=Escape auth=required session=restored state=StoppedState",
]


@pytest.mark.parametrize("text", KEEP_CASES)
def test_wider_rules_keep_diagnostic_text(yp, text):
    assert yp.redact_log_text(text) == text


def test_schemeless_watch_url_keeps_only_the_video_id(yp):
    result = yp.redact_log_text("siehe www.youtube.com/watch?v=dQw4w9WgXcQ&feature=share&si=AbCdEf123456.")
    assert "?v=dQw4w9WgXcQ" in result and "feature" not in result and "AbCdEf123456" not in result


def test_letter_model_separates_identifiers_from_random_values(yp):
    """Das Sprachmodell hinter _log_is_opaque: Zufall wird erkannt, Bezeichner bleiben (fester Seed)."""
    import random
    import string

    alphabet = string.ascii_letters + string.digits + "_-"
    rng = random.Random(20261231)
    for length, allowed_misses in ((16, 12), (17, 8), (24, 1), (33, 0)):
        values = ["".join(rng.choice(alphabet) for _ in range(length)) for _ in range(1000)]
        missed = [value for value in values if not yp._log_is_opaque(value)]
        assert len(missed) <= allowed_misses, (length, missed)
    names = [name for name in dir(yp) if len(name.strip("_")) >= 12]
    names += [name for cls in (yp.QThread, yp.QMediaPlayer, yp.YPlayerWindow) for name in dir(cls) if len(name.strip("_")) >= 12]
    opaque = [name for name in set(names) if yp._log_is_opaque(name)]
    assert len(names) > 600 and len(opaque) <= len(set(names)) // 200, opaque
    assert yp._log_naturalness("QThreadPoolThread") > 8 > -8 > yp._log_naturalness("hJ8kLmN0pQrStUvW")
    assert len(yp._LOG_LM_START) == 26 and len(yp._LOG_LM_CLASS) == 16 and len("".join(yp._LOG_LM_PAIRS)) == 676


def test_opaque_rule_thresholds(yp):
    """11 Zeichen (Video-ID) bleiben, ab 12 zufällig aussehende Zeichen wird geschwärzt."""
    assert yp._log_is_opaque("dQw4w9WgXcQ") is False
    assert yp._log_is_opaque("-dQw4w9WgXc_") is False            # führende/abschließende Trenner zählen nicht
    assert yp._log_is_opaque("hJ8kLmN0pQrS") is True
    assert yp._log_is_opaque("0x7f3a2b1c4d5e") is False
    assert yp._log_is_opaque("Qt6MultimediaWidgets") is False
    assert yp._log_is_opaque("manylinux2014") is False
    assert yp._log_is_opaque("20261231T235959Z") is False
    assert yp._log_is_opaque("cafe1234abcd5678") is True


def test_redaction_happens_before_truncation(yp):
    """Ein Token, das über die Längengrenze ragt, darf kein Anfangsstück hinterlassen."""
    secret = "AbCdEf0123456789AbCdEf0123456789AbCdEf0123456789"
    for offset in range(0, len(secret) + 2, 3):
        pad = "x " * ((yp.LOG_TEXT_MAX_LEN - offset) // 2)
        result = yp.redact_log_text(pad + " " + secret + " ende")
        assert "AbCdEf" not in result, f"Anfangsstück bei Versatz {offset}: …{result[-80:]}"
        assert len(result) <= yp.LOG_TEXT_MAX_LEN
    # Auch log_exc kürzt seine Eingabe, ohne ein Token anzuschneiden
    for offset in range(0, len(secret) + 2, 5):
        pad = "x " * ((yp.LOG_EXC_INPUT_MAX_LEN - offset) // 2)
        assert "AbCdEf" not in yp.log_exc(ValueError(pad + " " + secret))


def test_truncated_text_is_marked_and_bounded(yp):
    result = yp.redact_log_text("wort " * 20000)
    assert result.endswith("[gekürzt]") and len(result) <= yp.LOG_TEXT_MAX_LEN
    assert yp.redact_log_text(result) == result
    # Ein einziges riesiges "Wort" wird als Ganzes ersetzt
    assert "AAAA" not in yp.redact_log_text("A1b" * 100000)


def test_secret_across_chunk_border_is_caught(yp):
    """Kein Muster sieht mehr als LOG_CHUNK_LEN Zeichen - an der Grenze darf trotzdem nichts durchrutschen."""
    cookie = "SID=abcSECRET1; HSID=defSECRET2; SSID=ghiSECRET3"
    for shift in range(0, 60, 7):
        text = "wort " * ((yp.LOG_CHUNK_LEN - shift) // 5) + cookie + " ende " + "wort " * 900
        result = yp.redact_log_text(text)
        assert "SECRET" not in result, shift
        assert " ende " in result
    # Eine Kopfzeile, die über die Grenze reicht, bleibt bis zum Zeilenende geschwärzt
    text = "wort " * 810 + "Cookie: " + "a=geheim1; " * 30 + "letztes=geheim2\nnächste Zeile bleibt"
    result = yp.redact_log_text(text)
    assert "geheim" not in result and "nächste Zeile bleibt" in result


def test_redaction_failure_never_returns_raw_text(yp, monkeypatch):
    def kaputt(text):
        raise RuntimeError("Regel defekt")

    monkeypatch.setattr(yp, "_redact_core", kaputt)
    result = yp.redact_log_text(f"SAPISID={SAPISID}")
    assert SAPISID not in result and "geschwärzt" in result


# -----------------------------------------------------------------------------
# Befund 2: Ausnahmetexte (unbehandelte Ausnahmen, Qt, Server-Antworten)
# -----------------------------------------------------------------------------
def test_uncaught_exception_repr_does_not_leak_titles(yp, log_file, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", lambda *a: None)
    yp.setup_logging()

    def slot():
        title = TITLE
        return {}[title]

    try:
        slot()
    except KeyError:
        yp._log_uncaught_exception(*sys.exc_info())
    text = _log_text(yp)
    assert "Unbehandelte Ausnahme" in text and "KeyError: '[…]'" in text
    assert TITLE not in text and "privater" not in text
    assert "return {}[title]" in text              # Quelltextzeilen bleiben: sie sind öffentlich


@pytest.mark.parametrize("exc, kept, gone", [
    (KeyError("videoId"), "KeyError: 'videoId'", []),                      # fehlender dict-Schlüssel: Diagnose
    (KeyError(TITLE), "KeyError: '[…]'", [TITLE]),
    (KeyError(SAPISID), "KeyError: '[geschwärzt]'", [SAPISID]),
    (ValueError(f"bad cookie value {SAPISID!r}"), "bad cookie value", [SAPISID]),
    (ModuleNotFoundError("No module named 'keyring'"), "No module named 'keyring'", []),
    (AttributeError("'NoneType' object has no attribute 'get'"), "'NoneType' object has no attribute 'get'", []),
    (ValueError("Unbekannter Titel 'Yesterday'"), "Unbekannter Titel '[…]'", ["Yesterday"]),
    (Exception("Server returned HTTP 401: Unauthorized. authuser=max@example.org 'Max Mustermann'"),
     "HTTP 401: Unauthorized", ["Mustermann", "max@"]),
    (FileNotFoundError(2, "No such file or directory", "/home/fremder/x.json"), "No such file or directory", ["fremder"]),
])
def test_log_exc_masks_quoted_strings_but_keeps_identifiers(yp, exc, kept, gone):
    text = yp.log_exc(exc)
    assert kept in text, text
    for secret in gone:
        assert secret not in text, text


def test_log_exc_cuts_embedded_server_response(yp):
    """ytmusicapi hängt an nav()-Fehler die Darstellung der ganzen Server-Antwort an."""
    response = {"header": {"title": {"runs": [{"text": "Max Mustermanns Mix"}]}, "accountName": "Max Mustermann",
                           "channelHandle": "@maxmustermann"}, "contents": [{"videoId": "dQw4w9WgXcQ"}] * 50}
    exc = KeyError(f"Unable to find 'musicImmersiveHeaderRenderer' using path "
                   f"['header', 'musicImmersiveHeaderRenderer'] on {response!r}, exception: 'header'")
    text = yp.log_exc(exc)
    assert text.startswith("KeyError: ") and "Unable to find" in text
    assert "Mustermann" not in text and "maxmustermann" not in text and "runs" not in text
    assert len(text) <= yp.LOG_EXC_MAX_LEN + len("KeyError: ")
    # Dieselbe Regel gilt für die Statuszeile der Oberfläche
    shown = yp._short_error(exc)
    assert "Mustermann" not in shown and "Unable to find" in shown
    assert yp._short_error("ERROR: [youtube] dQw4w9WgXcQ: Private video") == "[youtube] dQw4w9WgXcQ: Private video"


def test_log_excerpt_rule(yp):
    assert yp._log_excerpt("kurz und harmlos") == "kurz und harmlos"
    assert yp._log_excerpt("[Errno 2] No such file: [geschwärzt] {'a': 1}") == "[Errno 2] No such file: [geschwärzt]…"
    assert yp._log_excerpt("liste ['a', 'b'] danach") == "liste…"
    assert yp._log_excerpt("x" * 500, 50) == "x" * 49 + "…"
    assert yp._log_excerpt("{alles daten}") == ""


def test_traceback_final_lines_are_reduced_in_every_record(yp, log_file):
    yp.setup_logging(debug=True)
    try:
        try:
            raise RuntimeError(f"inner cookie=SID={SAPISID}; HSID=abc")
        except RuntimeError as inner:
            outer = Exception("outer 'Geheimer Albumtitel'")
            outer.add_note(f"note: token {SAPISID} für 'Max Mustermann'")
            raise outer from inner
    except Exception:
        yp.log.warning("verkettet", exc_info=True)
    text = _log_text(yp)
    assert SAPISID not in text and "Albumtitel" not in text and "Mustermann" not in text
    assert "direct cause" in text and "Exception: outer '[…]'" in text and "note: token [geschwärzt]" in text


def test_qt_message_is_redacted_on_stderr_and_in_log(yp, log_file, capsys):
    from PyQt6.QtCore import QtMsgType

    yp.setup_logging(debug=False)
    context = types.SimpleNamespace(category="qt.multimedia\n2026-01-01 00:00:00 INFO gefälscht")
    yp._qt_message_to_log(QtMsgType.QtWarningMsg, context,
                          f"Could not open {os.path.expanduser('~')}/musik/x.webm \"Mein Lied\" token={SAPISID}\x1b]0;x\x07")
    err = capsys.readouterr().err
    text = _log_text(yp)
    for output in (err, text):
        assert SAPISID not in output and "Mein Lied" not in output and "\x1b" not in output
        assert os.path.expanduser("~") not in output
        assert "Could not open ~/musik/x.webm" in output
    assert len(text.splitlines()) == 1              # die Kategorie fälscht keine zweite Zeile


# -----------------------------------------------------------------------------
# Befund 1: Suchanfragen
# -----------------------------------------------------------------------------
QUERY = "mein  geheimer\tSuchbegriff é"


@pytest.mark.parametrize("echo", [
    QUERY,
    " ".join(QUERY.split()),
    QUERY.upper(),
    urllib.parse.quote(" ".join(QUERY.split())),
    urllib.parse.quote_plus(" ".join(QUERY.split())),
    urllib.parse.quote(" ".join(QUERY.split())).lower(),
    "mein\n   geheimer Suchbegriff é",
    "mein geheimer Suchbegriff e\u0301",            # zerlegte Schreibweise (NFD)
    "mein geheimer Suchbegriff \\xc3\\xa9",
    "mein geheimer Suchbegriff \\u00e9",
], ids=["roh", "ein-leerzeichen", "gross", "quote", "quote-plus", "quote-klein", "umbruch", "nfd", "bytes", "json"])
def test_log_exc_hides_query_in_every_spelling(yp, echo):
    text = yp.log_exc(RuntimeError(f"query {echo} failed: Unable to download API page"), hide=(QUERY,))
    assert "geheim" not in text.lower() and "suchbegriff" not in text.lower(), text
    assert "RuntimeError" in text


def test_search_prefix_cuts_the_rest_of_the_line(yp):
    for prefix in ("ytsearch5:", "ytsearch:", "ytsearchdate12:", "ytsearchall:", "scsearch3:"):
        result = yp.redact_log_text(f"ERROR: [x] {prefix}irgend  ein Text: Unable\nzweite Zeile")
        assert "irgend" not in result and "Unable" not in result, result
        assert prefix in result and "zweite Zeile" in result
    assert yp.redact_log_text("research: nothing found") == "research: nothing found"


def test_search_failure_logs_only_type_and_classification(yp, qapp, log_file, monkeypatch):
    query = "peinlicher  Schlagertitel\t1987"
    worker = yp.SearchWorker(query)
    spellings = (query, " ".join(query.split()), urllib.parse.quote(query), urllib.parse.quote_plus(query),
                 query.upper(), "peinlicher")

    def failing_search():
        raise RuntimeError("[youtube:search] " + " | ".join(spellings) + ": Unable to download API page: "
                           "HTTP Error 429: Too Many Requests (caused by 'Schlagertitel')")

    monkeypatch.setattr(worker, "_search", failing_search)
    errors = []
    worker.error.connect(errors.append)
    yp.setup_logging(debug=True)
    worker.run()
    text = _log_text(yp)
    assert "SearchWorker fehlgeschlagen: RuntimeError (zu viele Anfragen, HTTP 429)" in text
    for word in ("peinlich", "schlager", "1987"):
        assert word not in text.lower()
    assert "Traceback" not in text                  # der Traceback trüge den Fehlertext mit
    assert len(errors) == 1


def test_log_exc_type_classification(yp):
    kinds = yp.SEARCH_ERROR_KINDS
    assert yp.log_exc_type(TimeoutError("The read operation timed out"), kinds) == "TimeoutError (Zeitüberschreitung)"
    assert yp.log_exc_type(OSError("[Errno -2] Name or service not known"), kinds) == "OSError (keine Namensauflösung)"
    assert yp.log_exc_type(RuntimeError("völlig anderer Text mit Suchwort"), kinds) == "RuntimeError (ohne Einordnung)"
    assert yp.log_exc_type(RuntimeError("HTTP Error 403: Forbidden"), kinds) == "RuntimeError (HTTP 403)"

    class Kaputt(Exception):
        def __str__(self):
            raise RuntimeError("kein Text")

    assert yp.log_exc_type(Kaputt(), kinds) == "Kaputt (ohne Einordnung)"


# -----------------------------------------------------------------------------
# Befund 4: Steuerzeichen und gefälschte Zeilen
# -----------------------------------------------------------------------------
def test_control_characters_become_visible(yp):
    text = ("a\x1b]52;c;ZWNobyBwd25lZA==\x07b \x1b]0;TITEL\x07 \x08\x08 \x9b2J \x1bc \x1b[2J \x1b(B "
            "nul\x00 del\x7f nel\x85 ls\u2028 ps\u2029 vt\x0b ff\x0c tab\t rlo\u202e lri\u2066 ende")
    result = yp.redact_log_text(text)
    assert result.isprintable(), repr(result)
    for raw in ("\x1b", "\x07", "\x08", "\x9b", "\x00", "\x7f", "\x85", "\u2028", "\u2029", "\u202e", "\u2066"):
        assert raw not in result
    assert "ZWNobyBwd25lZA" not in result and "TITEL" not in result     # OSC-Inhalt (Zwischenablage, Fenstertitel)
    for visible in ("\\x08", "\\x00", "\\x7f", "\\x85", "\\u2028", "\\u2029", "\\x0b", "\\x0c", "\\t", "ende"):
        assert visible in result
    assert yp.redact_log_text(result) == result


def test_multiline_exception_cannot_forge_log_lines(yp, log_file):
    fake = "2026-12-31 23:59:59,000 INFO     [MainThread] Google-Anmeldung erfolgreich (FAKE)"
    yp.setup_logging(debug=True)
    try:
        raise ValueError(f"boom\n{fake}\r\n{fake}\u2028{fake}")
    except ValueError:
        yp.log.warning("Meldung\n%s", fake, exc_info=True)
    thread = threading.Thread(target=lambda: None, name=f"evil\n{fake}")
    record = logging.LogRecord("yplayer", logging.INFO, __file__, 1, "aus fremdem Thread", (), None)
    record.threadName = thread.name
    yp.log.handle(record)
    yp.shutdown_logging()
    lines = _log_text(yp).splitlines()
    stamped = [line for line in lines if re.match(r"\d{4}-\d{2}-\d{2} ", line)]
    assert len(stamped) == 2 and "Meldung\\n2026" in stamped[0] and "[evil\\n2026" in stamped[1]
    continuation = [line for line in lines if line not in stamped]
    assert continuation and all(line.startswith(yp.LOG_TRACEBACK_PREFIX) for line in continuation)
    assert any("Traceback (most recent call last)" in line for line in continuation)


def test_stderr_mirror_in_debug_mode_is_escaped_too(yp, log_file, capsys):
    yp.setup_logging(debug=True)
    yp.log.warning("vom Server: %s", "x\x1b]52;c;QUJD\x07y\x08\x9b2J")
    err = capsys.readouterr().err
    assert "\x1b" not in err and "\x07" not in err and "\x08" not in err and "\x9b" not in err


# -----------------------------------------------------------------------------
# Befund 6: Laufzeit (auch exponentielles Zurücksetzen bei Anführungszeichen mit Rückstrichen)
# -----------------------------------------------------------------------------
HOSTILE_FAMILIES = {
    "anfuehrung-rueckstrich": lambda n: 'sid="' + "\\a" * (n // 2),
    "authorization-rueckstrich": lambda n: 'Authorization: "' + "\\\\" * (n // 2) + "x",
    "cookie-rueckstrich": lambda n: 'cookie: "' + "\\a" * (n // 2),
    "token-einfach-rueckstrich": lambda n: "token='" + "\\'" * (n // 2),
    "dict-titel-rueckstrich": lambda n: repr({"title": 'sid="' + "\\a" * (n // 2)}),
    "a=": lambda n: "a=" * (n // 2),
    "a=-leerzeichen": lambda n: "a= " * (n // 3),
    "a=b;": lambda n: "a=b;" * (n // 4) + "!",
    "a=b;-leerzeichen": lambda n: "a=b; " * (n // 5),
    "schluessel-praefix": lambda n: "token" * (n // 5),
    "schluessel-worte": lambda n: "token " * (n // 6),
    "schluessel-offen": lambda n: "token=' " * (n // 8),
    "sid-doppelpunkt": lambda n: "sid: " * (n // 5),
    "klammern": lambda n: "[" * n,
    "klammern-gemischt": lambda n: "{[" * (n // 2),
    "klammern-verschachtelt": lambda n: "[{'a': [" * (n // 8) + "]}]" * (n // 8),
    "anfuehrungszeichen": lambda n: "'" * n,
    "anfuehrungszeichen-worte": lambda n: "'a" * (n // 2),
    "doppelt-rueckstrich": lambda n: '"\\' * (n // 2),
    "schema": lambda n: "ab://" * (n // 5),
    "at": lambda n: "a@" * (n // 2),
    "mail-fragmente": lambda n: "a@a." * (n // 4),
    "zugangsdaten": lambda n: "u:p@" * (n // 4),
    "punkte": lambda n: "1." * (n // 2),
    "doppelpunkte": lambda n: ":" * n,
    "hex-doppelpunkte": lambda n: "a:" * (n // 2),
    "base64-pfad": lambda n: "A1a/" * (n // 4),
    "base64-pfad-worte": lambda n: ("A1a/" * 5 + " ") * (n // 21),
    "punkt-token": lambda n: "Ab1." * (n // 4),
    "prozent": lambda n: "%3D" * (n // 3),
    "prozent-worte": lambda n: "a%3Db " * (n // 6),
    "abfrage": lambda n: "?a=" * (n // 3),
    "csi": lambda n: "\x1b[" * (n // 2),
    "osc-offen": lambda n: "\x1b]0;" * (n // 4),
    "suchpraefix": lambda n: "ytsearch5:" * (n // 10),
    "home": lambda n: "/home/" * (n // 6),
    "windows-home": lambda n: "C:\\Users\\" * (n // 9),
    "zeilen": lambda n: "\n" * n,
    "nullbreite": lambda n: "a\u200b" * (n // 2),
    "umlaute": lambda n: "ä " * (n // 2),
    "ziffern": lambda n: "1" * n,
    "kennungen": lambda n: ("1" * 17 + " ") * (n // 18),
    "bearer": lambda n: "Bearer " * (n // 7),
    "traceback-zeilen": lambda n: "KeyError: 'x'\n" * (n // 14),
}
HOSTILE_SIZES = (50, 500, 5_000, 20_000, 100_000, 1_000_000)
# Großzügig (CI-Rechner sind langsam), aber um Größenordnungen unter jedem quadratischen oder
# exponentiellen Verlauf: Die alte Fassung brauchte für 53 Zeichen 3,5 s, für 20 000 Zeichen 0,6 s.
HOSTILE_BUDGET = 1.5


@pytest.mark.parametrize("family", sorted(HOSTILE_FAMILIES))
def test_redaction_time_is_bounded_on_hostile_input(yp, family):
    make = HOSTILE_FAMILIES[family]
    functions = (
        yp.redact_log_text,
        yp._redact_traceback,
        lambda text: yp.log_exc(ValueError(text), hide=("a b", "token")),
        yp._short_error,
        lambda text: yp.RedactingFilter().filter(logging.LogRecord("yplayer", 30, __file__, 1, "%s", (text,), None)),
    )
    for size in HOSTILE_SIZES:
        text = make(size)
        for function in functions:
            started = time.perf_counter()
            function(text)
            elapsed = time.perf_counter() - started
            assert elapsed < HOSTILE_BUDGET, f"{family} mit {size} Zeichen: {elapsed:.2f} s"


def test_reported_exponential_inputs_return_immediately(yp):
    """Die gemeldeten Auslöser: 53 Zeichen kosteten 3,5 s, die Authorization-Form über 20 s."""
    started = time.perf_counter()
    for pairs in (16, 24, 40, 200):
        assert "\\a\\a" not in yp.redact_log_text('sid="' + "\\a" * pairs)
        yp.redact_log_text('Authorization: "' + "\\\\" * pairs + "x")
        yp.log_exc(RuntimeError('Discord hat die Verbindung beendet (sid="' + "\\a" * pairs + ")"))
    assert time.perf_counter() - started < 1.0


def test_no_pattern_sees_more_than_one_chunk(yp, monkeypatch):
    """Verteidigung in der Tiefe: die Eingabe jedes Musters ist begrenzt, egal wie lang der Text ist."""
    seen = []
    real = yp._redact_core

    def recording(text):
        seen.append(len(text))
        return real(text)

    monkeypatch.setattr(yp, "_redact_core", recording)
    yp.redact_log_text("wort " * 400_000)
    yp.redact_log_text("a=b; " * 400_000)
    yp.redact_log_text("x" * 2_000_000)
    assert seen and max(seen) <= yp.LOG_CHUNK_LEN
    assert sum(seen) <= 3 * (yp.LOG_TEXT_MAX_LEN + yp.LOG_CHUNK_LEN)


def test_record_is_redacted_only_once(yp, log_file, monkeypatch):
    calls = []
    real = yp._redact_log_text

    def counting(text, *args, **kwargs):
        calls.append(text)
        return real(text, *args, **kwargs)

    monkeypatch.setattr(yp, "_redact_log_text", counting)
    yp.setup_logging(debug=True)                    # Logger-Filter + Datei-Handler + stderr-Handler
    yp.log.warning("einmal %s", "bitte")
    assert calls == ["einmal bitte"]
    record = logging.LogRecord("yplayer", logging.INFO, __file__, 1, "token=%s", ("aBcD1234efgh",), None)
    filt = yp.RedactingFilter()
    assert filt.filter(record) and filt.filter(record)
    assert record.getMessage() == "token=[geschwärzt]"


# -----------------------------------------------------------------------------
# Befund 10: stderr (Debug-Starter) ist geschwärzt
# -----------------------------------------------------------------------------
def test_eprint_redacts_and_tolerates_missing_stderr(yp, capsys, monkeypatch):
    yp._eprint(f"Fehler: SAPISID={SAPISID}\nzweite Zeile \x1b[31m")
    err = capsys.readouterr().err
    assert err.startswith("[YPlayer] Fehler: SAPISID=[geschwärzt]\\nzweite Zeile") and err.count("\n") == 1
    assert SAPISID not in err and "\x1b" not in err
    monkeypatch.setattr(sys, "stderr", None)        # pythonw / gepackter Build ohne Konsole
    yp._eprint("niemand hört zu")
    yp._eprint_traceback(ValueError, ValueError("x"), None)

    class Kaputt:
        def write(self, text):
            raise OSError("Konsole weg")

    monkeypatch.setattr(sys, "stderr", Kaputt())
    yp._eprint("auch das stört nicht")


def test_file_errors_reach_stderr_redacted(yp, tmp_path, capsys, monkeypatch):
    def failing_replace(src, dst):
        raise OSError(13, f"Zugriff verweigert für token={SAPISID}", "/home/fremder/x.json")

    monkeypatch.setattr(yp.os, "replace", failing_replace)
    assert yp.save_json(tmp_path / "x.json", {"a": 1}) is False
    err = capsys.readouterr().err
    assert "Fehler beim Speichern von x.json" in err
    assert SAPISID not in err and "fremder" not in err


def test_default_excepthook_output_is_redacted(yp, log_file, capsys, monkeypatch):
    monkeypatch.setattr(sys, "excepthook", sys.__excepthook__)
    monkeypatch.setattr(threading, "excepthook", threading.__excepthook__)
    yp.setup_logging()
    try:
        raise KeyError(TITLE)
    except KeyError:
        sys.excepthook(*sys.exc_info())
    err = capsys.readouterr().err
    assert "Traceback (most recent call last)" in err and "KeyError: '[…]'" in err
    assert TITLE not in err

    def die():
        raise RuntimeError(f"cookie SID={SAPISID}; HSID=x in {os.path.expanduser('~')}/geheim")

    thread = threading.Thread(target=die, name="arbeiter\nINFO gefälscht")
    thread.start()
    thread.join()
    err = capsys.readouterr().err
    assert "Exception in thread arbeiter\\nINFO gefälscht:" in err and "RuntimeError: cookie SID=[geschwärzt]" in err
    assert SAPISID not in err and os.path.expanduser("~") not in err


def test_custom_previous_excepthook_is_still_called(yp, log_file, monkeypatch):
    seen = []
    monkeypatch.setattr(sys, "excepthook", lambda *args: seen.append(args[0]))
    yp.setup_logging()
    sys.excepthook(ValueError, ValueError("x"), None)
    assert seen == [ValueError]
