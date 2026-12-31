"""Tests für die Starter (YPlayer, YPlayer.pyw) und die Start-/Installationsskripte.

Es wird nie ein Fenster geöffnet: ``main`` wird durch eine Attrappe ersetzt.
"""
import importlib.machinery
import os
import re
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
    "name",
    ["run_yplayer.sh", "install.sh", "YPlayer.bat", "YPlayer-debug.bat", "YPlayer.desktop", "YPlayer", "YPlayer.pyw"],
)
def test_no_machine_specific_paths(name):
    text = (REPO_ROOT / name).read_text(encoding="utf-8")
    assert "/home/" not in text
    assert "C:\\Users" not in text


BATCH_FILES = ("YPlayer.bat", "YPlayer-debug.bat")


def _batch_lines(name):
    return (REPO_ROOT / name).read_text(encoding="ascii").splitlines()


def _is_comment(line):
    return line.strip().lower().startswith("rem")


@pytest.mark.parametrize("name", BATCH_FILES)
def test_batch_file_is_ascii_with_crlf(name):
    data = (REPO_ROOT / name).read_bytes()
    data.decode("ascii")  # Umlaute würden je nach Codepage falsch dargestellt
    assert data.count(b"\n") == data.count(b"\r\n"), f"{name} braucht CRLF-Zeilenenden"
    assert data.endswith(b"\r\n")


@pytest.mark.parametrize("name", BATCH_FILES)
def test_batch_file_has_no_parenthesised_blocks(name):
    """Klammerblöcke machen %errorlevel% und Pfade mit Klammern fehleranfällig."""
    for line in _batch_lines(name):
        stripped = line.strip()
        assert not stripped.endswith("("), line
        assert stripped != ")", line
        # Auch nicht hinter "set": eine Umgebungsvariable namens errorlevel verdeckt den echten Wert
        assert "%errorlevel%" not in stripped.lower(), line


# Jede Form, in der cmd.exe ein Aufrufargument einsetzt: %0-%9, %* und die
# Tilde-Varianten (%~1, %~dp0, %~$PATH:1 ...).
_BATCH_ARG_RE = re.compile(r"%(?:\*|[0-9]|~[^\s\"%]*?[0-9])")


def test_batch_argument_pattern_recognises_every_form():
    for text in ("%1", "%9", "%0", "%*", "%~1", "%~dp0", "%~f2", "%~nx1", "%~$PATH:1", '"%~1"=="--debug"'):
        assert _BATCH_ARG_RE.search(text), text
    for text in ("%RC%", "%errorlevel%", "%VENV_PY%", "100 %", "%%"):
        assert not _BATCH_ARG_RE.search(text), text


@pytest.mark.parametrize("name", BATCH_FILES)
def test_batch_file_never_expands_arguments(name):
    """Argumente werden als Text eingesetzt, *bevor* cmd.exe die Zeile zerlegt.

    Ein Argument wie  x"&calc"  verlässt dabei umgebende Anführungszeichen (und ein
    mit ^ maskiertes & kommt unmaskiert an). Dagegen gibt es in reinem Batch keine
    sichere Schreibweise, also darf kein Argument eingesetzt werden - auch nicht in
    Kommentaren, denn die Ersetzung findet auch dort statt. Erlaubt ist allein der
    Ordner der Datei selbst, und nur innerhalb von Anführungszeichen.
    """
    for line in _batch_lines(name):
        found = _BATCH_ARG_RE.findall(line)
        assert all(token == "%~dp0" for token in found), line
        if found:
            assert line == 'pushd "%~dp0"', line


@pytest.mark.parametrize("name", BATCH_FILES)
def test_batch_file_expands_only_its_own_variables(name):
    """Nur Variablen, die die Datei selbst setzt - nichts aus der Umgebung des Aufrufers."""
    lines = _batch_lines(name)
    own = {m.group(1).upper() for line in lines for m in [re.match(r'\s*set "([A-Za-z_]+)=', line)] if m}
    for line in lines:
        for var in re.findall(r"%([A-Za-z_][A-Za-z0-9_]*)%", line):
            assert var.upper() in own or var.lower() == "errorlevel", line
    text = "\n".join(lines).lower()
    # Verzögerte Ersetzung (!VAR!) und for-Variablen gibt es nicht; "call" wertet seine
    # Zeile ein zweites Mal aus und bekommt deshalb nur festen Text.
    assert "enabledelayedexpansion" not in text
    assert "setlocal enableextensions disabledelayedexpansion" in text
    assert "%%" not in text
    for line in lines:
        if re.match(r"\s*call\b", line, re.IGNORECASE):
            assert "%" not in line and '"' not in line, line


