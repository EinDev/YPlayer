# YPlayer

[![CI](https://github.com/LunaByteGirl/YPlayer/actions/workflows/ci.yml/badge.svg)](https://github.com/LunaByteGirl/YPlayer/actions/workflows/ci.yml)

Ein minimalistischer, nativer Desktop-Musikplayer für Linux & Windows mit Google-/YouTube-Music-Integration und Discord Rich Presence.

> YPlayer ist ein inoffizielles Hobbyprojekt und steht in keiner Verbindung zu Google, YouTube oder Discord – siehe [Rechtliches](#rechtliches).

## Funktionen

- **Nativ auf dem Desktop:** Schnelle PyQt6-Oberfläche für Linux (Wayland & X11) und Windows.
- **Home-Bildschirm:** Startseite mit Schnellzugriff auf Lieblingslieder, Playlists, Alben, Warteschlange, Favoriten und Suche, dazu „Zuletzt gehört“ und sechs Stimmungs-Mixe.
- **Suche:** Titel, Interpret oder Album suchen – oder direkt eine YouTube-URL einfügen.
- **Warteschlange, Favoriten & Verlauf:** Favoriten und die letzten 100 gehörten Titel werden lokal gespeichert; Zufallswiedergabe und Wiederholung (Aus / Alle / Einzeln) per Schaltfläche.
- **Lokales Audio-Caching:** Jeder Titel wird vor dem Abspielen vollständig heruntergeladen und lokal abgespielt – ohne Verbindungsabbrüche. Der nächste Titel der Warteschlange wird im Hintergrund vorgeladen.
- **Google-Konto-Verbindung (optional):** Zugriff auf persönliche Playlists, Alben und Lieblingslieder. Die Anmeldung übernimmt die YouTube-Sitzung aus **Firefox** – siehe [Google-Anmeldung](#google-anmeldung).
- **Discord-Konto & Rich Presence (optional):**
  - Verbindung über den lokalen Discord-IPC-Socket (Linux Unix-Sockets & Windows Named Pipes) – ohne Passwort oder Token.
  - Zeigt Avatar, Anzeigename und `@handle` an.
  - Synchronisiert aktuellen Titel, Interpreten, Cover und Laufzeit in Echtzeit zu Discord.
  - Direkter Button „Auf YouTube anhören“ im Discord-Status.
- **Vektor-Design:** Dunkles Studio-Design mit 100 % QtSvg-Vektorsymbolen (keine Emojis auf Buttons).

## Voraussetzungen

Die [fertigen Builds](#fertige-builds-releases) bringen Python und alle Pakete mit (optional zusätzlich `deno`, siehe unten). Für den Start aus dem Quellcode:

- **Python 3.11 oder neuer** (64 Bit) – unter Windows am einfachsten mit aktivierter Option „Add python.exe to PATH“. Unter Debian/Ubuntu zusätzlich das Paket `python3-venv`.
- **Internetverbindung** – beim ersten Start für die Python-Pakete aus `requirements.txt` (PyQt6, yt-dlp, ytmusicapi, pypresence).
- **Firefox** – nur für die Google-Anmeldung.
- **Discord-Desktop-App** – nur für Rich Presence.
- **`ffmpeg`** – *optional*. YPlayer lädt die Audiospur unverändert herunter (keine Umwandlung), und die PyQt6-Pakete von PyPI bringen ihr eigenes FFmpeg-Backend für die Wiedergabe mit. Ist `ffmpeg` installiert, kann yt-dlp damit kleinere Fehler in den heruntergeladenen Dateien korrigieren; empfehlenswert, aber nicht erforderlich.
- **`deno`** (JavaScript-Laufzeit) – *optional, empfohlen* – auch für die fertigen Builds. yt-dlp löst damit die JavaScript-Prüfungen von YouTube; die dazugehörige Komponente `yt-dlp-ejs` wird über `requirements.txt` mitinstalliert und ist in den Builds enthalten. Ohne `deno` weicht yt-dlp auf einen eingeschränkten Abrufweg aus, bei dem Formate fehlen oder einzelne Titel nicht laden können – siehe [Fehlerbehebung](#fehlerbehebung).

## Installation & Downloads

### Fertige Builds (Releases)

Die Links zeigen immer auf die neueste Version der [GitHub Releases](https://github.com/LunaByteGirl/YPlayer/releases/latest):

- **Windows Installer:** [`YPlayer-Setup-x64.exe`](https://github.com/LunaByteGirl/YPlayer/releases/latest/download/YPlayer-Setup-x64.exe) – Setup-Assistent mit Startmenü- und Desktop-Icon sowie Deinstallationsprogramm.
- **Windows Portable:** [`YPlayer-Windows-Portable-x64.zip`](https://github.com/LunaByteGirl/YPlayer/releases/latest/download/YPlayer-Windows-Portable-x64.zip) – Entpacken und sofort `YPlayer.exe` ohne Installation starten.
- **Linux AppImage:** [`YPlayer-x86_64.AppImage`](https://github.com/LunaByteGirl/YPlayer/releases/latest/download/YPlayer-x86_64.AppImage) – Standalone-AppImage für alle gängigen x86_64-Distributionen (Arch, Ubuntu, Debian, Fedora, openSUSE etc.):
  ```bash
  chmod +x YPlayer-x86_64.AppImage
  ./YPlayer-x86_64.AppImage
  ```

Die Builds sind nicht signiert; Windows SmartScreen kann deshalb beim ersten Start warnen.

---

### Aus dem Quellcode starten

#### Windows: 1-Klick-Startdatei

1. Repository klonen oder als ZIP herunterladen und entpacken:
   ```cmd
   git clone https://github.com/LunaByteGirl/YPlayer.git
   cd YPlayer
   ```

2. **Doppelklick auf `YPlayer.bat`:**
   - Sucht Python 3.11+ (über den `py`-Launcher oder `python`), erstellt beim ersten Start die virtuelle Umgebung `venv` im Programmordner und installiert die Abhängigkeiten. Eine vorhandene Umgebung mit älterem Python wird dabei neu aufgebaut.
   - Installiert nach einem Update automatisch nach, wenn sich `requirements.txt` geändert hat, und repariert eine abgebrochene Installation beim nächsten Start.
   - Startet YPlayer ohne störendes Konsolenfenster (`pythonw`).

Erscheint kein Fenster, zeigt `YPlayer.bat --debug` die Fehlermeldung in der Konsole an.

`YPlayer.pyw` lässt sich ebenfalls per Doppelklick starten, benutzt aber das systemweite Python statt der Umgebung `venv` – das funktioniert nur, wenn die Abhängigkeiten dort installiert sind (`pip install -r requirements.txt`).

#### Linux

1. Repository klonen:
   ```bash
   git clone https://github.com/LunaByteGirl/YPlayer.git
   cd YPlayer
   ```

2. Einrichten – **entweder** mit dem Installationsskript (empfohlen):
   ```bash
   ./install.sh
   ```
   Es arbeitet ausschließlich im eigenen Home-Verzeichnis (kein `sudo`) und kann beliebig oft ausgeführt werden:
   - erstellt die virtuelle Umgebung `~/.local/share/yplayer/venv` und installiert die Abhängigkeiten,
   - legt den Menüeintrag `~/.local/share/applications/YPlayer.desktop` und das Icon an,
   - verlinkt den Befehl `yplayer` nach `~/.local/bin`.

   Das Repository wird dabei nicht kopiert – der Menüeintrag zeigt auf diesen Ordner. Nach dem Verschieben des Ordners einfach `./install.sh` erneut ausführen. Mit `./install.sh --uninstall` wird alles wieder entfernt (persönliche Daten bleiben erhalten).

   **Oder** von Hand mit einer lokalen virtuellen Umgebung:
   ```bash
   python3 -m venv venv
   venv/bin/python3 -m pip install -r requirements.txt
   ```

3. YPlayer starten:
   ```bash
   ./run_yplayer.sh
   ```
   `run_yplayer.sh` sucht den Interpreter selbst: zuerst `~/.local/share/yplayer/venv` (oder `$YPLAYER_VENV`), dann `venv` bzw. `.venv` im Repository, zuletzt `python3` aus dem `PATH`. Wer seine Umgebung selbst aktiviert (`source venv/bin/activate`), kann auch direkt `./YPlayer` starten.

   Gut zu wissen: Existiert `~/.local/share/yplayer/venv`, wechselt YPlayer beim Start immer automatisch in diese Umgebung – egal, mit welchem Python es aufgerufen wurde.

Das AppImage lässt sich mit `./build_appimage.sh` selbst bauen.

## Tastatur-Shortcuts

- `Leertaste`: Wiedergabe / Pause
- `Links`: 5 Sekunden zurückspulen
- `Rechts`: 5 Sekunden vorspulen
- `N`: Nächster Titel
- `P`: Vorheriger Titel (springt nach mehr als 3 Sekunden Laufzeit zuerst an den Titelanfang)
- `M`: Stummschalten
- `F`: Aktuellen Titel zu den Favoriten hinzufügen bzw. daraus entfernen

Zufallswiedergabe und Wiederholung haben keine Tastenkürzel; sie werden über die Schaltflächen in der Wiedergabeleiste umgeschaltet.

## Google-Anmeldung

YPlayer fragt **kein** Google-Passwort ab und öffnet kein Anmeldefenster. Stattdessen:

1. In **Firefox** auf [youtube.com](https://www.youtube.com) anmelden. Andere Browser (Chrome, Edge, …) werden derzeit nicht unterstützt.
2. In YPlayer auf „MIT GOOGLE ANMELDEN“ klicken. YPlayer liest die YouTube-Cookies aus dem Firefox-Profil und speichert die Sitzung in `google_session.json` im [Datenverzeichnis](#datenschutz--sicherheit).

Nach einem Neustart ist YPlayer zunächst wieder abgemeldet; ein Klick auf „MIT GOOGLE ANMELDEN“ verwendet dann die gespeicherte Sitzung, ohne Firefox erneut zu lesen. Der kleine Schalter „AN/AUS“ in der Google-Karte der Seitenleiste aktiviert die automatische Anmeldung beim Programmstart (standardmäßig aus).

Ohne Google-Konto funktionieren Suche, Warteschlange, Favoriten und Verlauf uneingeschränkt.

## Datenschutz & Sicherheit

YPlayer hat keinen eigenen Server und sammelt keine Telemetrie. Alle Daten liegen lokal; bis auf die Google-Sitzung (siehe [Schutz der Google-Sitzung](#schutz-der-google-sitzung)) sind sie unverschlüsselt:

| Inhalt | Linux | Windows |
| --- | --- | --- |
| Daten (Sitzungen, Favoriten, Verlauf, Einstellungen) | `~/.local/share/yplayer` | `%APPDATA%\YPlayer` |
| Cache (Audio in `audio`, Cover und Avatare in `thumbs`) | `~/.cache/yplayer` | `%LOCALAPPDATA%\YPlayer\cache` |

Dateien im Datenverzeichnis:

- Google-Sitzung – **Zugangsdaten:** die YouTube-/Google-Cookies aus Firefox. Je nach System liegen sie im Schlüsselbund (Linux), in `google_session.bin` (Windows, verschlüsselt) oder als Rückfallebene in `google_session.json` (Klartext) – siehe [Schutz der Google-Sitzung](#schutz-der-google-sitzung). Wer die Klartextdatei lesen kann, kann auf das YouTube-Konto zugreifen. Keine dieser Dateien weitergeben, hochladen oder an Fehlerberichte anhängen; bei Verdacht auf Missbrauch die Sitzung in den Sicherheitseinstellungen des Google-Kontos beenden.
- `google_account.json` – Name, Handle und Profilbild-Adresse des Google-Kontos.
- `discord_session.json` – öffentliche Profildaten des Discord-Kontos (ID, Name, Avatar). Enthält **kein** Passwort und kein Token.
- `favorites.json`, `history.json` – Favoriten und die letzten 100 gehörten Titel.
- `settings.json` – Schalter für Rich Presence und Auto-Login.
- Unter Linux liegt hier zusätzlich die von `install.sh` erstellte Python-Umgebung `venv` (keine persönlichen Daten).

**Abmelden:** Ein Klick auf die Google- bzw. Discord-Schaltfläche in der Seitenleiste meldet das angemeldete Konto nach Rückfrage ab und löscht die Google-Sitzung aus allen Ablagen (Schlüsselbund-Eintrag, `google_session.bin`, `google_session.json`) sowie `google_account.json` bzw. `discord_session.json`. Wichtig: Ist Auto-Login aus, wirkt YPlayer nach einem Neustart abgemeldet, obwohl die Sitzung noch gespeichert ist – zum Löschen erst anmelden und dann abmelden. Die Firefox-Anmeldung selbst bleibt davon unberührt.

### Schutz der Google-Sitzung

Die Sitzungscookies werden so gut geschützt, wie es ohne eigenes Passwort geht. YPlayer wählt die Ablage selbst; welche gerade gilt, steht in der Meldung nach der Anmeldung und im Tooltip der Google-Karte in der Seitenleiste.

| Ablage | Wann | Wo |
| --- | --- | --- |
| Schlüsselbund | Linux, wenn das Python-Paket `keyring` installiert ist und ein Schlüsselbund-Dienst läuft (GNOME Keyring, KWallet, KeePassXC als Secret Service) | Eintrag „YPlayer“ / „google-session“ im Schlüsselbund |
| DPAPI | Windows, immer | `google_session.bin`, mit dem Windows-Konto verschlüsselt (`CryptProtectData`) |
| Datei | Rückfallebene, wenn das andere nicht verfügbar ist oder fehlschlägt | `google_session.json` im Klartext, nur für den eigenen Benutzer lesbar (Linux: Datei `0600`, Verzeichnis `0700`) |

`keyring` steht in `requirements.txt` und wird unter Linux mitinstalliert (bestehende Installation: `./install.sh` erneut ausführen). Fehlt das Paket, ist der Schlüsselbund gesperrt und die Abfrage wird abgebrochen, oder gibt es keine Desktop-Sitzung (SSH, kein D-Bus), speichert YPlayer wie bisher in der Datei. Eine vorhandene `google_session.json` wird beim nächsten Laden automatisch in die geschützte Ablage verschoben und danach gelöscht. Ist der Schlüsselbund beim Programmstart noch gesperrt, kann eine Entsperr-Abfrage des Systems erscheinen; YPlayer wartet darauf höchstens wenige Sekunden und gilt sonst als abgemeldet.

**Wovor das schützt:** vor anderen Benutzern des Rechners, vor Backups, Cloud-Synchronisation und versehentlich kopierten oder weitergegebenen Dateien (die Cookies stehen nicht mehr im Klartext im Datenverzeichnis), und bei Diebstahl des Datenträgers, solange Schlüsselbund bzw. Windows-Konto gesperrt und mit einem guten Kennwort geschützt sind.

**Wovor es nicht schützt:** vor Programmen, die unter deinem Benutzerkonto laufen, während du angemeldet bist – sie können den entsperrten Schlüsselbund bzw. DPAPI genauso befragen wie YPlayer. Schadsoftware auf dem eigenen Konto hält das nicht auf. Außerdem liegen dieselben Cookies ohnehin im Firefox-Profil, aus dem YPlayer sie liest. Die Datei-Ablage schützt nur über Dateirechte, also nicht bei Backups oder Datenträgerdiebstahl.

Zur Fehlersuche lässt sich die Ablage mit der Umgebungsvariable `YPLAYER_SESSION_STORE` festlegen: `auto` (Standard), `file` (immer die Datei), `keyring` oder `dpapi`. Ist die gewünschte Ablage nicht verfügbar, gilt die Datei.

**Audio-Cache:** Jeder abgespielte (und der jeweils vorgeladene nächste) Titel bleibt als Audiodatei im Cache und wird beim nächsten Abspielen wiederverwendet. Der Cache wird nicht automatisch geleert und kann mit der Zeit groß werden. Leeren, während YPlayer beendet ist:

```bash
rm -rf ~/.cache/yplayer/audio          # Linux
```
```cmd
rmdir /s /q "%LOCALAPPDATA%\YPlayer\cache\audio"
```

**Alles löschen:** Daten- und Cache-Verzeichnis entfernen (unter Linux danach ggf. `./install.sh` erneut ausführen, da die Python-Umgebung im Datenverzeichnis liegt).

**Discord Rich Presence** spricht ausschließlich mit dem lokal laufenden Discord-Client (IPC-Socket bzw. Named Pipe); YPlayer meldet sich nicht selbst bei Discord an. Übermittelt werden Titel, Interpret, Cover-Adresse, Laufzeit und der YouTube-Link des aktuellen Titels – Discord zeigt sie im eigenen Profil an. Rich Presence ist standardmäßig aktiv, sobald Discord läuft, und lässt sich über den Schalter „AN/AUS“ in der Seitenleiste abschalten. Das Profilbild wird von `cdn.discordapp.com` geladen.

Alle übrigen **Netzwerkverbindungen** gehen zu YouTube/Google (Suche, Audio, Cover, Kontodaten).

Sicherheitslücken bitte vertraulich melden – siehe [SECURITY.md](SECURITY.md).

## Fehlerbehebung

- **Titel lädt nicht („FEHLER: …“ in der Wiedergabeleiste) oder die Suche bleibt leer:** YouTube ändert sich häufig, yt-dlp muss dann aktualisiert werden:
  ```bash
  ~/.local/share/yplayer/venv/bin/python3 -m pip install -U yt-dlp   # Linux (install.sh)
  ```
  ```cmd
  venv\Scripts\python.exe -m pip install -U yt-dlp
  ```
  Die fertigen Builds (Installer, Portable, AppImage) enthalten eine feste yt-dlp-Version – dort hilft nur eine neuere YPlayer-Version oder der Start aus dem Quellcode.
- **Titel laden trotz aktuellem yt-dlp nicht:** Vermutlich fehlt die JavaScript-Laufzeit `deno` (Version 2.3 oder neuer), mit der yt-dlp die JavaScript-Prüfungen von YouTube löst. YPlayer nutzt die Standardeinstellung von yt-dlp, und die berücksichtigt nur `deno` – ein installiertes Node.js wird nicht verwendet.
  - *Start aus dem Quellcode:* `deno` am einfachsten direkt in die virtuelle Umgebung installieren (rund 90 MB):
    ```bash
    ~/.local/share/yplayer/venv/bin/python3 -m pip install -U "yt-dlp[default,deno]"   # Linux (install.sh)
    ```
    ```cmd
    venv\Scripts\python.exe -m pip install -U "yt-dlp[default,deno]"
    ```
  - *Fertige Builds:* `deno` systemweit installieren (<https://docs.deno.com/runtime/getting_started/installation/>), sodass es über `PATH` gefunden wird, und YPlayer neu starten.
- **`YPlayer benötigt Python 3.11 oder neuer`:** Das verwendete Python ist zu alt. Neueres Python installieren und unter Linux `./install.sh` erneut ausführen; unter Windows baut `YPlayer.bat` die Umgebung beim nächsten Start selbst neu auf.
- **Windows: Nach dem Start erscheint kein Fenster:** `YPlayer.bat --debug` in einer Eingabeaufforderung starten und die Fehlermeldung lesen. Bei beschädigter Umgebung den Ordner `venv` löschen und `YPlayer.bat` erneut starten.
- **Linux: `Could not load the Qt platform plugin "xcb"`:** Es fehlt eine Systembibliothek, unter Debian/Ubuntu meist `libxcb-cursor0` (`sudo apt install libxcb-cursor0`).
- **Linux: Wayland oder X11 erzwingen:** YPlayer versucht zuerst Wayland, dann X11. Bei Darstellungsproblemen lässt sich das überschreiben: `QT_QPA_PLATFORM=xcb ./run_yplayer.sh` (bzw. `wayland`).
- **Linux: Kein Ton oder Titel startet nicht, obwohl er geladen wurde:** Qt Multimedia benötigt einen laufenden Audiodienst (PipeWire oder PulseAudio). Wer PyQt6 aus den Paketquellen der Distribution statt von PyPI verwendet, braucht zusätzlich deren Multimedia- und SVG-Pakete samt Codecs (z. B. `python3-pyqt6.qtmultimedia` und `python3-pyqt6.qtsvg` unter Debian/Ubuntu).
- **`Fehlende Python-Pakete: …` beim Start von `run_yplayer.sh`:** `./install.sh` ausführen.
- **Google-Anmeldung schlägt fehl:** Prüfen, ob man in Firefox auf youtube.com angemeldet ist. Ist die gespeicherte Sitzung abgelaufen (Playlists bleiben leer), in YPlayer ab- und wieder anmelden.
- **Discord wird nicht gefunden:** Die Discord-Desktop-App muss laufen (auch als Flatpak oder Vesktop); Discord im Browser funktioniert nicht.

## Entwicklung

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

python -m pytest                     # Tests (ohne sichtbares Fenster, isoliertes Home-Verzeichnis)
ruff check .                         # Linting
```

Tests und Linting laufen auch automatisch in der CI (GitHub Actions). Änderungen an Shell-Skripten bitte zusätzlich mit `bash -n` und `shellcheck` prüfen. Weitere Hinweise stehen in [CONTRIBUTING.md](CONTRIBUTING.md).

## Projektstruktur

| Datei | Zweck |
| --- | --- |
| `YPlayer.py` | Die gesamte Anwendung – einzige Quelle des Programmcodes. |
| `YPlayer` | Dünner Linux-Starter (ruft `main()` aus `YPlayer.py` auf). |
| `YPlayer.pyw` | Dünner Windows-Starter ohne Konsolenfenster. |
| `YPlayer.bat` | Windows: richtet `venv` ein und startet YPlayer. |
| `run_yplayer.sh` | Linux: sucht die passende Python-Umgebung und startet YPlayer. |
| `install.sh` | Linux: Einrichtung für den aktuellen Benutzer (Venv, Menüeintrag, Icon), `--uninstall` zum Entfernen. |
| `YPlayer.desktop` | Vorlage für den Menüeintrag; `install.sh` trägt die absoluten Pfade ein. |
| `yplayer.svg`, `yplayer.png`, `yplayer.ico` | App-Icon. |
| `build_appimage.sh` | Baut das Linux-AppImage (PyInstaller + appimagetool). |
| `installer.iss` | Inno-Setup-Skript für den Windows-Installer. |
| `requirements.txt`, `requirements-dev.txt` | Laufzeit- bzw. Entwicklungsabhängigkeiten. |
| `pyproject.toml` | Konfiguration für ruff und pytest. |
| `tests/` | pytest-Tests. |
| `.github/workflows/` | CI und Release-Builds. |

## Rechtliches

YPlayer ist ein unabhängiges, inoffizielles Projekt und steht in keiner Verbindung zu Google, YouTube oder Discord; es wird von diesen Unternehmen weder unterstützt noch geprüft. Die Namen und Marken gehören ihren jeweiligen Inhabern.

YPlayer lädt Audiodaten über yt-dlp herunter und speichert sie lokal zwischen. Das Herunterladen und Zwischenspeichern von Inhalten kann gegen die Nutzungsbedingungen von YouTube verstoßen und je nach Land urheberrechtlich eingeschränkt sein. Die Nutzung erfolgt auf eigene Verantwortung.

## Lizenz

YPlayer steht unter der **GNU General Public License, Version 3 oder später** (GPL-3.0-or-later). Den vollständigen Text enthält die Datei [`LICENSE`](LICENSE).

Copyright © 2026 LunaByteGirl

Hintergrund: YPlayer verwendet PyQt6, das selbst unter der GPL v3 steht; die fertigen Builds enthalten außerdem Qt und FFmpeg-Bibliotheken. Wer YPlayer weitergibt oder verändert weitergibt, muss den Quellcode unter derselben Lizenz zugänglich machen.
