"""Lückenschluss nach Mutationstests: Bild-URLs, Bild-Abruf und -Dekodierung, Cache-Namen, Video-IDs."""
import decimal
import fractions
import struct
import urllib.request
import uuid
import zlib

import pytest

VID = "dQw4w9WgXcQ"
URL = "https://i.ytimg.com/vi/x/hq.jpg"


def _png_chunk(kind, payload):
    return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", zlib.crc32(kind + payload))


def _png(width, height):
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)       # 8 Bit Graustufen
    raw = b"".join(b"\0" + b"\0" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr)
            + _png_chunk(b"IDAT", zlib.compress(raw)) + _png_chunk(b"IEND", b""))


PNG = _png(8, 8)


class FakeResponse:
    def __init__(self, data, url=URL, headers=None, max_chunk=None):
        self._data = data
        self._pos = 0
        self._url = url
        self.headers = headers if headers is not None else {}
        self.max_chunk = max_chunk
        self.reads = []

    def read(self, amt=None):
        self.reads.append(amt)
        if amt is None:
            amt = len(self._data)
        if self.max_chunk is not None:
            amt = min(amt, self.max_chunk)
        chunk = self._data[self._pos:self._pos + amt]
        self._pos += len(chunk)
        return chunk

    def geturl(self):
        return self._url

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def opener(yp, monkeypatch):
    """Ersetzt den https-Opener; `opener.response` wird geliefert, Aufrufe werden protokolliert."""
    class Fake:
        response = None
        calls = []

        def __call__(self, req, timeout=None):
            self.calls.append((req.full_url, timeout))
            return self.response

    fake = Fake()
    fake.calls = []
    monkeypatch.setattr(yp._IMAGE_OPENER, "open", fake)
    return fake


# ----------------------------------------------------------------------------
# Erlaubnislisten und Grenzwerte
# ----------------------------------------------------------------------------
def test_image_allowlists_and_limits_are_pinned(yp):
    # Jede Erweiterung dieser Listen vergrößert die Angriffsfläche und muss bewusst geschehen
    assert yp.IMAGE_HOST_SUFFIXES == ("ytimg.com", "ggpht.com", "googleusercontent.com", "youtube.com", "gstatic.com")
    assert yp.DISCORD_AVATAR_HOSTS == ("cdn.discordapp.com",)
    assert yp.IMAGE_FORMATS == frozenset({"jpeg", "jpg", "png", "webp", "gif"})
    assert yp._YOUTUBE_HOSTS == {"youtube.com", "music.youtube.com", "youtube-nocookie.com", "youtu.be"}
    assert yp.IMAGE_MAX_BYTES == 5 * 1024 * 1024
    assert yp.MAX_AVATAR_BYTES == 5 * 1024 * 1024
    assert yp.IMAGE_MAX_DIMENSION == 4096
    assert yp.IMAGE_ALLOC_LIMIT_MB == 128
    assert yp.IMAGE_MAX_REDIRECTS == 3
    assert yp._ImageRedirectHandler.max_redirections == 3


@pytest.mark.parametrize("host", [None, "", 5, b"i.ytimg.com", ["i.ytimg.com"]])
def test_allowed_image_host_rejects_non_text(yp, host):
    assert yp._is_allowed_image_host(host) is False


def test_image_opener_is_built_with_https_and_redirect_check_only(yp):
    opener = yp._build_image_opener()
    assert isinstance(opener, urllib.request.OpenerDirector)
    assert isinstance(yp._IMAGE_OPENER, urllib.request.OpenerDirector)
    kinds = {type(h).__name__ for h in opener.handlers}
    assert {"HTTPSHandler", "_ImageRedirectHandler"} <= kinds
    assert not kinds & {"HTTPHandler", "FileHandler", "FTPHandler", "DataHandler", "HTTPRedirectHandler"}


# ----------------------------------------------------------------------------
# Dekodieren
# ----------------------------------------------------------------------------
def test_one_pixel_image_is_valid(yp, qapp):
    img = yp._decode_image(_png(1, 1))
    assert img is not None and (img.width(), img.height()) == (1, 1)
    assert yp._decode_image(_png(1, 7)) is not None and yp._decode_image(_png(7, 1)) is not None


