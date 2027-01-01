"""Lückenschluss nach Mutationstests: Start/Argumente, Dateiablage, Cookie-Filter, Sitzungsablage.

Jeder Test hier tötet mindestens einen Mutanten, den die übrige Suite überleben ließ
(z. B. eine gelöschte Prüfung, eine verschobene Grenze oder ein entferntes chmod).
"""
import os
import stat
import sys
import threading
import time
import types

import pytest

posix_only = pytest.mark.skipif(os.name != "posix", reason="POSIX-Dateirechte")
HEADERS = {"cookie": "__Secure-3PAPISID=geheim; SID=1", "x-goog-authuser": "0"}


def _mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def _names(directory):
    return sorted(p.name for p in directory.iterdir())


# ----------------------------------------------------------------------------
# Start: Einstiegspunkt, Venv-Wechsel, --debug, Paketversion
# ----------------------------------------------------------------------------
def test_entry_point_detection_survives_unresolvable_paths(yp, monkeypatch):
    monkeypatch.setitem(sys.modules, "__main__", types.SimpleNamespace(__file__="/irgendwo/YPlayer.py"))

    def broken_realpath(path, *args, **kwargs):
        raise ValueError("embedded null byte")

    monkeypatch.setattr(yp.os.path, "realpath", broken_realpath)
    assert yp._is_app_entry_point() is False


@posix_only
def test_venv_reexec_is_skipped_when_paths_cannot_be_resolved(yp, tmp_path, monkeypatch):
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    python = venv / "bin" / "python3"
    python.write_text("#!/bin/sh\n")
    python.chmod(0o755)
    # Gegenprobe: ohne Störung würde in dieses Venv gewechselt
    assert yp._venv_python_for_reexec(str(venv), "/usr", {}, True) == str(python)

    def broken_realpath(path, *args, **kwargs):
        raise OSError("Symlink-Schleife")

    monkeypatch.setattr(yp.os.path, "realpath", broken_realpath)
    assert yp._venv_python_for_reexec(str(venv), "/usr", {}, True) is None


@pytest.mark.parametrize("value,expected", [
    ("1", True), ("true", True), ("yes", True), ("on", True), (" YES ", True), ("On", True), ("TRUE", True),
    ("", False), ("0", False), ("no", False), ("off", False), ("2", False), ("yess", False), ("o", False),
])
def test_debug_env_accepts_exactly_the_documented_values(yp, value, expected):
    assert yp.debug_logging_requested(["YPlayer.py"], {yp.LOG_DEBUG_ENV: value}) is expected


def test_debug_flag_is_only_read_from_the_arguments_not_the_program_name(yp):
    assert yp.debug_logging_requested(["YPlayer.py", "--debug"], {}) is True
    assert yp.debug_logging_requested(["--debug"], {}) is False


def test_package_version_of_missing_package_is_a_readable_placeholder(yp):
    assert yp._package_version("yplayer-dieses-paket-gibt-es-nicht") == "unbekannt"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Qt-Plattformwahl nur unter Linux")
@pytest.mark.parametrize("preset,expected", [(None, "wayland;xcb"), ("offscreen", "offscreen")])
def test_main_prefers_wayland_but_respects_an_explicit_platform(yp, qapp, monkeypatch, preset, expected):
    class FakeApp:
        def __init__(self, argv):
            self.argv = argv

        def setApplicationName(self, name):
            pass

        def setWindowIcon(self, icon):
            pass

        def setFont(self, font):
            pass

        def exec(self):
            return 0

    class FakeWindow:
        def show(self):
            pass

    monkeypatch.setattr(yp, "QApplication", FakeApp)
    monkeypatch.setattr(yp, "YPlayerWindow", FakeWindow)
    monkeypatch.setattr(yp, "STARTUP_WARNINGS", [])
    if preset is None:
        monkeypatch.delenv("QT_QPA_PLATFORM", raising=False)
    else:
        monkeypatch.setenv("QT_QPA_PLATFORM", preset)
    seen = {}
    monkeypatch.setattr(yp, "find_app_icon", lambda: seen.setdefault("platform", os.environ.get("QT_QPA_PLATFORM")) and None)
    try:
        with pytest.raises(SystemExit):
            yp.main()
        assert seen["platform"] == expected
    finally:
        # main() schreibt direkt in os.environ; für die folgenden Tests wieder offscreen
        os.environ["QT_QPA_PLATFORM"] = "offscreen"


