"""Tests für die geschützte Ablage der Google-Sitzung (Datei, Schlüsselbund, DPAPI).

Kein Test spricht einen echten Schlüsselbund oder echtes DPAPI an: die
autouse-Fixture in conftest.py (Projektwurzel) erzwingt die Datei-Ablage, und
die Tests hier setzen ausschließlich Attrappen ein.
"""
import ctypes
import json
import sys
import threading
import types

import pytest

SESSION = {"cookie": "__Secure-3PAPISID=geheim; SID=äöü-1", "authorization": "alt", "x-goog-authuser": "0"}
SECRET = "geheim"


# ----------------------------------------------------------------------------
# Attrappen
# ----------------------------------------------------------------------------
class FakeKeyring:
    """Verhält sich wie ein Secret-Service-Backend, hält die Einträge aber im Speicher."""

    def __init__(self):
        self.items = {}
        self.calls = []
        self.fail = set()           # Methodennamen, die eine Ausnahme werfen
        self.truncate = None        # set_password speichert nur so viele Zeichen
        self.block = {}             # Methodenname -> Event, auf das gewartet wird

    def _enter(self, name):
        self.calls.append(name)
        if name in self.block:
            self.block[name].wait(10)
        if name in self.fail:
            raise RuntimeError("Failed to unlock the collection!")

    def get_password(self, service, username):
        self._enter("get")
        return self.items.get((service, username))

    def set_password(self, service, username, password):
        self._enter("set")
        self.items[(service, username)] = password if self.truncate is None else password[:self.truncate]

    def delete_password(self, service, username):
        self._enter("delete")
        if (service, username) not in self.items:
            raise RuntimeError("No such password!")
        del self.items[(service, username)]


FakeKeyring.__module__ = "keyring.backends.SecretService"


class FakeDpapi:
    """Attrappe für crypt32/kernel32: "verschlüsselt" umkehrbar und zählt Puffer."""

    MAGIC = b"DPAPI:"

    def __init__(self):
        self.allocated = {}         # Adresse -> Puffer (noch nicht freigegeben)
        self.freed = []
        self.calls = []
        self.fail = set()           # "protect" / "unprotect": Aufruf liefert FALSE
        self.fail_after_alloc = False
        self.empty_output = False
        self.CryptProtectData = self._make(True)
        self.CryptUnprotectData = self._make(False)
        self.LocalFree = self._make_free()

    @staticmethod
    def _bytes(blob):
        return ctypes.string_at(blob.pbData, blob.cbData)

    def _make(self, protect):
        def call(p_in, descr, p_entropy, reserved, prompt, flags, p_out):
            name = "protect" if protect else "unprotect"
            data = self._bytes(p_in._obj)
            entropy = self._bytes(p_entropy._obj)
            self.calls.append({"name": name, "descr": descr, "entropy": entropy, "reserved": reserved,
                               "prompt": prompt, "flags": flags})
            if name in self.fail and not self.fail_after_alloc:
                return 0
            if protect:
                result = self.MAGIC + entropy + b"|" + bytes(b ^ 0x5A for b in data)
            else:
                prefix = self.MAGIC + entropy + b"|"
                if not data.startswith(prefix):
                    return 0
                result = bytes(b ^ 0x5A for b in data[len(prefix):])
            if self.empty_output:
                return 1
            buf = ctypes.create_string_buffer(result, len(result))
            self.allocated[ctypes.addressof(buf)] = buf
            out = p_out._obj
            out.pbData = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
            out.cbData = len(result)
            return 0 if name in self.fail else 1
        return call

    def _make_free(self):
        def local_free(handle):
            address = handle.value
            assert address in self.allocated, "LocalFree für unbekannten oder bereits freigegebenen Puffer"
            del self.allocated[address]
            self.freed.append(address)
            return None
        return local_free

    @property
    def libs(self):
        return (self, self)


