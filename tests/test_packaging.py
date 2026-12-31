"""Tests für Version, Lock-Dateien und Build-Skripte (Paketierung).

Kein Test braucht Netzwerk oder öffnet ein Fenster: Geprüft wird, dass die
Versionsnummer genau eine Quelle hat (``__version__`` in YPlayer.py), dass
``--version`` vor allem anderen antwortet und dass die Lock-Dateien der
Release-Builds zu ``requirements.txt`` passen.
"""
import io
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

REPO_ROOT = Path(__file__).resolve().parent.parent
VERSION_RE = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z]+)*")
LOCKS = {
    "linux": REPO_ROOT / "requirements" / "build-linux-x86_64.txt",
    "win32": REPO_ROOT / "requirements" / "build-windows-x64.txt",
}

needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="benötigt bash (Linux/macOS)",
)


def _read(name):
    return (REPO_ROOT / name).read_text(encoding="utf-8")


# -----------------------------------------------------------------------------
# Version: eine Quelle, `--version` vor Qt, Venv-Wechsel und Drittanbieter-Importen
# -----------------------------------------------------------------------------
def _run_version(script, tmp_path, *extra_args):
    """Startet `python -S -E <script> --version` mit leerem Home.

    ``-S`` blendet site-packages aus: Würde vor der Antwort irgendein
    Drittanbieter-Modul (PyQt6, yt-dlp, ...) importiert, scheiterte der Aufruf.
    """
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "YPLAYER"))}
    env.update(HOME=str(tmp_path), USERPROFILE=str(tmp_path))
    return subprocess.run(
        [sys.executable, "-S", "-E", str(REPO_ROOT / script), *extra_args, "--version"],
        capture_output=True, text=True, env=env, cwd=tmp_path, timeout=60,
    )


def test_version_constant_is_well_formed(yp):
    assert isinstance(yp.__version__, str)
    assert VERSION_RE.fullmatch(yp.__version__), yp.__version__


@pytest.mark.parametrize("script", ["YPlayer.py", "YPlayer", "YPlayer.pyw"])
def test_version_flag_prints_version_without_third_party_imports(script, yp, tmp_path):
    proc = _run_version(script, tmp_path)
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"YPlayer {yp.__version__}\n"
    assert proc.stderr == ""
    # Nichts angelegt: Die Datenverzeichnisse entstehen erst nach der Antwort.
    assert list(tmp_path.iterdir()) == []


def test_version_flag_works_behind_other_arguments(yp, tmp_path):
    proc = _run_version("YPlayer.py", tmp_path, "--debug")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"YPlayer {yp.__version__}\n"


