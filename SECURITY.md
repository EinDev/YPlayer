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
| Google-Sitzung: Schlüsselbund-Eintrag „YPlayer“ (Linux), `google_session.bin` (Windows, DPAPI) oder als Rückfallebene `google_session.json` (Klartext) | YouTube-/Google-Cookies aus Firefox samt daraus abgeleitetem Authorization-Header | **hoch – Zugangsdaten zum Google-Konto** |
| `google_account.json` | Name, Handle und Profilbild-Adresse des Google-Kontos | personenbezogen |
| `discord_session.json` | öffentliche Discord-Profildaten (ID, Name, Avatar) – kein Passwort, kein Token | personenbezogen |
| `favorites.json`, `history.json` | Favoriten und Hörverlauf (letzte 100 Titel) | personenbezogen |
| `settings.json` | Schalter für Rich Presence und Auto-Login, optional Cache-Größe | gering |
| Cache `audio`, `thumbs` | heruntergeladene Audiodateien, Cover, Profilbilder | gering |

Speicherorte:

- Linux: Daten in `~/.local/share/yplayer`, Cache in `~/.cache/yplayer`
- Windows: Daten in `%APPDATA%\YPlayer`, Cache in `%LOCALAPPDATA%\YPlayer\cache`

Unter Linux sind das Datenverzeichnis (`0700`) und die Sitzungs- und Kontodateien (`0600`) nur für den eigenen Benutzer lesbar. Die Google-Sitzung wird zusätzlich im Schlüsselbund (Linux) bzw. per DPAPI (Windows) abgelegt, wenn das möglich ist; die übrigen Dateien werden nicht verschlüsselt.

## Vertrauensgrenzen

- **Google-Anmeldung:** YPlayer liest die YouTube-Cookies aus dem lokalen Firefox-Profil (über `yt-dlp`). Es wird kein Passwort abgefragt. Die Cookies werden ausschließlich an YouTube-/Google-Server gesendet.
- **Discord:** Kommunikation nur mit dem lokal laufenden Discord-Client über dessen IPC-Socket (Linux) bzw. Named Pipe (Windows). Übermittelt werden Titel, Interpret, Cover-Adresse, Laufzeit und YouTube-Link des laufenden Titels. Das Profilbild wird von `cdn.discordapp.com` geladen.
- **Netzwerk:** Suche und Audio-Download über `yt-dlp`, Kontodaten über `ytmusicapi`, Cover und Profilbilder per HTTPS. Bilder werden nur von YouTube-/Google-Hosts geladen (Weiterleitungen werden geprüft), auf 5 MB begrenzt und vor dem Anzeigen validiert; Audio-Downloads sind auf 4 Stunden bzw. 500 MB je Titel begrenzt.
- **Sitzungsablage:** Schlüsselbund bzw. DPAPI schützen die ruhenden Cookies (andere Benutzer, Backups, kopierte Dateien), nicht aber vor Programmen, die unter demselben Benutzerkonto laufen. Einzelheiten im README, Abschnitt „Schutz der Google-Sitzung“.
- **Abhängigkeiten:** PyQt6, yt-dlp, ytmusicapi und (nur Linux, optional) keyring werden von PyPI installiert; die fertigen Builds bündeln die zum Build-Zeitpunkt aktuellen Versionen und sind nicht signiert.

Sicherheitslücken in diesen Abhängigkeiten bitte direkt bei den jeweiligen Projekten melden.
