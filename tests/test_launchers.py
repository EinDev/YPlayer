"""Tests für die Starter (YPlayer, YPlayer.pyw) und die Start-/Installationsskripte.

Es wird nie ein Fenster geöffnet: ``main`` wird durch eine Attrappe ersetzt.
"""
import importlib.machinery
import os
import runpy
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
LAUNCHERS = ("YPlayer", "YPlayer.pyw")

needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="benötigt bash (Linux/macOS)",
)


@pytest.fixture
def fake_main(yp, monkeypatch):
    """Ersetzt YPlayer.main und stellt sys.path nach dem Test wieder her."""
    calls = []
    monkeypatch.setattr(yp, "main", lambda: calls.append("main"))
    monkeypatch.setattr(sys, "path", list(sys.path))
    return calls


@pytest.mark.parametrize("name", LAUNCHERS)
def test_launcher_calls_main(name, fake_main):
    runpy.run_path(str(REPO_ROOT / name), run_name="__main__")
    assert fake_main == ["main"]
    assert sys.path[0] == str(REPO_ROOT)


@pytest.mark.parametrize("name", LAUNCHERS)
def test_launcher_import_has_no_side_effect(name, fake_main):
    runpy.run_path(str(REPO_ROOT / name), run_name="nicht_main")
    assert fake_main == []


@pytest.mark.parametrize("name", LAUNCHERS)
def test_launcher_works_through_symlink(name, fake_main, tmp_path):
    link = tmp_path / "yplayer"
    try:
        link.symlink_to(REPO_ROOT / name)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks sind hier nicht erlaubt")
    runpy.run_path(str(link), run_name="__main__")
    assert fake_main == ["main"]
    # Der Ordner des Linkziels zählt, nicht der des Links.
    assert sys.path[0] == str(REPO_ROOT)


def test_import_resolves_to_yplayer_py():
    """`import YPlayer` trifft YPlayer.py - nicht den endungslosen Starter oder die .pyw."""
    spec = importlib.machinery.PathFinder.find_spec("YPlayer", [str(REPO_ROOT)])
    assert spec is not None
    assert Path(spec.origin).name == "YPlayer.py"
    # Auf Windows ist auch ".pyw" importierbar; ".py" muss davor stehen.
    assert importlib.machinery.SOURCE_SUFFIXES[0] == ".py"