@pytest.mark.parametrize("width,height,ok", [
    (4096, 1, True), (1, 4096, True), (4097, 1, False), (1, 4097, False),
])
def test_dimension_limit_is_inclusive(yp, qapp, width, height, ok):
    assert (yp._decode_image(_png(width, height)) is not None) is ok


def test_byte_limit_of_decoder_and_cache_is_inclusive(yp, qapp, monkeypatch, tmp_path):
    cached = tmp_path / "bild.png"
    cached.write_bytes(PNG)
    monkeypatch.setattr(yp, "IMAGE_MAX_BYTES", len(PNG))
    assert yp._decode_image(PNG) is not None
    assert yp._read_cached_image(cached) == PNG and cached.exists()
    monkeypatch.setattr(yp, "IMAGE_MAX_BYTES", len(PNG) - 1)
    assert yp._decode_image(PNG) is None
    assert yp._read_cached_image(cached) is None
    assert not cached.exists()          # zu große Cache-Datei wird verworfen


def test_read_cached_image_tolerates_unreadable_path(yp):
    class Broken:
        def is_file(self):
            raise OSError("Ein-/Ausgabefehler")

    assert yp._read_cached_image(Broken()) is None


# ----------------------------------------------------------------------------
# Abruf
# ----------------------------------------------------------------------------
def test_fetch_uses_a_positive_socket_timeout_and_the_normalised_url(yp, qapp, opener):
    opener.response = FakeResponse(PNG)
    assert yp._fetch_image_bytes("//i.ytimg.com/vi/x/hq.jpg") == PNG
    (url, timeout), = opener.calls
    assert url == URL
    assert 0 < timeout <= yp.IMAGE_FETCH_DEADLINE


def test_content_length_is_not_trusted_for_encoded_responses(yp, qapp, opener):
    # Mit Content-Encoding nennt Content-Length die komprimierte Größe
    opener.response = FakeResponse(PNG, headers={"Content-Encoding": "gzip", "Content-Length": "5"})
    assert yp._fetch_image_bytes(URL) == PNG
    opener.response = FakeResponse(PNG, headers={"Content-Length": "5"})
    assert yp._fetch_image_bytes(URL) is None
    opener.response = FakeResponse(PNG, headers={"Content-Length": str(len(PNG))})
    assert yp._fetch_image_bytes(URL) == PNG


def test_announced_oversize_is_rejected_without_reading_the_body(yp, qapp, opener):
    opener.response = FakeResponse(PNG, headers={"Content-Length": str(len(PNG))})
    assert yp._fetch_image_bytes(URL, max_bytes=len(PNG) - 1) is None
    assert opener.response.reads == []
    opener.response = FakeResponse(PNG, headers={"Content-Length": str(len(PNG))})
    assert yp._fetch_image_bytes(URL, max_bytes=len(PNG)) == PNG       # genau am Limit: erlaubt


@pytest.mark.parametrize("chunk", [None, 1, 7])
def test_unannounced_oversize_is_rejected_even_when_the_prefix_is_a_valid_image(yp, qapp, opener, chunk):
    # Ein PNG mit angehängten Daten bleibt dekodierbar: das Limit muss trotzdem greifen
    body = PNG + b"\0" * 500
    limit = len(PNG) + 6
    opener.response = FakeResponse(body, max_chunk=chunk)
    assert yp._fetch_image_bytes(URL, max_bytes=limit) is None
    # höchstens ein Byte über das Limit hinaus gelesen
    assert opener.response._pos <= limit + 1
    opener.response = FakeResponse(body[:limit], max_chunk=chunk)
    assert yp._fetch_image_bytes(URL, max_bytes=limit) == body[:limit]


def test_limit_reached_exactly_at_a_chunk_boundary_still_detects_more_data(yp, qapp, opener):
    limit = len(PNG) + 6
    opener.response = FakeResponse(PNG + b"\0" * 500, max_chunk=limit)
    assert yp._fetch_image_bytes(URL, max_bytes=limit) is None