# ----------------------------------------------------------------------------
# JSON-Dateien: Rechte, Quarantäne, atomares Schreiben
# ----------------------------------------------------------------------------
@posix_only
def test_quarantined_copy_of_a_corrupt_file_is_private(yp, tmp_path):
    target = tmp_path / "google_account.json"
    target.write_text("{kaputt")
    target.chmod(0o644)
    assert yp.load_json(target, {}) == {}
    backup = tmp_path / "google_account.json.corrupt"
    assert backup.read_text() == "{kaputt"
    assert _mode(backup) == 0o600


def test_load_json_unreadable_path_returns_default_without_quarantine(yp, tmp_path, capsys):
    target = tmp_path / "settings.json"
    target.mkdir()      # open() scheitert mit OSError (kein defekter Inhalt)
    assert yp.load_json(target, {"a": 1}) == {"a": 1}
    assert _names(tmp_path) == ["settings.json"] and target.is_dir()
    assert "Fehler beim Laden von settings.json" in capsys.readouterr().err


def test_save_json_creates_several_missing_parent_levels(yp, tmp_path):
    target = tmp_path / "a" / "b" / "c" / "data.json"
    assert yp.save_json(target, [1, 2]) is True
    assert yp.load_json(target, []) == [1, 2]


@pytest.mark.parametrize("writer", ["json", "bytes"])
def test_private_writers_flush_to_disk_before_replacing_the_target(yp, tmp_path, monkeypatch, writer):
    target = tmp_path / "google_session.json"
    target.write_text("alt")
    events = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd):
        # der Inhalt muss bereits aus dem Python-Puffer in der Datei stehen, sonst sichert fsync nichts
        events.append("fsync" if os.fstat(fd).st_size > 0 else "fsync vor flush")
        return real_fsync(fd)

    def replace(src, dst, *args, **kwargs):
        # zum Zeitpunkt des Ersetzens steht der neue Inhalt vollständig in der Temp-Datei
        events.append(("replace", os.path.getsize(src) > 0, os.path.basename(str(dst))))
        return real_replace(src, dst, *args, **kwargs)

    monkeypatch.setattr(yp.os, "fsync", fsync)
    monkeypatch.setattr(yp.os, "replace", replace)
    if writer == "json":
        assert yp.save_json(target, {"k": "v"}) is True
    else:
        assert yp._write_private_bytes(target, b"neu") is True
    assert events == ["fsync", ("replace", True, "google_session.json")]


@posix_only
def test_write_private_bytes_is_atomic_and_private(yp, tmp_path):
    target = tmp_path / "neu" / "tiefer" / "google_session.bin"
    assert yp._write_private_bytes(target, b"\x00\x01geheim") is True
    assert target.read_bytes() == b"\x00\x01geheim"
    assert _mode(target) == 0o600
    assert _names(target.parent) == ["google_session.bin"]
    # auch eine vorhandene, zu offene Datei ist danach privat
    target.chmod(0o644)
    assert yp._write_private_bytes(target, b"zwei") is True
    assert target.read_bytes() == b"zwei" and _mode(target) == 0o600


def test_write_private_bytes_failure_keeps_old_file_and_leaves_no_temp_file(yp, tmp_path, monkeypatch, capsys):
    target = tmp_path / "google_session.bin"
    target.write_bytes(b"alt")

    def broken_replace(src, dst, *args, **kwargs):
        raise OSError("Platte voll")

    monkeypatch.setattr(yp.os, "replace", broken_replace)
    assert yp._write_private_bytes(target, b"neu") is False
    assert target.read_bytes() == b"alt"
    assert _names(tmp_path) == ["google_session.bin"]
    assert "google_session.bin" in capsys.readouterr().err


