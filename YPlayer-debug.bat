@echo off
setlocal EnableExtensions DisableDelayedExpansion
title YPlayer (Debug)

rem ---------------------------------------------------------------------------
rem  YPlayer mit Konsole starten, um Fehlermeldungen zu sehen (Windows).
rem
rem  Setzt nur YPLAYER_DEBUG=1 und ruft YPlayer.bat auf. Der Debug-Modus ist
rem  eine eigene Datei statt eines Arguments, weil eine Batchdatei Argumente
rem  nicht gefahrlos auswerten kann (Erklaerung in YPlayer.bat). Auch hier
rem  werden Aufrufargumente deshalb nirgends eingesetzt.
rem
rem  Nur ASCII, Zeilenenden CRLF, keine Klammerbloecke (wie YPlayer.bat).
rem ---------------------------------------------------------------------------

pushd "%~dp0"
if errorlevel 1 goto :err_folder
if not exist "YPlayer.bat" goto :err_files

set "YPLAYER_DEBUG=1"
rem Fester Text ohne Variablen: "call" wertet seine Zeile ein zweites Mal aus.
call YPlayer.bat
rem Nur "if errorlevel": als Variable eingesetzt liesse sich der Wert durch
rem eine gleichnamige Umgebungsvariable ueberdecken.
if errorlevel 1 goto :failed
popd
exit /b 0

:failed
popd
exit /b 1

:err_folder
echo.
echo [FEHLER] Der Programmordner konnte nicht geoeffnet werden.
pause
exit /b 1

:err_files
echo.
echo [FEHLER] YPlayer.bat fehlt neben dieser Datei.
echo Bitte das Repository vollstaendig entpacken.
echo.
pause
popd
exit /b 1
