# Sicherheit

## Sicherheitslücke melden

Bitte melde Sicherheitslücken **nicht** über öffentliche Issues, sondern vertraulich über die private Meldefunktion von GitHub:

1. Im Repository den Reiter **Security** öffnen.
2. **Report a vulnerability** wählen – oder direkt: <https://github.com/LunaByteGirl/YPlayer/security/advisories/new>

Hilfreich sind:

- betroffene Version bzw. Commit und Betriebssystem,
- eine Beschreibung mit Schritten zum Nachstellen,
- eine Einschätzung der Auswirkungen.

Bitte hänge **niemals** den Inhalt von `google_session.json`, `google_session.bin`, `google_account.json`, `discord_session.json` oder anderen Daten-Dateien aus dem Datenverzeichnis an – auch nicht in privaten Meldungen.

Die einzige Ausnahme ist das Diagnoseprotokoll `yplayer.log` (samt `yplayer.log.1` … `.3`): Es ist so gebaut, dass es keine Cookies, Tokens, Titel oder Kontonamen enthält, und darf nach kurzem Durchsehen weitergegeben werden. Die automatische Schwärzung arbeitet mit Mustern und kann Lücken haben – bitte vorher überfliegen. Wer im Protokoll doch ein Geheimnis findet (z. B. einen Cookie-Wert), meldet das bitte als Sicherheitslücke auf dem oben beschriebenen Weg und fügt die betreffende Zeile **nicht** unverändert ein.

YPlayer ist ein Hobbyprojekt ohne zugesicherte Reaktionszeiten. Meldungen werden nach bestem Bemühen bearbeitet. Unterstützt wird jeweils nur die neueste Version (aktueller `main`-Stand bzw. letztes Release).

Sollte die private Meldefunktion im Repository nicht verfügbar sein, eröffne bitte ein Issue **ohne technische Details** und bitte dort um einen vertraulichen Kontaktweg.

## Welche Daten YPlayer verarbeitet

YPlayer hat keinen eigenen Server; alle Daten liegen lokal im Benutzerprofil – bis auf die Google-Sitzung unverschlüsselt als JSON-Dateien.

| Datei / Ordner | Inhalt | Schutzbedarf |
| --- | --- | --- |
| Google-Sitzung: Schlüsselbund-Eintrag „YPlayer“ (Linux), `google_session.bin` (Windows, DPAPI) oder als Rückfallebene `google_session.json` (Klartext) | YouTube-Cookies (nur Domain `youtube.com`) aus dem Browser samt daraus abgeleitetem Authorization-Header | **hoch – Zugangsdaten zum Google-Konto** |
| `google_account.json` | Name, Handle und Profilbild-Adresse des Google-Kontos | personenbezogen |
| `discord_session.json` | öffentliche Discord-Profildaten (ID, Name, Avatar) – kein Passwort, kein Token | personenbezogen |
| `favorites.json`, `history.json` | Favoriten (höchstens 2000) und Hörverlauf (letzte 100 Titel) | personenbezogen |
| `settings.json` | Schalter für Rich Presence und Auto-Login, Browserwahl der Google-Anmeldung (Kennung, optional Profilname/-pfad), optional Cache-Größe | gering |
| Cache `audio`, `thumbs` | heruntergeladene Audiodateien, Cover, Profilbilder – die Dateinamen enthalten Video-IDs (also den Hörverlauf) bzw. Konto-Kennungen | personenbezogen |

Speicherorte:

- Linux: Daten in `~/.local/share/yplayer`, Cache in `~/.cache/yplayer`
- Windows: Daten in `%APPDATA%\YPlayer`, Cache in `%LOCALAPPDATA%\YPlayer\cache`

Unter Linux sind das Datenverzeichnis und die Cache-Ordner (`0700`) sowie die Sitzungs- und Kontodateien (`0600`) nur für den eigenen Benutzer lesbar; Ordner aus älteren Versionen werden beim Start nachgezogen. Dateien, die YPlayer oder yt-dlp in den Cache schreiben, erhalten `0600`. Die Google-Sitzung wird zusätzlich im Schlüsselbund (Linux) bzw. per DPAPI (Windows) abgelegt, wenn das möglich ist; die übrigen Dateien werden nicht verschlüsselt.

## Vertrauensgrenzen