# ----------------------------------------------------------------------------
# Cookie-Filter
# ----------------------------------------------------------------------------
def _cookie(name="SID", value="wert", expires=None, expired=False):
    return types.SimpleNamespace(name=name, value=value, expires=expires, is_expired=lambda: expired)


@pytest.mark.parametrize("expires,expected", [
    (None, None), (0, None), (-5, None), (True, None), ("1900000000", None),
    (1, 1),
    (1_900_000_000, 1_900_000_000),                   # Sekunden
    (1e11, 1e11),                                     # Grenze: noch Sekunden
    (1e11 + 1000, 1e8 + 1),                           # Millisekunden
    (1_900_000_000_000, 1_900_000_000),               # Millisekunden
    (1e14, 1e11),                                     # Grenze: noch Millisekunden
    ((1_900_000_000 + 11644473600) * 1_000_000, 1_900_000_000),   # Chromium: Mikrosekunden seit 1601
])
def test_cookie_expiry_is_normalised_to_unix_seconds(yp, expires, expected):
    result = yp._cookie_expiry_unix(types.SimpleNamespace(expires=expires))
    if expected is None:
        assert result is None
    else:
        assert result == pytest.approx(expected, abs=1e-3)


def test_cookie_without_expiry_attribute_counts_as_session_cookie(yp):
    assert yp._cookie_expiry_unix(object()) is None


@pytest.mark.parametrize("name,value", [
    ("", "wert"), (None, "wert"), (b"SID", "wert"), ("SID", b"wert"), (7, "wert"), ("SID", 7),
])
def test_cookie_with_missing_or_non_text_name_or_value_is_rejected(yp, name, value):
    assert yp._is_safe_cookie(_cookie(name=name, value=value)) is False


def test_cookie_with_empty_value_is_kept(yp):
    assert yp._is_safe_cookie(_cookie(value="")) is True
    assert yp._is_safe_cookie(_cookie(value=None)) is True


def test_cookie_with_ordinary_characters_is_kept(yp):
    import string
    harmless = string.ascii_letters + string.digits + "-_.~%+/=:!*()'\"@,?&[]{}|^`$#<>\\"
    # der Wert darf jedes sichtbare ASCII-Zeichen außer ";" enthalten - und nichts sonst
    assert set(harmless) == {chr(c) for c in range(0x21, 0x7f)} - {";"}
    assert yp._is_safe_cookie(_cookie(name="__Secure-3PAPISID", value=harmless)) is True
    for ch in harmless:
        assert yp._is_safe_cookie(_cookie(value=f"a{ch}b")) is True, ch


@pytest.mark.parametrize("bad", [" ", "\t", "\x1f", "\x7f", "\x80", "ä", "€", "\u2028"])
def test_cookie_value_outside_visible_ascii_is_rejected(yp, bad):
    # Leerzeichen, Steuerzeichen und alles jenseits von ASCII: http.client scheiterte sonst erst beim Senden
    assert yp._is_safe_cookie(_cookie(value=f"a{bad}b")) is False
    assert yp._is_safe_cookie(_cookie(value=bad)) is False


def test_cookie_name_must_be_an_rfc_token(yp):
    token = "!#$%&'*+.^_`|~-" + "azAZ09"
    assert yp._is_safe_cookie(_cookie(name=token, value="ab")) is True
    for ch in "()<>@,:\\\"/[]?={} \tä":
        assert yp._is_safe_cookie(_cookie(name=f"SI{ch}D", value="ab")) is False, ch


def test_cookie_name_and_value_length_limits_are_inclusive(yp):
    assert yp._is_safe_cookie(_cookie(name="n" * 256, value="v" * 4096)) is True
    assert yp._is_safe_cookie(_cookie(name="n" * 257, value="v")) is False
    assert yp._is_safe_cookie(_cookie(name="n", value="v" * 4097)) is False


