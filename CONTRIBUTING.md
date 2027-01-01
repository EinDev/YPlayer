# Mitwirken an YPlayer

Danke für dein Interesse! Fehlerberichte, Ideen und Pull Requests sind willkommen.

> Hinweis: YPlayer steht unter der GPL-3.0-or-later (siehe [`LICENSE`](LICENSE)). Mit einem Beitrag stellst du deine Änderungen unter dieselbe Lizenz.

## Entwicklungsumgebung

```bash
git clone https://github.com/LunaByteGirl/YPlayer.git
cd YPlayer
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
```

Benötigt wird Python 3.11 oder neuer.

Achtung unter Linux: Existiert `~/.local/share/yplayer/venv` (von `install.sh` angelegt), wechselt `YPlayer.py` beim Start automatisch in diese virtuelle Umgebung – auch wenn eine andere aktiviert ist. Wer mit der eigenen Umgebung testen will, schaltet den Wechsel ab:

```bash
YPLAYER_VENV_REEXEC=1 python YPlayer.py
```

(`build_appimage.sh` benutzt eine eigene Build-Umgebung unter `~/.cache/yplayer-build/venv` und berührt die der App nicht. Beim Import, etwa durch pytest, findet der Wechsel nie statt.)

## Tests, Linting und Typprüfung

```bash
python -m pytest              # Tests
ruff check .                  # Linting
python tools/typecheck.py     # Typprüfung (mypy)
```

- Die Tests öffnen kein sichtbares Fenster (Qt läuft „offscreen“) und verwenden ein temporäres Home-Verzeichnis – echte Sitzungsdateien werden nie angefasst.
- Shell-Skripte: `bash -n <Skript>` und `shellcheck <Skript>` müssen ohne Meldung durchlaufen.
- Neue Funktionen und Fehlerkorrekturen sollten nach Möglichkeit einen Test in `tests/` mitbringen.
- Signale aus Hintergrund-Threads (`QThread`, `QRunnable`) immer mit gebundenen Methoden des Fensters verbinden, nie mit `lambda` oder `functools.partial` – sonst kann PyQt nach einer Speicherbereinigung ein bereits freigegebenes Objekt aufrufen (Absturz). Threads nie mit `terminate()` beenden.
- Tests dürfen weder das Netz noch einen echten Discord-Client oder Schlüsselbund ansprechen. Die Fixtures in `conftest.py` und `tests/conftest.py` sperren den echten Schlüsselbund bzw. DPAPI (es gilt die Datei-Ablage im temporären Home), blenden laufende Discord-Clients aus und lassen jeden unerwarteten modalen Dialog als Fehler enden. **Das Netz sperren sie nicht:** Aufrufe von yt-dlp, ytmusicapi und Bild-Abrufe muss jeder Test selbst durch Attrappen ersetzen.
- Kein Code darf den Testprozess beenden: `os._exit`, ein `faulthandler`-Wächter mit `exit=True` oder `sys.exit` aus einem Nebenthread lassen den laufenden Test scheitern (`tests/conftest.py`). Zusätzlich vergleicht die Sitzung am Ende gelaufene und gesammelte Tests; mit `YPLAYER_TEST_RUN_FILE=<Datei>` schreibt sie einen Laufbericht, den `python tools/check_test_run.py <Datei>` prüft (so in der CI) – ein Lauf, der mittendrin mit Status 0 endet, fällt damit auf. `main()` beendet den Prozess nur hart, wenn YPlayer selbst der Einstiegspunkt ist.

### Dauertest der Wiedergabe

`tools/playback_soak.py` sucht nach Stellen, an denen die Warteschlange stehen bleibt („Lieder gehen nicht weiter“). Es startet das echte Fenster ohne Bildschirm, lässt den echten `QMediaPlayer` kurze, mit `ffmpeg` erzeugte Dateien abspielen und ersetzt nur yt-dlp durch eine Attrappe (kein Netzwerk). Ein Zufalls-Nutzer bedient die App, dazu kommen eingestreute Fehler (langsame/hängende/fehlschlagende Downloads, defekte Dateien, kurzer Netzausfall). Gemeldet wird jeder „Hänger“ – weder Position noch Titel bewegen sich, obwohl die Warteschlange nicht zu Ende ist – samt der letzten Zustandswechsel des Players, außerdem eine eingefrorene Oberfläche.

```bash
python tools/playback_soak.py --tracks 100 --seed 1 --repeat all --shuffle   # ein Lauf
python tools/playback_soak.py --runs 24 --jobs 4 --tracks 40                  # alle Modi reihum
python tools/playback_soak.py --runs 24 --jobs 4 --actions 0 --outages 0 --lock-modes   # nur zuhören
```