# ----------------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------------
@pytest.fixture
def store(yp, monkeypatch, tmp_path):
    """Sitzungsdateien in ein leeres Verzeichnis umlenken; Ablage weiterhin 'file'."""
    session = tmp_path / "google_session.json"
    monkeypatch.setattr(yp, "SESSION_FILE", session)
    monkeypatch.setattr(yp, "_keyring_stuck", None)
    monkeypatch.setattr(yp, "_session_log_seen", set())
    return types.SimpleNamespace(
        dir=tmp_path, json=session, bin=tmp_path / "google_session.bin",
        tombstone=tmp_path / "google_session.logout",
    )


@pytest.fixture
def keyring(yp, monkeypatch, store):
    """Ablage 'auto' unter Linux mit einem Attrappen-Schlüsselbund."""
    fake = FakeKeyring()
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv(yp.SESSION_STORE_ENV, "auto")
    monkeypatch.setattr(yp, "_keyring_installed", lambda: True)
    monkeypatch.setattr(yp, "_usable_keyring_backend", lambda: fake)
    store.keyring = fake
    store.key = (yp.KEYRING_SERVICE, yp.KEYRING_ENTRY)
    return store


@pytest.fixture
def dpapi(yp, monkeypatch, store):
    """Ablage 'auto' unter (vorgetäuschtem) Windows mit Attrappen für crypt32/kernel32."""
    fake = FakeDpapi()
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setenv(yp.SESSION_STORE_ENV, "auto")
    monkeypatch.setattr(yp, "_dpapi_libs", lambda: fake.libs)
    store.dpapi = fake
    return store


@pytest.fixture
def dialogs(yp, monkeypatch):
    """Modale Dialoge würden die Tests blockieren: abfangen und protokollieren."""
    calls = []

    def record(kind):
        def _fn(*args, **kwargs):
            calls.append((kind, args[1] if len(args) > 1 else "", args[2] if len(args) > 2 else ""))
            return yp.QMessageBox.StandardButton.Ok
        return staticmethod(_fn)

    for kind in ("information", "warning", "question", "critical"):
        monkeypatch.setattr(yp.QMessageBox, kind, record(kind))
    return types.SimpleNamespace(calls=calls)


def files_in(directory):
    return sorted(p.name for p in directory.iterdir())


def assert_no_secret_in(directory):
    for path in directory.iterdir():
        assert SECRET.encode() not in path.read_bytes(), path.name


# ----------------------------------------------------------------------------
# Datei-Ablage (Rückfallebene)
# ----------------------------------------------------------------------------
def test_file_store_round_trip(yp, store):
    assert yp.load_google_session() is None
    assert yp.save_google_session(dict(SESSION)) is True
    assert files_in(store.dir) == ["google_session.json"]
    assert json.loads(store.json.read_text(encoding="utf-8")) == SESSION
    assert yp.load_google_session() == SESSION
    assert yp.google_session_storage_kind() == "file"
    assert "Datei" in yp.google_session_storage_label()


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX-Dateirechte")
def test_file_store_is_private(yp, store):
    yp.save_google_session(dict(SESSION))
    assert store.json.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("headers", [None, [], {}, {"cookie": ""}, {"cookie": 5}, {"authorization": "x"}])
def test_save_rejects_unusable_sessions(yp, store, headers):
    assert yp.save_google_session(headers) is False
    assert files_in(store.dir) == []


def test_save_reports_failure_when_nothing_is_writable(yp, store, monkeypatch):
    monkeypatch.setattr(yp, "save_json", lambda *a: False)
    assert yp.save_google_session(dict(SESSION)) is False


def test_clear_removes_files_and_copies(yp, store):
    names = ["google_session.json", "google_session.json.corrupt", "google_session.json.x1.tmp",
             "google_session.bin", "google_session.bin.x2.tmp", "google_session.logout"]
    for name in names:
        (store.dir / name).write_text("x", encoding="utf-8")
    (store.dir / "google_account.json").write_text("{}", encoding="utf-8")
    (store.dir / "favorites.json").write_text("[]", encoding="utf-8")
    assert yp.clear_google_session_storage() is True
    assert files_in(store.dir) == ["favorites.json", "google_account.json"]