@pytest.mark.parametrize("name", BATCH_FILES)
def test_batch_comments_contain_no_command_separators(name):
    for line in _batch_lines(name):
        if _is_comment(line):
            assert not set(line) & set("&|<>^%"), line


def test_batch_debug_mode_comes_from_environment_not_arguments():
    main = _batch_lines("YPlayer.bat")
    assert 'if defined YPLAYER_DEBUG set "DEBUG=1"' in main
    assert not any("--debug" in line or "/debug" in line for line in main)
    # Der Hinweis für den Benutzer nennt den neuen Weg.
    assert any("YPlayer-debug.bat" in line and line.startswith("echo ") for line in main)

    debug = _batch_lines("YPlayer-debug.bat")
    assert debug.index('set "YPLAYER_DEBUG=1"') < debug.index("call YPlayer.bat")
    assert debug.index('pushd "%~dp0"') < debug.index("call YPlayer.bat")
    # Jede Sprungmarke, die angesprungen wird, existiert.
    for name in BATCH_FILES:
        lines = _batch_lines(name)
        labels = {line.strip().lower() for line in lines if line.startswith(":")}
        for line in lines:
            if not _is_comment(line):
                for target in re.findall(r"goto (:\w+)", line):
                    assert target.lower() in labels, line


def test_docs_do_not_advertise_batch_arguments():
    for name in ("README.md", "CONTRIBUTING.md"):
        text = (REPO_ROOT / name).read_text(encoding="utf-8")
        assert "YPlayer.bat --debug" not in text
        assert "YPlayer-debug.bat" in text


def test_desktop_entry_is_generic():
    entry = {}
    lines = (REPO_ROOT / "YPlayer.desktop").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "[Desktop Entry]"
    for line in lines[1:]:
        key, _, value = line.partition("=")
        entry[key] = value
    assert entry["Type"] == "Application"
    # Kein Feldcode: YPlayer nimmt keine Dateien/URLs an und soll nicht als Ziel angeboten werden
    assert entry["Exec"] == "yplayer"
    assert not any("%" in line for line in lines)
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
    assert entry["Exec"] == '"%s"' % str(launcher).replace("$", "\\\\$")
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


# -----------------------------------------------------------------------------
# install.sh / run_yplayer.sh: Sicherheit
# -----------------------------------------------------------------------------
_FAKE_BASE_PYTHON = r"""#!/bin/sh
# Ersatz fuer python3: protokolliert Aufrufe und spielt "venv" und "pip" nach.
self="$0"
{
    printf 'cwd=%s' "$PWD"
    for a in "$@"; do printf ' <%s>' "$a"; done
    printf '\n'
} >> "$FAKE_PY_LOG"
if [ "$1" != "-I" ]; then
    echo "Aufruf ohne -I" >&2
    exit 97
fi
shift
case "$1" in
    -c)
        case "$2" in
            *"import pip"*) [ -f "$(dirname "$self")/../pip-ok" ] || exit 1 ;;
        esac
        exit 0
        ;;
    -m)
        if [ "$2" = "venv" ]; then
            shift 2
            clear=0
            if [ "$1" = "--clear" ]; then clear=1; shift; fi
            dir="$1"
            if [ "$clear" -eq 1 ] && [ -d "$dir" ]; then
                find "$dir" -mindepth 1 -delete
            fi
            mkdir -p "$dir/bin"
            cp "$self" "$dir/bin/python3"
            chmod +x "$dir/bin/python3"
            : > "$dir/pyvenv.cfg"
            : > "$dir/pip-ok"
            exit 0
        fi
        exit 0
        ;;
esac
exit 0
"""


