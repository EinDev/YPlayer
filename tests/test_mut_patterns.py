"""Lückenschluss nach Mutationstests: Muster und Zeichenklassen der Prüfungen (IDs, Hosts, URLs, Schwärzung).

Die Mutanten dazu sind handgeschrieben (aufgeweichte Regex, fullmatch -> match, entfernte Alternativen):
genau die Art Änderung, die bei einer "kleinen Vereinfachung" eines Musters unbemerkt bliebe.
"""
import os
import struct
import zlib

import pytest

VID = "dQw4w9WgXcQ"
HASH = "0123456789abcdef0123456789abcdef"
R = "[geschwärzt]"


def _png_chunk(kind, payload):
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


PNG = (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 4, 4, 8, 0, 0, 0, 0))
       + _png_chunk(b"IDAT", zlib.compress(b"\0" * 20)) + _png_chunk(b"IEND", b""))


# ----------------------------------------------------------------------------
# Titel- und Video-IDs
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("ch", list("./\\ %?&#=+:;,*~'\"<>|$!@()[]{}^`") + ["\n", "\t", "\x00", "ä", "\u202e"])
def test_track_id_alphabet_excludes_every_special_character(yp, ch):
    assert yp.is_valid_track_id(f"abcde{ch}fghij") is False
    assert yp.is_valid_track_id(f"{ch}bcdefghijk") is False
    assert yp.is_valid_track_id(f"abcdefghij{ch}") is False


def test_track_id_alphabet_is_exactly_the_url_safe_base64_set(yp):
    import string
    allowed = string.ascii_letters + string.digits + "_-"
    for ch in allowed:
        assert yp.is_valid_track_id(ch * 11)
    assert yp.TRACK_ID_RE.pattern == "[A-Za-z0-9_-]{11}"
    assert yp._VIDEO_ID_RE is yp.TRACK_ID_RE


def test_log_id_rejects_longer_identifiers(yp):
    assert yp.log_id(VID) == VID
    assert yp.log_id(VID + "X") == "<ungültige ID>"
    assert yp.log_id(VID[:-1]) == "<ungültige ID>"


@pytest.mark.parametrize("query", [
    f"https://youtu.be/{VID}XYZ",                   # längeres Segment ist keine Video-ID
    f"https://www.youtube.com/watch?v={VID}XYZ",
    f"https://www.youtube.com/shorts/{VID}.mp4",
    f"ftp://youtube.com/watch?v={VID}",             # nur http(s) gilt als URL-Schema
    f"file://youtube.com/watch?v={VID}",
    f"javascript://youtube.com/watch?v={VID}",
])
def test_video_id_extraction_rejects_near_misses(yp, query):
    assert yp._extract_youtube_video_id(query) is None


def test_video_id_extraction_accepts_http_and_mixed_case_scheme(yp):
    assert yp._extract_youtube_video_id(f"http://youtu.be/{VID}") == VID
    assert yp._extract_youtube_video_id(f"HTTPS://YouTu.be/{VID}") == VID


# ----------------------------------------------------------------------------
# Discord: IDs, Avatar-Hash, Cache-Pfad
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("uid", ["123/../../x", "123\n", "123 ", "12a", "1.5", "１２３", "", "1" * 21])
def test_discord_avatar_cache_path_requires_a_pure_snowflake(yp, uid):
    assert yp.discord_avatar_cache_path(uid) is None
    assert yp.is_valid_discord_id(uid) is False
    assert yp.sanitize_discord_user({"id": uid, "username": "x"}) is None


def test_discord_avatar_cache_path_for_valid_id(yp):
    assert yp.discord_avatar_cache_path("123") == yp.CACHE_THUMBS / "discord_avatar_123.png"
    assert yp.discord_avatar_cache_path(123) == yp.CACHE_THUMBS / "discord_avatar_123.png"


@pytest.mark.parametrize("avatar", [
    "abc/../../x", "abc.png", "a" * 65, "abc def", "abc\n", "", None, 5, "ä" * 8,
])
def test_sanitize_user_drops_avatar_values_that_are_not_a_plain_token(yp, avatar):
    assert yp.sanitize_discord_user({"id": "1", "username": "x", "avatar": avatar})["avatar"] is None


