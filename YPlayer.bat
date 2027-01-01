@echo off
setlocal EnableExtensions DisableDelayedExpansion
title YPlayer

rem ---------------------------------------------------------------------------
rem  YPlayer aus dem Quellcode starten (Windows).
rem
rem    YPlayer.bat          normal starten (ohne Konsolenfenster)
rem    YPlayer-debug.bat    mit Konsole starten, um Fehlermeldungen zu sehen
rem                         (setzt YPLAYER_DEBUG=1 und ruft diese Datei auf)
rem
rem  Hinweise fuer Aenderungen an dieser Datei:
rem   - Nur ASCII verwenden (keine Umlaute), die Codepage der Konsole ist unbekannt.
rem   - Zeilenenden muessen CRLF sein (siehe .gitattributes).
rem   - Keine Klammerbloecke, sondern goto: so stimmt errorlevel immer, und
rem     Pfade mit Klammern oder kaufmaennischem Und koennen nichts zerlegen.
rem   - Rueckgabewerte nur mit "if errorlevel" pruefen, nie als Variable
rem     einsetzen: die liesse sich durch eine gleichnamige Umgebungsvariable
rem     ueberdecken.
rem   - Nach dem pushd werden nur relative Pfade benutzt.
rem   - Aufrufargumente (Prozent-1 bis Prozent-9, Prozent-Stern, auch mit Tilde)
rem     werden NIRGENDS eingesetzt. cmd.exe ersetzt sie als reinen Text, bevor
rem     die Zeile zerlegt wird: ein Argument mit eingebettetem Anfuehrungs-
rem     zeichen und Und-Zeichen schliesst dabei die umgebenden Anfuehrungs-
rem     zeichen, und sein Rest wird als eigener Befehl ausgefuehrt.
rem     Auch ohne eigene Anfuehrungszeichen waere das Einsetzen unsicher, weil
rem     ein beim Aufruf mit Zirkumflex maskiertes Und-Zeichen beim zweiten
rem     Zerlegen unmaskiert ankommt. Reines Batch kann ein Argument nicht
rem     pruefen, ohne es vorher einzusetzen - deshalb gibt es hier gar keine
rem     Argumente mehr. Der Debug-Modus wird ueber die Umgebungsvariable
rem     YPLAYER_DEBUG gewaehlt; "if defined" setzt deren Wert nicht ein.
rem     Einzige Ausnahme ist der Ordner dieser Datei (Prozent-Tilde-dp0): ein
rem     Pfad kann kein Anfuehrungszeichen enthalten und steht immer in welchen.
rem ---------------------------------------------------------------------------

rem pushd statt cd /d: funktioniert auch auf Netzwerkpfaden (UNC).
pushd "%~dp0"
if errorlevel 1 goto :err_folder

set "DEBUG="
rem Aufrufargumente werden absichtlich nicht ausgewertet (siehe oben).
if defined YPLAYER_DEBUG set "DEBUG=1"

set "VENV_PY=venv\Scripts\python.exe"
set "VENV_PYW=venv\Scripts\pythonw.exe"
set "STAMP=venv\yplayer-requirements.stamp"

echo ====================================================
echo  YPlayer - Native YouTube ^& YouTube Music Player
echo ====================================================

if not exist "YPlayer.py" goto :err_files
if not exist "requirements.txt" goto :err_files

rem --- 1. Vorhandene virtuelle Umgebung pruefen ------------------------------
if not exist "%VENV_PY%" goto :create_venv
rem Auch ein Venv mit zu altem Python (vor 3.11) wird neu aufgebaut.
"%VENV_PY%" -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 goto :check_deps
echo.
echo Die virtuelle Umgebung ist defekt oder zu alt und wird neu erstellt...
rmdir /s /q "venv"
if exist "%VENV_PY%" goto :err_venv_locked

rem --- 2. Virtuelle Umgebung erstellen ---------------------------------------
:create_venv
rem Zuerst den Python-Launcher "py" versuchen, dann "python". Jeder Kandidat
rem muss wirklich Code ausfuehren koennen: der Microsoft-Store-Platzhalter
rem "python.exe" tut das nicht und scheidet dadurch aus.
set "PY="
py -3 -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if defined PY goto :have_python
python -c "import sys; sys.exit(0 if sys.version_info[:2] >= (3, 11) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=python"
if defined PY goto :have_python

rem Kein passendes Python: unterscheiden zwischen "zu alt" und "nicht vorhanden".
py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 goto :err_python_old
python -c "import sys" >nul 2>&1
if not errorlevel 1 goto :err_python_old
goto :err_python_missing

:have_python
echo.
echo [1/2] Richte virtuelle Umgebung ein...
%PY% -m venv "venv"
if errorlevel 1 goto :err_venv
if not exist "%VENV_PY%" goto :err_venv
goto :install_deps