- **Google-Anmeldung:** YPlayer liest die Cookies über `yt-dlp` aus dem lokalen Browserprofil – je nach Einstellung `google_browser` aus Firefox, LibreWolf oder einem Chromium-Browser (Chrome, Chromium, Edge, Brave, Vivaldi, Opera, Whale); in der Voreinstellung `auto` werden diese Profile der Reihe nach gelesen, bis eines eine YouTube-Anmeldung enthält. yt-dlp liest dabei jeweils die gesamte Cookie-Datenbank des Profils (als temporäre Kopie, die es danach löscht) und entschlüsselt Chromium-Cookies mit dem Schlüssel des Browsers aus dem Schlüsselbund/KWallet (Linux) bzw. per DPAPI (Windows). YPlayer behält davon ausschließlich nicht abgelaufene Cookies der Domain `youtube.com` und verwirft den Rest sofort; Cookie-Werte werden weder protokolliert noch angezeigt. Es wird kein Passwort abgefragt. Die Cookies werden ausschließlich an YouTube-/Google-Server gesendet. Schutzmechanismen des Browsers (gesperrte Datenbank, App-Bound Encryption unter Windows) umgeht YPlayer nicht – die Anmeldung schlägt dann mit einem Hinweis fehl. `google_browser_profile` in `settings.json` kann einen beliebigen Ordner als Profil benennen; wer diese Datei ändern kann, hat aber ohnehin die Rechte des Benutzers.
- **Discord:** Kommunikation nur mit dem lokal laufenden Discord-Client über dessen IPC-Socket (Linux) bzw. Named Pipe (Windows). Übermittelt werden Titel, Interpret, Cover-Adresse, Laufzeit und YouTube-Link des laufenden Titels. Das Profilbild wird von `cdn.discordapp.com` geladen. Meldet der Client beim Verbinden ein anderes Konto als das in YPlayer angemeldete, wird die gespeicherte Identität nicht ersetzt: Rich Presence hält an (Anzeige „ANDERES KONTO“), bis man sich in YPlayer ausdrücklich neu anmeldet.
- **Netzwerk:** Suche und Audio-Download über `yt-dlp`, Kontodaten über `ytmusicapi`, Cover und Profilbilder per HTTPS. Bilder werden nur von YouTube-/Google-Hosts geladen (Weiterleitungen werden geprüft), auf 5 MB begrenzt und vor dem Anzeigen validiert; der Thumbnail-Cache (200 MB) wird bereinigt, sobald er die Grenze überschreitet, und je 10 Minuten werden höchstens 200 MB, je Programmlauf höchstens 1 GB an Vorschaubildern geladen; Audio-Downloads sind auf 4 Stunden bzw. 500 MB je Titel begrenzt.
- **yt-dlp ohne Plugins und ohne Konfigurationsdateien:** YPlayer benutzt yt-dlp als Bibliothek im eigenen Prozess – demselben, der die Google-Sitzung hält. Die Plugin-Schnittstelle von yt-dlp (Python-Dateien unter `~/.config/yt-dlp/plugins/`, `~/.yt-dlp/plugins/`, `/etc/yt-dlp/plugins/` oder in einem Ordner `yt_dlp_plugins` im Python-Pfad) ist deshalb **absichtlich abgeschaltet** (`YTDLP_NO_PLUGINS=1`, gesetzt vor dem Import): Plugins, die für das Kommandozeilenprogramm `yt-dlp` installiert wurden, laufen in YPlayer nicht. Auch dessen Konfigurationsdateien (`yt-dlp.conf`, `~/.config/yt-dlp/config`) werden nicht gelesen – die eingebettete Schnittstelle wertet sie nicht aus, YPlayer übergibt alle Optionen selbst. Erlaubt sind außerdem nur die Extraktoren für YouTube-Videos und die YouTube-Suche (`allowed_extractors`); Sucheingaben erreichen yt-dlp ausschließlich als `ytsearchN:<Text>` oder als neu aufgebaute Adresse `https://www.youtube.com/watch?v=<ID>`. Die Variable `YTDLP_NO_PLUGINS` erben auch Programme, die YPlayer startet (z. B. Discord); das ist ohne Wirkung.
- **Metadaten:** Titel, Interpreten, Laufzeiten und Bildadressen stammen von YouTube bzw. aus den JSON-Dateien im Datenverzeichnis und gelten als nicht vertrauenswürdig. Jeder Titel läuft – egal ob aus der Suche, der Bibliothek oder einer Datei – durch dieselbe Prüfung (`normalize_track`): nur gültige Video-IDs, begrenzte Textlängen (300 Zeichen), keine Steuerzeichen, Zeilenumbrüche oder Bidi-Überschreibungen, Laufzeiten nur als endliche, begrenzte Zahl. JSON-Dateien über 8 MB werden nicht geladen, sondern wie beschädigte Dateien nach `<name>.corrupt` verschoben.
- **Abgelehnte Google-Sitzung:** Ob Google die Sitzung nicht mehr annimmt, entscheidet YPlayer am Typ der Ausnahme und am HTTP-Status (401) – nie an Wörtern wie „sign in“ im Fehlertext, denn Fehlertexte können Fremddaten enthalten (z. B. einen Playlist-Titel). Ein einzelnes 401 meldet nur im laufenden Programm ab und bittet um eine neue Anmeldung; die gespeicherte Sitzung wird erst gelöscht, wenn eine eigene Gegenprobe ebenfalls ein 401 ergibt (oder beim ausdrücklichen Abmelden).
- **Sitzungsablage:** Schlüsselbund bzw. DPAPI schützen die ruhenden Cookies (andere Benutzer, Backups, kopierte Dateien), nicht aber vor Programmen, die unter demselben Benutzerkonto laufen. Einzelheiten im README, Abschnitt „Schutz der Google-Sitzung“.
- **Venv im Datenverzeichnis:** Beim Start aus dem Quellcode wechselt `YPlayer.py` in die von `install.sh` angelegte Python-Umgebung `~/.local/share/yplayer/venv`. Deren Inhalt ist damit ausführbarer Code – wer das Datenverzeichnis aus einer Sicherung zurückspielt oder von einem anderen Rechner kopiert, spielt auch Code zurück. Vor dem Wechsel prüft YPlayer deshalb, dass der Ordner, der ihn enthaltende Ordner, `bin/`, der Interpreter, `pyvenv.cfg` und `site-packages` dem eigenen Benutzer (oder root) gehören und für andere nicht beschreibbar sind (für die Gruppe nur, wenn es die eigene Hauptgruppe ist) und dass die Markierung `.yplayer-venv` von `install.sh`, sofern vorhanden, eine eigene reguläre Datei ist; andernfalls läuft YPlayer mit dem aufrufenden Interpreter weiter und nennt den Grund. Eine fehlende Markierung (Installation aus der Zeit davor) wird geduldet. Die Prüfung schützt vor anderen Benutzern und falsch zurückgespielten Rechten, **nicht** vor Programmen unter dem eigenen Konto – die können das Venv ebenso ändern wie `YPlayer.py` selbst. Im Zweifel das Venv löschen und `./install.sh` neu ausführen. Der Starter `run_yplayer.sh` ruft den Venv-Interpreter direkt auf und nimmt diese Prüfung nicht vor.
- **Abhängigkeiten:** PyQt6, yt-dlp, ytmusicapi und (nur Linux, optional) keyring werden von PyPI installiert. Beim Start aus dem Quellcode (`install.sh`, `YPlayer.bat`) sind das die jeweils aktuellen Versionen. Die fertigen Builds bündeln dagegen genau die Versionen aus den Lock-Dateien in `requirements/` (exakte Versionen mit SHA256-Prüfsummen, `pip --require-hashes`); neue Versionen werden erst übernommen, wenn sie mindestens 7 Tage auf PyPI liegen, und nur über einen geprüften Pull Request. Die Builds enthalten außerdem Bibliotheken, die in diesen Paketen stecken (Qt und FFmpeg in `PyQt6-Qt6`, OpenSSL in `cryptography`); welche Komponenten gebündelt sind, steht in [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).
- **Releases:** Die fertigen Builds entstehen ausschließlich in GitHub Actions (`.github/workflows/release.yml`) aus einem Commit, der Teil von `main` ist, und nur beim Hochladen eines Versions-Tags. Ein veröffentlichtes Release wird vom Workflow nie überschrieben. Jedem Release liegen `SHA256SUMS.txt` und die Paketlisten des Builds (`pip-freeze-*.txt`) bei; alle Dateien tragen einen Herkunftsnachweis (`gh attestation verify <Datei> --repo LunaByteGirl/YPlayer`). Die Builds sind **nicht** mit einem Code-Signing-Zertifikat signiert. Welche Repository-Einstellungen diese Kette zusätzlich absichern (unveränderliche Releases, Regeln für Tags und `main`), steht in der README unter „Repository-Einstellungen“.

Sicherheitslücken in diesen Abhängigkeiten bitte direkt bei den jeweiligen Projekten melden.