@pytest.mark.parametrize("bad", [";", "\r", "\n", "\x00"])
def test_cookie_with_any_single_separator_or_control_character_is_rejected(yp, bad):
    # je Zeichen einzeln und sowohl im Namen als auch im Wert (Header-Injection)
    assert yp._is_safe_cookie(_cookie(value=f"a{bad}b")) is False
    assert yp._is_safe_cookie(_cookie(name=f"SI{bad}D", value="ab")) is False


def test_cookie_expiring_exactly_now_is_rejected(yp, monkeypatch):
    now = 2_000_000_000
    monkeypatch.setattr(yp.time, "time", lambda: float(now))
    # Millisekunden-Angabe: http.cookiejar hielte das Cookie für ewig gültig
    assert yp._is_safe_cookie(_cookie(expires=now * 1000)) is False
    assert yp._is_safe_cookie(_cookie(expires=now * 1000 - 1000)) is False
    assert yp._is_safe_cookie(_cookie(expires=now * 1000 + 1000)) is True


def test_chromium_cookie_expiry_in_the_past_is_rejected(yp):
    past = (time.time() - 3600 + 11644473600) * 1_000_000
    future = (time.time() + 3600 + 11644473600) * 1_000_000
    assert yp._is_safe_cookie(_cookie(expires=past)) is False
    assert yp._is_safe_cookie(_cookie(expires=future)) is True


# ----------------------------------------------------------------------------
# Sitzungsablage
# ----------------------------------------------------------------------------
@pytest.fixture
def store(yp, monkeypatch, tmp_path):
    session = tmp_path / "google_session.json"
    monkeypatch.setattr(yp, "SESSION_FILE", session)
    monkeypatch.setattr(yp, "_keyring_stuck", None)
    monkeypatch.setattr(yp, "_session_log_seen", set())
    return types.SimpleNamespace(
        dir=tmp_path, json=session, bin=tmp_path / "google_session.bin",
        tombstone=tmp_path / "google_session.logout",
    )


def test_keyring_backend_allowlist_is_exactly_the_real_keyrings(yp):
    # Erweiterungen müssen bewusst geschehen: Klartext-Backends (keyrings.alt) wären ein Rückschritt
    assert yp._KEYRING_BACKEND_MODULES == frozenset({
        "keyring.backends.SecretService", "keyring.backends.libsecret", "keyring.backends.kwallet",
    })


@pytest.mark.parametrize("payload", [None, "", 123, b'{"cookie": "a=b"}', ["cookie"], {"cookie": "a=b"}])
def test_decode_session_rejects_anything_but_non_empty_text(yp, store, capsys, payload):
    assert yp._decode_session(payload) is None
    # "nichts gespeichert" ist kein Fehler und wird nicht gemeldet
    assert capsys.readouterr().err == ""


def test_decode_session_accepts_only_headers_with_a_cookie(yp, store, capsys):
    assert yp._decode_session('{"cookie": "a=b", "x": "y"}') == {"cookie": "a=b", "x": "y"}
    assert yp._decode_session('{"cookie": ""}') is None
    assert yp._decode_session('["cookie"]') is None
    assert capsys.readouterr().err == ""
    assert yp._decode_session("{kaputt") is None
    assert "unlesbar" in capsys.readouterr().err


def _fake_crypt(fail_protect=False, garble=False):
    def crypt(data, protect):
        if protect:
            if fail_protect:
                raise OSError("CryptProtectData fehlgeschlagen")
            return b"ENC:" + data
        if garble:
            return b"etwas anderes"
        assert data.startswith(b"ENC:")
        return data[4:]
    return crypt


def test_dpapi_save_roundtrip(yp, store, monkeypatch):
    monkeypatch.setattr(yp, "_dpapi_crypt", _fake_crypt())
    assert yp._dpapi_save('{"cookie": "a=b"}') is True
    assert store.bin.read_bytes() == b'ENC:{"cookie": "a=b"}'
    assert yp._dpapi_load() == '{"cookie": "a=b"}'