# ----------------------------------------------------------------------------
# Auswahl der Ablage / Umgebungsvariable
# ----------------------------------------------------------------------------
@pytest.mark.parametrize("platform, installed, env, expected", [
    ("linux", True, None, "keyring"),
    ("linux", True, "auto", "keyring"),
    ("linux", True, " KeyRing ", "keyring"),
    ("linux", True, "file", "file"),
    ("linux", True, "dpapi", "file"),
    ("linux", True, "unsinn", "keyring"),
    ("linux", True, "", "keyring"),
    ("linux", False, "auto", "file"),
    ("linux", False, "keyring", "file"),
    ("win32", True, None, "dpapi"),
    ("win32", False, "dpapi", "dpapi"),
    ("win32", True, "keyring", "file"),
    ("win32", True, "file", "file"),
])
def test_preferred_store(yp, monkeypatch, platform, installed, env, expected):
    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(yp, "_keyring_installed", lambda: installed)
    if env is None:
        monkeypatch.delenv(yp.SESSION_STORE_ENV, raising=False)
    else:
        monkeypatch.setenv(yp.SESSION_STORE_ENV, env)
    assert yp._preferred_session_store() == expected


def test_env_override_file_never_touches_keyring(yp, keyring, monkeypatch):
    monkeypatch.setenv(yp.SESSION_STORE_ENV, "file")
    assert yp.save_google_session(dict(SESSION), timeout=5)
    assert yp.load_google_session(timeout=5) == SESSION
    assert keyring.json.exists()
    assert "set" not in keyring.keyring.calls
    assert keyring.keyring.items == {}
    assert yp.google_session_storage_kind() == "file"


def test_env_override_file_drops_older_protected_copies(yp, keyring, monkeypatch):
    keyring.keyring.items[keyring.key] = json.dumps({"cookie": "alt"})
    keyring.bin.write_bytes(b"alt")
    monkeypatch.setenv(yp.SESSION_STORE_ENV, "file")
    assert yp.save_google_session(dict(SESSION), timeout=5)
    assert keyring.keyring.items == {}
    assert files_in(keyring.dir) == ["google_session.json"]


# ----------------------------------------------------------------------------
# Schlüsselbund
# ----------------------------------------------------------------------------
def test_keyring_round_trip_leaves_no_file(yp, keyring):
    assert yp.save_google_session(dict(SESSION), timeout=5) is True
    assert files_in(keyring.dir) == []
    assert json.loads(keyring.keyring.items[keyring.key]) == SESSION
    assert yp.load_google_session(timeout=5) == SESSION
    assert yp.google_session_storage_kind() == "keyring"
    assert "Schlüsselbund" in yp.google_session_storage_label()


def test_keyring_save_replaces_plaintext_file_and_copies(yp, keyring):
    keyring.json.write_text(json.dumps({"cookie": "alt"}), encoding="utf-8")
    (keyring.dir / "google_session.json.corrupt").write_text("alt", encoding="utf-8")
    assert yp.save_google_session(dict(SESSION), timeout=5)
    assert files_in(keyring.dir) == []


@pytest.mark.parametrize("broken", ["set", "get"])
def test_keyring_error_on_save_falls_back_to_file(yp, keyring, broken, capsys):
    keyring.keyring.fail.add(broken)
    assert yp.save_google_session(dict(SESSION), timeout=5) is True
    assert json.loads(keyring.json.read_text(encoding="utf-8")) == SESSION
    assert yp.google_session_storage_kind() == "file"
    # nichts Unbestätigtes bleibt im Schlüsselbund; ein evtl. älterer Eintrag ist als ungültig vorgemerkt
    assert keyring.keyring.items == {}
    assert keyring.tombstone.exists()
    assert SECRET not in capsys.readouterr().err


def test_keyring_truncated_write_is_detected(yp, keyring):
    keyring.keyring.truncate = 10
    assert yp.save_google_session(dict(SESSION), timeout=5) is True
    assert keyring.keyring.items == {}
    assert keyring.json.exists()


def test_keyring_unavailable_backend_falls_back_to_file(yp, keyring, monkeypatch):
    monkeypatch.setattr(yp, "_usable_keyring_backend", lambda: None)
    assert yp.save_google_session(dict(SESSION), timeout=5) is True
    assert yp.load_google_session(timeout=5) == SESSION
    assert keyring.json.exists()
    assert keyring.keyring.calls == []