# ----------------------------------------------------------------------------
# Cache-Dateinamen
# ----------------------------------------------------------------------------
def test_cache_file_stem_boundaries(yp):
    assert yp._cache_file_stem("a" * 120) == "a" * 120
    long_id = "a" * 121
    assert yp._cache_file_stem(long_id) == "a" * 80 + "_" + uuid.uuid5(uuid.NAMESPACE_URL, long_id).hex
    assert yp._cache_file_stem("a/b") == "a_b_" + uuid.uuid5(uuid.NAMESPACE_URL, "a/b").hex
    assert yp._cache_file_stem("a_b") == "a_b"
    assert yp._cache_file_stem(VID) == VID


# ----------------------------------------------------------------------------
# Video-IDs aus URLs
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("query", [None, 5, b"https://youtu.be/dQw4w9WgXcQ", ["x"]])
def test_video_id_extraction_rejects_non_text(yp, query):
    assert yp._extract_youtube_video_id(query) is None


@pytest.mark.parametrize("query,expected", [
    (f"https://www.youtube.com/v/{VID}", VID),
    (f"https://www.youtube-nocookie.com/embed/{VID}", VID),
    (f"youtube.com/shorts/{VID}?feature=share", VID),
    (f"https://m.youtube.com/live/{VID}", VID),
    (f"  https://youtu.be/{VID}  ", VID),
    (f"hör dir https://youtu.be/{VID} an", None),           # Freitext mit Leerzeichen ist eine Suche
    (f"https://www.youtube.com/channel/{VID}", None),       # zweites Segment ist nicht immer eine Video-ID
    (f"https://www.youtube.com/playlist/{VID}", None),
    ("https://www.youtube.com/shorts", None),
    ("https://www.youtube.com/embed/", None),
    (f"https://www.youtube.com/watch?list={VID}", None),
    (f"https://youtube.com.evil.example/watch?v={VID}", None),
])
def test_video_id_extraction_by_url_shape(yp, query, expected):
    assert yp._extract_youtube_video_id(query) == expected


# ----------------------------------------------------------------------------
# Discord-Sitzung und -ID
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("value", [
    decimal.Decimal("123"), fractions.Fraction(123), 12.0, True, False, None, b"123", ["123"], "", "-5", -5,
    "1" * 21, 10 ** 20,
])
def test_discord_id_must_be_a_digit_string_or_int(yp, value):
    assert yp.is_valid_discord_id(value) is False


def test_discord_id_accepts_snowflakes(yp):
    assert yp.is_valid_discord_id("1474703271959465994") and yp.is_valid_discord_id(1474703271959465994)
    assert yp.is_valid_discord_id("0") and yp.is_valid_discord_id("9" * 20)


def test_clear_discord_session_reports_but_survives_a_failed_delete(yp, monkeypatch, tmp_path, capsys):
    blocker = tmp_path / "discord_session.json"
    blocker.mkdir()                     # unlink() auf ein Verzeichnis scheitert
    monkeypatch.setattr(yp, "DISCORD_SESSION_FILE", blocker)
    yp.clear_discord_session()
    assert blocker.exists()
    # Meldungen gehen geschwärzt nach stderr (stdout bleibt leer), mit Typ und Auszug des Fehlers
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("[YPlayer] Fehler beim Löschen der Discord-Sitzung: ")
    assert captured.err.count("\n") == 1 and "Error" in captured.err.split(": ")[1]


# ----------------------------------------------------------------------------
# Zweite Runde
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("stamp,kept", [
    (0, False), (1, True), (1_767_139_200, True), (10 ** 11 - 1, True), (10 ** 11, False), (10 ** 12, False),
    (-5, False), (True, False), (1.5, False), ("1767139200", False),
])
def test_discord_session_login_time_must_be_a_plausible_integer(yp, monkeypatch, tmp_path, stamp, kept):
    monkeypatch.setattr(yp, "DISCORD_SESSION_FILE", tmp_path / "discord_session.json")
    assert yp.save_discord_session({"id": "123", "username": "erika", "logged_in_at": stamp})
    user = yp.load_discord_session()
    assert user["id"] == "123"
    assert ("logged_in_at" in user) is kept
    if kept:
        assert user["logged_in_at"] == stamp