def test_sanitize_user_keeps_plain_avatar_tokens(yp):
    for avatar in ("a_" + HASH, HASH, "a" * 64, "A1_b"):
        assert yp.sanitize_discord_user({"id": "1", "username": "x", "avatar": avatar})["avatar"] == avatar


@pytest.mark.parametrize("avatar_hash,custom", [
    (HASH, True), ("a_" + HASH, True), (HASH.upper(), True),
    (HASH + "0", False),                    # 33 Zeichen
    (HASH[:-1], False),
    (HASH + "/../../../evil", False),       # gültiger Anfang, dann Pfadanteile
    (HASH + "?size=4096", False),
    ("b_" + HASH, False),
    (HASH[:-1] + "g", False),
])
def test_discord_avatar_url_uses_only_exact_hashes(yp, qapp, monkeypatch, tmp_path, avatar_hash, custom):
    requested = []

    class Response:
        headers = {}

        def __init__(self, url):
            self._url, self._data = url, PNG

        def read(self, amt=None):
            data, self._data = self._data, b""
            return data

        def geturl(self):
            return self._url

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake_open(req, timeout=None):
        requested.append(req.full_url)
        return Response(req.full_url)

    monkeypatch.setattr(yp, "CACHE_THUMBS", tmp_path)
    monkeypatch.setattr(yp._IMAGE_OPENER, "open", fake_open)
    assert yp.download_discord_avatar("1234567", avatar_hash) == str(tmp_path / "discord_avatar_1234567.png")
    expected = (f"https://cdn.discordapp.com/avatars/1234567/{avatar_hash}.png?size=128" if custom
                else "https://cdn.discordapp.com/embed/avatars/2.png")
    assert requested == [expected]


# ----------------------------------------------------------------------------
# Bild-URLs und Hosts
# ----------------------------------------------------------------------------
def test_allowed_image_host_ignores_case(yp):
    assert yp._is_allowed_image_host("I.YTIMG.COM") is True
    assert yp._is_allowed_image_host("YTIMG.com") is True


@pytest.mark.parametrize("url", [
    "https://i.ytimg.com/a\\b.jpg",
    "https://i.ytimg.com\\.evil.example/a.jpg",
    "https://i.ytimg.com/a b.jpg",
    "https://i.ytimg.com/a\tb.jpg",
    "https://i.ytimg.com/a\nb.jpg",
    "https://i.ytimg.com/a\x7fb.jpg",
    "https://i.ytimg.com/a\x00b.jpg",
    "https://user@i.ytimg.com/a.jpg",
    "https://user:pw@i.ytimg.com/a.jpg",
    "https://evil.example@i.ytimg.com/a.jpg",
    "https://i.ytimg.com:80/a.jpg",
    "https://i.ytimg.com:8443/a.jpg",
    "https://i.ytimg.com:444/a.jpg",
    "https://i.ytimg.com:0/a.jpg",
])
def test_image_url_with_odd_characters_userinfo_or_port_is_rejected(yp, url):
    assert yp._normalize_image_url(url) == ""


def test_image_url_plain_and_with_default_port_is_accepted(yp):
    assert yp._normalize_image_url("https://i.ytimg.com/vi/x/hq.jpg") == "https://i.ytimg.com/vi/x/hq.jpg"
    assert yp._normalize_image_url("https://i.ytimg.com:443/vi/x/hq.jpg") == "https://i.ytimg.com:443/vi/x/hq.jpg"
    assert yp._normalize_image_url("  //lh3.googleusercontent.com/a=s96 ") == "https://lh3.googleusercontent.com/a=s96"


@pytest.mark.parametrize("bad", ["<", ">", '"', " ", "\\", "é", "\x7f", "\x1f", "\u200b"])
def test_discord_image_url_rejects_markup_non_ascii_and_control_characters(yp, bad):
    assert yp._is_discord_image_url(f"https://i.ytimg.com/vi/a{bad}b/hq.jpg") is False