def test_dpapi_save_keeps_older_valid_blob_when_encryption_fails(yp, store, monkeypatch):
    store.bin.write_bytes(b"ENC:alt")
    monkeypatch.setattr(yp, "_dpapi_crypt", _fake_crypt(fail_protect=True))
    assert yp._dpapi_save("neu") is False
    assert store.bin.read_bytes() == b"ENC:alt"


def test_dpapi_save_removes_blob_that_cannot_be_read_back(yp, store, monkeypatch):
    monkeypatch.setattr(yp, "_dpapi_crypt", _fake_crypt(garble=True))
    assert yp._dpapi_save("neu") is False
    assert not store.bin.exists()


def test_keyring_call_waits_for_a_slow_keyring_within_the_timeout(yp, store):
    def slow():
        time.sleep(0.25)
        return "wert"

    assert yp._keyring_call(slow, 10) == (True, "wert")
    assert yp._keyring_stuck is None


def test_keyring_call_reports_failure_when_no_thread_can_be_started(yp, store, monkeypatch, capsys):
    calls = []

    def no_thread(*args, **kwargs):
        raise RuntimeError("can't start new thread")

    with monkeypatch.context() as m:
        m.setattr(yp.threading, "Thread", no_thread)
        result = yp._keyring_call(lambda: calls.append(1) or "wert", 1)
    assert result == (False, None)
    assert calls == []
    assert "Schlüsselbund nicht nutzbar: RuntimeError" in capsys.readouterr().err
    assert threading.Thread is not no_thread


def test_discard_keyring_entry_never_touches_a_keyring_on_windows(yp, store, monkeypatch):
    store.tombstone.write_bytes(b"")
    calls = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(yp, "_keyring_installed", lambda: True)
    monkeypatch.setattr(yp, "_keyring_call", lambda *a, **k: calls.append(a) or (False, None))
    assert yp._discard_keyring_entry(1) is True
    assert calls == [] and not store.tombstone.exists()


def test_strong_session_save_rejects_unserialisable_headers_and_unknown_stores(yp, store, monkeypatch):
    calls = []
    monkeypatch.setattr(yp, "_keyring_call", lambda *a, **k: calls.append(a) or (True, True))
    monkeypatch.setattr(yp, "_dpapi_save", lambda payload: calls.append(payload) or True)
    assert yp._strong_session_save("keyring", {"cookie": "a=b", "x": {1, 2}}, 1) is False
    assert yp._strong_session_save("dpapi", {"cookie": "a=b", "x": object()}, 1) is False
    assert yp._strong_session_save("file", dict(HEADERS), 1) is False
    assert calls == []


@pytest.mark.parametrize("kind,blob_remains", [("keyring", False), ("dpapi", True)])
def test_saving_to_a_protected_store_removes_plaintext_and_foreign_copies(yp, store, monkeypatch, kind, blob_remains):
    store.json.write_text('{"cookie": "alt=1"}')
    store.bin.write_bytes(b"blob")
    monkeypatch.setattr(yp, "_preferred_session_store", lambda: kind)
    monkeypatch.setattr(yp, "_strong_session_save", lambda k, headers, timeout: True)
    assert yp.save_google_session(dict(HEADERS)) is True
    assert not store.json.exists()
    assert store.bin.exists() is blob_remains
    assert yp.google_session_storage_kind() == kind


def test_loading_from_the_session_file_removes_a_stale_protected_blob(yp, store):
    # Ablage "file" (autouse-Fixture): eine alte DPAPI-Datei darf nicht neben der Sitzungsdatei liegen bleiben
    assert yp.save_json(store.json, dict(HEADERS))
    store.bin.write_bytes(b"veraltet")
    assert yp.load_google_session() == HEADERS
    assert not store.bin.exists() and store.json.exists()
    assert yp.google_session_storage_kind() == "file"