@pytest.fixture
def fake_install_env(repo_copy, tmp_path):
    """Umgebung für install.sh mit nachgebildetem python3 im PATH (kein Netzwerk)."""
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("install.sh verweigert die Ausführung als root")
    home = tmp_path / "ho me"
    home.mkdir()
    bin_dir = tmp_path / "fake bin"
    bin_dir.mkdir()
    python = bin_dir / "python3"
    python.write_text(_FAKE_BASE_PYTHON, encoding="utf-8")
    python.chmod(0o755)
    log = tmp_path / "python.log"
    log.write_text("", encoding="utf-8")

    def make_env(**extra):
        env = _env(home, FAKE_PY_LOG=str(log))
        env["PATH"] = f"{bin_dir}{os.pathsep}/usr/bin{os.pathsep}/bin"
        env.pop("CDPATH", None)
        env.update(extra)
        return env

    def run(*args, cwd=None, **extra):
        return subprocess.run(
            [str(repo_copy / "install.sh"), *args], env=make_env(**extra),
            cwd=cwd or tmp_path, capture_output=True, text=True,
        )

    def calls():
        return log.read_text(encoding="utf-8").splitlines()

    class Namespace:
        pass

    ns = Namespace()
    ns.home, ns.repo, ns.run, ns.calls, ns.python, ns.make_env = home, repo_copy, run, calls, python, make_env
    ns.default_venv = home / ".local/share/yplayer/venv"
    return ns