def test_keyring_import_error_falls_back_to_file(yp, keyring, monkeypatch):
    def boom():
        raise ImportError("No module named 'keyring'")

    monkeypatch.setattr(yp, "_usable_keyring_backend", boom)
    assert yp.save_google_session(dict(SESSION), timeout=5) is True
    assert keyring.json.exists()


def test_keyring_locked_on_load_returns_none_without_crash(yp, keyring):
    keyring.keyring.items[keyring.key] = json.dumps(SESSION)
    keyring.keyring.fail.add("get")
    assert yp.load_google_session(timeout=5) is None
    # nichts gelöscht: nach dem Entsperren ist die Sitzung wieder da
    keyring.keyring.fail.clear()
    assert yp.load_google_session(timeout=5) == SESSION


@pytest.mark.parametrize("stored", ["", "kaputt", "[]", '{"cookie": ""}', '{"authorization": "x"}'])
def test_keyring_garbage_entry_is_ignored(yp, keyring, stored):
    keyring.keyring.items[keyring.key] = stored
    assert yp.load_google_session(timeout=5) is None


def test_keyring_prompt_timeout_falls_back_and_does_not_stack_calls(yp, keyring):
    gate = threading.Event()
    keyring.keyring.items[keyring.key] = json.dumps({"cookie": "alt"})
    keyring.keyring.block["get"] = gate
    try:
        assert yp.load_google_session(timeout=0.05) is None       # Entsperr-Abfrage hängt
        stuck = yp._keyring_stuck
        assert stuck is not None and stuck.is_alive()
        calls = list(keyring.keyring.calls)
        # Solange die Abfrage offen ist, geht alles ohne Wartezeit an die Datei
        assert yp.save_google_session(dict(SESSION), timeout=30) is True
        assert yp.load_google_session(timeout=30) == SESSION
        assert keyring.keyring.calls == calls
        assert keyring.json.exists() and keyring.tombstone.exists()
    finally:
        gate.set()
    stuck.join(5)
    assert not stuck.is_alive()
    # Schlüsselbund wieder erreichbar: Datei wandert hinein, veralteter Eintrag ist ersetzt
    assert yp.load_google_session(timeout=5) == SESSION
    assert json.loads(keyring.keyring.items[keyring.key]) == SESSION
    assert files_in(keyring.dir) == []


def test_keyring_late_write_after_timeout_is_undone(yp, keyring):
    gate = threading.Event()
    keyring.keyring.block["set"] = gate
    try:
        assert yp.save_google_session(dict(SESSION), timeout=0.05) is True
        stuck = yp._keyring_stuck
        assert keyring.json.exists()
    finally:
        gate.set()
    stuck.join(5)
    assert not stuck.is_alive()
    # der verspätet geschriebene Eintrag wurde wieder entfernt: nur eine Kopie
    assert keyring.keyring.items == {}
    assert json.loads(keyring.json.read_text(encoding="utf-8")) == SESSION


# --- Auswahl des Backends ----------------------------------------------------
def _backend(module):
    cls = type("Keyring", (), {})
    cls.__module__ = module
    return cls()


@pytest.fixture
def fake_keyring_module(yp, monkeypatch):
    module = types.ModuleType("keyring")
    module.current = None
    module.get_keyring = lambda: module.current
    monkeypatch.setitem(sys.modules, "keyring", module)
    monkeypatch.setattr(sys, "platform", "linux")
    return module


@pytest.mark.parametrize("module", [
    "keyring.backends.SecretService", "keyring.backends.libsecret", "keyring.backends.kwallet",
])
def test_real_keyring_backends_are_accepted(yp, fake_keyring_module, module):
    fake_keyring_module.current = _backend(module)
    assert yp._usable_keyring_backend() is fake_keyring_module.current


@pytest.mark.parametrize("module", [
    "keyring.backends.fail", "keyring.backends.null", "keyring.backends.chainer",
    "keyrings.alt.file", "keyrings.alt.Gnome", "keyring.backends.Windows", "fremd.backend",
])
def test_insecure_keyring_backends_are_rejected(yp, fake_keyring_module, module):
    fake_keyring_module.current = _backend(module)
    assert yp._usable_keyring_backend() is None