Der Dauertest braucht `ffmpeg` und läuft in Echtzeit (Minuten), gehört also nicht in die CI. Wer an Wiedergabe, Download oder Warteschlange etwas ändert, lässt ihn vorher laufen; die schnellen, deterministischen Fassungen der gefundenen Fälle stehen in `tests/test_playback_continuity.py`.

### Typprüfung

`tools/typecheck.py` lässt mypy zweimal über `YPlayer.py` laufen – einmal für Linux, einmal für Windows, weil mypy je Lauf nur die Zweige einer Plattform prüft (ein Befund, der beide betrifft, erscheint deshalb doppelt). Der Code trägt kaum Annotationen; mypy prüft trotzdem jeden Funktionsrumpf (`check_untyped_defs`) und findet so vor allem Tippfehler in Attribut- und Methodennamen, falsche Argumente und vergessene `None`-Fälle.

- Die bekannten Altbefunde stehen in `mypy-baseline.txt` und werden herausgefiltert; gemeldet wird nur Neues. Die Liste enthält bisher ausschließlich Stellen, die mypy nicht durchschauen kann (z. B. `ctypes.WinDLL` unter Linux, `itemWidget()` liefert laut Qt nur ein `QWidget`), keine bekannten Fehler.
- Neue Befunde bitte beheben. Ist ein Befund nachweislich falsch, gezielt an der Zeile unterdrücken: `# type: ignore[<code>]` mit kurzer Begründung – nie ohne Fehlercode.
- Wer einen Altbefund behebt, streicht ihn aus der Baseline: `python tools/typecheck.py --sync` schreibt die Datei neu (die Prüfung schlägt sonst fehl, damit die Liste nicht veraltet). Den Diff der Baseline vor dem Commit ansehen – es dürfen nur Zeilen verschwinden.
- mypy ist in `requirements-dev.txt` exakt gepinnt, weil neue Versionen andere Befunde liefern; beim Anheben gegebenenfalls die Baseline neu erzeugen.
- Auch die CI installiert ruff in der Version, die in `requirements-dev.txt` steht – dort wird sie angehoben, nicht im Workflow.

## Regeln für den Code

