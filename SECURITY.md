# Sicherheit

## Sicherheitslücke melden

Bitte melde Sicherheitslücken **nicht** über öffentliche Issues, sondern vertraulich über die private Meldefunktion von GitHub:

1. Im Repository den Reiter **Security** öffnen.
2. **Report a vulnerability** wählen – oder direkt: <https://github.com/LunaByteGirl/YPlayer/security/advisories/new>

Hilfreich sind:

- betroffene Version bzw. Commit und Betriebssystem,
- eine Beschreibung mit Schritten zum Nachstellen,
- eine Einschätzung der Auswirkungen.

Bitte hänge **niemals** den Inhalt von `google_session.json` oder anderen Dateien aus dem Datenverzeichnis an – auch nicht in privaten Meldungen.

YPlayer ist ein Hobbyprojekt ohne zugesicherte Reaktionszeiten. Meldungen werden nach bestem Bemühen bearbeitet. Unterstützt wird jeweils nur die neueste Version (aktueller `main`-Stand bzw. letztes Release).

Sollte die private Meldefunktion im Repository nicht verfügbar sein, eröffne bitte ein Issue **ohne technische Details** und bitte dort um einen vertraulichen Kontaktweg.

## Welche Daten YPlayer verarbeitet

YPlayer hat keinen eigenen Server; alle Daten liegen lokal und unverschlüsselt als JSON-Dateien im Benutzerprofil.

| Datei / Ordner | Inhalt | Schutzbedarf |
| --- | --- | --- |
| `google_session.json` | YouTube-/Google-Cookies aus Firefox samt daraus abgeleitetem Authorization-Header | **hoch – Zugangsdaten zum Google-Konto** |
| `google_account.json` | Name, Handle und Profilbild-Adresse des Google-Kontos | personenbezogen |
| `discord_session.json` | öffentliche Discord-Profildaten (ID, Name, Avatar) – kein Passwort, kein Token | personenbezogen |
| `favorites.json`, `history.json` | Favoriten und Hörverlauf (letzte 100 Titel) | personenbezogen |
| `settings.json` | Schalter für Rich Presence und Auto-Login | gering |
| Cache `audio`, `thumbs` | heruntergeladene Audiodateien, Cover, Profilbilder | gering |

Speicherorte:

- Linux: Daten in `~/.local/share/yplayer`, Cache in `~/.cache/yplayer`
- Windows: Daten in `%APPDATA%\YPlayer`, Cache in `%LOCALAPPDATA%\YPlayer\cache`

Die Dateien werden mit den Standardrechten des Systems angelegt und nicht gesondert geschützt. Auf gemeinsam genutzten Linux-Rechnern empfiehlt sich `chmod 700 ~/.local/share/yplayer`.

## Vertrauensgrenzen

- **Google-Anmeldung:** YPlayer liest die YouTube-Cookies aus dem lokalen Firefox-Profil (über `yt-dlp`). Es wird kein Passwort abgefragt. Die Cookies werden ausschließlich an YouTube-/Google-Server gesendet.
- **Discord:** Kommunikation nur mit dem lokal laufenden Discord-Client über dessen IPC-Socket (Linux) bzw. Named Pipe (Windows). Übermittelt werden Titel, Interpret, Cover-Adresse, Laufzeit und YouTube-Link des laufenden Titels. Das Profilbild wird von `cdn.discordapp.com` geladen.
- **Netzwerk:** Suche und Audio-Download über `yt-dlp`, Kontodaten über `ytmusicapi`, Cover und Profilbilder per HTTPS.
- **Abhängigkeiten:** PyQt6, yt-dlp, ytmusicapi und pypresence werden von PyPI installiert; die fertigen Builds bündeln die zum Build-Zeitpunkt aktuellen Versionen und sind nicht signiert.

Sicherheitslücken in diesen Abhängigkeiten bitte direkt bei den jeweiligen Projekten melden.