def test_chainer_uses_best_backend_only_if_trusted(yp, fake_keyring_module):
    good, plain = _backend("keyring.backends.SecretService"), _backend("keyrings.alt.file")
    chainer = _backend("keyring.backends.chainer")
    chainer.backends = [good, plain]
    fake_keyring_module.current = chainer
    assert yp._usable_keyring_backend() is good
    chainer.backends = [plain, good]
    assert yp._usable_keyring_backend() is None
    chainer.backends = []
    assert yp._usable_keyring_backend() is None


def test_keyring_is_never_used_on_windows(yp, fake_keyring_module, monkeypatch):
    fake_keyring_module.current = _backend("keyring.backends.SecretService")
    monkeypatch.setattr(sys, "platform", "win32")
    assert yp._usable_keyring_backend() is None


def test_rejected_backend_means_file_store(yp, store, fake_keyring_module, monkeypatch):
    fake_keyring_module.current = _backend("keyrings.alt.file")
    monkeypatch.setenv(yp.SESSION_STORE_ENV, "keyring")
    monkeypatch.setattr(yp, "_keyring_installed", lambda: True)
    assert yp.save_google_session(dict(SESSION), timeout=5) is True
    assert store.json.exists()
    assert yp.google_session_storage_kind() == "file"


# ----------------------------------------------------------------------------
# Migration der Klartextdatei
# ----------------------------------------------------------------------------
def test_legacy_file_migrates_into_keyring(yp, keyring):
    keyring.json.write_text(json.dumps(SESSION), encoding="utf-8")
    (keyring.dir / "google_session.json.corrupt").write_text(SECRET, encoding="utf-8")
    assert yp.load_google_session(timeout=5) == SESSION
    assert json.loads(keyring.keyring.items[keyring.key]) == SESSION
    assert files_in(keyring.dir) == []
    assert yp.google_session_storage_kind() == "keyring"
    assert yp.load_google_session(timeout=5) == SESSION


@pytest.mark.parametrize("broken", ["set", "get"])
def test_legacy_file_is_kept_until_write_is_confirmed(yp, keyring, broken):
    keyring.json.write_text(json.dumps(SESSION), encoding="utf-8")
    keyring.keyring.fail.add(broken)
    assert yp.load_google_session(timeout=5) == SESSION
    assert keyring.json.exists()
    assert yp.google_session_storage_kind() == "file"
    # später klappt es
    keyring.keyring.fail.clear()
    assert yp.load_google_session(timeout=5) == SESSION
    assert not keyring.json.exists()
    assert json.loads(keyring.keyring.items[keyring.key]) == SESSION


def test_legacy_file_is_kept_when_readback_differs(yp, keyring):
    keyring.json.write_text(json.dumps(SESSION), encoding="utf-8")
    keyring.keyring.truncate = 5
    assert yp.load_google_session(timeout=5) == SESSION
    assert keyring.json.exists()
    assert keyring.keyring.items == {}


def test_file_wins_over_stale_keyring_entry(yp, keyring):
    keyring.keyring.items[keyring.key] = json.dumps({"cookie": "alt"})
    keyring.json.write_text(json.dumps(SESSION), encoding="utf-8")
    assert yp.load_google_session(timeout=5) == SESSION
    assert json.loads(keyring.keyring.items[keyring.key]) == SESSION


def test_invalid_legacy_file_is_not_migrated(yp, keyring):
    keyring.json.write_text('{"authorization": "x"}', encoding="utf-8")
    assert yp.load_google_session(timeout=5) is None
    assert keyring.keyring.items == {}
    assert keyring.json.exists()


def test_stronger_store_disappearing_degrades_gracefully(yp, keyring, monkeypatch):
    assert yp.save_google_session(dict(SESSION), timeout=5)
    monkeypatch.setattr(yp, "_keyring_installed", lambda: False)
    assert yp.load_google_session(timeout=5) is None
    assert yp.build_ytmusic_from_saved() is None