@pytest.mark.skipif(os.name != "posix", reason="Venv-Wechsel gibt es nur unter POSIX")
def test_version_flag_answers_before_venv_reexec(yp, tmp_path):
    """Ein (hier absichtlich kaputtes) YPlayer-Venv darf `--version` nicht beeinflussen."""
    venv_python = tmp_path / ".local" / "share" / "yplayer" / "venv" / "bin" / "python3"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("#!/bin/sh\necho falscher-interpreter\nexit 99\n", encoding="utf-8")
    venv_python.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "YPLAYER"))}
    env["HOME"] = str(tmp_path)
    proc = subprocess.run(
        [sys.executable, "-S", "-E", str(REPO_ROOT / "YPlayer.py"), "--version"],
        capture_output=True, text=True, env=env, timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout == f"YPlayer {yp.__version__}\n"


def test_version_flag_is_ignored_when_only_imported(yp):
    """pytest & Co. dürfen nicht beendet werden, nur weil ihr argv `--version` enthält."""
    assert yp._handle_version_flag(argv=["pytest", "--version"], entry_point=False) is None


def test_version_flag_requires_the_flag(yp):
    assert yp._handle_version_flag(argv=["YPlayer.py"], entry_point=True) is None
    # argv[0] ist der Programmname, kein Argument.
    assert yp._handle_version_flag(argv=["--version"], entry_point=True) is None
    assert yp._handle_version_flag(argv=["YPlayer.py", "--versionx"], entry_point=True) is None


def test_version_flag_exits_with_status_zero(yp, monkeypatch):
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    with pytest.raises(SystemExit) as exc:
        yp._handle_version_flag(argv=["YPlayer.py", "--version"], entry_point=True)
    assert exc.value.code == 0
    assert out.getvalue() == f"YPlayer {yp.__version__}\n"


def test_version_flag_survives_missing_stdout(yp, monkeypatch):
    """pythonw.exe und PyInstaller --windowed haben kein stdout (sys.stdout ist None)."""
    monkeypatch.setattr(sys, "stdout", None)
    with pytest.raises(SystemExit) as exc:
        yp._handle_version_flag(argv=["YPlayer.py", "--version"], entry_point=True)
    assert exc.value.code == 0


def test_version_is_defined_exactly_once():
    assert len(re.findall(r"^__version__\s*=", _read("YPlayer.py"), flags=re.M)) == 1


def test_installer_has_no_version_of_its_own():
    """installer.iss kennt nur den Platzhalter; die echte Version kommt per /DMyAppVersion."""
    text = _read("installer.iss")
    assert re.findall(r'#define\s+MyAppVersion\s+"([^"]*)"', text) == ["0.0.0"]
    assert "AppVersion={#MyAppVersion}" in text


def test_release_workflow_takes_version_from_yplayer_py():
    text = _read(".github/workflows/release.yml")
    assert "python3 YPlayer.py --version" in text
    # Tag und __version__ werden verglichen, bevor irgendetwas gebaut wird.
    assert '"$GITHUB_REF_NAME" != "v$version"' in text
    assert text.count("needs: prepare") == 2
    assert '"/DMyAppVersion=$env:APP_VERSION"' in text
    assert "APP_VERSION: ${{ needs.prepare.outputs.version }}" in text
    assert "YPLAYER_VERSION: ${{ needs.prepare.outputs.version }}" in text
    # Keine fest eingetragene Versionsnummer der App im Workflow.
    assert not re.search(r"(APP_VERSION|YPLAYER_VERSION):\s*[\"']?[0-9]", text)


def _fake_tools(tmp_path):
    """PATH-Verzeichnis, das dem Build-Skript eine x86_64-Maschine vorspielt."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("uname", "echo x86_64"), ("curl", "exit 97"), ("sha256sum", "exit 97")):
        tool = bin_dir / name
        tool.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
        tool.chmod(0o755)
    return bin_dir


def _run_build_script(tmp_path, **extra_env):
    env = dict(os.environ)
    env.update(
        PATH=f"{_fake_tools(tmp_path)}{os.pathsep}{env['PATH']}",
        HOME=str(tmp_path / "home"),
        PYTHON=sys.executable,
        YPLAYER_BUILD_CACHE=str(tmp_path / "cache"),
    )
    env.update(extra_env)
    return subprocess.run(
        ["bash", str(REPO_ROOT / "build_appimage.sh")],
        capture_output=True, text=True, env=env, timeout=120,
    )


@needs_bash
def test_build_script_rejects_mismatching_version(yp, tmp_path):
    proc = _run_build_script(tmp_path, YPLAYER_VERSION="0.0.1")
    assert proc.returncode != 0
    assert "YPLAYER_VERSION (0.0.1) passt nicht zu __version__" in proc.stderr
    assert f"({yp.__version__})" in proc.stderr
    # Abbruch vor jeder Veränderung: kein Venv, kein Download.
    assert not (tmp_path / "cache").exists()


@needs_bash
def test_build_script_refuses_to_clear_a_foreign_directory(tmp_path):
    """`venv --clear` leert das Zielverzeichnis - das darf nie fremde Daten treffen."""
    precious = tmp_path / "wichtig"
    precious.mkdir()
    (precious / "daten.txt").write_text("nicht löschen", encoding="utf-8")
    proc = _run_build_script(tmp_path, YPLAYER_BUILD_VENV=str(precious))
    assert proc.returncode != 0
    assert "ist aber kein Venv" in proc.stderr
    assert (precious / "daten.txt").read_text(encoding="utf-8") == "nicht löschen"


@needs_bash
@pytest.mark.parametrize("name", ["build_appimage.sh", "requirements/compile.sh"])
def test_build_scripts_parse_and_are_executable(name):
    script = REPO_ROOT / name
    subprocess.run(["bash", "-n", str(script)], check=True)
    assert os.access(script, os.X_OK)
    assert script.read_bytes().startswith(b"#!/usr/bin/env bash\n")


# -----------------------------------------------------------------------------
# Lock-Dateien der Release-Builds
# -----------------------------------------------------------------------------
def _parse_lock(path):
    """Liefert {normalisierter Name: (Version, Anzahl Prüfsummen)} einer Lock-Datei."""
    pins = {}
    current = None
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line.startswith(" "):
            match = re.fullmatch(r"([A-Za-z0-9._-]+)==(\S+)(?: \\)?", stripped)
            assert match, f"{path.name}: nicht exakt gepinnt: {line!r}"
            current = canonicalize_name(match[1])
            assert current not in pins, f"{path.name}: doppelt: {current}"
            pins[current] = [match[2], 0]
        else:
            assert current is not None, f"{path.name}: Prüfsumme ohne Paket: {line!r}"
            assert re.fullmatch(r"--hash=sha256:[0-9a-f]{64}(?: \\)?", stripped), f"{path.name}: {line!r}"
            pins[current][1] += 1
    return {name: tuple(value) for name, value in pins.items()}


def _input_requirements(platform):
    """Direkte Anforderungen aus requirements.txt und requirements/build.in für eine Plattform."""
    result = []
    for name in ("requirements.txt", "requirements/build.in"):
        for line in _read(name).splitlines():
            line = line.split(" #")[0].strip()
            if not line or line.startswith(("#", "-r")):
                continue
            req = Requirement(line)
            if req.marker is None or req.marker.evaluate({"sys_platform": platform}):
                result.append(req)
    return result


@pytest.mark.parametrize("platform", sorted(LOCKS))
def test_lock_file_pins_everything_with_hashes(platform):
    pins = _parse_lock(LOCKS[platform])
    assert len(pins) > 10
    for name, (_version, hashes) in pins.items():
        assert hashes >= 1, f"{name} hat keine Prüfsumme"


@pytest.mark.parametrize("platform", sorted(LOCKS))
def test_lock_file_satisfies_requirements_txt(platform):
    """Wer eine Untergrenze in requirements.txt anhebt, muss requirements/compile.sh laufen lassen."""
    pins = _parse_lock(LOCKS[platform])
    names = set()
    for req in _input_requirements(platform):
        name = canonicalize_name(req.name)
        names.add(name)
        assert name in pins, f"{req.name} fehlt in {LOCKS[platform].name}"
        assert req.specifier.contains(Version(pins[name][0]), prereleases=True), (
            f"{LOCKS[platform].name} pinnt {name}=={pins[name][0]}, verlangt ist {req}"
        )
    assert {"pyqt6", "yt-dlp", "ytmusicapi", "pyinstaller", "pytest"} <= names


def test_lock_files_differ_only_where_the_platform_demands_it():
    linux, windows = _parse_lock(LOCKS["linux"]), _parse_lock(LOCKS["win32"])
    # keyring (samt SecretStorage) ist in requirements.txt auf Linux beschränkt.
    assert {"keyring", "secretstorage"} <= set(linux)
    assert "keyring" not in windows
    # PyInstaller braucht unter Windows eigene Pakete; fehlten sie, bräche erst der Release-Build.
    assert {"pefile", "pywin32-ctypes"} <= set(windows)
    assert "pefile" not in linux
    # Gemeinsame Pakete tragen auf beiden Plattformen dieselbe Version.
    for name in set(linux) & set(windows):
        assert linux[name][0] == windows[name][0], name


def test_requirements_txt_stays_unpinned():
    """requirements.txt bleibt die lose Eingabe für Quellcode-Installationen (install.sh, YPlayer.bat)."""
    text = _read("requirements.txt")
    assert "--hash" not in text
    for platform in sorted(LOCKS):
        for req in _input_requirements(platform):
            assert all(spec.operator != "==" for spec in req.specifier), str(req)
    for script in ("install.sh", "YPlayer.bat"):
        content = _read(script)
        assert "requirements.txt" in content
        assert "require-hashes" not in content
        assert "requirements/build" not in content.replace("\\", "/")


def test_build_python_version_is_consistent():
    """Die Lock-Dateien gelten für genau eine Python-Version - überall dieselbe."""
    workflow = re.search(r'BUILD_PYTHON_VERSION:\s*"([0-9.]+)"', _read(".github/workflows/release.yml"))
    compile_sh = re.search(r'^PYTHON_VERSION="([0-9.]+)"', _read("requirements/compile.sh"), flags=re.M)
    build_sh = re.search(r'^LOCK_PYTHON_VERSION="([0-9.]+)"', _read("build_appimage.sh"), flags=re.M)
    assert workflow and compile_sh and build_sh
    assert workflow[1] == compile_sh[1] == build_sh[1]
    ci = _read(".github/workflows/ci.yml")
    assert ci.count(f'python-version: "{workflow[1]}"\n            lock: requirements/build-') == 2


def test_release_builds_install_only_from_lock_files():
    release = _read(".github/workflows/release.yml")
    installs = re.findall(r"pip install[^\n]*(?:\n\s+[^\n]*requirements/[^\n]*)?", release)
    assert len(installs) == 2, installs
    for command in installs:
        assert "--require-hashes" in command and "requirements/build-" in command, command
    build = _read("build_appimage.sh")
    assert '--require-hashes --only-binary=:all: -r "$LOCK_FILE"' in build
    assert "pip install --upgrade" not in build
