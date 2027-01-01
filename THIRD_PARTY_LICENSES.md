# Drittanbieter-Komponenten und ihre Lizenzen

YPlayer selbst steht unter der GPL-3.0-or-later ([`LICENSE`](LICENSE)). Die fertigen Builds (Windows-Installer, Portable-ZIP, Linux-AppImage) enthalten zusätzlich die unten aufgeführten Komponenten anderer Projekte. Wer YPlayer aus dem Quellcode startet, bekommt dieselben Python-Pakete von PyPI installiert.

Diese Datei ist eine technische Übersicht, **keine Rechtsberatung**. Maßgeblich sind die Lizenztexte der jeweiligen Projekte.

**Wo die Lizenztexte liegen:** Jeder Build enthält `LICENSE`, diese Datei und die Lizenzdateien genau der gebündelten Paketversionen (je Paket ein Ordner `<paket>-<version>`, dazu die Lizenz des Python-Interpreters). Im AppImage liegen sie unter `usr/share/licenses/yplayer/`, die Pakete darin unter `third-party/` (ansehen mit `./YPlayer-x86_64.AppImage --appimage-extract`). Windows-Installer und Portable-ZIP enthalten `LICENSE`, `THIRD_PARTY_LICENSES.md` und `licenses\<paket>-<version>\` im Programmordner; der Installer legt die GPL zusätzlich als `LICENSE.txt` ab und zeigt sie bei der Installation an. Fehlt beim Bauen eine Lizenzdatei, bricht der Build ab. Die exakten Versionen eines Releases stehen in `pip-freeze-linux.txt` bzw. `pip-freeze-windows.txt` auf der Release-Seite.

## Python-Pakete

Erzeugt aus den Metadaten der installierten Pakete (nicht von Hand gepflegt):

```bash
python tools/third_party_notices.py --lock requirements/build-linux-x86_64.txt --table
```

Die Windows-Builds enthalten dieselben Pakete ohne `keyring` und dessen Abhängigkeiten (`SecretStorage`, `jeepney`, `cryptography`, `cffi`, `pycparser`, `jaraco.*`, `more-itertools`). Reine Build- und Testwerkzeuge aus den Lock-Dateien (PyInstaller, pytest, setuptools und deren Abhängigkeiten) werden nicht mit ausgeliefert und fehlen deshalb hier.

| Paket | Lizenz (laut Paket-Metadaten) | Projekt |
| --- | --- | --- |
| brotli | MIT | https://github.com/google/brotli |
| certifi | MPL-2.0 | https://github.com/certifi/python-certifi |
| cffi | MIT-0 | https://github.com/python-cffi/cffi |
| charset-normalizer | MIT | https://github.com/jawah/charset_normalizer/blob/master/CHANGELOG.md |
| cryptography | Apache-2.0 OR BSD-3-Clause | https://github.com/pyca/cryptography/ |
| idna | BSD-3-Clause | https://github.com/kjd/idna |
| jaraco.classes | MIT License | https://github.com/jaraco/jaraco.classes |
| jaraco.context | MIT | https://github.com/jaraco/jaraco.context |
| jaraco.functools | MIT | https://github.com/jaraco/jaraco.functools |
| jeepney | MIT | https://gitlab.com/takluyver/jeepney |
| keyring | MIT | https://github.com/jaraco/keyring |
| more-itertools | MIT | https://github.com/more-itertools/more-itertools |
| mutagen | GPL-2.0-or-later | https://github.com/quodlibet/mutagen |
| pycparser | BSD-3-Clause | https://github.com/eliben/pycparser |
| pycryptodomex | BSD, Public Domain | https://github.com/Legrandin/pycryptodome/ |
| PyQt6 | GPL-3.0-only | https://www.riverbankcomputing.com/software/pyqt/ |
| PyQt6-Qt6 | LGPL v3 | https://www.riverbankcomputing.com/software/pyqt/ |
| PyQt6_sip | BSD-2-Clause | https://github.com/Python-SIP/sip |
| requests | Apache-2.0 | https://github.com/psf/requests |
| SecretStorage | BSD-3-Clause | https://github.com/mitya57/secretstorage |
| urllib3 | MIT | https://github.com/urllib3/urllib3/blob/main/CHANGES.rst |
| websockets | BSD-3-Clause | https://github.com/python-websockets/websockets |
| yt-dlp | Unlicense | https://github.com/yt-dlp/yt-dlp |
| yt-dlp-ejs | Unlicense AND MIT AND ISC | https://github.com/yt-dlp/ejs |
| ytmusicapi | MIT | https://github.com/sigma67/ytmusicapi |

Anmerkungen:

- **PyQt6** steht unter der GPL v3 (alternativ kommerziell). Das ist der Grund, warum YPlayer als Ganzes nur unter der GPL weitergegeben werden kann.
- **yt-dlp-ejs** enthält in `yt/solver/lib.min.js` die JavaScript-Bibliotheken [meriyah](https://github.com/meriyah/meriyah) (ISC) und [astring](https://github.com/davidbonnet/astring) (MIT) in minifizierter Form; daher der Lizenzausdruck `Unlicense AND MIT AND ISC`. Das Paket selbst bringt nur den Text der Unlicense mit.
- **requests** (Apache-2.0) bringt neben `LICENSE` eine `NOTICE`-Datei mit; sie wird mit ausgeliefert.
- **certifi** (MPL-2.0) ist die Zertifikatsliste von Mozilla; sie wird unverändert weitergegeben.
- **mutagen** (GPL-2.0-or-later) wird in der Fassung „Version 3“ zusammen mit YPlayer weitergegeben.

## Weitere gebündelte Komponenten (kein eigenes Python-Paket)

| Komponente | Woher | Lizenz |
| --- | --- | --- |
| Python-Interpreter und Standardbibliothek | CPython 3.13 des Build-Systems | PSF-2.0 |
| PyInstaller-Bootloader (Startprogramm `YPlayer` / `YPlayer.exe`) | PyInstaller | GPL-2.0-or-later mit Bootloader-Ausnahme (keine Auflagen für das gepackte Programm) |
| Qt 6 (Core, Gui, Widgets, Svg, Multimedia, Network, DBus, OpenGL, Qml/Quick als Abhängigkeit des Multimedia-Plugins, XCB- und Wayland-Anbindung, Bildformat-Plugins) | Wheel `PyQt6-Qt6` | LGPL-3.0 (Open-Source-Ausgabe von Qt; die genannten Module sind LGPL-, keine reinen GPL-Module) |
| Von Qt mitgebrachter Fremdcode (u. a. zlib, libpng, libjpeg-turbo, libwebp, libtiff, FreeType, HarfBuzz, PCRE2, ICU) | in den Qt-Bibliotheken von `PyQt6-Qt6` | jeweils freizügige Lizenzen; vollständige Liste: <https://doc.qt.io/qt-6/licenses-used-in-qt.html> |
| FFmpeg (`libavcodec`, `libavformat`, `libavutil`, `libswresample`, `libswscale`) | Wheel `PyQt6-Qt6`, Backend von Qt Multimedia | LGPL-2.1-or-later |
| OpenSSL (statisch in `cryptography` eingebunden, nur Linux) | Wheel `cryptography` | Apache-2.0 |
| Brotli (C-Bibliothek im Paket `brotli`) | Wheel `brotli` | MIT |
| Systembibliotheken des Build-Rechners (nur AppImage; u. a. X11/xcb, GLib, GTK 3, D-Bus, PulseAudio, fontconfig), die PyInstaller als Abhängigkeiten der Qt-Plugins einsammelt | Ubuntu 22.04 (Build-Runner) | überwiegend LGPL-2.1-or-later bzw. MIT/X11; siehe `/usr/share/doc/<paket>/copyright` der jeweiligen Ubuntu-Pakete |
| AppImage-Laufzeit (nur AppImage) | <https://github.com/AppImage/type2-runtime> | MIT |
| Microsoft-Visual-C++-Laufzeit (nur Windows; `msvcp140*.dll`, `vcruntime140*.dll`) | Wheel `PyQt6-Qt6` bzw. Python | Microsoft-Laufzeitbibliotheken, weiterverteilbar; Systembibliothek im Sinne der GPL |

Zu **FFmpeg**: Geprüft am Wheel `PyQt6-Qt6` 6.12.1 (Linux x86_64 und Windows x64). Die Bibliotheken melden „LGPL version 2.1 or later“ und wurden ohne `--enable-gpl` und ohne `--enable-nonfree` gebaut (Konfiguration unter Linux: `--disable-programs --disable-doc --disable-debug --enable-network --disable-lzma --enable-pic --disable-vulkan --disable-v4l2-m2m --disable-decoder=truemotion1 --disable-avdevice --disable-avfilter --enable-shared --disable-static --enable-openssl`). Die Bibliotheken sind dynamisch eingebunden und lassen sich im Programmordner austauschen.

## Verträglichkeit mit der GPL-3.0-or-later

Alle aufgeführten Lizenzen lassen die gemeinsame Weitergabe unter der GPL v3 zu: MIT, BSD, ISC, Unlicense/Public Domain, PSF-2.0 und MIT-0 sind freizügig; Apache-2.0 und MPL-2.0 sind mit der GPL v3 verträglich; LGPL-3.0 und LGPL-2.1-or-later sowie GPL-2.0-or-later erlauben die Weitergabe unter der GPL v3. Weil PyQt6 unter „GPL-3.0-only“ steht, gilt für die fertigen Builds als Ganzes die GPL in Version 3.

## Quellcode

- YPlayer: <https://github.com/LunaByteGirl/YPlayer> (jedes Release ist ein Git-Tag; der Quellcode steht auf derselben Release-Seite wie die Builds).
- Python-Pakete: die jeweilige Version auf <https://pypi.org> bzw. die in der Tabelle genannte Projektseite.
- Qt: <https://download.qt.io/official_releases/qt/> (passend zur Version von `PyQt6-Qt6`), PyQt6: Quellpaket auf <https://pypi.org/project/PyQt6/>.
- FFmpeg: <https://ffmpeg.org/download.html> bzw. <https://github.com/FFmpeg/FFmpeg> (Tag der Version, die Qt Multimedia beim Start im Protokoll nennt: „Using Qt multimedia with FFmpeg version …“).