def test_short_error_replaces_the_delete_character(yp):
    assert yp._short_error("a\x7fb\x00c\x1fd") == "a b c d"


# ----------------------------------------------------------------------------
# Schwärzung: jede Alternative der Muster einzeln
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("header", [
    "Proxy-Authorization", "Authorization", "Set-Cookie", "Cookie", "X-Goog-Visitor-Id",
    "X-YouTube-Identity-Token", "X-Goog-PageId",
])
def test_every_secret_header_is_redacted_even_with_a_short_value(yp, header):
    # kurze Werte: keine der Längen-Heuristiken greift, nur der Name der Kopfzeile
    assert yp.redact_log_text(f"{header}: kurz7") == f"{header}: {R}"
    assert yp.redact_log_text(f"gesendet '{header.lower()}': 'kurz7', 'accept': '*/*'") == (
        f"gesendet '{header.lower()}': {R}, 'accept': '*/*'")


@pytest.mark.parametrize("key", [
    "SID", "HSID", "SIDCC", "SIDTS", "__Secure-1PSIDTS", "access_token", "client_secret", "password", "Passwort",
    "passwd", "nonce", "signature", "api_key", "apikey", "api-key", "sig", "lsig", "LOGIN_INFO",
    "VISITOR_INFO1_LIVE", "VISITOR_PRIVACY_METADATA", "visitor_data", "YSC", "__Secure-ENID", "__Host-GAPS",
])
def test_every_named_secret_is_redacted_even_with_a_short_value(yp, key):
    assert yp.redact_log_text(f"Wert {key}=kurz7 abgelehnt") == f"Wert {key}={R} abgelehnt"
    assert "kurz7" not in yp.redact_log_text(f'{{"{key}": "kurz7"}}')


@pytest.mark.parametrize("scheme", ["Bearer", "Basic", "SAPISIDHASH", "SAPISID1PHASH", "SAPISID3PHASH", "bearer"])
def test_every_authorization_scheme_is_redacted(yp, scheme):
    assert yp.redact_log_text(f"gesendet: {scheme} kurz7, weiter") == f"gesendet: {scheme} {R}, weiter"


def test_discord_mfa_token_is_redacted(yp):
    assert yp.redact_log_text("Token mfa.AbCdEfGhIjKlMnOpQrStUvWx im Feld") == f"Token {R} im Feld"


def test_uuid_is_redacted_in_upper_case_too(yp):
    assert yp.redact_log_text("Kennung 3F2B8C1E-9A4D-4E7F-B6A5-0C1D2E3F4A5B.") == f"Kennung {R}."
    # hinter einem Schlüsselwort ("nonce war …") gehört auch das Satzzeichen zum geschwärzten Wert
    assert yp.redact_log_text("nonce war 3F2B8C1E-9A4D-4E7F-B6A5-0C1D2E3F4A5B.") == f"nonce war {R}"


@pytest.mark.parametrize("text,redacted", [
    ("1" * 31, False), ("1" * 32, True), ("12345678" * 5, True),                    # nur Ziffern: Hex-Regel ab 32
    ("Zx9vB2nM4cQ", False), ("Zx9vB2nM4cQ7", True),                                 # gemischt, wortlos: ab 12 (11 = Video-ID)
    ("Zx9vB2nM4cQ7wE1rAzY8uT3", True), ("Zx9vB2nM4cQ7wE1rAzY8uT3i", True),
    ("Konfiguration12", False), ("DownloadWorker12", False), ("VerbindungFehlgeschlag42", False),   # Wörter mit Ziffern bleiben
    ("abc123xyz78", False), ("abc123xyz789", True),                                 # wortlos mit Ziffern: ab 12 (Sprachmodell)
    ("xQzRtPlKmNbVcXw", False), ("xQzRtPlKmNbVcXwJ", True),                         # ohne Ziffern: ab 16
    ("cafe123cafe1234", False), ("cafe1234cafe1234", True),                         # kurze Hex-Werte: ab 16
    ("abc123xyz789" * 2 + "ghijk12", True), ("abc123xyz789" * 2 + "ghijk123", True),    # auch ohne Großbuchstaben
    ("aB3dE5/gH7jK", False), ("aB3dE5/gH7jK9", True),                               # Base64 mit "/": ab 12 ...
    ("aB3d/E5g/H7jK9", True), ("aB3d/E5g/H7j/K9", False),                           # ... bei höchstens 3 Abschnitten
    ("aB3d/E5gH/7jK9/mN4b/V6cX8zQ", False), ("aB3d/E5gH/7jK9/mN4b/V6cX8zQ1", True),     # sonst ab 24
    ("aB3dE5gH7jK9/mN4bV6cX8zQ1/wE3rT5yU7iO", True),
    ("aB3dE5gH7jK9/mN4bV6cX8zQ1/wE3rT5yU7iO9/p", True),
])
def test_length_thresholds_of_the_opaque_value_rules(yp, text, redacted):
    result = yp.redact_log_text(f"Wert {text} Ende")
    assert result == (f"Wert {R} Ende" if redacted else f"Wert {text} Ende")


