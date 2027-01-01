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
    # Tests und beide Builds warten auf die Versionsprüfung.
    assert text.count("needs: prepare") == 3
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
    installs = re.findall(r"pip install[^\n]*(?:\n +[^\n]+)?", release)
    assert len(installs) == 2, installs
    for command in installs:
        assert "--require-hashes --only-binary=:all: -r" in command, command
    jobs = _workflow_jobs(release)
    assert "requirements/build-windows-x64.txt" in jobs["build-windows"]
    assert '"$LOCK_FILE"' in jobs["test"] and "LOCK_FILE: ${{ matrix.lock }}" in jobs["test"]
    build = _read("build_appimage.sh")
    assert '--require-hashes --only-binary=:all: -r "$LOCK_FILE"' in build
    assert "pip install --upgrade" not in build


# -----------------------------------------------------------------------------
# Absicherung der Workflows (Build, Veröffentlichung, Lock-Aktualisierung)
#
# Die Workflows lassen sich lokal nicht ausführen. Diese Tests halten deshalb
# die Eigenschaften fest, auf denen die Sicherheit der Releases beruht - wer
# eine davon ändert, soll es bewusst tun.
# -----------------------------------------------------------------------------
WORKFLOWS = ("audit.yml", "ci.yml", "refresh-locks.yml", "release.yml")
RELEASE_FILES = (
    "YPlayer-Setup-x64.exe", "YPlayer-Windows-Portable-x64.zip", "YPlayer-x86_64.AppImage",
    "SHA256SUMS.txt", "pip-freeze-windows.txt", "pip-freeze-linux.txt",
    "bundle-files-windows.txt", "bundle-files-linux.txt",
)
# Lock-Datei des Prüfwerkzeugs (pip-audit) - kein Build-Lock, daher nicht in LOCKS.
AUDIT_LOCK = REPO_ROOT / "requirements" / "audit.txt"
ALL_LOCK_NAMES = ("build-linux-x86_64.txt", "build-windows-x64.txt", "audit.txt")