# ----------------------------------------------------------------------------
# Abmelden
# ----------------------------------------------------------------------------
def test_logout_clears_keyring_entry(yp, keyring):
    yp.save_google_session(dict(SESSION), timeout=5)
    assert yp.clear_google_session_storage(timeout=5) is True
    assert keyring.keyring.items == {}
    assert files_in(keyring.dir) == []
    assert yp.load_google_session(timeout=5) is None


def test_logout_without_entry_is_fine(yp, keyring):
    assert yp.clear_google_session_storage(timeout=5) is True
    assert "delete" not in keyring.keyring.calls
    assert files_in(keyring.dir) == []


def test_logout_with_locked_keyring_never_resurrects_the_session(yp, keyring):
    yp.save_google_session(dict(SESSION), timeout=5)
    keyring.keyring.fail.add("delete")
    assert yp.clear_google_session_storage(timeout=5) is False
    assert keyring.tombstone.exists() and keyring.tombstone.read_bytes() == b""
    assert keyring.keyring.items != {}
    # Schlüsselbund wieder nutzbar: der alte Eintrag wird nicht geladen, sondern gelöscht
    keyring.keyring.fail.clear()
    assert yp.load_google_session(timeout=5) is None
    assert keyring.keyring.items == {}
    assert files_in(keyring.dir) == []


def test_new_login_after_failed_logout_replaces_entry(yp, keyring):
    keyring.keyring.items[keyring.key] = json.dumps({"cookie": "alt"})
    keyring.keyring.fail.add("delete")
    yp.clear_google_session_storage(timeout=5)
    keyring.keyring.fail.clear()
    assert yp.save_google_session(dict(SESSION), timeout=5)
    assert files_in(keyring.dir) == []
    assert yp.load_google_session(timeout=5) == SESSION


def test_window_logout_clears_all_stores(yp, window, keyring, dialogs):
    yp.save_google_session(dict(SESSION), timeout=5)
    keyring.bin.write_bytes(b"alt")
    keyring.json.write_text("{}", encoding="utf-8")
    window.yt_instance = object()
    window._clear_google_session()
    assert keyring.keyring.items == {}
    assert files_in(keyring.dir) == []
    assert window.yt_instance is None
    assert window.google_card.toolTip() == ""


# ----------------------------------------------------------------------------
# DPAPI (Windows) über Attrappen
# ----------------------------------------------------------------------------
def test_dpapi_crypt_round_trip_and_call_contract(yp):
    fake = FakeDpapi()
    blob = yp._dpapi_crypt(b"klartext \x00\xff", True, libs=fake.libs)
    assert blob != b"klartext \x00\xff" and b"klartext" not in blob
    assert yp._dpapi_crypt(blob, False, libs=fake.libs) == b"klartext \x00\xff"
    protect, unprotect = fake.calls
    assert protect["descr"] == "YPlayer Google-Sitzung" and unprotect["descr"] is None
    for call in fake.calls:
        assert call["flags"] == 0x1                      # CRYPTPROTECT_UI_FORBIDDEN
        assert call["entropy"] == yp._DPAPI_ENTROPY
        assert call["reserved"] is None and call["prompt"] is None
    # jeder Ausgabepuffer wurde genau einmal freigegeben
    assert fake.allocated == {} and len(fake.freed) == 2


def test_dpapi_declares_signatures(yp):
    fake = FakeDpapi()
    yp._dpapi_crypt(b"x", True, libs=fake.libs)
    yp._dpapi_crypt(yp._dpapi_crypt(b"x", True, libs=fake.libs), False, libs=fake.libs)
    blob_p = ctypes.POINTER(yp._DataBlob)
    assert fake.CryptProtectData.argtypes == [
        blob_p, ctypes.c_wchar_p, blob_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, blob_p]
    assert fake.CryptUnprotectData.argtypes == [
        blob_p, ctypes.c_void_p, blob_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, blob_p]
    assert fake.CryptProtectData.restype is ctypes.c_int
    assert fake.CryptUnprotectData.restype is ctypes.c_int
    assert fake.LocalFree.argtypes == [ctypes.c_void_p]
    assert fake.LocalFree.restype is ctypes.c_void_p