rem --- 3. Abhaengigkeiten pruefen --------------------------------------------
:check_deps
rem Der Stempel ist eine Kopie der requirements.txt der letzten erfolgreichen
rem Installation. Fehlt er oder weicht er ab (z. B. nach einem Update), wird
rem neu installiert. So wird auch eine abgebrochene Installation repariert.
if not exist "%STAMP%" goto :install_deps
fc /b "requirements.txt" "%STAMP%" >nul 2>&1
if errorlevel 1 goto :install_deps
"%VENV_PY%" -c "import importlib.util as u, sys; sys.exit(0 if all(u.find_spec(m) for m in ('PyQt6', 'yt_dlp', 'ytmusicapi')) else 1)" >nul 2>&1
if errorlevel 1 goto :install_deps
goto :start_app

:install_deps
echo.
echo [2/2] Installiere Abhaengigkeiten (PyQt6, yt-dlp, ytmusicapi)...
if exist "%STAMP%" del /q "%STAMP%"
"%VENV_PY%" -m pip install --upgrade pip
if errorlevel 1 echo [HINWEIS] pip konnte nicht aktualisiert werden - es geht mit der vorhandenen Version weiter.
"%VENV_PY%" -m pip install --upgrade -r "requirements.txt"
if errorlevel 1 goto :err_pip
rem Erst wenn sich alles wirklich laden laesst, gilt die Installation als gelungen.
"%VENV_PY%" -c "import PyQt6.QtWidgets, PyQt6.QtSvg, PyQt6.QtMultimedia, yt_dlp, ytmusicapi"
if errorlevel 1 goto :err_import
copy /y "requirements.txt" "%STAMP%" >nul
if errorlevel 1 echo [HINWEIS] Der Installationsstempel konnte nicht geschrieben werden.
echo.
echo Installation erfolgreich abgeschlossen!

rem --- 4. YPlayer starten ----------------------------------------------------
:start_app
if defined DEBUG goto :start_debug
echo Starte YPlayer...
rem pythonw hat keine Konsole: Fehler beim Start waeren unsichtbar. Dafuer gibt
rem es den Debug-Modus weiter unten.
if exist "%VENV_PYW%" goto :start_windowed
start "" "%VENV_PY%" "YPlayer.py"
goto :started
:start_windowed
start "" "%VENV_PYW%" "YPlayer.py"
:started
if errorlevel 1 goto :err_start
echo.
echo Falls kein Fenster erscheint: "YPlayer-debug.bat" zeigt die Fehlermeldung.
popd
exit /b 0

:start_debug
echo Starte YPlayer im Debug-Modus (dieses Fenster bleibt offen)...
echo.
"%VENV_PY%" "YPlayer.py"
rem Kein Prozent-errorlevel-Prozent: eine gleichnamige Umgebungsvariable des
rem Aufrufers wuerde den echten Rueckgabewert verdecken. "if errorlevel" liest
rem immer den echten Wert.
if errorlevel 1 goto :debug_failed
echo.
echo YPlayer wurde beendet.
pause
popd
exit /b 0

:debug_failed
echo.
echo YPlayer wurde mit einem Fehler beendet. Die Meldung steht oben und im
echo Diagnoseprotokoll yplayer.log.
pause
popd
exit /b 1

rem --- Fehlermeldungen -------------------------------------------------------
:err_folder
echo.
echo [FEHLER] Der Programmordner konnte nicht geoeffnet werden.
pause
exit /b 1

:err_files
echo.
echo [FEHLER] YPlayer.py oder requirements.txt fehlt neben dieser Datei.
echo Bitte das Repository vollstaendig entpacken und YPlayer.bat dort starten.
goto :fail

:err_python_missing
echo.
echo [FEHLER] Python wurde auf diesem System nicht gefunden!
echo Bitte lade Python 3.11 oder neuer (64 Bit) herunter:
echo   https://www.python.org/downloads/
echo WICHTIG: Setze bei der Installation das Haekchen bei "Add python.exe to PATH"!
goto :fail

:err_python_old
echo.
echo [FEHLER] Die installierte Python-Version ist zu alt.
echo YPlayer benoetigt Python 3.11 oder neuer (64 Bit):
echo   https://www.python.org/downloads/
goto :fail

:err_venv
echo.
echo [FEHLER] Die virtuelle Umgebung konnte nicht erstellt werden.
echo Pruefe, ob in diesem Ordner geschrieben werden darf und genug Speicherplatz frei ist.
if exist "venv" rmdir /s /q "venv"
goto :fail

:err_venv_locked
echo.
echo [FEHLER] Der Ordner "venv" konnte nicht geloescht werden.
echo Bitte YPlayer beenden, den Ordner "venv" von Hand loeschen und erneut starten.
goto :fail

:err_pip
echo.
echo [FEHLER] Die Abhaengigkeiten konnten nicht installiert werden.
echo Pruefe die Internetverbindung und starte YPlayer.bat erneut.
echo Hinweis: PyQt6 gibt es nur fuer 64-Bit-Python.
goto :fail

:err_import
echo.
echo [FEHLER] Die Abhaengigkeiten sind installiert, lassen sich aber nicht laden.
echo Die Meldung oben nennt die Ursache. Oft hilft es, den Ordner "venv" zu
echo loeschen und YPlayer.bat erneut zu starten.
goto :fail

:err_start
echo.
echo [FEHLER] YPlayer konnte nicht gestartet werden.
goto :fail

:fail
echo.
pause
popd
exit /b 1