# ----------------------------------------------------------------------------
# Zweite Runde: Meldungen, Rechte außerhalb von POSIX, Schlüsselbund-Details
# ----------------------------------------------------------------------------
def test_permissions_are_left_alone_outside_posix(yp, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(yp.os, "chmod", lambda path, mode: calls.append((path, mode)))
    with monkeypatch.context() as m:
        m.setattr(yp.os, "name", "posix")
        yp._restrict_permissions(tmp_path, 0o700)
    assert calls == [(tmp_path, 0o700)]
    with monkeypatch.context() as m:
        m.setattr(yp.os, "name", "nt")
        yp._restrict_permissions(tmp_path, 0o700)
    assert len(calls) == 1


def test_corrupt_file_is_reported_with_the_backup_location(yp, tmp_path, capsys):
    target = tmp_path / "favorites.json"
    target.write_text("[1, 2")
    assert yp.load_json(target, []) == []
    err = capsys.readouterr().err
    assert "favorites.json ist beschädigt" in err and "Sicherung unter" in err and "favorites.json.corrupt" in err


def test_failed_quarantine_is_reported_and_does_not_raise(yp, tmp_path, monkeypatch, capsys):
    target = tmp_path / "favorites.json"
    target.write_text("[1, 2")

    def broken_replace(src, dst, *args, **kwargs):
        raise OSError("schreibgeschützt")

    monkeypatch.setattr(yp.os, "replace", broken_replace)
    assert yp.load_json(target, []) == []
    assert target.exists()
    # der Fehler erscheint als geschwärzte Kurzbeschreibung (Typ + Auszug), nicht als Rohtext
    assert capsys.readouterr().err == (
        "[YPlayer] favorites.json ist beschädigt; Sicherung fehlgeschlagen: OSError: schreibgeschützt\n")


def test_save_json_failure_is_reported(yp, tmp_path, capsys):
    assert yp.save_json(tmp_path / "x.json", {"k": object()}) is False
    assert "Fehler beim Speichern von x.json" in capsys.readouterr().err
    assert _names(tmp_path) == []


def test_unwritable_app_dir_is_reported_on_stderr_and_as_startup_warning(yp, monkeypatch, tmp_path, capsys):
    blocker = tmp_path / "datei"
    blocker.write_text("x")
    monkeypatch.setattr(yp, "DATA_DIR", blocker / "daten")
    monkeypatch.setattr(yp, "CACHE_THUMBS", tmp_path / "thumbs")
    monkeypatch.setattr(yp, "CACHE_AUDIO", tmp_path / "audio")
    monkeypatch.setattr(yp, "PRIVATE_FILES", ())
    monkeypatch.setattr(yp, "STARTUP_WARNINGS", [])
    yp.ensure_app_dirs()
    assert len(yp.STARTUP_WARNINGS) == 1 and "konnte nicht angelegt werden" in yp.STARTUP_WARNINGS[0]
    # stderr ist geschwärzt (unter Windows auch der Benutzername im Pfad), die Warnung selbst nicht
    assert yp.redact_log_text(yp.STARTUP_WARNINGS[0]) in capsys.readouterr().err
    assert (tmp_path / "thumbs").is_dir() and (tmp_path / "audio").is_dir()


def test_remove_session_files_reports_what_it_could_not_delete(yp, store, capsys):
    store.json.mkdir()                  # unlink() scheitert: der Name bleibt belegt
    (store.dir / "google_session.json.corrupt").write_text("alt")
    assert yp._remove_session_files(store.json) is False
    assert "Fehler beim Löschen von google_session.json" in capsys.readouterr().err
    assert _names(store.dir) == ["google_session.json"]         # die Kopie ist trotzdem weg


def test_write_bytes_atomic_failure_returns_false_and_leaves_nothing(yp, tmp_path):
    assert yp._write_bytes_atomic(tmp_path / "fehlt" / "bild.png", b"x") is False
    assert _names(tmp_path) == []
    assert yp._write_bytes_atomic(tmp_path / "bild.png", b"x") is True
    assert _names(tmp_path) == ["bild.png"]


def test_keyring_timeouts_are_pinned(yp):
    # Im UI-Thread darf eine Entsperr-Abfrage nur kurz blockieren
    assert yp.KEYRING_UI_TIMEOUT == 3.0
    assert yp.KEYRING_WORKER_TIMEOUT == 60.0


@pytest.mark.parametrize("value,complains", [("auto", False), ("AUTO ", False), ("file", False), ("quatsch", True)])
def test_session_store_choice_only_complains_about_unknown_values(yp, store, monkeypatch, capsys, value, complains):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv(yp.SESSION_STORE_ENV, value)
    assert yp._preferred_session_store() == "file"      # "keyring" ist in den Tests nicht installiert
    assert ("unbekannten Wert" in capsys.readouterr().err) is complains


def test_dpapi_load_without_blob_is_silent(yp, store, capsys):
    assert yp._dpapi_load() is None
    assert capsys.readouterr().err == ""


class StrictKeyring:
    """Schlüsselbund-Attrappe, die Dienst und Eintrag unterscheidet."""

    def __init__(self, delete_works=True):
        self.items = {}
        self.delete_works = delete_works

    def get_password(self, service, username):
        return self.items.get((service, username))

    def set_password(self, service, username, password):
        self.items[(service, username)] = password

    def delete_password(self, service, username):
        if self.delete_works:
            del self.items[(service, username)]


def test_missing_keyring_backend_is_reported_as_such(yp, store, monkeypatch, capsys):
    monkeypatch.setattr(yp, "_usable_keyring_backend", lambda: None)
    assert yp._keyring_call(yp._keyring_op_load, 5) == (False, None)
    err = capsys.readouterr().err
    assert "Schlüsselbund nicht nutzbar: kein Schlüsselbund-Dienst gefunden" in err


def test_successful_keyring_call_reports_nothing(yp, store, monkeypatch, capsys):
    backend = StrictKeyring()
    backend.items[(yp.KEYRING_SERVICE, yp.KEYRING_ENTRY)] = "wert"
    monkeypatch.setattr(yp, "_usable_keyring_backend", lambda: backend)
    assert yp._keyring_call(yp._keyring_op_load, 5) == (True, "wert")
    assert capsys.readouterr().err == ""


def test_keyring_delete_that_does_not_delete_counts_as_failure(yp, store, monkeypatch):
    backend = StrictKeyring(delete_works=False)
    backend.items[(yp.KEYRING_SERVICE, yp.KEYRING_ENTRY)] = "wert"
    monkeypatch.setattr(yp, "_usable_keyring_backend", lambda: backend)
    assert yp._keyring_call(yp._keyring_op_delete, 5)[0] is False
    backend.delete_works = True
    assert yp._keyring_call(yp._keyring_op_delete, 5)[0] is True
    assert backend.items == {}


def test_hanging_keyring_call_runs_in_a_daemon_thread(yp, store):
    release = threading.Event()
    try:
        assert yp._keyring_call(lambda: release.wait(10), 0.05) == (False, None)
        stuck = yp._keyring_stuck
        assert stuck is not None and stuck.is_alive()
        assert stuck.daemon is True         # ein hängender Schlüsselbund darf das Beenden nicht blockieren
    finally:
        release.set()
    stuck.join(5)


@pytest.mark.parametrize("marker_writable", [True, False])
def test_undeletable_keyring_entry_leaves_a_marker_and_complains_only_if_that_fails(
        yp, store, monkeypatch, capsys, marker_writable):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(yp, "_keyring_installed", lambda: True)
    monkeypatch.setattr(yp, "_keyring_call", lambda *a, **k: (False, None))
    if not marker_writable:
        monkeypatch.setattr(yp, "_write_private_bytes", lambda path, data: False)
    assert yp._discard_keyring_entry(1) is False
    assert store.tombstone.exists() is marker_writable
    assert ("nicht als ungültig markiert" in capsys.readouterr().err) is (not marker_writable)


def test_sanitize_tracks_keeps_text_thumbnails_and_replaces_others(yp):
    fn = yp.YPlayerWindow._sanitize_tracks
    ids = ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc", "ddddddddddd", "eeeeeeeeeee", "fffffffffff", "ggggggggggg"]
    long_url = "https://i.ytimg.com/vi/" + "x" * (1024 - len("https://i.ytimg.com/vi/"))
    tracks = fn([
        {"id": ids[0], "thumbnail": "https://i.ytimg.com/vi/a/hq.jpg"},
        {"id": ids[1], "thumbnail": None},
        {"id": ids[2], "thumbnail": ["x"]},
        {"id": ids[3]},
        {"id": ids[4], "thumbnail": "https://evil.example/hq.jpg"},     # fremder Host: Adresse entfällt
        {"id": ids[5], "thumbnail": long_url},                          # genau TRACK_URL_MAX: bleibt
        {"id": ids[6], "thumbnail": long_url + "x"},                    # ein Zeichen mehr: entfällt
        {"id": "a", "thumbnail": "https://i.ytimg.com/vi/a/hq.jpg"},    # keine gültige Video-ID: kein Titel
    ])
    assert yp.TRACK_URL_MAX == 1024 and len(long_url) == 1024
    assert [t["id"] for t in tracks] == ids
    assert [t["thumbnail"] for t in tracks] == ["https://i.ytimg.com/vi/a/hq.jpg", "", "", "", "", long_url, ""]


class _MainApp:
    def __init__(self, argv):
        self.font = None

    def setApplicationName(self, name):
        pass

    def setWindowIcon(self, icon):
        pass

    def setFont(self, font):
        type(self).font = font

    def exec(self):
        return 0


def _run_main(yp, monkeypatch, platform, warnings=()):
    """Startet main() mit Attrappen; liefert, was währenddessen beobachtet wurde."""
    import ctypes

    seen = {"appid": [], "warnings": [], "static": []}

    class FakeWindow:
        def show(self):
            seen["qt_handler"] = yp._log_state["qt_handler"]

    class Shell32:
        def SetCurrentProcessExplicitAppUserModelID(self, value):
            seen["appid"].append(value)

    class Windll:
        shell32 = Shell32()

    monkeypatch.setattr(yp, "QApplication", _MainApp)
    monkeypatch.setattr(yp, "YPlayerWindow", FakeWindow)
    monkeypatch.setattr(yp, "STARTUP_WARNINGS", list(warnings))
    # Dialoge laufen nur noch über message_warning (reiner Text); QMessageBox.warning darf niemand rufen
    monkeypatch.setattr(yp, "message_warning", lambda *args: seen["warnings"].append(args))
    monkeypatch.setattr(yp.QMessageBox, "warning", lambda *args: seen["static"].append(args))
    monkeypatch.setattr(ctypes, "windll", Windll(), raising=False)
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr(yp.sys, "platform", platform)
    monkeypatch.setattr(yp.sys, "argv", ["YPlayer.py"])
    with pytest.raises(SystemExit):
        yp.main()
    seen["window_type"] = FakeWindow
    return seen


@pytest.mark.parametrize("platform,appids", [
    ("win32", ["YPlayer.Music.Player.1.0"]), ("linux", []), ("darwin", []),
])
def test_main_sets_the_windows_app_id_only_on_windows(yp, qapp, monkeypatch, platform, appids):
    seen = _run_main(yp, monkeypatch, platform)
    assert seen["appid"] == appids
    assert seen["qt_handler"] is True       # Qt-Meldungen landen im Protokoll
    assert seen["warnings"] == []


def test_main_shows_startup_warnings_in_a_dialog_owned_by_the_window(yp, qapp, monkeypatch):
    seen = _run_main(yp, monkeypatch, "linux", warnings=["Verzeichnis X fehlt", "Verzeichnis Y fehlt"])
    (parent, title, text), = seen["warnings"]
    assert isinstance(parent, seen["window_type"]) and title == "YPlayer"
    assert text == "Einige Daten können nicht gespeichert werden:\n\nVerzeichnis X fehlt\nVerzeichnis Y fehlt"
    assert seen["static"] == []