def test_dpapi_data_blob_layout(yp):
    fields = dict(yp._DataBlob._fields_)
    assert list(fields) == ["cbData", "pbData"]
    assert ctypes.sizeof(fields["cbData"]) == 4
    assert yp._DataBlob.pbData.offset == ctypes.sizeof(ctypes.c_void_p)
    assert ctypes.sizeof(yp._DataBlob) == 2 * ctypes.sizeof(ctypes.c_void_p)


@pytest.mark.parametrize("protect", [True, False])
def test_dpapi_failure_raises_and_frees(yp, protect):
    fake = FakeDpapi()
    blob = yp._dpapi_crypt(b"daten", True, libs=fake.libs)
    fake.fail = {"protect", "unprotect"}
    with pytest.raises(OSError):
        yp._dpapi_crypt(b"daten" if protect else blob, protect, libs=fake.libs)
    assert fake.allocated == {}
    # Fehlschlag, obwohl bereits ein Puffer angelegt wurde: trotzdem freigeben
    fake.fail_after_alloc = True
    with pytest.raises(OSError):
        yp._dpapi_crypt(b"daten" if protect else blob, protect, libs=fake.libs)
    assert fake.allocated == {}


def test_dpapi_empty_output_and_bad_input(yp):
    fake = FakeDpapi()
    fake.empty_output = True
    with pytest.raises(OSError):
        yp._dpapi_crypt(b"daten", True, libs=fake.libs)
    for bad in (b"", "text", None):
        with pytest.raises(ValueError):
            yp._dpapi_crypt(bad, True, libs=fake.libs)
    assert fake.allocated == {}


def test_dpapi_foreign_blob_is_rejected(yp):
    fake = FakeDpapi()
    with pytest.raises(OSError):
        yp._dpapi_crypt(b"kein DPAPI-Blob", False, libs=fake.libs)
    assert fake.allocated == {}


def test_dpapi_store_round_trip(yp, dpapi):
    assert yp.save_google_session(dict(SESSION)) is True
    assert files_in(dpapi.dir) == ["google_session.bin"]
    assert_no_secret_in(dpapi.dir)
    assert yp.load_google_session() == SESSION
    assert yp.google_session_storage_kind() == "dpapi"
    assert "DPAPI" in yp.google_session_storage_label()
    assert dpapi.dpapi.allocated == {}


def test_dpapi_migrates_legacy_file(yp, dpapi):
    dpapi.json.write_text(json.dumps(SESSION), encoding="utf-8")
    assert yp.load_google_session() == SESSION
    assert files_in(dpapi.dir) == ["google_session.bin"]
    assert_no_secret_in(dpapi.dir)
    assert yp.load_google_session() == SESSION


@pytest.mark.parametrize("broken", ["protect", "unprotect"])
def test_dpapi_failure_falls_back_to_file(yp, dpapi, broken, capsys):
    dpapi.dpapi.fail.add(broken)
    assert yp.save_google_session(dict(SESSION)) is True
    assert files_in(dpapi.dir) == ["google_session.json"]
    assert yp.load_google_session() == SESSION
    assert yp.google_session_storage_kind() == "file"
    assert dpapi.dpapi.allocated == {}
    assert SECRET not in capsys.readouterr().err


@pytest.mark.parametrize("broken", ["protect", "unprotect"])
def test_dpapi_migration_keeps_file_until_confirmed(yp, dpapi, broken):
    dpapi.json.write_text(json.dumps(SESSION), encoding="utf-8")
    dpapi.dpapi.fail.add(broken)
    assert yp.load_google_session() == SESSION
    assert files_in(dpapi.dir) == ["google_session.json"]


def test_dpapi_missing_library_falls_back_to_file(yp, dpapi, monkeypatch):
    def boom():
        raise AttributeError("module 'ctypes' has no attribute 'WinDLL'")

    monkeypatch.setattr(yp, "_dpapi_libs", boom)
    assert yp.save_google_session(dict(SESSION)) is True
    assert files_in(dpapi.dir) == ["google_session.json"]


