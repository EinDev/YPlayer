"""Tests für Abhängigkeiten: Untergrenzen, Lizenzübersicht und Lizenzdateien der Builds.

Kein Test braucht Netzwerk. Geprüft wird, dass die Sicherheits-Untergrenzen in
``requirements.txt`` stehen bleiben, dass ``THIRD_PARTY_LICENSES.md`` jedes
gebündelte Paket der Lock-Dateien nennt und dass ``tools/third_party_notices.py``
die Lizenzdateien wirklich einsammelt (und bei Lücken abbricht).
"""
import importlib.util
import re
import sys
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCKS = sorted((REPO_ROOT / "requirements").glob("build-*.txt"))


def _read(name):
    return (REPO_ROOT / name).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def notices():
    spec = importlib.util.spec_from_file_location(
        "third_party_notices", REPO_ROOT / "tools" / "third_party_notices.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _floors():
    """{normalisierter Name: kleinste erlaubte Version} aus requirements.txt."""
    floors = {}
    for line in _read("requirements.txt").splitlines():
        line = line.split(" #")[0].strip()
        if not line or line.startswith("#"):
            continue
        req = Requirement(line)
        lower = [Version(spec.version) for spec in req.specifier if spec.operator == ">="]
        assert len(lower) == 1, f"{req}: genau eine Untergrenze (>=) erwartet"
        floors[canonicalize_name(req.name)] = lower[0]
    return floors


# Älteste Versionen ohne die im Kommentar von requirements.txt genannte Lücke
# bzw. mit der API, die YPlayer nutzt. Wer hier senkt, muss wissen warum.
REQUIRED_FLOORS = {
    "pyqt6": "6.5.0",
    "pyqt6-qt6": "6.5.3",        # libwebp 1.3.2 (CVE-2023-4863)
    "yt-dlp": "2026.7.4",        # GHSA-6v4j-43gg-vj32 und ältere
    "ytmusicapi": "1.6.0",       # YTMusic.get_account_info()
    "brotli": "1.2.1",           # GHSA-9v8h-qqgm-4m35
    "urllib3": "2.8.0",          # GHSA-vxq7-64xx-v4gw, GHSA-8988-9cw3-xx77
    "requests": "2.33.0",        # GHSA-gc5v-m9x4-r6x2
}


@pytest.mark.parametrize("name", sorted(REQUIRED_FLOORS))
def test_requirements_floor_is_not_lowered(name):
    floors = _floors()
    assert name in floors, f"{name} fehlt in requirements.txt"
    assert floors[name] >= Version(REQUIRED_FLOORS[name]), (
        f"{name}>={floors[name]} lässt Versionen unter {REQUIRED_FLOORS[name]} zu"
    )


def test_requirements_have_no_upper_bounds():
    """yt-dlp (und alles andere) muss nach vorn frei bleiben - keine Obergrenzen."""
    for line in _read("requirements.txt").splitlines():
        line = line.split(" #")[0].strip()
        if line and not line.startswith("#"):
            assert all(spec.operator == ">=" for spec in Requirement(line).specifier), line


def test_app_uses_the_api_that_sets_the_ytmusicapi_floor():
    """Fällt get_account_info weg, darf die Untergrenze neu bewertet werden."""
    assert '_call_yt("get_account_info")' in _read("YPlayer.py")


def test_dev_requirements_floor_for_pytest():
    match = re.search(r"^pytest>=(\S+)$", _read("requirements-dev.txt"), flags=re.M)
    build = re.search(r"^pytest>=(\S+)$", _read("requirements/build.in"), flags=re.M)
    assert match and build
    # GHSA-6w46-j5rx-g56g: vorhersagbares Temp-Verzeichnis vor 9.0.3
    assert Version(match[1]) >= Version("9.0.3") and Version(build[1]) >= Version("9.0.3")


# -----------------------------------------------------------------------------
# Lizenzübersicht
# -----------------------------------------------------------------------------
def _documented_packages():
    text = _read("THIRD_PARTY_LICENSES.md")
    table = text.split("## Python-Pakete", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| ([A-Za-z0-9._-]+) \| ([^|]+) \| ([^|]*) \|$", table, flags=re.M)
    return {canonicalize_name(name): licence.strip() for name, licence, _url in rows if name != "Paket" and name.strip("-")}


def test_lock_files_exist():
    assert len(LOCKS) == 2


@pytest.mark.parametrize("lock", LOCKS, ids=lambda p: p.name)
def test_third_party_licenses_lists_every_bundled_package(lock, notices):
    """Ein neues Paket in der Lock-Datei braucht einen Eintrag (oder BUILD_ONLY) - bewusst von Hand."""
    documented = _documented_packages()
    pins = {canonicalize_name(name) for name in notices.read_lock(str(lock))}
    bundled = pins - {canonicalize_name(name) for name in notices.BUILD_ONLY}
    missing = sorted(bundled - set(documented))
    assert not missing, (
        f"{lock.name}: in THIRD_PARTY_LICENSES.md fehlen {missing} "
        "(Tabelle neu erzeugen oder BUILD_ONLY in tools/third_party_notices.py ergänzen)"
    )
    assert all(licence and licence != "unbekannt" for licence in documented.values())


def test_third_party_licenses_has_no_stale_entries(notices):
    pins = set()
    for lock in LOCKS:
        pins |= {canonicalize_name(name) for name in notices.read_lock(str(lock))}
    assert sorted(set(_documented_packages()) - pins) == []


def test_build_only_tools_are_not_runtime_requirements(notices):
    runtime = set(_floors())
    assert not runtime & {canonicalize_name(name) for name in notices.BUILD_ONLY}
    # Was YPlayer.py importiert, darf nie als reines Build-Werkzeug gelten.
    for name in ("pyqt6", "pyqt6-qt6", "yt-dlp", "ytmusicapi", "keyring", "requests", "certifi"):
        assert name not in notices.BUILD_ONLY


def test_third_party_licenses_states_the_copyleft_components():
    text = _read("THIRD_PARTY_LICENSES.md")
    documented = _documented_packages()
    assert documented["pyqt6"].startswith("GPL-3.0")
    assert "LGPL" in documented["pyqt6-qt6"]
    assert "FFmpeg" in text and "LGPL-2.1-or-later" in text
    assert "keine Rechtsberatung" in text


def test_notices_tool_collects_license_files_of_this_environment(notices, tmp_path):
    """Läuft gegen die Testumgebung selbst: jede installierte Laufzeit-Abhängigkeit hat Lizenzdateien."""
    installed = notices.installed()
    pins = {name: installed[name].version for name in ("yt-dlp", "ytmusicapi", "requests") if name in installed}
    assert {"yt-dlp", "ytmusicapi", "requests"} <= set(pins)
    notices.collect(pins, str(tmp_path / "out"))
    for name, version in pins.items():
        files = list((tmp_path / "out" / f"{name}-{version}").iterdir())
        assert files, name
    # Apache-2.0 verlangt, die NOTICE-Datei weiterzugeben.
    assert (tmp_path / "out" / f"requests-{pins['requests']}" / "NOTICE").is_file()
    assert any(path.name.startswith("python-") for path in (tmp_path / "out").iterdir())


def test_notices_tool_refuses_an_environment_that_does_not_match(notices):
    with pytest.raises(SystemExit) as excinfo:
        notices.resolve({"yt-dlp": "0.0.1", "gibt-es-nicht": "1.0"})
    message = str(excinfo.value)
    assert "gibt-es-nicht==1.0: nicht installiert" in message
    assert "die Lock-Datei verlangt 0.0.1" in message


def test_notices_tool_skips_build_only_packages(notices):
    installed = notices.installed()
    assert "pytest" in installed
    assert notices.resolve({"pytest": installed["pytest"].version}) == []


# -----------------------------------------------------------------------------
# Paketierung: Lizenzen werden ausgeliefert, Build-Werkzeuge nicht
# -----------------------------------------------------------------------------
def test_appimage_ships_licenses_and_excludes_build_tools():
    build = _read("build_appimage.sh")
    assert 'cp LICENSE THIRD_PARTY_LICENSES.md "$LICENSE_DIR/"' in build
    assert 'tools/third_party_notices.py --lock "$LOCK_FILE" --collect "$LICENSE_DIR/third-party"' in build
    for module in ("PyInstaller", "setuptools", "altgraph", "_distutils_hack", "pkg_resources"):
        assert f"--exclude-module {module} " in build, module


def test_windows_build_excludes_the_same_build_tools_as_the_appimage():
    """Der PyInstaller-Hook von yt-dlp zöge sonst PyInstaller und setuptools ins Programm."""
    release = _read(".github/workflows/release.yml")
    windows = release.split("\n  build-windows:\n", 1)[1].split("\n  build-linux:\n", 1)[0]
    appimage = re.findall(r"--exclude-module (\S+)", _read("build_appimage.sh").split("-m PyInstaller", 1)[1])
    assert appimage == ["PyInstaller", "altgraph", "setuptools", "_distutils_hack", "pkg_resources"]
    command = windows.split("-m PyInstaller\n", 1)[1].split("\n\n", 1)[0]
    assert re.findall(r"^ +--exclude-module (\S+)$", command, flags=re.M) == appimage
    assert command.rstrip().endswith("YPlayer.py")
    # Dieselben Pakete gelten für die Lizenzübersicht als reine Build-Werkzeuge.
    assert "--collect-all yt_dlp" in command


def test_windows_build_collects_license_files_with_the_build_interpreter():
    release = _read(".github/workflows/release.yml")
    windows = release.split("\n  build-windows:\n", 1)[1].split("\n  build-linux:\n", 1)[0]
    assert (
        r'& "$env:RUNNER_TEMP\build-venv\Scripts\python.exe" tools/third_party_notices.py'
        r" --lock requirements/build-windows-x64.txt --collect dist\YPlayer\licenses"
    ) in windows
    assert r"Copy-Item -LiteralPath LICENSE, THIRD_PARTY_LICENSES.md -Destination dist\YPlayer" in windows


def test_installer_ships_licenses():
    text = _read("installer.iss")
    assert 'Source: "LICENSE"; DestDir: "{app}"' in text
    assert 'Source: "THIRD_PARTY_LICENSES.md"; DestDir: "{app}"' in text


def test_notices_tool_needs_only_the_standard_library():
    """Es läuft im Build-Venv, in dem nur die Lock-Datei installiert ist."""
    source = _read("tools/third_party_notices.py")
    imported = set(re.findall(r"^import ([a-z_.]+)", source, flags=re.M))
    assert imported <= set(sys.stdlib_module_names) | {"importlib.metadata"}
    assert not re.search(r"^from ", source, flags=re.M)
