# YPlayer

[![CI](https://github.com/LunaByteGirl/YPlayer/actions/workflows/ci.yml/badge.svg)](https://github.com/LunaByteGirl/YPlayer/actions/workflows/ci.yml)

Ein minimalistischer, nativer Desktop-Musikplayer für Linux & Windows mit Google-/YouTube-Music-Integration und Discord Rich Presence.

> YPlayer ist ein inoffizielles Hobbyprojekt und steht in keiner Verbindung zu Google, YouTube oder Discord – siehe [Rechtliches](#rechtliches).

![YPlayer-Startseite mit Schnellzugriff, zuletzt gehörten Titeln und Stimmungs-Mixen](docs/screenshot.png)

**Inhalt:** [Funktionen](#funktionen) · [Voraussetzungen](#voraussetzungen) · [Installation](#installation--downloads) · [Tastatur-Shortcuts](#tastatur-shortcuts) · [Google-Anmeldung](#google-anmeldung) · [Datenschutz & Sicherheit](#datenschutz--sicherheit) · [Fehlerbehebung](#fehlerbehebung) · [Entwicklung](#entwicklung) · [Lizenz](#lizenz)

*English summary:* YPlayer is a small native desktop music player for Linux and Windows (PyQt6) that plays YouTube Music via yt-dlp, with optional Google library access and Discord Rich Presence. The interface and this documentation are in German. Licensed under GPL-3.0-or-later.

## Funktionen

- **Nativ auf dem Desktop:** Schnelle PyQt6-Oberfläche für Linux (Wayland & X11) und Windows.
- **Home-Bildschirm:** Startseite mit Schnellzugriff auf Lieblingslieder, Playlists, Alben, Warteschlange, Favoriten und Suche, dazu „Zuletzt gehört“ und sechs Stimmungs-Mixe.
- **Suche:** Titel, Interpret oder Album suchen – oder direkt eine YouTube-URL einfügen.
- **Warteschlange, Favoriten & Verlauf:** Favoriten und die letzten 100 gehörten Titel werden lokal gespeichert; Zufallswiedergabe und Wiederholung (Aus / Alle / Einzeln) per Schaltfläche.
- **Lokales Audio-Caching:** Jeder Titel wird vor dem Abspielen vollständig heruntergeladen und lokal abgespielt – ohne Verbindungsabbrüche. Der nächste Titel der Warteschlange wird im Hintergrund vorgeladen; der Cache ist standardmäßig auf 2 GB begrenzt. Schlägt ein Titel fehl, springt YPlayer nach kurzer Pause zum nächsten.
- **Google-Konto-Verbindung (optional):** Zugriff auf persönliche Playlists, Alben und Lieblingslieder. Die Anmeldung übernimmt die YouTube-Sitzung aus dem Browser – Firefox oder ein Chromium-Browser (Chrome, Chromium, Edge, Brave, Vivaldi, Opera), mit Einschränkungen unter Windows; siehe [Google-Anmeldung](#google-anmeldung).
- **Discord-Konto & Rich Presence (optional):**
  - Verbindung über den lokalen Discord-IPC-Socket (Linux Unix-Sockets & Windows Named Pipes) – ohne Passwort oder Token.
  - Zeigt Avatar, Anzeigename und `@handle` an.
  - Synchronisiert aktuellen Titel, Interpreten, Cover und Laufzeit in Echtzeit zu Discord.
  - Direkter Button „Auf YouTube anhören“ im Discord-Status.
- **Vektor-Design:** Dunkles Studio-Design mit 100 % QtSvg-Vektorsymbolen (keine Emojis auf Buttons).

## Voraussetzungen

Die [fertigen Builds](#fertige-builds-releases) bringen Python und alle Pakete mit (optional zusätzlich `deno`, siehe unten). Für den Start aus dem Quellcode:

- **Python 3.11 oder neuer** (64 Bit) – unter Windows am einfachsten mit aktivierter Option „Add python.exe to PATH“. Unter Debian/Ubuntu zusätzlich das Paket `python3-venv`.
- **Internetverbindung** – beim ersten Start für die Python-Pakete aus `requirements.txt` (PyQt6, yt-dlp, ytmusicapi; unter Linux zusätzlich keyring).
- **Ein unterstützter Browser** – nur für die Google-Anmeldung. Am zuverlässigsten ist **Firefox**; Chromium-Browser funktionieren je nach System nur eingeschränkt, siehe [Google-Anmeldung](#google-anmeldung).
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

Die Builds sind nicht signiert; Windows SmartScreen kann deshalb beim ersten Start warnen („Weitere Informationen“ → „Trotzdem ausführen“).

**Download prüfen (ab der nächsten Version):** Jedem Release liegt eine Datei `SHA256SUMS.txt` bei, und alle Dateien eines Releases (auch `SHA256SUMS.txt` selbst) tragen einen Herkunftsnachweis von GitHub Actions.

```bash
sha256sum -c SHA256SUMS.txt --ignore-missing                       # Prüfsumme (Linux)
gh attestation verify YPlayer-x86_64.AppImage --repo LunaByteGirl/YPlayer   # Herkunft (GitHub CLI)
```
```powershell
Get-FileHash .\YPlayer-Setup-x64.exe -Algorithm SHA256             # mit SHA256SUMS.txt vergleichen
```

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

Erscheint kein Fenster, zeigt ein Doppelklick auf `YPlayer-debug.bat` die Fehlermeldung in der Konsole an und schreibt ein ausführliches [Diagnoseprotokoll](#diagnoseprotokoll). (`YPlayer.bat` wertet keine Aufrufargumente aus.)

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

   Das Repository wird dabei nicht kopiert – der Menüeintrag zeigt auf diesen Ordner. Nach dem Verschieben des Ordners einfach `./install.sh` erneut ausführen. Mit `./install.sh --uninstall` wird alles wieder entfernt (persönliche Daten bleiben erhalten). Das Skript löscht dabei nur, was es selbst angelegt hat: eine Python-Umgebung nur mit seiner Markierungsdatei `.yplayer-venv`, Menüeintrag und Icons nur, wenn sie auf diesen Ordner zeigen. Ordnerpfade mit einem `%` werden nicht unterstützt.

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

1. Im Browser auf [youtube.com](https://www.youtube.com) anmelden – am zuverlässigsten in **Firefox**.
2. In YPlayer auf „MIT GOOGLE ANMELDEN“ klicken. YPlayer liest die YouTube-Cookies über `yt-dlp` aus dem Browserprofil, behält davon nur die Cookies der Domain `youtube.com` und speichert die Sitzung geschützt – im Schlüsselbund (Linux) bzw. verschlüsselt mit dem Windows-Konto, siehe [Schutz der Google-Sitzung](#schutz-der-google-sitzung).

**Welcher Browser?** Standardmäßig probiert YPlayer die Browser der Reihe nach – zuerst den der letzten erfolgreichen Anmeldung, dann Firefox, LibreWolf und die Chromium-Familie (Chrome, Chromium, Brave, Edge, Vivaldi, Opera, Whale) – und nimmt den ersten, in dem tatsächlich jemand bei YouTube angemeldet ist. Je Browser wartet YPlayer höchstens 30 Sekunden. Eine Auswahl in der Oberfläche gibt es nicht; wer einen bestimmten Browser erzwingen will, trägt ihn bei beendetem YPlayer in `settings.json` im [Datenverzeichnis](#datenschutz--sicherheit) ein:

```json
{
  "google_browser": "chrome",
  "google_browser_profile": "Profile 1"
}
```

- `google_browser`: `auto` (Standard), `firefox`, `librewolf`, `chrome`, `chromium`, `edge`, `brave`, `vivaldi`, `opera` oder `whale`. Unbekannte Werte gelten als `auto`. Safari wird nicht unterstützt.
- `google_browser_profile` (optional, nur bei fester Browserwahl): Profilname (z. B. `Profile 1`) oder Pfad zum Profilordner. Ein Pfad muss auf den Ordner zeigen, der die Cookie-Datenbank enthält (`cookies.sqlite` bzw. `Cookies`), oder unterhalb des üblichen Profilordners des Browsers liegen; anderes (etwa `/` oder das Home-Verzeichnis) und Netzwerkpfade (`\\server\…`) werden abgelehnt. Ohne Angabe nimmt yt-dlp das zuletzt benutzte Profil. Über einen Pfad lassen sich mit `"google_browser": "firefox"` auch andere Firefox-Ableger sowie Installationen an unüblichen Orten ansprechen.
- `google_browser_container` (optional, nur Firefox und LibreWolf): Name eines Firefox-Containers, z. B. `"Arbeit"`. Ohne Angabe liest YPlayer nur die Anmeldung außerhalb aller Container (das normale Fenster) – Konten aus verschiedenen Containern werden nie vermischt. Der Eintrag wird nur von Hand in `settings.json` gesetzt.
- `google_browser_last` pflegt YPlayer selbst (Browser der letzten erfolgreichen Anmeldung).

**Was funktioniert, was nicht** – die Angaben stammen aus dem Quelltext von yt-dlp, das die Cookies liest; getestet wurde mit nachgebildeten Profilen, **nicht mit echten Browser-Installationen**:

| Browser | Linux | Windows |
| --- | --- | --- |
| Firefox | lesbar auch bei laufendem Browser, ohne Schlüsselbund (auch Snap/Flatpak) | lesbar auch bei laufendem Browser |
| LibreWolf | wie Firefox; YPlayer sucht in `~/.librewolf` und im Flatpak-Ordner | wie Firefox; gesucht wird in `%APPDATA%\librewolf\Profiles` |
| Chrome, Chromium, Edge, Brave, Vivaldi, Opera, Whale | lesbar, wenn der Schlüsselbund (GNOME-Schlüsselbund bzw. KWallet) entsperrt ist; Snap-/Flatpak-Installationen werden nicht gefunden | **meist nicht:** der laufende Browser sperrt seine Cookie-Datenbank, und aktuelle Versionen binden die Cookies an den Browser selbst (App-Bound Encryption), was sich von außen nicht entschlüsseln lässt |

Unter Windows ist deshalb praktisch **Firefox** der Weg; YPlayer meldet in den anderen Fällen, woran es lag („Chrome muss vollständig geschlossen sein“, „Cookies lassen sich nicht entschlüsseln“). Frisch im Browser angemeldet und YPlayer findet die Sitzung nicht? Den Browser einmal schließen – yt-dlp liest nur die Hauptdatei der Cookie-Datenbank, in der ganz neue Cookies noch fehlen können.

Nach einem Neustart ist YPlayer zunächst wieder abgemeldet; ein Klick auf „MIT GOOGLE ANMELDEN“ verwendet dann die gespeicherte Sitzung, ohne den Browser erneut zu lesen. Der kleine Schalter „AN/AUS“ in der Google-Karte der Seitenleiste aktiviert die automatische Anmeldung beim Programmstart (standardmäßig aus).

Ohne Google-Konto funktionieren Suche, Warteschlange, Favoriten und Verlauf uneingeschränkt.

## Datenschutz & Sicherheit

YPlayer hat keinen eigenen Server und sammelt keine Telemetrie. Alle Daten liegen lokal; bis auf die Google-Sitzung (siehe [Schutz der Google-Sitzung](#schutz-der-google-sitzung)) sind sie unverschlüsselt:

| Inhalt | Linux | Windows |
| --- | --- | --- |
| Daten (Sitzungen, Favoriten, Verlauf, Einstellungen) | `~/.local/share/yplayer` | `%APPDATA%\YPlayer` |
| Cache (Audio in `audio`, Cover und Avatare in `thumbs`) | `~/.cache/yplayer` | `%LOCALAPPDATA%\YPlayer\cache` |

Dateien im Datenverzeichnis:

- Google-Sitzung – **Zugangsdaten:** die YouTube-Cookies aus dem Browser (nur Domain `youtube.com`). Je nach System liegen sie im Schlüsselbund (Linux), in `google_session.bin` (Windows, verschlüsselt) oder als Rückfallebene in `google_session.json` (Klartext) – siehe [Schutz der Google-Sitzung](#schutz-der-google-sitzung). Wer die Klartextdatei lesen kann, kann auf das YouTube-Konto zugreifen. Keine dieser Dateien weitergeben, hochladen oder an Fehlerberichte anhängen (dafür gibt es `yplayer.log`); bei Verdacht auf Missbrauch die Sitzung in den Sicherheitseinstellungen des Google-Kontos beenden.
- `google_account.json` – Name, Handle und Profilbild-Adresse des Google-Kontos.
- `discord_session.json` – öffentliche Profildaten des Discord-Kontos (ID, Name, Avatar). Enthält **kein** Passwort und kein Token.
- `favorites.json`, `history.json` – Favoriten (höchstens 2000) und die letzten 100 gehörten Titel.
- `settings.json` – Schalter für Rich Presence und Auto-Login, die Browserwahl der Google-Anmeldung (`google_browser`, optional `google_browser_profile`, siehe [Google-Anmeldung](#google-anmeldung)) sowie optional `audio_cache_max_mb` (Größe des Audio-Caches).
- `yplayer.log` (dazu bis zu drei ältere Teile `yplayer.log.1` … `.3`) – das [Diagnoseprotokoll](#diagnoseprotokoll) für Fehlerberichte; Zugangsdaten werden darin nach bestem Bemühen geschwärzt.
- `browser-tmp/` – nur während einer Google-Anmeldung: Arbeitskopie der Cookie-Datenbank des Browsers, die yt-dlp zum Lesen braucht. Der Ordner ist danach leer; Reste eines abgestürzten Laufs entfernt der nächste Start.
- Unter Linux liegt hier zusätzlich die von `install.sh` erstellte Python-Umgebung `venv` (keine persönlichen Daten).

**Abmelden:** Ein Klick auf die Google- bzw. Discord-Schaltfläche in der Seitenleiste meldet das angemeldete Konto nach Rückfrage ab und löscht die Google-Sitzung aus allen Ablagen (Schlüsselbund-Eintrag, `google_session.bin`, `google_session.json`) sowie `google_account.json` bzw. `discord_session.json`. Wichtig: Ist Auto-Login aus, wirkt YPlayer nach einem Neustart abgemeldet, obwohl die Sitzung noch gespeichert ist – zum Löschen erst anmelden und dann abmelden. Die Firefox-Anmeldung selbst bleibt davon unberührt.

**yt-dlp-Plugins und -Konfiguration:** YPlayer bindet yt-dlp als Bibliothek ein und schaltet dessen Plugin-Schnittstelle bewusst ab. Plugins, die für das Kommandozeilenprogramm `yt-dlp` installiert sind (z. B. unter `~/.config/yt-dlp/plugins/`), und dessen Konfigurationsdateien (`yt-dlp.conf`) wirken in YPlayer **nicht** – sie liefen sonst in dem Prozess, der die Google-Sitzung hält. Außerdem sind nur die YouTube-Extraktoren freigegeben. Einzelheiten in [SECURITY.md](SECURITY.md).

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

**Audio-Cache:** Jeder abgespielte (und der jeweils vorgeladene nächste) Titel bleibt als Audiodatei im Cache und wird beim nächsten Abspielen wiederverwendet. Der Cache ist auf 2 GB begrenzt; ist er voll, werden die am längsten nicht gespielten Titel gelöscht. Die Grenze lässt sich in `settings.json` mit `"audio_cache_max_mb": 4096` ändern (Wert in MB, `0` schaltet die Begrenzung ab). Cover und Profilbilder sind auf 200 MB begrenzt. Von Hand leeren, während YPlayer beendet ist:

```bash
rm -rf ~/.cache/yplayer/audio          # Linux
```
```cmd
rmdir /s /q "%LOCALAPPDATA%\YPlayer\cache\audio"
```

**Alles löschen:** Daten- und Cache-Verzeichnis entfernen (unter Linux danach ggf. `./install.sh` erneut ausführen, da die Python-Umgebung im Datenverzeichnis liegt).

**Discord Rich Presence** spricht ausschließlich mit dem lokal laufenden Discord-Client (IPC-Socket bzw. Named Pipe); YPlayer meldet sich nicht selbst bei Discord an. Übermittelt werden Titel, Interpret, Cover-Adresse, Laufzeit und der YouTube-Link des aktuellen Titels – Discord zeigt sie im eigenen Profil an. Rich Presence ist nur aktiv, wenn man sich in YPlayer mit Discord angemeldet hat; im Gast-Modus baut YPlayer keine Verbindung zu Discord auf. Über den Schalter „AN/AUS“ in der Seitenleiste lässt sie sich abschalten. Hinweis: Der Link zum laufenden Titel wird im Profil angezeigt – auch bei nicht gelisteten Videos. Das Profilbild wird von `cdn.discordapp.com` geladen.

Alle übrigen **Netzwerkverbindungen** gehen zu YouTube/Google (Suche, Audio, Cover, Kontodaten).

Sicherheitslücken bitte vertraulich melden – siehe [SECURITY.md](SECURITY.md).

## Diagnoseprotokoll

Damit sich Fehler nachvollziehen lassen, schreibt YPlayer ein Protokoll in das Datenverzeichnis:

| | Linux | Windows |
| --- | --- | --- |
| Protokolldatei | `~/.local/share/yplayer/yplayer.log` | `%APPDATA%\YPlayer\yplayer.log` |

Die Datei ist nur für den eigenen Benutzer lesbar, wird höchstens 1 MB groß und dann rotiert (`yplayer.log.1` bis `yplayer.log.3`, zusammen also höchstens rund 4 MB). Sie verlässt den Rechner nie von selbst – YPlayer sendet keine Protokolle oder Telemetrie. Zum Zurücksetzen die Dateien einfach löschen.

**Das steht drin:**

- beim Start: Betriebssystem, Versionen von Python, PyQt/Qt, yt-dlp und ytmusicapi, der verwendete Interpreter und die gewählte Ablage der Google-Sitzung (nur die Art: Schlüsselbund, DPAPI oder Datei),
- Downloads mit YouTube-Video-ID, Dauer, Größe und im Fehlerfall dem Grund (z. B. die Meldung von yt-dlp),
- An- und Abmeldung bei Google (Erfolg, Fehlschlag, abgelaufene Sitzung), Rückfälle der Sitzungsablage, Bereinigung der Caches,
- Verbindungsaufbau und -abbruch zu Discord sowie abgelehnte Aktivitäten,
- Fehler der Hintergrundaufgaben, Warnungen von Qt und unbehandelte Programmfehler samt Traceback.

**Das soll nicht drinstehen** (YPlayer schreibt es nicht hinein und schwärzt es, wo es in fremden Fehlertexten auftaucht – nach bestem Bemühen, nicht mit Garantie):

- Cookies, der `Authorization`-Wert (SAPISIDHASH), Inhalte der Google-Sitzung, Discord-Tokens oder -Nonces,
- Titel, Interpreten, Playlist-Namen und Suchanfragen – protokolliert werden nur Video-IDs. Aus einer Video-ID lässt sich allerdings der Titel ermitteln; wer seinen Hörverlauf nicht preisgeben möchte, entfernt diese Zeilen vor dem Weitergeben,
- Discord-Benutzername und -ID, Name und Handle des Google-Kontos,
- vollständige Internetadressen: Abfrage-Teile (alles ab `?`) werden entfernt, weil sie Signaturen enthalten können,
- IP-Adressen und E-Mail-Adressen (sie erscheinen als `[IP]` bzw. `[E-Mail]`),
- der Pfad des Home-Verzeichnisses (er erscheint als `~`, fremde Benutzerordner als `[Benutzer]`).

Dafür läuft jede Zeile durch einen Filter. Er ersetzt Cookie-Paare, Werte hinter Schlüsselnamen wie `token` oder `visitorData`, zufällig aussehende Zeichenketten ab 12 Zeichen (die 11 Zeichen einer Video-ID bleiben lesbar), IP- und E-Mail-Adressen durch `[geschwärzt]`, `[IP]` bzw. `[E-Mail]`. Von Fehlertexten fremder Bibliotheken bleibt nur ein kurzer Auszug: Text in Anführungszeichen wird zu `[…]`, angehängte Server-Antworten entfallen, von Suchfehlern stehen nur Fehlertyp und Einordnung im Protokoll. Steuerzeichen erscheinen sichtbar als `\x1b`, Folgezeilen eines Tracebacks beginnen mit `  | `. Dieselbe Schwärzung gilt für die Meldungen, die mit `--debug` bzw. `YPlayer-debug.bat` im Terminal erscheinen.

**Das ist ein Sicherheitsnetz, keine Garantie.** Der Filter arbeitet mit Mustern. Was keine erkennbare Form hat, bleibt stehen: ein Titel oder Name mitten in einem Satz ohne Anführungszeichen, ein einzelnes Wort in einer Fehlermeldung, ein kurzes oder zufällig wortähnliches Token ohne Schlüsselnamen davor, Dateinamen eigener Musikdateien. **Bitte die Datei vor dem Weitergeben kurz überfliegen.** Das Protokoll ist dafür gedacht, an einen Fehlerbericht angehängt zu werden; alle anderen Dateien des Datenverzeichnisses sind es nicht.

**Ausführliches Protokoll (Debug):** Normalerweise werden nur wichtige Ereignisse festgehalten. Mit dem Schalter `--debug` oder der Umgebungsvariable `YPLAYER_DEBUG=1` kommen Einzelheiten hinzu (z. B. Tracebacks zu Fehlern der Hintergrundaufgaben, einzelne Verbindungsversuche zu Discord), und alle Meldungen erscheinen zusätzlich im Terminal:

```bash
./run_yplayer.sh --debug             # Linux (auch: YPLAYER_DEBUG=1 ./run_yplayer.sh, ./YPlayer-x86_64.AppImage --debug)
```
```cmd
rem Windows, aus dem Quellcode:
YPlayer-debug.bat
rem Windows, Installer/Portable (ohne Konsolenfenster - die Einzelheiten stehen dann nur in der Datei):
YPlayer.exe --debug
```

Nach einem Programmfehler in der Oberfläche läuft YPlayer nach Möglichkeit weiter; der Fehler steht dann als „Unbehandelte Ausnahme“ im Protokoll.

## Fehlerbehebung

- **Fehler melden:** Das [Diagnoseprotokoll](#diagnoseprotokoll) enthält die Angaben, nach denen bei einem Fehlerbericht gefragt wird. Am besten den Fehler mit `--debug` noch einmal auslösen und die Datei `yplayer.log` (nach kurzem Durchsehen) anhängen.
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
  - *Hinweis (Windows):* yt-dlp sucht `deno`, `ffmpeg` und `ffprobe` zuerst im Programmordner und im **aktuellen Arbeitsverzeichnis**, erst danach in `PATH`. YPlayer deshalb nicht aus einem Ordner heraus starten, in dem fremde Dateien liegen können (z. B. „Downloads“) – eine dort abgelegte `deno.exe` oder `ffmpeg.exe` würde ausgeführt. Die Verknüpfungen des Installers und `YPlayer.bat` starten im Programmordner.
- **„Livestreams können nicht abgespielt werden“ oder ein Titel wird abgelehnt:** YPlayer lädt Titel vollständig herunter und lehnt deshalb Livestreams, geplante Premieren sowie Titel über 4 Stunden oder 500 MB ab. Auch Titel ohne gültige YouTube-ID (z. B. eigene Uploads in YouTube Music) werden übersprungen.
- **Wiedergabe springt weiter oder stoppt mit „FEHLER“:** Nach einem Fehler springt YPlayer automatisch zum nächsten Titel; nach drei Fehlern in Folge (z. B. ohne Internet) hält die Wiedergabe an.
- **`YPlayer benötigt Python 3.11 oder neuer`:** Das verwendete Python ist zu alt. Neueres Python installieren und unter Linux `./install.sh` erneut ausführen; unter Windows baut `YPlayer.bat` die Umgebung beim nächsten Start selbst neu auf.
- **Windows: Nach dem Start erscheint kein Fenster:** `YPlayer-debug.bat` starten und die Fehlermeldung lesen (sie steht danach auch in `%APPDATA%\YPlayer\yplayer.log`). Bei beschädigter Umgebung den Ordner `venv` löschen und `YPlayer.bat` erneut starten.
- **Linux: `Could not load the Qt platform plugin "xcb"`:** Es fehlt eine Systembibliothek, unter Debian/Ubuntu meist `libxcb-cursor0` (`sudo apt install libxcb-cursor0`).
- **Linux: Wayland oder X11 erzwingen:** YPlayer versucht zuerst Wayland, dann X11. Bei Darstellungsproblemen lässt sich das überschreiben: `QT_QPA_PLATFORM=xcb ./run_yplayer.sh` (bzw. `wayland`).
- **Linux: Kein Ton oder Titel startet nicht, obwohl er geladen wurde:** Qt Multimedia benötigt einen laufenden Audiodienst (PipeWire oder PulseAudio). Wer PyQt6 aus den Paketquellen der Distribution statt von PyPI verwendet, braucht zusätzlich deren Multimedia- und SVG-Pakete samt Codecs (z. B. `python3-pyqt6.qtmultimedia` und `python3-pyqt6.qtsvg` unter Debian/Ubuntu).
- **`Fehlende Python-Pakete: …` beim Start von `run_yplayer.sh`:** `./install.sh` ausführen.
- **Google-Anmeldung schlägt fehl:** Die Meldung nennt den Browser und den Grund:
  - *„nicht bei YouTube angemeldet“* – in diesem Browser auf youtube.com anmelden; direkt nach der Anmeldung den Browser einmal schließen.
  - *„… muss vollständig geschlossen sein“* (Chromium-Browser unter Windows) – den Browser samt Hintergrundprozessen beenden.
  - *„Cookies lassen sich nicht entschlüsseln … App-Bound Encryption“* (aktuelle Chromium-Browser unter Windows) – lässt sich nicht umgehen: in Firefox auf youtube.com anmelden.
  - *„Cookies konnten nicht entschlüsselt werden“* / *„Schlüsselbund ist gesperrt“* / *„hat nicht innerhalb von 30 Sekunden geantwortet“* (Chromium-Browser unter Linux) – Schlüsselbund bzw. KWallet entsperren; unter GNOME muss das Python-Paket `secretstorage` vorhanden sein (kommt mit `keyring`), unter KDE das Programm `kwallet-query`.
  - *„kein Profil gefunden“* – Browser nicht installiert oder an unüblichem Ort (Snap/Flatpak bei Chromium-Browsern): Profilpfad in `google_browser_profile` eintragen oder Firefox verwenden.
  - Wird der falsche Browser bzw. das falsche Konto gewählt: `google_browser` in `settings.json` festlegen, siehe [Google-Anmeldung](#google-anmeldung).

  Eine abgelaufene Sitzung erkennt YPlayer selbst, meldet das Konto mit einem Hinweis ab und löscht die gespeicherte Sitzung – danach einfach erneut anmelden.
- **Linux: Entsperr-Abfrage des Schlüsselbunds beim Start oder kurzes Hängen bei der Anmeldung:** YPlayer liest die Google-Sitzung aus dem Schlüsselbund. Wer das nicht möchte, startet mit `YPLAYER_SESSION_STORE=file ./run_yplayer.sh` (Ablage als Datei, nur für den eigenen Benutzer lesbar).
- **Discord wird nicht gefunden:** Die Discord-Desktop-App muss laufen (auch als Flatpak oder Vesktop); Discord im Browser funktioniert nicht.

## Entwicklung

```bash
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt

python -m pytest                     # Tests (ohne sichtbares Fenster, isoliertes Home-Verzeichnis)
ruff check .                         # Linting
python tools/typecheck.py            # Typprüfung (mypy, für Linux und Windows)
python YPlayer.py --version          # Versionsnummer ausgeben (startet die App nicht)
```

Tests, Linting und Typprüfung laufen auch automatisch in der CI (GitHub Actions, Linux und Windows, Python 3.11 und 3.14). Die CI nimmt die ruff-Version aus `requirements-dev.txt` – lokal und in der CI prüft also dieselbe Version. Änderungen an Shell-Skripten bitte zusätzlich mit `bash -n` und `shellcheck` prüfen, Änderungen an den Workflows in `.github/workflows/` mit [actionlint](https://github.com/rhysd/actionlint) und [zizmor](https://docs.zizmor.sh/). Weitere Hinweise stehen in [CONTRIBUTING.md](CONTRIBUTING.md).

### Release erstellen

Die Versionsnummer steht an genau einer Stelle: `__version__` in `YPlayer.py`. Installer, AppImage und der Release-Workflow lesen sie von dort (`python YPlayer.py --version`).

1. `__version__` in `YPlayer.py` anheben und die Änderung nach `main` bringen (erst `main` hochladen, dann taggen).
2. Diesen Commit taggen und den Tag hochladen – der Tag muss exakt `v` + `__version__` lauten:

   ```bash
   git tag v1.2.3 && git push origin v1.2.3
   ```

Die CI (`release.yml`) baut daraus Installer, Portable-ZIP und AppImage und veröffentlicht sie mit Prüfsummen und Herkunftsnachweis. Bevor etwas gebaut wird, prüft der erste Job drei Dinge und bricht sonst ab:

- Der Tag passt zu `__version__`.
- Der getaggte Commit ist Teil von `main` – ein Tag auf einem anderen Branch wird nicht veröffentlicht.
- Zu dem Tag gibt es noch kein Release. **Veröffentlichte Releases werden nie überschrieben**; ein fehlerhaftes Release wird durch eine neue Version (`v1.2.4`) ersetzt, nicht durch erneutes Hochladen.

Veröffentlicht wird ausschließlich durch das Hochladen eines Tags. Ein von Hand gestarteter Lauf („Run workflow“) baut nur und legt die Dateien als Workflow-Artefakte ab – auch dann, wenn er auf einem Tag gestartet wird.

Die Builds entstehen jeweils in einer frischen Python-Umgebung, die nur die Pakete aus der Lock-Datei enthält (siehe nächster Abschnitt), und ohne Abhängigkeits-Cache. Die Tests laufen mit denselben Lock-Dateien in einem eigenen Job; schlagen sie fehl, wird nicht veröffentlicht.

### Repository-Einstellungen

Einige Schutzmaßnahmen lassen sich nicht im Repository selbst festlegen; sie müssen einmalig auf GitHub eingeschaltet werden (nur für Inhaber·innen des Repositorys):

| Einstellung | Wo | Wozu |
| --- | --- | --- |
| **Unveränderliche Releases** (*Immutable releases*) | *Settings → General → Releases* | Dateien eines veröffentlichten Releases lassen sich nicht mehr austauschen oder löschen, der Tag lässt sich nicht verschieben. Der Workflow überschreibt zwar nichts – diese Einstellung verhindert es auch von Hand und für jedes Token. |
| **Regelsatz für Tags `v*`** | *Settings → Rules → Rulesets → New tag ruleset*, Ziel `v*` | *Restrict creations*, *Restrict updates* und *Restrict deletions* einschalten; als Ausnahme (*Bypass list*) nur die Rolle *Repository admin*. Damit kann nur die Betreuerin bzw. der Betreuer Release-Tags anlegen – insbesondere kein Workflow-Token. |
| **Regelsatz für `main`** | *Settings → Rules → Rulesets → New branch ruleset*, Ziel: Standard-Branch | *Require a pull request before merging* mit einer Freigabe **und** *Require review from Code Owners* (dazu eine Datei `.github/CODEOWNERS` mit dem eigenen Konto anlegen), *Require status checks to pass* (CI), *Block force pushes*, *Restrict deletions*. Für eigene Pull Requests die Rolle *Repository admin* in die *Bypass list* aufnehmen. |
| **Workflow-Rechte** | *Settings → Actions → General → Workflow permissions* | *Read repository contents and packages permissions* als Vorgabe (die Workflows fordern Schreibrechte nur dort an, wo sie nötig sind). |
| **„Allow GitHub Actions to create and approve pull requests“** | ebenda | Nötig, damit `refresh-locks.yml` seinen Pull Request öffnen kann. **Achtung:** Die Option erlaubt Workflows auch, Pull Requests *freizugeben*. Deshalb genügt für `main` nicht „eine Freigabe“ – es muss die Freigabe durch die Code-Owner verlangt werden (Zeile darüber). |
| **Private Sicherheitsmeldungen** | *Settings → Advanced Security → Private vulnerability reporting* | Der in [SECURITY.md](SECURITY.md) beschriebene Meldeweg. |

Ohne den Regelsatz für `main` hängt die Prüfung „Commit ist Teil von `main`“ allein daran, wer nach `main` schreiben darf; ohne den Tag-Regelsatz könnte jedes Konto mit Schreibrecht ein Release auslösen.

### Abhängigkeiten der Release-Builds (Lock-Dateien)

`requirements.txt` enthält bewusst nur Untergrenzen und gilt für den Start aus dem Quellcode (`install.sh`, `YPlayer.bat`) – dort bleibt yt-dlp jederzeit aktualisierbar. Die fertigen Builds entstehen dagegen aus Lock-Dateien mit exakten Versionen und SHA256-Prüfsummen, die `pip` mit `--require-hashes` installiert:

| Datei | Verwendet für |
| --- | --- |
| `requirements/build.in` | Eingabe: `requirements.txt` plus Build-Werkzeuge (PyInstaller, pytest). |
| `requirements/build-linux-x86_64.txt` | AppImage (`build_appimage.sh`, Linux-Job in `release.yml`). |
| `requirements/build-windows-x64.txt` | Installer und Portable-ZIP (Windows-Job in `release.yml`). |

Es gibt je Plattform eine eigene Datei, weil sich die Paketmengen unterscheiden: `keyring` samt SecretStorage nur unter Linux, `pefile` und `pywin32-ctypes` (für PyInstaller) nur unter Windows. Beide gelten für Python 3.13, mit dem die Builds entstehen.

Aktualisieren (benötigt [uv](https://docs.astral.sh/uv/); beide Dateien lassen sich auf jedem System erzeugen):

```bash
requirements/compile.sh --upgrade    # alles auf den neuesten Stand, z. B. für ein frisches yt-dlp
requirements/compile.sh              # nur an geänderte Eingaben anpassen (z. B. neue Untergrenze)
```

**Karenzzeit:** `compile.sh` berücksichtigt nur Veröffentlichungen, die seit mindestens 7 Tagen auf PyPI liegen (`uv --exclude-newer`). Eine gekaperte Paketversion wird meist innerhalb weniger Tage entdeckt und zurückgezogen; so gelangt sie nicht sofort – samt Prüfsumme – in die Lock-Dateien. Das gilt bewusst auch für yt-dlp. Für einen eiligen, selbst geprüften Sprung (YouTube hat etwas geändert und die Korrektur ist erst einen Tag alt) lässt sich die Frist von Hand verkürzen:

```bash
YPLAYER_LOCK_COOLDOWN="0 days" requirements/compile.sh --upgrade-package yt-dlp
```

Dependabot (`.github/dependabot.yml`) wartet für `requirements.txt`, `requirements-dev.txt` und die Actions ebenfalls 7 Tage; die Lock-Dateien in `requirements/` fasst es nicht an.

**Untergrenzen in `requirements.txt`:** Jede hat einen im Kommentar genannten Grund – entweder nutzt YPlayer eine Funktion erst ab dieser Version, oder ältere Versionen haben eine bekannte Schwachstelle in Code, den YPlayer erreicht. Deshalb stehen dort auch drei indirekte Abhängigkeiten (`brotli`, `urllib3`, `requests`) und `PyQt6-Qt6`: `pip install --upgrade -r requirements.txt` hebt indirekte Pakete in einer vorhandenen Umgebung sonst nicht an.

**Bekannte Schwachstellen prüfen** (mit [pip-audit](https://pypi.org/project/pip-audit/), liest die Lock-Dateien, installiert nichts):

```bash
pip-audit --require-hashes --disable-pip -r requirements/build-linux-x86_64.txt
pip-audit --require-hashes --disable-pip -r requirements/build-windows-x64.txt
```

Nicht erfasst sind dabei die Bibliotheken *innerhalb* der Wheels – Qt und FFmpeg in `PyQt6-Qt6`, OpenSSL in `cryptography`. Für sie gibt es keine Einträge in den Python-Schwachstellendatenbanken; hier hilft nur, `PyQt6-Qt6` aktuell zu halten (das erledigt die wöchentliche Aktualisierung der Lock-Dateien).

**Lizenzen:** Kommt ein Paket neu in die Lock-Dateien, gehört es in [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md) (Tabelle neu erzeugen: `python tools/third_party_notices.py --lock requirements/build-linux-x86_64.txt --table` in einer Umgebung, in die die Lock-Datei installiert ist) – oder, wenn es ein reines Build-Werkzeug ist, in die Liste `BUILD_ONLY` des Skripts. `tests/test_dependencies.py` schlägt sonst fehl.

Damit die gepinnten Versionen nicht veralten, erledigt der Workflow `refresh-locks.yml` die Aktualisierung wöchentlich und öffnet bei Änderungen einen Pull Request (Voraussetzung: siehe [Repository-Einstellungen](#repository-einstellungen)). Er besteht aus zwei getrennten Jobs: Der erste führt die Auflösung aus und hat keine Schreibrechte; der zweite hat Schreibrechte, führt aber keinen fremden Code aus und übernimmt ausschließlich die zwei Lock-Dateien – und nur, wenn sie nichts als exakte Versionen mit SHA256-Prüfsummen enthalten. Die CI installiert beide Lock-Dateien auf Linux und Windows und lässt die Tests damit laufen. Der Pull Request wird trotzdem von einem Menschen geprüft und gemergt: Die Automatik schlägt Versionen nur vor. Vor einem Release lohnt sich ein Blick, ob der letzte dieser Pull Requests gemergt ist – das im Build enthaltene yt-dlp ist so alt wie die Lock-Datei (also mindestens eine Woche).

## Projektstruktur

| Datei | Zweck |
| --- | --- |
| `YPlayer.py` | Die gesamte Anwendung – einzige Quelle des Programmcodes. |
| `YPlayer` | Dünner Linux-Starter (ruft `main()` aus `YPlayer.py` auf). |
| `YPlayer.pyw` | Dünner Windows-Starter ohne Konsolenfenster. |
| `YPlayer.bat` | Windows: richtet `venv` ein und startet YPlayer. |
| `YPlayer-debug.bat` | Windows: startet `YPlayer.bat` im Debug-Modus (Konsole bleibt offen). |
| `run_yplayer.sh` | Linux: sucht die passende Python-Umgebung und startet YPlayer. |
| `install.sh` | Linux: Einrichtung für den aktuellen Benutzer (Venv, Menüeintrag, Icon), `--uninstall` zum Entfernen. |
| `YPlayer.desktop` | Vorlage für den Menüeintrag; `install.sh` trägt die absoluten Pfade ein. |
| `yplayer.svg`, `yplayer.png`, `yplayer.ico` | App-Icon. |
| `build_appimage.sh` | Baut das Linux-AppImage (PyInstaller + appimagetool). |
| `installer.iss` | Inno-Setup-Skript für den Windows-Installer. |
| `requirements.txt`, `requirements-dev.txt` | Laufzeit- bzw. Entwicklungsabhängigkeiten für den Start aus dem Quellcode. |
| `requirements/` | Lock-Dateien der Release-Builds (exakte Versionen mit Prüfsummen) und `compile.sh`, das sie erzeugt. |
| `pyproject.toml` | Konfiguration für ruff, pytest und mypy. |
| `tools/typecheck.py`, `mypy-baseline.txt` | Typprüfung mit mypy und die Liste der bekannten Altbefunde. |
| `THIRD_PARTY_LICENSES.md`, `tools/third_party_notices.py` | Lizenzen der gebündelten Fremdkomponenten und das Skript, das die Paketliste und die Lizenzdateien aus den installierten Paketen erzeugt. |
| `tests/`, `conftest.py` | pytest-Tests und ihre gemeinsame Einrichtung. |
| `docs/` | Bilder für diese README. |
| `LICENSE`, `SECURITY.md`, `CONTRIBUTING.md` | Lizenztext, Meldeweg für Sicherheitslücken, Hinweise zum Mitwirken. |
| `.github/` | CI (`ci.yml`), Release-Builds (`release.yml`), Aktualisierung der Lock-Dateien (`refresh-locks.yml`) und Dependabot-Konfiguration. |

## Rechtliches

YPlayer ist ein unabhängiges, inoffizielles Projekt und steht in keiner Verbindung zu Google, YouTube oder Discord; es wird von diesen Unternehmen weder unterstützt noch geprüft. Die Namen und Marken gehören ihren jeweiligen Inhabern.

YPlayer lädt Audiodaten über yt-dlp herunter und speichert sie lokal zwischen. Das Herunterladen und Zwischenspeichern von Inhalten kann gegen die Nutzungsbedingungen von YouTube verstoßen und je nach Land urheberrechtlich eingeschränkt sein. Die Nutzung erfolgt auf eigene Verantwortung.

## Lizenz

YPlayer steht unter der **GNU General Public License, Version 3 oder später** (GPL-3.0-or-later). Den vollständigen Text enthält die Datei [`LICENSE`](LICENSE).

Copyright © 2026 LunaByteGirl

Hintergrund: YPlayer verwendet PyQt6, das selbst unter der GPL v3 steht; die fertigen Builds enthalten außerdem Qt (LGPL v3), FFmpeg-Bibliotheken (LGPL v2.1 oder später) und weitere Python-Pakete. Welche das sind und unter welchen Lizenzen sie stehen, führt [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md) auf. Wer YPlayer weitergibt oder verändert weitergibt, muss den Quellcode unter derselben Lizenz zugänglich machen.