def test_dpapi_undecryptable_blob_means_logged_out(yp, dpapi):
    dpapi.bin.write_bytes(b"von einem anderen Konto")
    assert yp.load_google_session() is None
    assert yp.build_ytmusic_from_saved() is None
    # eine neue Anmeldung überschreibt die unbrauchbare Datei
    assert yp.save_google_session(dict(SESSION)) is True
    assert yp.load_google_session() == SESSION


def test_dpapi_write_failure_keeps_older_blob_and_falls_back(yp, dpapi, monkeypatch):
    yp.save_google_session({"cookie": "alt"})
    old = dpapi.bin.read_bytes()
    monkeypatch.setattr(yp, "_write_private_bytes", lambda *a: False)
    monkeypatch.setattr(yp, "save_json", lambda *a: False)
    assert yp.save_google_session(dict(SESSION)) is False
    assert dpapi.bin.read_bytes() == old


def test_dpapi_logout_removes_blob(yp, dpapi):
    yp.save_google_session(dict(SESSION))
    assert yp.clear_google_session_storage() is True
    assert files_in(dpapi.dir) == []
    assert yp.load_google_session() is None


def test_dpapi_env_override_file(yp, dpapi, monkeypatch):
    monkeypatch.setenv(yp.SESSION_STORE_ENV, "file")
    assert yp.save_google_session(dict(SESSION)) is True
    assert files_in(dpapi.dir) == ["google_session.json"]
    assert dpapi.dpapi.calls == []


# ----------------------------------------------------------------------------
# Zusammenspiel mit Anmeldung und Oberfläche
# ----------------------------------------------------------------------------
class _FakeYTMusic:
    def __init__(self, auth=None):
        self.auth = auth


def test_build_from_saved_uses_keyring(yp, keyring, monkeypatch):
    monkeypatch.setattr(yp, "YTMusic", _FakeYTMusic)
    yp.save_google_session(dict(SESSION), timeout=5)
    yt = yp.build_ytmusic_from_saved()
    assert isinstance(yt, _FakeYTMusic)
    assert yt.auth["cookie"] == SESSION["cookie"]
    assert yt.auth["authorization"].startswith("SAPISIDHASH ")
    assert files_in(keyring.dir) == []


def test_cookie_login_stores_session_in_keyring(yp, keyring, monkeypatch):
    cookie = types.SimpleNamespace(name="__Secure-3PAPISID", value=SECRET, domain=".youtube.com",
                                   path="/", secure=True, is_expired=lambda: False)
    monkeypatch.setattr(yp, "YTMusic", _FakeYTMusic)
    monkeypatch.setattr(yp, "extract_cookies_from_browser", lambda browser, *a, **k: [cookie])
    yt, err = yp.build_ytmusic_from_cookies()
    assert err is None and isinstance(yt, _FakeYTMusic)
    assert files_in(keyring.dir) == []
    assert SECRET in keyring.keyring.items[keyring.key]


def test_login_message_and_tooltip_name_the_store(yp, window, keyring, monkeypatch, dialogs):
    monkeypatch.setattr(yp, "YTMusic", _FakeYTMusic)
    monkeypatch.setattr(window, "fetch_google_account_info", lambda: None)
    yp.save_google_session(dict(SESSION), timeout=5)
    window.on_google_login_finished(True, "ok")
    kind, _title, text = dialogs.calls[0][:3]
    assert kind == "information"
    assert "Sitzung geschützt gespeichert (Schlüsselbund)" in text
    assert window.google_card.toolTip() == "Sitzung geschützt gespeichert (Schlüsselbund)"


def test_stored_session_is_reused_on_login_click_without_file(yp, window, keyring, monkeypatch, dialogs):
    monkeypatch.setattr(yp, "YTMusic", _FakeYTMusic)
    monkeypatch.setattr(window, "fetch_google_account_info", lambda: None)
    started = []
    monkeypatch.setattr(yp, "GoogleLoginWorker", lambda: started.append(1))
    yp.save_google_session(dict(SESSION), timeout=5)
    window.handle_google_auth()
    assert isinstance(window.yt_instance, _FakeYTMusic)
    assert started == []
