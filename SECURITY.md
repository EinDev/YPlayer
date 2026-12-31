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

Die einzige Ausnahme ist das Diagnoseprotokoll `yplayer.log` (samt `yplayer.log.1` … `.3`): YPlayer schreibt Cookies, Tokens, Titel und Kontonamen nicht hinein und schwärzt sie nach bestem Bemühen, wo sie in fremden Fehlertexten auftauchen; nach kurzem Durchsehen darf es weitergegeben werden. Die automatische Schwärzung arbeitet mit Mustern und ist keine Garantie: Freier Text ohne erkennbare Form (ein Name mitten im Satz, ein kurzes Token ohne Schlüsselnamen) bleibt stehen – bitte vorher überfliegen. Dasselbe gilt für die Ausgabe von `YPlayer-debug.bat` bzw. `--debug` im Terminal. Wer im Protokoll doch ein Geheimnis findet (z. B. einen Cookie-Wert), meldet das bitte als Sicherheitslücke auf dem oben beschriebenen Weg und fügt die betreffende Zeile **nicht** unverändert ein.

YPlayer ist ein Hobbyprojekt ohne zugesicherte Reaktionszeiten. Meldungen werden nach bestem Bemühen bearbeitet. Unterstützt wird jeweils nur die neueste Version (aktueller `main`-Stand bzw. letztes Release).

Sollte die private Meldefunktion im Repository nicht verfügbar sein, eröffne bitte ein Issue **ohne technische Details** und bitte dort um einen vertraulichen Kontaktweg.

## Welche Daten YPlayer verarbeitet

YPlayer hat keinen eigenen Server; alle Daten liegen lokal im Benutzerprofil – bis auf die Google-Sitzung unverschlüsselt als JSON-Dateien.

| Datei / Ordner | Inhalt | Schutzbedarf |
| --- | --- | --- |
| Google-Sitzung: Schlüsselbund-Eintrag „YPlayer“ (Linux), `google_session.bin` (Windows, DPAPI) oder als Rückfallebene `google_session.json` (Klartext) | YouTube-Cookies (nur Domain `youtube.com`) aus dem Browser samt daraus abgeleitetem Authorization-Header | **hoch – Zugangsdaten zum Google-Konto** |
| `google_account.json` | Name, Handle und Profilbild-Adresse des Google-Kontos | personenbezogen |
| `discord_session.json` | öffentliche Discord-Profildaten (ID, Name, Avatar) – kein Passwort, kein Token | personenbezogen |
| `favorites.json`, `history.json` | Favoriten und Hörverlauf (letzte 100 Titel) | personenbezogen |
| `settings.json` | Schalter für Rich Presence und Auto-Login, Browserwahl der Google-Anmeldung (Kennung, optional Profilname/-pfad), optional Cache-Größe | gering |
| Cache `audio`, `thumbs` | heruntergeladene Audiodateien, Cover, Profilbilder | gering |

Speicherorte:

- Linux: Daten in `~/.local/share/yplayer`, Cache in `~/.cache/yplayer`
- Windows: Daten in `%APPDATA%\YPlayer`, Cache in `%LOCALAPPDATA%\YPlayer\cache`

Unter Linux sind das Datenverzeichnis (`0700`) und die Sitzungs- und Kontodateien (`0600`) nur für den eigenen Benutzer lesbar. Die Google-Sitzung wird zusätzlich im Schlüsselbund (Linux) bzw. per DPAPI (Windows) abgelegt, wenn das möglich ist; die übrigen Dateien werden nicht verschlüsselt.

## Vertrauensgrenzen

