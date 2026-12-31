"""Gemeinsame Test-Infrastruktur.

YPlayer.py legt beim Import Verzeichnisse im Home an und startet sich ggf. im
eigenen Venv neu. Deshalb wird hier *vor* dem Import ein temporäres Home gesetzt
und Qt auf die Offscreen-Plattform umgestellt.
"""
import importlib.util
import os
import sys
import tempfile
from pathlib import Path

import pytest

_TMP_HOME = tempfile.mkdtemp(prefix="yplayer-test-home-")
os.environ["HOME"] = _TMP_HOME
os.environ["USERPROFILE"] = _TMP_HOME
os.environ["APPDATA"] = os.path.join(_TMP_HOME, "AppData", "Roaming")
os.environ["LOCALAPPDATA"] = os.path.join(_TMP_HOME, "AppData", "Local")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_app_module():
    spec = importlib.util.spec_from_file_location("YPlayer", REPO_ROOT / "YPlayer.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["YPlayer"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def yp():
    """Das geladene YPlayer-Modul (mit isoliertem Home-Verzeichnis)."""
    return _load_app_module()


@pytest.fixture(scope="session")
def qapp(yp):
    from PyQt6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def window(yp, qapp):
    """Ein frisches Hauptfenster; Discord-Hintergrundthread wird danach gestoppt."""
    win = yp.YPlayerWindow()
    yield win
    win.close()