def test_short_email_address_is_redacted(yp):
    assert yp.redact_log_text("Konto ab@example.org fehlt") == "Konto [E-Mail] fehlt"
    assert yp.redact_log_text("Konto a@b.de fehlt") == "Konto [E-Mail] fehlt"


@pytest.mark.parametrize("url,expected", [
    (f"https://www.youtube.com/watch?v={VID}XXXXX", "https://www.youtube.com/watch?…"),     # zu lang: keine Video-ID
    (f"https://www.youtube.com/watch?v={VID}%26token%3Dabc", "https://www.youtube.com/watch?…"),
    (f"https://www.youtube.com/watch?t=1&v={VID}#x", f"https://www.youtube.com/watch?v={VID}"),
    (f"https://www.youtube.com/watch?v={VID}", f"https://www.youtube.com/watch?v={VID}"),
])
def test_only_an_exact_video_id_survives_url_redaction(yp, url, expected):
    assert yp.redact_log_text(url) == expected


def test_ansi_sequences_with_several_parameters_are_removed(yp):
    assert yp.redact_log_text("\x1b[1;31;40mFehler\x1b[0m") == "Fehler"
    assert yp._short_error("\x1b[?25l\x1b[1;31mERROR: ERROR: kaputt\x1b[0m") == "kaputt"


def test_newlines_in_messages_cannot_forge_log_lines(yp):
    import logging
    record = logging.LogRecord("yplayer", logging.INFO, __file__, 1, "Titel: %s", ("a\r\n2027-01-01 INFO gefälscht",), None)
    yp.RedactingFilter().filter(record)
    assert record.getMessage() == "Titel: a\\r\\n2027-01-01 INFO gefälscht"


# ----------------------------------------------------------------------------
# Protokolldatei und DPAPI
# ----------------------------------------------------------------------------
@pytest.mark.skipif(os.name != "posix", reason="Eigentümerprüfung nur unter POSIX")
def test_log_handler_refuses_a_file_owned_by_someone_else(yp, tmp_path, monkeypatch):
    path = tmp_path / "yplayer.log"
    path.write_text("fremd\n")
    real = os.geteuid()
    monkeypatch.setattr(yp.os, "geteuid", lambda: real + 1)
    with pytest.raises(OSError, match="gehört nicht"):
        yp.PrivateRotatingFileHandler(str(path), maxBytes=1000, backupCount=1, encoding="utf-8")
    assert path.read_text() == "fremd\n"


def test_dpapi_parameters_are_pinned(yp):
    # Eine geänderte Entropie machte gespeicherte Sitzungen unlesbar; ohne UI_FORBIDDEN könnte Windows nachfragen
    assert yp._DPAPI_ENTROPY == b"YPlayer/google-session/v1"
    assert yp._CRYPTPROTECT_UI_FORBIDDEN == 0x1
    assert (yp.KEYRING_SERVICE, yp.KEYRING_ENTRY) == ("YPlayer", "google-session")
