"""Die Dokumentation muss zum Code passen.

Geprüft wird nur, was sich mechanisch prüfen lässt: Verweise und Sprungmarken,
die Tabelle der Einstellungen, die Projektstruktur, die in der Fehlerbehebung
zitierten Anzeigen und Protokollzeilen, ``.gitignore`` und die einheitlichen
Begriffe. Gelesen werden nur Dateien - das Programm wird hier nicht gestartet.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
DOCS = ("README.md", "SECURITY.md", "CONTRIBUTING.md", "THIRD_PARTY_LICENSES.md")


def _read(name):
    return (REPO_ROOT / name).read_text(encoding="utf-8")


def _without_code_blocks(text):
    return re.sub(r"^ *```.*?^ *```", "", text, flags=re.M | re.S)


def _anchors(text):
    """Sprungmarken der Überschriften, wie GitHub sie bildet."""
    anchors = set()
    for heading in re.findall(r"^#{1,6} +(.+?) *$", _without_code_blocks(text), flags=re.M):
        slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        anchors.add(slug)
    return anchors


def _section(text, heading):
    """Text eines Abschnitts bis zur nächsten Überschrift gleicher oder höherer Ebene."""
    level = len(heading) - len(heading.lstrip("#"))
    start = text.index(heading + "\n")
    rest = text[start + len(heading):]
    match = re.search(r"^#{1,%d} " % level, rest, flags=re.M)
    return rest[:match.start()] if match else rest


# -----------------------------------------------------------------------------
# Verweise
# -----------------------------------------------------------------------------
@pytest.mark.parametrize("name", DOCS)
def test_internal_links_resolve(name):
    text = _without_code_blocks(_read(name))
    problems = []
    for target in re.findall(r"\]\(([^)\s]+)\)", text):
        if re.match(r"[a-z][a-z0-9+.-]*:", target):
            continue                                    # https:, mailto: - nicht Sache dieses Tests
        path, _, anchor = target.partition("#")
        if path and not (REPO_ROOT / path).exists():
            problems.append(f"{target}: Datei fehlt")
            continue
        if anchor:
            linked = path or name
            if linked.endswith(".md") and anchor not in _anchors(_read(linked)):
                problems.append(f"{target}: Sprungmarke fehlt in {linked}")
    assert problems == []


def test_readme_table_of_contents_lists_every_section():
    text = _read("README.md")
    contents = next(line for line in text.splitlines() if line.startswith("**Inhalt:**"))
    linked = set(re.findall(r"\(#([^)]+)\)", contents))
    sections = _anchors("\n".join(line for line in _without_code_blocks(text).splitlines() if line.startswith("## ")))
    assert sections - linked == set()


# -----------------------------------------------------------------------------
# Einstellungen
# -----------------------------------------------------------------------------
def test_every_settings_key_is_documented():
    source = _read("YPlayer.py")
    keys = set(re.findall(r"settings(?:\.get|\.setdefault)?[\[(]\s*\"([a-z_]+)\"", source))
    sanitizer = source.split("def _sanitize_settings", 1)[1].split("\n    def ", 1)[0]
    keys |= set(re.findall(r"\"([a-z]+(?:_[a-z]+)+)\"", sanitizer))
    assert {"discord_rpc", "google_auto_login", "google_browser", "audio_cache_max_mb"} <= keys
    table = _section(_read("README.md"), "## Einstellungen (`settings.json`)")
    documented = set(re.findall(r"^\| `([a-z_]+)` \|", table, flags=re.M))
    assert keys - documented == set()
    assert documented - keys == set()


def test_documented_settings_defaults_match_the_code(yp):
    table = _section(_read("README.md"), "## Einstellungen (`settings.json`)")
    defaults = dict(re.findall(r"^\| `([a-z_]+)` \| ([^|]+?) \|", table, flags=re.M))
    sanitized = yp.YPlayerWindow._sanitize_settings(None)
    assert defaults["discord_rpc"] == f"`{str(sanitized['discord_rpc']).lower()}`"
    assert defaults["google_auto_login"] == f"`{str(sanitized['google_auto_login']).lower()}`"
    assert defaults["google_browser"] == f'`"{yp.GOOGLE_BROWSER_AUTO}"`'
    assert defaults["google_browser_container"] == f'`"{yp.GOOGLE_BROWSER_NO_CONTAINER}"`'
    assert defaults["audio_cache_max_mb"] == f"`{yp.AUDIO_CACHE_MAX_BYTES // (1024 * 1024)}`"
    # Alle Browser-Kennungen stehen in der README
    readme = _read("README.md")
    for browser in yp.GOOGLE_BROWSERS:
        assert f"`{browser}`" in readme


def test_debug_values_are_documented(yp):
    readme = _read("README.md")
    for value in ("1", "true", "yes", "on"):
        assert yp.debug_logging_requested(["YPlayer"], {yp.LOG_DEBUG_ENV: value})
        assert f"`{value}`" in readme
    assert not yp.debug_logging_requested(["YPlayer"], {yp.LOG_DEBUG_ENV: "0"})


# -----------------------------------------------------------------------------
# Fehlerbehebung: zitierte Anzeigen und Protokollzeilen gibt es wirklich
# -----------------------------------------------------------------------------
def test_playback_troubleshooting_quotes_real_status_texts_and_log_lines():
    source = _read("YPlayer.py")
    section = _section(_read("README.md"), "### Lieder gehen nicht weiter / Wiedergabe bleibt stehen")
    statuses = re.findall(r"^\| „([^“]+)“ \|", section, flags=re.M)
    assert len(statuses) >= 6
    for status in statuses:
        fixed = re.split(r"…| \d", status)[0].rstrip()      # fester Anfang vor dem veränderlichen Teil
        assert fixed and fixed in source, status
    log_lines = re.findall(r"`([A-ZÄÖÜ][^`]*?):?`", section.split("Aufschlussreich", 1)[1])
    assert len(log_lines) >= 12
    for line in log_lines:
        assert re.search(r"log\.\w+\(\s*\"%s|reason=\"%s|\"%s\"" % ((re.escape(line),) * 3), source), line


def test_documented_playback_timings_match_the_code(yp):
    section = _section(_read("README.md"), "### Lieder gehen nicht weiter / Wiedergabe bleibt stehen")
    waits = [delay // 1000 for delay in yp.NETWORK_WAIT_DELAYS_MS]
    assert ", ".join(map(str, waits[:-1])) + f" und {waits[-1]} Sekunden" in section
    assert f"zusammen {sum(waits) // 60} Minuten" in section
    retries = [delay // 1000 for delay in yp.DOWNLOAD_RETRY_DELAYS_MS]
    assert f"nach {retries[0]} bzw. {retries[1]} Sekunden" in section
    assert f"NEUER VERSUCH 1/{len(retries)}" in section
    assert f"{yp.MAX_UNPLAYABLE_IN_A_ROW} Titel in Folge" in section
    assert f"Position {yp.PLAYBACK_STALL_TICKS * yp.PLAYBACK_WATCHDOG_INTERVAL_MS // 1000} Sekunden" in section
    assert f"nach {yp.DOWNLOAD_STALL_TICKS * yp.PLAYBACK_WATCHDOG_INTERVAL_MS // 1000} Sekunden aufgegeben" in section
    assert f"bis zu {int(yp.DiscordLoginWorker.LAUNCH_WAIT_SECONDS)} Sekunden" in _read("README.md")


# -----------------------------------------------------------------------------
# Projektstruktur und .gitignore
# -----------------------------------------------------------------------------
def _git(*args):
    if shutil.which("git") is None or not (REPO_ROOT / ".git").exists():
        pytest.skip("kein Git-Checkout")
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True)


def test_project_structure_lists_every_top_level_entry():
    result = _git("ls-files")
    if result.returncode != 0:
        pytest.skip("git ls-files nicht verfügbar")
    top_level = {line.split("/", 1)[0] + ("/" if "/" in line else "") for line in result.stdout.splitlines() if line}
    table = _section(_read("README.md"), "## Projektstruktur")
    documented = set(re.findall(r"`([^`]+)`", "\n".join(
        line.split("|")[1] for line in table.splitlines() if line.startswith("| `"))))
    documented |= {name.split("/", 1)[0] + "/" for name in documented if "/" in name}
    assert top_level - documented - {"README.md"} == set()
    for name in documented:
        assert (REPO_ROOT / name).exists(), name


def test_gitignore_covers_session_artefacts():
    names = [
        "google_session.json", "google_session.bin", "google_session.logout", "google_session.json.corrupt",
        "google_session.json.abc123.tmp", "google_account.json", "google_account.json.corrupt",
        "discord_session.json", "favorites.json", "history.json.corrupt", "settings.json", "settings.json.x1.tmp",
        "yplayer.log", "yplayer.log.1", "browser-tmp/cookies.sqlite", "cookies.txt",
    ]
    result = _git("check-ignore", "--no-index", *names)
    if result.returncode not in (0, 1):
        pytest.skip("git check-ignore nicht verfügbar")
    assert sorted(set(names) - set(result.stdout.splitlines())) == []
    # ... und keine Datei des Projekts fällt darunter
    assert _git("ls-files", "-ci", "--exclude-standard").stdout.strip() == ""


# -----------------------------------------------------------------------------
# Begriffe und feste Aussagen
# -----------------------------------------------------------------------------
@pytest.mark.parametrize("name", ("README.md", "SECURITY.md", "CONTRIBUTING.md"))
def test_docs_use_one_term_per_thing(name):
    """Virtuelle Umgebung, automatische Anmeldung, Tastenkürzel, Schaltfläche, Profilbild."""
    text = _without_code_blocks(_read(name))
    text = re.sub(r"`[^`\n]*`", "", text)                   # Dateinamen und Befehle (--no-venv, avatar_path …)
    for word in ("Venv", "Auto-Login", "Shortcut", "Button", "Avatar"):
        assert word not in text, word


def test_docs_name_the_lock_files_and_workflows_that_exist():
    text = "\n".join(_read(name) for name in DOCS)
    for path in sorted((REPO_ROOT / "requirements").iterdir()):
        assert f"requirements/{path.name}" in text or f"`{path.name}`" in text, path.name
    for path in sorted((REPO_ROOT / ".github" / "workflows").iterdir()):
        assert f"`{path.name}`" in text, path.name
    assert "`.github/CODEOWNERS`" in text


def test_documented_system_requirements_match_the_installer_and_the_build():
    readme = _read("README.md")
    installer = _read("installer.iss")
    assert "MinVersion=10.0.17763" in installer and "Version 1809" in readme     # 17763 = Windows 10 1809
    assert "ArchitecturesAllowed=x64compatible" in installer and "64 Bit" in readme
    assert "manylinux_2_35" in _read("requirements/compile.sh") and "glibc 2.35" in readme
    assert "alle gängigen" not in readme