@pytest.mark.parametrize("name", LAUNCHERS)
def test_launchers_stay_thin(name):
    """YPlayer.py ist die einzige Quelle; die Starter enthalten keine App-Logik."""
    source = (REPO_ROOT / name).read_text(encoding="utf-8")
    code = [
        line for line in source.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    assert len(code) <= 10
    assert "from YPlayer import main" in source


@pytest.mark.parametrize(
    "name", ["run_yplayer.sh", "install.sh", "YPlayer.bat", "YPlayer.desktop", "YPlayer", "YPlayer.pyw"]
)
def test_no_machine_specific_paths(name):
    text = (REPO_ROOT / name).read_text(encoding="utf-8")
    assert "/home/" not in text
    assert "C:\\Users" not in text


def test_batch_file_is_ascii_with_crlf():
    data = (REPO_ROOT / "YPlayer.bat").read_bytes()
    data.decode("ascii")  # Umlaute würden je nach Codepage falsch dargestellt
    assert data.count(b"\n") == data.count(b"\r\n"), "YPlayer.bat braucht CRLF-Zeilenenden"


def test_batch_file_has_no_parenthesised_blocks():
    """Klammerblöcke machen %errorlevel% und Pfade mit Klammern fehleranfällig."""
    for line in (REPO_ROOT / "YPlayer.bat").read_text(encoding="ascii").splitlines():
        stripped = line.strip()
        assert not stripped.endswith("("), line
        assert stripped != ")", line
        assert "%errorlevel%" not in stripped.lower() or stripped.lower().startswith("set "), line


def test_desktop_entry_is_generic():
    entry = {}
    lines = (REPO_ROOT / "YPlayer.desktop").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "[Desktop Entry]"
    for line in lines[1:]:
        key, _, value = line.partition("=")
        entry[key] = value
    assert entry["Type"] == "Application"
    assert entry["Exec"] == "yplayer %U"
    assert entry["Icon"] == "yplayer"
    assert entry["StartupWMClass"] == "YPlayer"
    assert entry["Terminal"] == "false"
    assert "Path" not in entry


@needs_bash
@pytest.mark.parametrize("name", ["run_yplayer.sh", "install.sh"])
def test_shell_scripts_parse_and_are_executable(name):
    script = REPO_ROOT / name
    subprocess.run(["bash", "-n", str(script)], check=True)
    assert os.access(script, os.X_OK)
    assert script.read_bytes().startswith(b"#!/usr/bin/env bash\n")


def _fake_python(path: Path, ok: bool = True) -> Path:
    """Ein Ersatz-„python3“: besteht die Abhängigkeitsprüfung (oder nicht) und gibt seine Argumente aus."""
    path.parent.mkdir(parents=True)
    path.write_text(
        "#!/bin/sh\n"
        'if [ "$1" = "-" ]; then cat >/dev/null; exit %d; fi\n'
        'for a in "$@"; do printf "<%%s>\\n" "$a"; done\n' % (0 if ok else 1),
        encoding="utf-8",
    )
    path.chmod(0o755)
    return path


@pytest.fixture
def repo_copy(tmp_path):
    """Kopie der Startskripte in einem Ordner mit Leer- und Sonderzeichen."""
    repo = tmp_path / "re po $x & (1)"
    repo.mkdir()
    for name in ("run_yplayer.sh", "install.sh", "YPlayer.py", "YPlayer.desktop",
                 "requirements.txt", "yplayer.png", "yplayer.svg"):
        shutil.copy2(REPO_ROOT / name, repo / name)
    return repo


def _env(home: Path, **extra):
    env = {k: v for k, v in os.environ.items() if k not in ("YPLAYER_VENV", "XDG_DATA_HOME")}
    env["HOME"] = str(home)
    env.update(extra)
    return env


@needs_bash
def test_run_script_prefers_yplayer_venv_and_passes_args(repo_copy, tmp_path):
    home = tmp_path / "ho me"
    home.mkdir()
    _fake_python(tmp_path / "ve nv" / "bin" / "python3")
    # Ein lokales venv existiert ebenfalls, darf aber nicht gewinnen.
    _fake_python(repo_copy / "venv" / "bin" / "python3", ok=False)
    link = tmp_path / "yplayer"
    link.symlink_to(repo_copy / "run_yplayer.sh")

    result = subprocess.run(
        [str(link), "a b", "--x=$HOME"],
        env=_env(home, YPLAYER_VENV=str(tmp_path / "ve nv")),
        cwd=tmp_path, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [f"<{repo_copy / 'YPlayer.py'}>", "<a b>", "<--x=$HOME>"]


@needs_bash
@pytest.mark.parametrize("venv_name", ["venv", ".venv"])
def test_run_script_falls_back_to_local_venv(repo_copy, tmp_path, venv_name):
    home = tmp_path / "home"
    home.mkdir()
    _fake_python(repo_copy / venv_name / "bin" / "python3")
    result = subprocess.run(
        [str(repo_copy / "run_yplayer.sh")], env=_env(home), capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [f"<{repo_copy / 'YPlayer.py'}>"]


@needs_bash
def test_run_script_reports_missing_dependencies(repo_copy, tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    _fake_python(repo_copy / "venv" / "bin" / "python3", ok=False)
    result = subprocess.run(
        [str(repo_copy / "run_yplayer.sh")], env=_env(home), capture_output=True, text=True,
    )
    assert result.returncode == 1
    assert result.stdout == ""
    assert "Fehler: YPlayer kann mit" in result.stderr
    assert "install.sh" in result.stderr


@needs_bash
def test_install_script_is_idempotent_and_uninstalls(repo_copy, tmp_path):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("install.sh verweigert die Ausführung als root")
    home = tmp_path / "ho me"
    home.mkdir()
    env = _env(home)
    install = str(repo_copy / "install.sh")
    desktop = home / ".local/share/applications/YPlayer.desktop"
    icon = home / ".local/share/icons/hicolor/256x256/apps/yplayer.png"
    link = home / ".local/bin/yplayer"

    for _ in range(2):  # zweimal: muss idempotent sein
        subprocess.run([install, "--no-venv"], env=env, check=True, capture_output=True)
    launcher = repo_copy / "run_yplayer.sh"
    assert link.is_symlink() and os.readlink(link) == str(launcher)
    assert icon.read_bytes() == (REPO_ROOT / "yplayer.png").read_bytes()
    assert (home / ".local/share/icons/hicolor/scalable/apps/yplayer.svg").is_file()

    entry = dict(
        line.partition("=")[::2] for line in desktop.read_text(encoding="utf-8").splitlines()[1:]
    )
    # Exec ist gequotet: "$" wird als \\$ geschrieben (Exec- plus String-Escaping).
    assert entry["Exec"] == '"%s" %%U' % str(launcher).replace("$", "\\\\$")
    assert entry["Icon"] == str(icon)
    assert entry["StartupWMClass"] == "YPlayer"

    # Die Daten des Benutzers und fremde Dateien bleiben bei --uninstall erhalten.
    data = home / ".local/share/yplayer"
    data.mkdir(parents=True)
    (data / "favorites.json").write_text("[]", encoding="utf-8")
    subprocess.run([install, "--uninstall"], env=env, check=True, capture_output=True)
    assert not desktop.exists() and not icon.exists() and not link.is_symlink()
    assert (data / "favorites.json").exists()
    subprocess.run([install, "--uninstall"], env=env, check=True, capture_output=True)


@needs_bash
def test_install_script_keeps_foreign_launcher(repo_copy, tmp_path):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("install.sh verweigert die Ausführung als root")
    home = tmp_path / "home"
    foreign = home / ".local/bin/yplayer"
    foreign.parent.mkdir(parents=True)
    foreign.write_text("fremd", encoding="utf-8")
    install = str(repo_copy / "install.sh")
    for args in (["--no-venv"], ["--uninstall"]):
        subprocess.run([install, *args], env=_env(home), check=True, capture_output=True)
        assert foreign.read_text(encoding="utf-8") == "fremd"