def _make_venv(path: Path, python: Path, with_pip: bool, marker: bool = False):
    (path / "bin").mkdir(parents=True)
    shutil.copy2(python, path / "bin" / "python3")
    (path / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    if with_pip:
        (path / "pip-ok").write_text("", encoding="utf-8")
    if marker:
        (path / ".yplayer-venv").write_text("x\n", encoding="utf-8")


@needs_bash
def test_install_creates_marked_venv_and_runs_python_isolated(fake_install_env, tmp_path):
    env = fake_install_env
    cwd = tmp_path / "arbeits ordner"
    cwd.mkdir()
    result = env.run(cwd=cwd)
    assert result.returncode == 0, result.stderr
    assert (env.default_venv / ".yplayer-venv").is_file()
    assert (env.default_venv / "pyvenv.cfg").is_file()
    calls = env.calls()
    assert len(calls) >= 5
    # Jeder Python-Aufruf läuft isoliert (-I): das aktuelle Verzeichnis und
    # PYTHONPATH landen nie in sys.path.
    assert all(f"cwd={cwd} <-I> " in line for line in calls), calls
    assert any("<-m> <venv>" in line for line in calls)
    assert not any("<--clear>" in line for line in calls)
    assert any("<-m> <pip> <install>" in line and "requirements.txt" in line for line in calls)

    # Zweiter Lauf: Venv bleibt bestehen und wird nicht neu angelegt
    (env.default_venv / "eigene-datei").write_text("x", encoding="utf-8")
    assert env.run().returncode == 0
    assert (env.default_venv / "eigene-datei").exists()
    assert sum("<-m> <venv>" in line for line in env.calls()) == 1

    result = env.run("--uninstall")
    assert result.returncode == 0, result.stderr
    assert not env.default_venv.exists()
    assert "Venv" in result.stdout


@needs_bash
@pytest.mark.parametrize("kind", ["daten", "venv-ohne-pip"])
def test_install_never_clears_foreign_directory(fake_install_env, tmp_path, kind):
    """YPLAYER_VENV auf einen fremden Ordner: nichts wird gelöscht oder überschrieben."""
    env = fake_install_env
    foreign = tmp_path / "fremder ordner"
    if kind == "daten":
        foreign.mkdir()
    else:  # z. B. mit uv oder "python -m venv --without-pip" angelegt
        _make_venv(foreign, env.python, with_pip=False)
    (foreign / "wichtig.txt").write_text("Daten", encoding="utf-8")
    before = sorted(p.relative_to(foreign).as_posix() for p in foreign.rglob("*"))

    result = env.run(YPLAYER_VENV=str(foreign))
    assert result.returncode == 1
    assert "Markierung" in result.stderr and str(foreign) in result.stderr
    assert sorted(p.relative_to(foreign).as_posix() for p in foreign.rglob("*")) == before
    assert not any("<venv>" in line for line in env.calls())
    # Abbruch vor allen weiteren Schritten
    assert not (env.home / ".local/bin/yplayer").exists()

    result = env.run("--uninstall", YPLAYER_VENV=str(foreign))
    assert result.returncode == 0, result.stderr
    assert (foreign / "wichtig.txt").read_text(encoding="utf-8") == "Daten"
    assert "bleibt erhalten" in result.stdout


@needs_bash
def test_install_uses_but_never_removes_shared_venv(fake_install_env, tmp_path):
    env = fake_install_env
    shared = tmp_path / "geteiltes venv"
    _make_venv(shared, env.python, with_pip=True)
    result = env.run(YPLAYER_VENV=str(shared))
    assert result.returncode == 0, result.stderr
    assert not (shared / ".yplayer-venv").exists()  # fremdes Venv wird nicht übernommen
    assert not any("<venv>" in line for line in env.calls())
    result = env.run("--uninstall", YPLAYER_VENV=str(shared))
    assert result.returncode == 0, result.stderr
    assert (shared / "pyvenv.cfg").exists() and (shared / "bin/python3").exists()


@needs_bash
def test_install_recreates_own_broken_venv(fake_install_env, tmp_path):
    env = fake_install_env
    own = tmp_path / "eigenes venv"
    _make_venv(own, env.python, with_pip=False, marker=True)
    (own / "alt").write_text("x", encoding="utf-8")
    result = env.run(YPLAYER_VENV=str(own))
    assert result.returncode == 0, result.stderr
    assert any("<-m> <venv> <--clear>" in line for line in env.calls())
    assert not (own / "alt").exists()
    assert (own / ".yplayer-venv").is_file()  # Markierung überlebt das Neuanlegen
    assert env.run("--uninstall", YPLAYER_VENV=str(own)).returncode == 0
    assert not own.exists()


@needs_bash
def test_install_fills_empty_directory(fake_install_env, tmp_path):
    env = fake_install_env
    empty = tmp_path / "leer"
    empty.mkdir()
    result = env.run(YPLAYER_VENV=str(empty))
    assert result.returncode == 0, result.stderr
    assert (empty / ".yplayer-venv").is_file() and (empty / "pyvenv.cfg").is_file()


@needs_bash
@pytest.mark.parametrize("with_pip", [True, False])
def test_install_adopts_legacy_default_venv_without_deleting(fake_install_env, with_pip):
    """Installation aus der Zeit vor der Markierung (nur am Standardpfad)."""
    env = fake_install_env
    _make_venv(env.default_venv, env.python, with_pip=with_pip)
    (env.default_venv / "behalten").write_text("x", encoding="utf-8")

    # Ohne Markierung löscht --uninstall das Venv nicht
    result = env.run("--uninstall")
    assert result.returncode == 0, result.stderr
    assert (env.default_venv / "behalten").exists()
    assert "bleibt erhalten" in result.stdout

    result = env.run()
    assert result.returncode == 0, result.stderr
    assert "verwaltet" in result.stdout
    assert (env.default_venv / ".yplayer-venv").is_file()
    assert (env.default_venv / "behalten").exists()
    assert not any("<--clear>" in line for line in env.calls())
    assert any("<-m> <venv>" in line for line in env.calls()) is (not with_pip)

    assert env.run("--uninstall").returncode == 0
    assert not env.default_venv.exists()


@needs_bash
def test_install_rejects_relative_venv_path(fake_install_env, tmp_path):
    env = fake_install_env
    (tmp_path / "rel").mkdir()
    (tmp_path / "rel" / "pyvenv.cfg").write_text("", encoding="utf-8")
    (tmp_path / "rel" / ".yplayer-venv").write_text("", encoding="utf-8")
    for args in ([], ["--uninstall"]):
        result = env.run(*args, YPLAYER_VENV="rel")
        assert result.returncode == 1
        assert "absoluter Pfad" in result.stderr
    assert (tmp_path / "rel" / "pyvenv.cfg").exists()


@needs_bash
@pytest.mark.parametrize("script", ["install.sh", "run_yplayer.sh"])
def test_scripts_ignore_cdpath(fake_install_env, tmp_path, script):
    """Ein exportiertes CDPATH darf die Ermittlung des Skript-Ordners nicht umlenken."""
    env = fake_install_env
    decoy = tmp_path / "köder"
    (decoy / env.repo.name).mkdir(parents=True)
    _fake_python(env.repo / "venv" / "bin" / "python3")
    args = ["--no-venv"] if script == "install.sh" else ["arg"]
    result = subprocess.run(
        ["bash", f"{env.repo.name}/{script}", *args],
        env=env.make_env(CDPATH=str(decoy)), cwd=tmp_path, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    if script == "install.sh":
        assert os.readlink(env.home / ".local/bin/yplayer") == str(env.repo / "run_yplayer.sh")
    else:
        assert result.stdout.splitlines() == [f"<{env.repo / 'YPlayer.py'}>", "<arg>"]

    # Auch über einen relativen Symlink (nur run_yplayer.sh löst Links auf)
    if script == "run_yplayer.sh":
        links = tmp_path / "links"
        links.mkdir()
        (decoy / "links").mkdir()
        (links / "yplayer").symlink_to(env.repo / script)
        result = subprocess.run(
            ["bash", "links/yplayer"], env=env.make_env(CDPATH=str(decoy)),
            cwd=tmp_path, capture_output=True, text=True,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.splitlines() == [f"<{env.repo / 'YPlayer.py'}>"]


@needs_bash
@pytest.mark.parametrize("script", ["install.sh", "run_yplayer.sh"])
def test_scripts_reset_cdpath_for_every_cd(script):
    for line in (REPO_ROOT / script).read_text(encoding="utf-8").splitlines():
        code = line.split("#", 1)[0]
        if "cd -P" in code:
            assert "CDPATH='' cd -P" in code, line


@needs_bash
def test_install_ignores_relative_xdg_data_home(fake_install_env, tmp_path):
    env = fake_install_env
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    result = env.run("--no-venv", cwd=cwd, XDG_DATA_HOME="relativ/daten")
    assert result.returncode == 0, result.stderr
    assert (env.home / ".local/share/applications/YPlayer.desktop").is_file()
    assert not (cwd / "relativ").exists()

    # Ein absoluter Wert wird weiterhin beachtet
    data = tmp_path / "xdg daten"
    result = env.run("--no-venv", cwd=cwd, XDG_DATA_HOME=str(data))
    assert result.returncode == 0, result.stderr
    assert (data / "applications/YPlayer.desktop").is_file()


@needs_bash
def test_desktop_entry_written_by_older_version_is_still_ours(fake_install_env):
    """Ältere Versionen schrieben "Exec=… %U": Deinstallation und Neuinstallation erkennen den Eintrag weiter."""
    env = fake_install_env
    desktop = env.home / ".local/share/applications/YPlayer.desktop"
    assert env.run("--no-venv").returncode == 0
    current = desktop.read_text(encoding="utf-8")
    exec_line = next(line for line in current.splitlines() if line.startswith("Exec="))
    assert "%" not in exec_line                     # kein Feldcode: YPlayer nimmt keine URLs entgegen
    desktop.write_text(current.replace(exec_line, exec_line + " %U"), encoding="utf-8")

    assert env.run("--no-venv").returncode == 0     # Neuinstallation ersetzt die alte Zeile
    assert desktop.read_text(encoding="utf-8") == current

    desktop.write_text(current.replace(exec_line, exec_line + " %U"), encoding="utf-8")
    result = env.run("--uninstall")
    assert result.returncode == 0, result.stderr
    assert not desktop.exists()


@pytest.mark.parametrize("name", BATCH_FILES)
def test_batch_file_reads_exit_codes_only_with_if_errorlevel(name):
    """`set "RC=%errorlevel%"` liest eine gleichnamige Umgebungsvariable statt des echten Rückgabewerts."""
    lines = [line for line in _batch_lines(name) if not _is_comment(line)]
    text = "\n".join(lines).lower()
    assert "%errorlevel%" not in text and "%rc%" not in text
    # Nach dem Start im Debug-Modus bzw. nach "call" folgt unmittelbar die Prüfung
    starts = [i for i, line in enumerate(lines)
              if line in ('"%VENV_PY%" "YPlayer.py"', "call YPlayer.bat")]
    assert starts
    for i in starts:
        assert re.fullmatch(r"if errorlevel 1 goto :\w+", lines[i + 1]), lines[i + 1]
    assert re.search(r"^exit /b 1$", "\n".join(lines), re.MULTILINE)


@needs_bash
def test_uninstall_keeps_foreign_desktop_entry_and_icons(fake_install_env):
    env = fake_install_env
    desktop = env.home / ".local/share/applications/YPlayer.desktop"
    icon = env.home / ".local/share/icons/hicolor/256x256/apps/yplayer.png"
    svg = env.home / ".local/share/icons/hicolor/scalable/apps/yplayer.svg"
    for path in (desktop, icon, svg):
        path.parent.mkdir(parents=True)
    desktop.write_text('[Desktop Entry]\nType=Application\nExec="/opt/anderes/run_yplayer.sh" %U\n', encoding="utf-8")
    icon.write_bytes(b"fremdes icon")
    svg.write_text("<svg/>", encoding="utf-8")

    result = env.run("--uninstall")
    assert result.returncode == 0, result.stderr
    assert "gehört nicht zu dieser Installation" in result.stdout
    assert desktop.exists() and icon.read_bytes() == b"fremdes icon" and svg.exists()

    # Ohne Menüeintrag bleiben fremde Icons ebenfalls liegen
    desktop.unlink()
    assert env.run("--uninstall").returncode == 0
    assert icon.exists() and svg.exists()

    # Der eigene Eintrag (und nur dann die Icons) wird entfernt
    assert env.run("--no-venv").returncode == 0
    assert desktop.exists()
    assert env.run("--uninstall").returncode == 0
    assert not desktop.exists() and not icon.exists() and not svg.exists()


@needs_bash
def test_install_rejects_percent_in_repo_path(tmp_path):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("install.sh verweigert die Ausführung als root")
    repo = tmp_path / "100% musik"
    repo.mkdir()
    for name in ("run_yplayer.sh", "install.sh", "YPlayer.py", "YPlayer.desktop",
                 "requirements.txt", "yplayer.png", "yplayer.svg"):
        shutil.copy2(REPO_ROOT / name, repo / name)
    home = tmp_path / "home"
    home.mkdir()
    result = subprocess.run(
        [str(repo / "install.sh"), "--no-venv"], env=_env(home), capture_output=True, text=True,
    )
    assert result.returncode == 1
    assert "Prozentzeichen" in result.stderr
    assert not (home / ".local").exists()
    # Entfernen bleibt möglich
    result = subprocess.run(
        [str(repo / "install.sh"), "--uninstall"], env=_env(home), capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr


@needs_bash
def test_run_script_does_not_import_from_current_directory(repo_copy, tmp_path):
    """Die Abhängigkeitsprüfung darf keinen Code aus dem Arbeitsverzeichnis laden."""
    home = tmp_path / "home"
    home.mkdir()
    (repo_copy / "YPlayer.py").write_text("print('gestartet')\n", encoding="utf-8")
    cwd = tmp_path / "downloads"
    cwd.mkdir()
    planted = "import pathlib\npathlib.Path(%r).write_text('x')\n" % str(tmp_path / "PWNED")
    for name in ("importlib.py", "sys.py", "PyQt6.py", "yt_dlp.py", "ytmusicapi.py", "sitecustomize.py"):
        (cwd / name).write_text(planted, encoding="utf-8")
    (cwd / "importlib").mkdir()
    (cwd / "importlib" / "__init__.py").write_text(planted, encoding="utf-8")
    (cwd / "importlib" / "util.py").write_text(planted, encoding="utf-8")

    # Ein echter Interpreter: nur er zeigt, ob wirklich nichts importiert wird.
    venv = tmp_path / "venv"
    (venv / "bin").mkdir(parents=True)
    (venv / "bin" / "python3").symlink_to(sys.executable)
    env = _env(home, YPLAYER_VENV=str(venv))
    env.pop("PYTHONPATH", None)
    result = subprocess.run(
        [str(repo_copy / "run_yplayer.sh")], env=env, cwd=cwd, capture_output=True, text=True,
    )
    assert not (tmp_path / "PWNED").exists(), result.stderr
    # Die Attrappen im Arbeitsverzeichnis zählen auch nicht als installierte Pakete.
    assert result.returncode in (0, 1)
    if result.returncode == 0:
        assert result.stdout == "gestartet\n"
    else:
        assert "Fehlende Python-Pakete" in result.stderr or "nicht gestartet" in result.stderr
