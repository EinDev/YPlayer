"""Schutz für alle Tests: niemals den echten Schlüsselbund des Entwicklers ansprechen.

YPlayer legt die Google-Sitzung bevorzugt im Schlüsselbund des Desktops ab und
löscht den Eintrag beim Abmelden. Liefe die Testsuite auf einem Entwicklerrechner
mit installiertem "keyring", würden Tests sonst die echte Sitzung überschreiben
oder löschen. Deshalb gilt in jedem Test die Datei-Ablage, und das Paket
"keyring" zählt als nicht installiert. Tests der Sitzungsablage
(tests/test_session_store.py) setzen gezielt Attrappen ein.
"""
import pytest


@pytest.fixture(autouse=True)
def _no_real_session_store(yp, monkeypatch):
    monkeypatch.setenv(yp.SESSION_STORE_ENV, "file")
    monkeypatch.setattr(yp, "_keyring_installed", lambda: False)

    def no_dpapi():
        raise OSError("kein DPAPI im Test")

    monkeypatch.setattr(yp, "_dpapi_libs", no_dpapi)
    monkeypatch.setattr(yp, "_session_store_last", None)
