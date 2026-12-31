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

Achtung unter Linux: Existiert `~/.local/share/yplayer/venv` (z. B. durch `install.sh` oder `build_appimage.sh`), wechselt `YPlayer.py` beim Start automatisch in diese Umgebung – auch wenn eine andere aktiviert ist.

## Tests und Linting

```bash
python -m pytest        # Tests
ruff check .            # Linting
```

- Die Tests öffnen kein sichtbares Fenster (Qt läuft „offscreen“) und verwenden ein temporäres Home-Verzeichnis – echte Sitzungsdateien werden nie angefasst.
- Shell-Skripte: `bash -n <Skript>` und `shellcheck <Skript>` müssen ohne Meldung durchlaufen.
- Neue Funktionen und Fehlerkorrekturen sollten nach Möglichkeit einen Test in `tests/` mitbringen.
- Signale aus Hintergrund-Threads (`QThread`, `QRunnable`) immer mit gebundenen Methoden des Fensters verbinden, nie mit `lambda` oder `functools.partial` – sonst kann PyQt nach einer Speicherbereinigung ein bereits freigegebenes Objekt aufrufen (Absturz). Threads nie mit `terminate()` beenden.
- Tests dürfen weder das Netz noch einen echten Discord-Client oder Schlüsselbund ansprechen; die Fixtures in `conftest.py` und `tests/conftest.py` sorgen dafür.

## Regeln für den Code

- **`YPlayer.py` ist die einzige Quelle des Programmcodes.** Die Starter `YPlayer` (Linux) und `YPlayer.pyw` (Windows) bleiben dünn: Sie rufen nur `main()` aus `YPlayer.py` auf und enthalten keine eigene Logik. Programmcode wird nie in die Starter kopiert.
- Oberflächentexte, README und Kommentare sind auf Deutsch.
- Keine fest eingetragenen persönlichen Pfade (`/home/<name>/…`, `C:\Users\<name>\…`). Skripte müssen mit Leer- und Sonderzeichen in Pfaden zurechtkommen.
- `YPlayer.bat` und `YPlayer-debug.bat` bleiben reines ASCII (keine Umlaute) mit CRLF-Zeilenenden; die Zeilenenden regelt `.gitattributes`. Aufrufargumente (`%1`, `%*`, `%~1` …) dürfen darin nicht eingesetzt werden – `tests/test_launchers.py` prüft das.
- Neue Abhängigkeiten gehören in `requirements.txt` (Laufzeit) bzw. `requirements-dev.txt` (Entwicklung).
- Niemals Sitzungs- oder Nutzerdaten einchecken (`google_session.json`, `discord_session.json`, `favorites.json`, …) und sie auch nicht in Issues oder Pull Requests einfügen.

## Commits und Pull Requests

- Kleine, thematisch zusammengehörige Commits mit einer aussagekräftigen Betreffzeile im Imperativ (z. B. „Fix …“, „Add …“), wie in der bisherigen Historie.
- Ein Pull Request behandelt ein Thema und beschreibt kurz, **was** sich ändert und **warum**; bei Änderungen an der Oberfläche hilft ein Screenshot.
- Vor dem Pull Request müssen `python -m pytest` und `ruff check .` lokal fehlerfrei durchlaufen; die CI prüft dasselbe.
- Bitte angeben, auf welchen Plattformen getestet wurde (Linux Wayland/X11, Windows).
- Wenn sich das Verhalten ändert, die README mit anpassen.

## Fehler melden

Bitte im Issue angeben: Betriebssystem, Startart (Installer, Portable, AppImage oder Quellcode), YPlayer-Version bzw. Commit und die Fehlermeldung (unter Windows: Ausgabe von `YPlayer-debug.bat`; unter Linux: Ausgabe von `./run_yplayer.sh` im Terminal).

Sicherheitslücken bitte **nicht** öffentlich melden – siehe [SECURITY.md](SECURITY.md).