def test_discord_avatar_download_is_quiet_on_success_and_reports_failure(yp, qapp, opener, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(yp, "CACHE_THUMBS", tmp_path)
    opener.response = FakeResponse(PNG, url="https://cdn.discordapp.com/embed/avatars/3.png")
    assert yp.download_discord_avatar("123", None) == str(tmp_path / "discord_avatar_123.png")
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == ""
    opener.response = FakeResponse(b"kein Bild", url="https://cdn.discordapp.com/embed/avatars/3.png")
    assert yp.download_discord_avatar("123", None) == str(tmp_path / "discord_avatar_123.png")     # alter Cache
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err == "[YPlayer] Discord-Avatar Download fehlgeschlagen.\n"
    assert yp.download_discord_avatar("456", None) is None


def test_scaled_decode_keeps_at_least_one_pixel_per_edge(yp, qapp):
    wide = yp._decode_image(_png(4096, 1), max_edge=64)
    assert wide is not None and (wide.width(), wide.height()) == (64, 1)
    tall = yp._decode_image(_png(1, 4096), max_edge=64)
    assert tall is not None and (tall.width(), tall.height()) == (1, 64)
    assert yp._is_valid_image(_png(4096, 1)) is True
    small = yp._decode_image(_png(64, 32), max_edge=64)
    assert (small.width(), small.height()) == (64, 32)          # passt schon: unverändert
    big = yp._decode_image(_png(128, 64), max_edge=64)
    assert (big.width(), big.height()) == (64, 32)


def test_fetch_hands_its_host_list_to_the_redirect_check(yp, qapp, monkeypatch):
    seen = []

    def fake_open(req, timeout=None):
        seen.append(req)
        return FakeResponse(PNG, url=req.full_url)

    monkeypatch.setattr(yp._IMAGE_OPENER, "open", fake_open)
    url = "https://cdn.discordapp.com/embed/avatars/1.png"
    assert yp._fetch_image_bytes(url, hosts=yp.DISCORD_AVATAR_HOSTS) == PNG
    req = seen[0]
    assert req.yplayer_image_hosts == yp.DISCORD_AVATAR_HOSTS
    # ... und der Handler lässt mit dieser Anfrage nur Ziele derselben Liste zu
    handler = yp._ImageRedirectHandler()
    with pytest.raises(yp.urllib.error.HTTPError) as refused:
        handler.redirect_request(req, None, 302, "Found", {}, "https://i.ytimg.com/vi/x/hq.jpg")
    assert refused.value.code == 302 and refused.value.url == url
    assert "nicht erlaubte Adresse" in str(refused.value)
    follow = handler.redirect_request(req, None, 302, "Found", {}, "https://cdn.discordapp.com/embed/avatars/2.png")
    assert follow.full_url == "https://cdn.discordapp.com/embed/avatars/2.png"
    assert follow.yplayer_image_hosts == yp.DISCORD_AVATAR_HOSTS


def test_google_avatar_path_that_cannot_be_resolved_is_rejected(yp, monkeypatch, tmp_path):
    monkeypatch.setattr(yp, "CACHE_THUMBS", tmp_path)
    good = str(tmp_path / "google_avatar_abc.png")
    assert yp._safe_google_avatar_path(good) == yp.Path(good)

    def broken(self, *args, **kwargs):
        raise RuntimeError("Symlink-Schleife")

    monkeypatch.setattr(yp.Path, "resolve", broken)
    assert yp._safe_google_avatar_path(good) is None


@pytest.mark.parametrize("query", [
    f"youtu.be/{VID}?t=1 und mehr Text",        # Leerzeichen: das ist eine Suchanfrage
    f"youtube.com/watch?v={VID}&x=a b",
    "http://[::1",                              # nicht zerlegbare URL
    "https://[youtube.com/watch?v=" + VID,
])
def test_video_id_extraction_treats_free_text_and_broken_urls_as_search(yp, query):
    assert yp._extract_youtube_video_id(query) is None