- **`YPlayer.py` ist die einzige Quelle des Programmcodes.** Die Starter `YPlayer` (Linux) und `YPlayer.pyw` (Windows) bleiben dünn: Sie rufen nur `main()` aus `YPlayer.py` auf und enthalten keine eigene Logik. Programmcode wird nie in die Starter kopiert.
- Oberflächentexte, README und Kommentare sind auf Deutsch.
- Keine fest eingetragenen persönlichen Pfade (`/home/<name>/…`, `C:\Users\<name>\…`). Skripte müssen mit Leer- und Sonderzeichen in Pfaden zurechtkommen.
- `YPlayer.bat` und `YPlayer-debug.bat` bleiben reines ASCII (keine Umlaute) mit CRLF-Zeilenenden; die Zeilenenden regelt `.gitattributes`. Aufrufargumente (`%1`, `%*`, `%~1` …) dürfen darin nicht eingesetzt werden – `tests/test_launchers.py` prüft das.
- Neue Abhängigkeiten gehören in `requirements.txt` (Laufzeit) bzw. `requirements-dev.txt` (Entwicklung); danach die Lock-Dateien neu erzeugen – siehe [Abhängigkeiten](#abhängigkeiten).
- Workflows in `.github/workflows/`: Actions immer mit vollständiger Commit-SHA und Versionskommentar einbinden (`uses: owner/action@<sha> # v1.2.3`), Rechte je Job so klein wie möglich halten (`permissions`), und Werte nie per `${{ … }}` in den Text eines `run:`-Skripts einsetzen, sondern über `env:` übergeben. Abhängigkeits-Caches gehören nicht in `release.yml`. `tests/test_packaging.py` prüft diese Regeln; zusätzlich bitte `actionlint` und `zizmor` laufen lassen.
- Die Versionsnummer steht nur in `__version__` in `YPlayer.py`. Sie wird für ein Release angehoben (siehe README, „Release erstellen“), nicht in einzelnen Pull Requests.
- Niemals Sitzungs- oder Nutzerdaten einchecken (`google_session.json`, `discord_session.json`, `favorites.json`, …) und sie auch nicht in Issues oder Pull Requests einfügen. Einzige Ausnahme ist das Diagnoseprotokoll `yplayer.log` in Fehlerberichten (siehe unten).
- Neue Protokollzeilen (`log.info(...)` usw.) nennen Video-IDs, Zähler und Fehlertypen – nie Titel, Suchanfragen, Kontonamen, Cookies oder Header. Fehlertexte von Bibliotheken laufen über `log_exc(e)` (Typ plus kurzer, bereinigter Auszug); wiederholt eine Bibliothek in ihren Fehlertexten private Eingaben wie die Suchanfrage, wird mit `log_exc_type(e, …)` nur Typ und feste Einordnung protokolliert. Meldungen fürs Terminal gehen über `_eprint(...)`, nie über `print(..., file=sys.stderr)` – nur so sind sie geschwärzt. Der Schwärzungsfilter ist das Sicherheitsnetz dahinter, kein Ersatz: Er erkennt Formen, keinen freien Text.
- Reguläre Ausdrücke der Schwärzung müssen in linearer Zeit laufen (Python kennt kein Zeitlimit für `re`, und `re` blockiert die ganze Oberfläche): keine verschachtelten Wiederholungen, keine überlappenden Alternativen, Wiederholungen begrenzt oder nur am Anfang eines Laufs beginnend; Werte in Anführungszeichen werden von Hand durchlaufen. Die Regeln stehen über den Mustern in `YPlayer.py`; `tests/test_security_logging.py` misst jede Familie feindlicher Eingaben bis 1 MB – neue Muster dort ergänzen.

## Designs (Skins)

- Farben stehen ausschließlich in den `register_skin(...)`-Aufrufen und in `BRAND_COLORS` (`YPlayer.py`, Abschnitt „Designs (Skins)“). Überall sonst werden Token-Namen verwendet: im `QSS_TEMPLATE` als `$token`, bei Symbolen als `IconFactory.play("on_accent", 22)`. `tests/test_skins.py` schlägt fehl, sobald anderswo ein `#rrggbb` oder ein zweiter `setStyleSheet`-Aufruf auftaucht.
- Zustände (aktiv, an, spielt, Fehler) werden als dynamische Eigenschaft gesetzt (`set_state(widget, "active", True)`) und im Stylesheet über `[active="true"]` gestaltet – nicht über Farben im Code.
- Ein neues Design ist ein eigener `register_skin(...)`-Block am Ende der Liste: 14 Farb-Tokens (`SKIN_COLOR_TOKENS`) plus optionale Form-Angaben (`SKIN_OPTION_DEFAULTS`: Radius, Rahmenstärke, Laufweite, Seitenleiste, Hero-Stil, Motiv oder eigener Motiv-Zeichner `art`). Hover-, Akzent- und Verlaufsfarben leitet `build_palette()` daraus ab. Die Kontrastprüfung läuft automatisch über alle angemeldeten Designs.

## Abhängigkeiten

Hintergrund und Tabelle der Dateien stehen in der [README](README.md#abhängigkeiten-der-release-builds-lock-dateien); hier die Arbeitsschritte.

- **Lock-Dateien:** `requirements/compile.sh` (benötigt [uv](https://docs.astral.sh/uv/)) erzeugt drei Lock-Dateien mit exakten Versionen und SHA256-Prüfsummen: `build-linux-x86_64.txt` und `build-windows-x64.txt` aus `build.in` (also aus `requirements.txt`) für die Release-Builds, `audit.txt` aus `audit.in` für pip-audit. Nach jeder Änderung an `requirements.txt`, `requirements/build.in` oder `requirements/audit.in` das Skript laufen lassen und die geänderten Dateien mit einchecken. Die Lock-Dateien nie von Hand bearbeiten. `compile.sh` nimmt nur Veröffentlichungen, die seit mindestens 7 Tagen auf PyPI liegen (Schutz vor gekaperten Paketversionen; die Ausnahme für eilige Fälle steht in der README).
- **Untergrenzen:** `requirements.txt` enthält nur Untergrenzen (`>=`), jede mit einem Grund im Kommentar. Der CI-Job „floors“ installiert genau diese niedrigsten Versionen (Python 3.11, Linux) und lässt die Tests damit laufen – eine Untergrenze, die für den Code zu niedrig ist, fällt dort auf. Wer eine Funktion einer neueren Version benutzt, hebt die Untergrenze an und nennt den Grund.
- **Dependabot** hebt die Untergrenzen nicht mehr von sich aus an (`versioning-strategy: increase-if-necessary`): Eine neue Version erfüllt ein `>=` immer. Es schlägt weiterhin die exakt gepinnten Werkzeuge in `requirements-dev.txt` (ruff, mypy), Sicherheitsaktualisierungen und neue Versionen der Actions vor. Dass die neuesten Versionen funktionieren, zeigen die übrigen CI-Jobs – auch im wöchentlichen Lauf ohne Push.
- **`audit.yml` meldet eine Schwachstelle** (der Lauf schlägt fehl, täglich oder im Pull Request): Zuerst nachsehen, ob YPlayer den betroffenen Code überhaupt erreicht. Dann den Pin anheben – `requirements/compile.sh --upgrade-package <name>`, bei einer Korrektur, die jünger als 7 Tage ist, nach eigener Prüfung mit `YPLAYER_LOCK_COOLDOWN="0 days"` davor. Lässt `requirements.txt` die verwundbare Version noch zu, dort die Untergrenze anheben (bei indirekten Paketen eine eigene Zeile ergänzen) und die Kennung der Meldung (GHSA/CVE) in den Kommentar schreiben; danach `requirements/compile.sh` erneut laufen lassen. Gibt es noch keine korrigierte Version, ein Issue anlegen und den Befund dort festhalten – nicht den Workflow abschalten.
- **Lizenzen:** Ein Paket, das neu in die Lock-Dateien kommt, gehört in `THIRD_PARTY_LICENSES.md` oder, als reines Build-Werkzeug, in `BUILD_ONLY` in `tools/third_party_notices.py`; `tests/test_dependencies.py` prüft das.

### AppImage selbst bauen

`./build_appimage.sh` läuft nur unter Linux x86_64 und braucht `python3` mit dem Modul `venv` (am besten Python 3.13, für das die Lock-Datei aufgelöst ist – sonst kann ein Paket fehlen), `curl`, `sha256sum` und eine Internetverbindung für die Pakete, appimagetool und die AppImage-Laufzeit (beide mit fester Prüfsumme). Die Umgebungsvariablen stehen im Kopf des Skripts. Das AppImage läuft später nur auf Systemen, deren glibc mindestens so neu ist wie die des Build-Rechners; die Releases entstehen deshalb unter Ubuntu 22.04 (glibc 2.35).

## Commits und Pull Requests

- Kleine, thematisch zusammengehörige Commits mit einer aussagekräftigen Betreffzeile im Imperativ (z. B. „Fix …“, „Add …“), wie in der bisherigen Historie.
- Ein Pull Request behandelt ein Thema und beschreibt kurz, **was** sich ändert und **warum**; bei Änderungen an der Oberfläche hilft ein Screenshot.
- Vor dem Pull Request müssen `python -m pytest`, `ruff check .` und `python tools/typecheck.py` lokal fehlerfrei durchlaufen; die CI prüft dasselbe.
- Bitte angeben, auf welchen Plattformen getestet wurde (Linux Wayland/X11, Windows).
- Wenn sich das Verhalten ändert, die README mit anpassen (neue Schlüssel in `settings.json` gehören in die Tabelle „Einstellungen“, neue Dateien im Datenverzeichnis in die Tabelle in `SECURITY.md`). `tests/test_docs.py` prüft Verweise, Einstellungstabelle und Projektstruktur.

## Fehler melden

Bitte im Issue angeben: Betriebssystem, Startart (Installer, Portable, AppImage oder Quellcode), YPlayer-Version (`python YPlayer.py --version` bzw. `./YPlayer-x86_64.AppImage --version`) bzw. Commit, die Schritte zum Nachstellen und das Diagnoseprotokoll:

1. YPlayer mit ausführlichem Protokoll starten und den Fehler noch einmal auslösen – `./run_yplayer.sh --debug` (Linux), `YPlayer-debug.bat` bzw. `YPlayer.exe --debug` (Windows) oder mit der Umgebungsvariable `YPLAYER_DEBUG=1`.
2. Die Datei `yplayer.log` aus dem Datenverzeichnis nehmen (Linux: `~/.local/share/yplayer/`, Windows: `%APPDATA%\YPlayer\`).
3. **Die Datei kurz überfliegen** und dann anhängen oder den passenden Ausschnitt einfügen.

Das Protokoll ist zum Weitergeben gedacht: Cookies, Tokens, Titel, Suchanfragen und Kontonamen werden nicht geschrieben bzw. nach bestem Bemühen automatisch geschwärzt (Einzelheiten und Grenzen in der [README](README.md#diagnoseprotokoll)). Die Schwärzung arbeitet mit Mustern und ist keine Garantie – deshalb der Blick vorab. Das gilt genauso für kopierte Ausgaben aus dem Terminal bzw. dem Fenster von `YPlayer-debug.bat`. Enthalten sind YouTube-Video-IDs der gespielten Titel; wer das nicht möchte, löscht die betreffenden Zeilen. Alle **anderen** Dateien des Datenverzeichnisses (`google_session.*`, `google_account.json`, `discord_session.json`, …) gehören nie in ein Issue.

Bleibt die Wiedergabe stehen oder gehen Lieder nicht weiter, helfen zusätzlich die Angaben aus der [README](README.md#lieder-gehen-nicht-weiter--wiedergabe-bleibt-stehen): die Anzeige in der Wiedergabeleiste, ob es am Ende oder mitten im Titel geschah, Wechsel des Ausgabegeräts (Kopfhörer, Bluetooth) und ein vorheriger Ruhezustand.

Sicherheitslücken bitte **nicht** öffentlich melden – siehe [SECURITY.md](SECURITY.md).