- **Google-Anmeldung:** YPlayer liest die Cookies über `yt-dlp` aus dem lokalen Browserprofil – je nach Einstellung `google_browser` aus Firefox, LibreWolf oder einem Chromium-Browser (Chrome, Chromium, Edge, Brave, Vivaldi, Opera, Whale); in der Voreinstellung `auto` werden diese Profile der Reihe nach gelesen, bis eines eine YouTube-Anmeldung enthält. yt-dlp liest dabei jeweils die gesamte Cookie-Datenbank des Profils als Kopie. Diese Kopie liegt nicht im allgemeinen Temp-Verzeichnis, sondern in `browser-tmp/` unter dem nur für den Benutzer lesbaren Datenverzeichnis; sie wird nach dem Lesen, beim Zeitlimit (hängender Schlüsselbund) und beim Beenden gelöscht, Reste eines abgestürzten Laufs entfernt der nächste Start. yt-dlp und entschlüsselt Chromium-Cookies mit dem Schlüssel des Browsers aus dem Schlüsselbund/KWallet (Linux) bzw. per DPAPI (Windows). YPlayer behält davon ausschließlich nicht abgelaufene Cookies, die ein Browser an `https://music.youtube.com/` senden würde (Domain bzw. genau dieser Host, Pfad `/`, keine partitionierten Cookies, bei Firefox nur außerhalb von Containern bzw. aus dem in `google_browser_container` benannten), mit zulässigen Zeichen in Name und Wert, und verwirft den Rest sofort; Cookie-Werte werden weder protokolliert noch angezeigt. Es wird kein Passwort abgefragt. Die Cookies werden ausschließlich an YouTube-/Google-Server gesendet. Schutzmechanismen des Browsers (gesperrte Datenbank, App-Bound Encryption unter Windows) umgeht YPlayer nicht – die Anmeldung schlägt dann mit einem Hinweis fehl. `google_browser_profile` in `settings.json` kann einen Ordner als Profil benennen; angenommen wird nur ein vorhandener Ordner, der die Cookie-Datenbank direkt enthält oder unter dem üblichen Profilordner des Browsers liegt, keine Netzwerkpfade. (Wer diese Datei ändern kann, hat ohnehin die Rechte des Benutzers; die Prüfung verhindert vor allem, dass ein zu weit gefasster Pfad die ganze Platte durchsuchen lässt.) Wartet ein Leseversuch nach dem Zeitlimit noch auf den Schlüsselbund, wird für denselben Schlüsselbund kein weiterer gestartet.
- **Discord:** Kommunikation nur mit dem lokal laufenden Discord-Client über dessen IPC-Socket (Linux) bzw. Named Pipe (Windows). Übermittelt werden Titel, Interpret, Cover-Adresse, Laufzeit und YouTube-Link des laufenden Titels. Das Profilbild wird von `cdn.discordapp.com` geladen.
- **Netzwerk:** Suche und Audio-Download über `yt-dlp`, Kontodaten über `ytmusicapi`, Cover und Profilbilder per HTTPS. Bilder werden nur von YouTube-/Google-Hosts geladen (Weiterleitungen werden geprüft), auf 5 MB begrenzt und vor dem Anzeigen validiert; Audio-Downloads sind auf 4 Stunden bzw. 500 MB je Titel begrenzt.
- **Sitzungsablage:** Schlüsselbund bzw. DPAPI schützen die ruhenden Cookies (andere Benutzer, Backups, kopierte Dateien), nicht aber vor Programmen, die unter demselben Benutzerkonto laufen. Einzelheiten im README, Abschnitt „Schutz der Google-Sitzung“.
- **Abhängigkeiten:** PyQt6, yt-dlp, ytmusicapi und (nur Linux, optional) keyring werden von PyPI installiert. Beim Start aus dem Quellcode (`install.sh`, `YPlayer.bat`) sind das die jeweils aktuellen Versionen. Die fertigen Builds bündeln dagegen genau die Versionen aus den Lock-Dateien in `requirements/` (exakte Versionen mit SHA256-Prüfsummen, `pip --require-hashes`); neue Versionen werden erst übernommen, wenn sie mindestens 7 Tage auf PyPI liegen, und nur über einen geprüften Pull Request. Die Builds enthalten außerdem Bibliotheken, die in diesen Paketen stecken (Qt und FFmpeg in `PyQt6-Qt6`, OpenSSL in `cryptography`); welche Komponenten gebündelt sind, steht in [`THIRD_PARTY_LICENSES.md`](THIRD_PARTY_LICENSES.md).
- **Releases:** Die fertigen Builds entstehen ausschließlich in GitHub Actions (`.github/workflows/release.yml`) aus einem Commit, der Teil von `main` ist, und nur beim Hochladen eines Versions-Tags. Ein veröffentlichtes Release wird vom Workflow nie überschrieben. Jedem Release liegen `SHA256SUMS.txt` und die Paketlisten des Builds (`pip-freeze-*.txt`) bei; alle Dateien tragen einen Herkunftsnachweis (`gh attestation verify <Datei> --repo LunaByteGirl/YPlayer`). Die Builds sind **nicht** mit einem Code-Signing-Zertifikat signiert. Welche Repository-Einstellungen diese Kette zusätzlich absichern (unveränderliche Releases, Regeln für Tags und `main`), steht in der README unter „Repository-Einstellungen“.

Sicherheitslücken in diesen Abhängigkeiten bitte direkt bei den jeweiligen Projekten melden.