def _workflow_jobs(text):
    """Zerlegt den Text eines Workflows in {Job-Name: Text des Jobs}."""
    body = text.split("\njobs:\n", 1)[1]
    parts = re.split(r"^  ([A-Za-z][A-Za-z0-9_-]*):\n", body, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def _run_bodies(text):
    """Liefert die Skripte aller `run:`-Schritte eines Workflows."""
    bodies = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = re.match(r"( *)(?:- )?run: (.*)$", line)
        if not match:
            continue
        if match[2] not in ("|", ">-"):
            bodies.append(match[2])
            continue
        indent = len(match[1])
        block = []
        for following in lines[index + 1:]:
            if following.strip() and len(following) - len(following.lstrip()) <= indent:
                break
            block.append(following)
        bodies.append("\n".join(block))
    return bodies


def _code(text):
    """Text ohne Kommentarzeilen (Kommentare dürfen z. B. `--clobber` erwähnen)."""
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


@pytest.mark.parametrize("name", WORKFLOWS)
def test_workflow_actions_are_pinned_and_scripts_take_no_expressions(name):
    text = _read(f".github/workflows/{name}")
    uses = re.findall(r"^\s*(?:- )?uses: (\S+)(.*)$", text, flags=re.M)
    assert uses
    for action, comment in uses:
        # Vollständige Commit-SHA statt eines verschiebbaren Tags, Version als Kommentar.
        assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", action), action
        assert re.fullmatch(r" # v\d+\.\d+\.\d+", comment), (action, comment)
    bodies = _run_bodies(text)
    assert len(bodies) >= 4
    for body in bodies:
        # Werte kommen über `env:` in die Skripte, nie per ${{ }} in den Skripttext.
        assert "${{" not in body, body
    # Ohne ausdrückliche Rechte je Job gilt: nur lesen.
    assert "\npermissions:\n  contents: read\n" in text
    assert "pull_request_target" not in text


def test_release_is_published_only_for_pushed_tags_and_never_overwritten():
    release = _read(".github/workflows/release.yml")
    jobs = _workflow_jobs(release)
    assert set(jobs) == {"prepare", "test", "build-windows", "build-linux", "release"}
    # Nur der Veröffentlichungs-Job darf schreiben - und nur bei einem gepushten Tag.
    for name, job in jobs.items():
        assert ("contents: write" in job) == (name == "release"), name
    publish = jobs["release"]
    assert "    if: github.event_name == 'push' && startsWith(github.ref, 'refs/tags/v')\n" in publish
    assert "    needs: [test, build-windows, build-linux]\n" in publish
    # Bestehende Releases werden nie verändert.
    code = _code(release)
    assert "--clobber" not in code
    assert "gh release upload" not in code and "gh release edit" not in code and "gh release delete" not in code
    assert code.count("gh release create") == 1 and "--verify-tag" in publish
    for job in (jobs["prepare"], publish):
        assert 'if gh release view "$GITHUB_REF_NAME" > /dev/null 2>&1; then' in job
    # Der Veröffentlichungs-Job führt keinen Code aus dem Repository oder von PyPI aus.
    assert "actions/checkout" not in publish
    assert not re.search(r"pip install|\bpython|pytest|\./", _code(publish))


def test_release_tag_must_be_part_of_main():
    prepare = _workflow_jobs(_read(".github/workflows/release.yml"))["prepare"]
    assert "fetch-depth: 0" in prepare
    assert 'branch_ref="refs/remotes/origin/$RELEASE_BRANCH"' in prepare
    assert 'git merge-base --is-ancestor "$commit" "$branch_ref"' in prepare
    assert re.search(r"^  RELEASE_BRANCH: main$", _read(".github/workflows/release.yml"), flags=re.M)


def test_release_builds_use_a_fresh_environment_without_cache_or_tests():
    release = _read(".github/workflows/release.yml")
    jobs = _workflow_jobs(release)
    # Kein Abhängigkeits-Cache im Release-Workflow (in der CI ist er in Ordnung).
    assert not re.search(r"^\s*cache(-dependency-path)?:", release, flags=re.M)
    assert "actions/cache" not in release
    assert "cache: pip" in _read(".github/workflows/ci.yml")
    for name in ("build-windows", "build-linux"):
        assert "pytest" not in _code(jobs[name]), name
    assert "python -m pytest" in jobs["test"]
    windows = jobs["build-windows"]
    venv_python = r'& "$env:RUNNER_TEMP\build-venv\Scripts\python.exe" -m'
    assert r'run: python -m venv "$env:RUNNER_TEMP\build-venv"' in windows
    # Installiert, gebaut und protokolliert wird nur mit dem Interpreter des Build-Venvs.
    assert windows.count(venv_python) == 3
    assert f"{venv_python} PyInstaller\n" in windows
    assert f"{venv_python} pip freeze" in windows
    assert not re.search(r"^\s+(?:run: )?python -m (?!venv )", _code(windows), flags=re.M)
    # Unter Linux legt build_appimage.sh das Build-Venv an; der Job installiert selbst nichts.
    assert "pip install" not in jobs["build-linux"]
    assert "./build_appimage.sh" in jobs["build-linux"]


def test_all_workflows_are_covered_by_these_tests():
    """Ein neuer Workflow muss in WORKFLOWS stehen, sonst prüft ihn hier niemand."""
    found = sorted(path.name for path in (REPO_ROOT / ".github" / "workflows").iterdir())
    assert found == sorted(WORKFLOWS)


def test_windows_build_ships_licenses_before_packaging():
    """ZIP und Installer entstehen aus dist\\YPlayer - die Lizenzen müssen vorher dort liegen."""
    windows = _workflow_jobs(_read(".github/workflows/release.yml"))["build-windows"]
    collect = (
        r'& "$env:RUNNER_TEMP\build-venv\Scripts\python.exe" tools/third_party_notices.py'
        r" --lock requirements/build-windows-x64.txt --collect dist\YPlayer\licenses" "\n"
        "          if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }\n"
    )
    assert collect in windows
    copy = r"Copy-Item -LiteralPath LICENSE, THIRD_PARTY_LICENSES.md -Destination dist\YPlayer" "\n"
    assert copy in windows
    order = [windows.index(marker) for marker in (
        "-m PyInstaller\n", collect, copy, "- name: Record bundle contents\n",
        "installer.iss\n", "Compress-Archive -Path dist\\YPlayer\\*",
    )]
    assert order == sorted(order)
    # Der Installer übernimmt das ganze Verzeichnis samt Unterordnern (licenses\...).
    assert (
        r'Source: "dist\YPlayer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs'
        in _read("installer.iss")
    )


def test_release_builds_record_the_bundle_contents():
    """Welche Dateien (auch Bibliotheken des Build-Rechners) im Programm stecken, ist je Release nachlesbar."""
    jobs = _workflow_jobs(_read(".github/workflows/release.yml"))
    windows, linux = jobs["build-windows"], jobs["build-linux"]
    assert "Get-ChildItem -LiteralPath $root -Recurse -File -Force" in windows
    assert "[Array]::Sort($lines, [StringComparer]::Ordinal)" in windows
    assert "$lines | Out-File -FilePath bundle-files-windows.txt -Encoding utf8" in windows
    assert (
        "find build/AppDir -mindepth 1 \\( -type f -o -type l \\) -printf '%P\\t%s\\n' \\\n"
        "            | LC_ALL=C sort > bundle-files-linux.txt\n"
    ) in linux
    # Die Liste entsteht, nachdem das Programm vollständig ist, und wird mit hochgeladen.
    assert linux.index("./build_appimage.sh") < linux.index("bundle-files-linux.txt")
    for job, name in ((windows, "bundle-files-windows.txt"), (linux, "bundle-files-linux.txt")):
        upload = job.split("actions/upload-artifact@", 1)[1]
        assert f"            {name}\n" in upload, name
    # build_appimage.sh baut das AppImage genau aus diesem Verzeichnis.
    build = _read("build_appimage.sh")
    assert 'APPDIR="build/AppDir"' in build
    assert '"$APPIMAGETOOL" --runtime-file "$APPIMAGE_RUNTIME" "$APPDIR" "$OUTPUT"' in build


def test_every_release_file_is_published_and_attested():
    publish = _workflow_jobs(_read(".github/workflows/release.yml"))["release"]
    subjects = re.search(r"subject-path: \|\n((?: +release/\S+\n)+)", publish)
    assert subjects
    assert sorted(line.strip() for line in subjects[1].splitlines()) == sorted(f"release/{name}" for name in RELEASE_FILES)
    files = re.search(r"files=\(\n((?: +\S+\n)+) +\)", publish)
    assert files
    assert sorted(line.strip() for line in files[1].splitlines()) == sorted(RELEASE_FILES)


def test_lock_refresh_separates_resolver_from_write_access():
    text = _read(".github/workflows/refresh-locks.yml")
    jobs = _workflow_jobs(text)
    assert list(jobs) == ["compile", "propose"]
    compile_job, propose = jobs["compile"], _code(jobs["propose"])
    # Der Job, der fremden Code (uv) ausführt, hat keinerlei Schreibrechte ...
    assert "    permissions:\n      contents: read\n    defaults:" in compile_job
    assert ": write" not in _code(compile_job)
    assert "github.token" not in compile_job and "GH_TOKEN" not in compile_job
    assert "requirements/compile.sh --upgrade" in compile_job
    # ... und uv wird mit Prüfsumme installiert.
    assert re.search(r'^  UV_VERSION: "\d+\.\d+\.\d+"$', text, flags=re.M)
    assert re.search(r"^  UV_SHA256: [0-9a-f]{64}$", text, flags=re.M)
    assert "printf 'uv==%s --hash=sha256:%s\\n' \"$UV_VERSION\" \"$UV_SHA256\"" in compile_job
    assert "pip install --require-hashes --only-binary=:all: --no-deps -r" in compile_job
    assert text.count("pip install") == 1
    # Der Job mit Schreibrechten führt nichts aus PyPI, dem Artefakt oder dem Checkout aus.
    assert "    needs: compile\n" in propose
    assert not re.search(r"\b(pip|uv|python3?|setup-python|compile\.sh)\b", propose.replace("requirements/compile.sh --upgrade\\`", ""))
    assert "persist-credentials: false" in propose
    # Übernommen werden genau die zwei Lock-Dateien, und nur mit Pins und SHA256-Prüfsummen.
    names = " ".join(ALL_LOCK_NAMES)
    assert f"expected=({names})" in propose
    assert "--hash=sha256:[0-9a-f]{64}" in propose
    assert "git add -- " + " ".join(f"requirements/{name}" for name in ALL_LOCK_NAMES) + "\n" in propose
    upload = compile_job.split("actions/upload-artifact@", 1)[1]
    assert re.findall(r"^ {12}(\S+)$", upload, flags=re.M) == [f"requirements/{name}" for name in ALL_LOCK_NAMES]
    assert "'^ M requirements/(build-linux-x86_64|build-windows-x64|audit)\\.txt$'" in propose
    # Pushes mit GITHUB_TOKEN lösen keine Workflows aus - sie werden von Hand gestartet.
    for workflow in ("ci.yml", "audit.yml", "release.yml"):
        assert f'gh workflow run {workflow} --ref "$BRANCH"' in propose
        assert "\n  workflow_dispatch:\n" in _read(f".github/workflows/{workflow}")
    assert "git add -A" not in propose and "git add ." not in propose


@needs_bash
def test_lock_refresh_validation_pattern_accepts_only_pins_and_hashes(tmp_path):
    """Die Muster des Prüfschritts gegen die echten Lock-Dateien und gegen Einschleusungen."""
    propose = _workflow_jobs(_read(".github/workflows/refresh-locks.yml"))["propose"]
    patterns = dict(re.findall(r"^ +(comment|pin|hash)='(.*)'$", propose, flags=re.M))
    assert set(patterns) == {"comment", "pin", "hash"}

    def rejected(content):
        sample = tmp_path / "lock.txt"
        sample.write_bytes(content)
        command = ["grep", "-nvE"]
        for pattern in patterns.values():
            command += ["-e", pattern]
        proc = subprocess.run([*command, str(sample)], capture_output=True, env={**os.environ, "LC_ALL": "C"})
        assert proc.returncode in (0, 1), proc.stderr
        return proc.stdout.decode("latin-1").splitlines()

    for path in (*LOCKS.values(), AUDIT_LOCK):
        assert rejected(path.read_bytes()) == [], path.name
        # Die Grenzen des Prüfschritts: Größe und Mindestzahl an Pins.
        assert 1000 <= path.stat().st_size <= 1048576, path.name
        assert len(_parse_lock(path)) >= 10, path.name
    digest = "0" * 64
    good = f"idna==3.22 \\\n    --hash=sha256:{digest} \\\n    --hash=sha256:{digest}\n    # via requests\n"
    assert rejected(good.encode()) == []
    for bad in (
        "--extra-index-url https://example.invalid/simple",
        "--index-url=https://example.invalid/simple",
        "-r ../other.txt",
        "-e .",
        "idna @ https://example.invalid/idna.whl \\",
        "https://example.invalid/idna.whl",
        "idna>=3.22 \\",
        "idna==3.22 --index-url=https://example.invalid \\",
        "idna==3.22",
        f"    --hash=md5:{digest[:32]}",
        f"    --hash=sha256:{digest[:63]}",
        f"    --hash=sha256:{digest} --extra-index-url https://example.invalid",
        "idna==3.22 \\\r",
        "# caf\u00e9",
        "# \x1b[31m",
    ):
        assert len(rejected(good.encode() + bad.encode() + b"\n")) == 1, bad


def test_lock_refresh_and_dependabot_wait_before_adopting_new_releases():
    compile_sh = _read("requirements/compile.sh")
    assert 'LOCK_COOLDOWN="${YPLAYER_LOCK_COOLDOWN:-7 days}"' in compile_sh
    assert '--exclude-newer "$LOCK_COOLDOWN"' in compile_sh
    # Keine Ausnahme für einzelne Pakete.
    assert "--exclude-newer-package" not in _code(compile_sh)
    dependabot = _read(".github/dependabot.yml")
    entries = re.split(r"^  - package-ecosystem: ", dependabot, flags=re.M)[1:]
    assert sorted(entry.split("\n", 1)[0] for entry in entries) == ["github-actions", "pip"]
    for entry in entries:
        assert "    cooldown:\n      default-days: 7\n" in entry, entry
    # Dependabot liest auch *.txt/*.in in Unterordnern von "/": die Lock-Dateien ausnehmen.
    pip_entry = next(entry for entry in entries if entry.startswith("pip\n"))
    assert '    exclude-paths:\n      - "requirements/**"\n' in pip_entry


def test_dependabot_leaves_the_reasoned_floors_alone():
    """`>=`-Untergrenzen haben Gründe - Dependabot hebt sie nicht wöchentlich auf die neueste Version."""
    dependabot = _read(".github/dependabot.yml")
    entries = re.split(r"^  - package-ecosystem: ", dependabot, flags=re.M)[1:]
    pip_entry = next(entry for entry in entries if entry.startswith("pip\n"))
    assert "\n    versioning-strategy: increase-if-necessary\n" in pip_entry
    assert "versioning-strategy" not in next(entry for entry in entries if entry.startswith("github-actions\n"))
    # Ersatz für die entfallenden wöchentlichen Pull Requests: die CI läuft von selbst.
    ci = _read(".github/workflows/ci.yml")
    assert re.search(r'^  schedule:\n(?:    #.*\n)*    - cron: "\d+ \d+ \* \* \d"$', ci, flags=re.M)


def test_codeowners_names_the_maintainer_for_everything():
    """Die Branch-Regel verlangt die Freigabe eines Code-Owners (siehe refresh-locks.yml)."""
    lines = [line for line in _read(".github/CODEOWNERS").splitlines() if line and not line.startswith("#")]
    assert lines == ["* @LunaByteGirl"]
    assert "github.repository_owner == 'LunaByteGirl'" in _read(".github/workflows/refresh-locks.yml")


# -----------------------------------------------------------------------------
# Prüfung auf bekannte Sicherheitslücken (audit.yml) und Test der Untergrenzen
# -----------------------------------------------------------------------------
def test_audit_lock_file_is_complete_and_generated_like_the_build_locks():
    pins = _parse_lock(AUDIT_LOCK)
    assert "pip-audit" in pins
    assert all(hashes >= 1 for _version, hashes in pins.values())
    requirement = Requirement(_code(_read("requirements/audit.in")).strip())
    assert canonicalize_name(requirement.name) == "pip-audit"
    assert requirement.specifier.contains(Version(pins["pip-audit"][0]))
    compile_sh = _read("requirements/compile.sh")
    # Dieselbe Funktion (Prüfsummen, nur Wheels, Karenzzeit) für alle drei Dateien.
    assert re.findall(r"^compile (\S+) (\S+) (\S+) \"\$@\"$", compile_sh, flags=re.M) == [
        ("build.in", "x86_64-manylinux_2_35", "build-linux-x86_64.txt"),
        ("build.in", "x86_64-pc-windows-msvc", "build-windows-x64.txt"),
        ("audit.in", "x86_64-manylinux_2_35", "audit.txt"),
    ]
    assert compile_sh.count("uv pip compile") == 1 and 'uv pip compile "$input"' in compile_sh
    # pip-audit gehört nicht in die Programme: kein Bezug aus den Build-Eingaben.
    assert "audit" not in _read("requirements/build.in")
    assert "pip-audit" not in _parse_lock(LOCKS["linux"]) and "pip-audit" not in _parse_lock(LOCKS["win32"])


def test_audit_workflow_only_reads_and_installs_pip_audit_hash_pinned():
    text = _read(".github/workflows/audit.yml")
    jobs = _workflow_jobs(text)
    assert list(jobs) == ["pip-audit"]
    job = jobs["pip-audit"]
    # Keine Schreibrechte, kein Token, kein Cache.
    assert "    permissions:\n      contents: read\n    defaults:" in job
    assert ": write" not in _code(text)
    assert "github.token" not in text and "GH_TOKEN" not in text and "secrets." not in text
    assert "persist-credentials: false" in job
    assert not re.search(r"^\s*cache(-dependency-path)?:", text, flags=re.M)
    # pip-audit kommt mit Prüfsummen aus der eigenen Lock-Datei, in ein eigenes Venv.
    assert _code(text).count("pip install") == 1
    assert (
        '"$RUNNER_TEMP/audit-venv/bin/python" -m\n'
        "          pip install --require-hashes --only-binary=:all: -r\n"
        "          requirements/audit.txt\n"
    ) in job
    compile_sh = re.search(r'^PYTHON_VERSION="([0-9.]+)"', _read("requirements/compile.sh"), flags=re.M)
    assert f'python-version: "{compile_sh[1]}"\n' in job
    # Geprüft werden alle Lock-Dateien (ohne Auflösung) und eine frische Auflösung.
    names = " ".join(f"requirements/{name}" for name in ALL_LOCK_NAMES)
    assert f"for lock in {names}; do\n" in job
    assert '/bin/pip-audit" --progress-spinner off --require-hashes --disable-pip -r "$lock"' in job
    assert re.search(r'/bin/pip-audit" --progress-spinner off -r\n +requirements\.txt\n', job)
    # Voreingestellter Dienst (PyPI); ein Fund lässt den Lauf scheitern.
    assert "--vulnerability-service" not in text and "-s osv" not in text
    assert "continue-on-error" not in text and "|| true" not in text
    assert "--ignore-vuln" not in text


def test_audit_workflow_runs_daily_and_for_requirement_changes():
    text = _read(".github/workflows/audit.yml")
    triggers = text.split("\non:\n", 1)[1].split("\npermissions:\n", 1)[0]
    paths = (
        '    paths:\n      - "requirements*.txt"\n      - "requirements/**"\n'
        '      - ".github/workflows/audit.yml"\n'
    )
    assert f"  push:\n    branches: [main]\n{paths}" in triggers
    assert f"  pull_request:\n{paths}" in triggers
    assert re.search(r'^    - cron: "\d+ \d+ \* \* \*"$', triggers, flags=re.M)   # täglich
    assert "    if: github.event_name != 'schedule' || github.repository_owner == 'LunaByteGirl'\n" in text


def test_ci_tests_the_declared_floors():
    """Die Untergrenzen aus requirements.txt werden wirklich installiert und getestet."""
    ci = _read(".github/workflows/ci.yml")
    jobs = _workflow_jobs(ci)
    assert set(jobs) == {"lint", "typecheck", "test", "floors"}
    floors = jobs["floors"]
    assert "    runs-on: ubuntu-latest\n" in floors            # x86_64
    assert '          python-version: "3.11"\n' in floors       # älteste unterstützte Version
    assert not re.search(r"^\s*cache(-dependency-path)?:", floors, flags=re.M)
    # uv mit Prüfsumme, dieselbe Version wie beim Erzeugen der Lock-Dateien.
    refresh = _read(".github/workflows/refresh-locks.yml")
    for key, pattern in (("UV_VERSION", r'"\d+\.\d+\.\d+"'), ("UV_SHA256", r"[0-9a-f]{64}")):
        values = [re.search(rf"^  {key}: ({pattern})$", text, flags=re.M) for text in (ci, refresh)]
        assert all(values), key
        assert values[0][1] == values[1][1], key
    assert "printf 'uv==%s --hash=sha256:%s\\n' \"$UV_VERSION\" \"$UV_SHA256\"" in floors
    assert "pip install --require-hashes --only-binary=:all: --no-deps -r" in floors
    install = (
        "uv pip install --system --resolution lowest-direct\n"
        '          --only-binary :all: --exclude-newer "7 days"\n'
        "          -r requirements-dev.txt\n"
    )
    assert install in floors
    # Erst wird geprüft, dass wirklich die Untergrenzen installiert sind, dann getestet.
    check = 'python -m pip install --dry-run --no-index --no-deps -r "$RUNNER_TEMP/floors.txt"\n'
    order = [floors.index(marker) for marker in (install, check, "run: python -m pytest -v\n")]
    assert order == sorted(order)


@needs_bash
def test_floor_check_turns_every_requirement_into_an_exact_pin(tmp_path):
    """Die sed-Zeile des Floors-Jobs gegen die echte requirements.txt."""
    floors = _workflow_jobs(_read(".github/workflows/ci.yml"))["floors"]
    pipeline = re.search(r"^ +(grep -vE .*) \\\n +(\| sed -E '.*') \\\n", floors, flags=re.M)
    assert pipeline
    proc = subprocess.run(
        ["bash", "-c", f"set -eo pipefail; {pipeline[1]} {pipeline[2]}"],
        capture_output=True, text=True, cwd=REPO_ROOT, check=True,
    )
    produced = proc.stdout.splitlines()
    expected = []
    for line in _read("requirements.txt").splitlines():
        line = line.split(" #")[0].strip()
        if line and not line.startswith("#"):
            req = Requirement(line)
            (spec,) = req.specifier
            assert spec.operator == ">="
            expected.append(f"{req.name}=={spec.version}")
    assert produced == expected and len(produced) >= 8


def test_ci_verifies_that_every_test_run_was_complete():
    """Nach jedem Testlauf prüft ein eigener Schritt den Laufbericht (tools/check_test_run.py).

    Ein pytest-Prozess, der mittendrin mit Status 0 endet, ließe den Schritt "Run tests"
    sonst grün erscheinen, obwohl ein Teil der Tests nie gelaufen ist.
    """
    ci = _read(".github/workflows/ci.yml")
    jobs = _workflow_jobs(ci)
    run = (
        "      - name: Run tests\n"
        "        env:\n"
        "          YPLAYER_TEST_RUN_FILE: ${{ runner.temp }}/yplayer-test-run.json\n"
        "        run: python -m pytest -v\n"
    )
    check = (
        "      - name: Check that the test run was complete\n"
        "        env:\n"
        "          YPLAYER_TEST_RUN_FILE: ${{ runner.temp }}/yplayer-test-run.json\n"
        '        run: python tools/check_test_run.py "$YPLAYER_TEST_RUN_FILE"\n'
    )
    for name in ("test", "floors"):
        job = jobs[name]
        assert job.count(run) == 1 and job.count(check) == 1, name
        assert job.index(run) < job.index(check), name
        # Der Prüfschritt ist der letzte des Jobs und läuft nur nach einem grünen Testschritt
        assert "- name:" not in job[job.index(check) + len(check):], name
        assert "continue-on-error" not in job and "if: always()" not in job, name
    # Kein weiterer pytest-Aufruf ohne diese Prüfung
    assert ci.count("python -m pytest") == 2
    assert (REPO_ROOT / "tools" / "check_test_run.py").is_file()
    # Das Werkzeug kommt ohne zusätzliche Pakete aus
    imports = set(re.findall(r"^(?:import|from) (\w+)", _read("tools/check_test_run.py"), flags=re.M))
    assert imports == {"json", "sys"}
    # Die Test-Infrastruktur schreibt den Bericht, den der Schritt liest
    assert 'os.environ.pop("YPLAYER_TEST_RUN_FILE", None)' in _read("tests/conftest.py")


def test_ci_takes_the_ruff_version_from_requirements_dev():
    ci = _read(".github/workflows/ci.yml")
    assert not re.search(r"pip install [\"']?ruff", ci)
    assert "grep -E '^ruff[=<>~!]' requirements-dev.txt" in ci
    assert len(re.findall(r"^ruff[=<>~!]", _read("requirements-dev.txt"), flags=re.M)) == 1


def test_installer_deletes_only_its_own_previous_bundle():
    assert (REPO_ROOT / "installer.iss").read_bytes().isascii()   # ISCC liest ohne BOM als ANSI
    text = _read("installer.iss")
    section = re.search(r"^\[InstallDelete\]\n(.*?)^\[", text, flags=re.M | re.S)[1]
    entries = [line for line in section.splitlines() if line and not line.startswith(";")]
    assert entries == [r'Type: filesandordirs; Name: "{app}\_internal"; Check: IsExistingYPlayerDir']
    code = text.split("\n[Code]\n", 1)[1]
    assert "function IsExistingYPlayerDir(): Boolean;" in code
    assert r"Result := FileExists(ExpandConstant('{app}\{#MyAppExeName}'));" in code


def test_apprun_does_not_export_ld_library_path():
    """Der PyInstaller-Bootloader setzt LD_LIBRARY_PATH selbst; AppRun vererbt nichts Zusätzliches."""
    build = _read("build_appimage.sh")
    apprun = re.search(r"cat << 'EOF' > \"\$APPDIR/AppRun\"\n(.*?)\nEOF\n", build, flags=re.S)[1]
    assert apprun.startswith("#!/bin/sh\n")
    assert "LD_LIBRARY_PATH" not in apprun
    assert 'exec "${HERE}/usr/bin/YPlayer" "$@"' in apprun
    # Kein leeres Listenelement (= aktuelles Verzeichnis) in PATH.
    assert 'export PATH="${HERE}/usr/bin${PATH:+:${PATH}}"' in apprun
