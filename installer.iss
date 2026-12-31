; YPlayer Windows Inno Setup Script
;
; Build:   ISCC.exe /DMyAppVersion=1.2.3 installer.iss
; The version is NOT maintained here: its single source is __version__ in
; YPlayer.py. CI reads it with "python YPlayer.py --version", checks that a
; release tag matches it (v1.2.3 <-> 1.2.3) and injects it via /DMyAppVersion.
; Keep this file pure ASCII (ISCC reads it as ANSI unless it has a UTF-8 BOM).

#define MyAppName "YPlayer"
; Placeholder for local builds without /DMyAppVersion=... - never a real version.
#ifndef MyAppVersion
#define MyAppVersion "0.0.0"
#endif
#define MyAppPublisher "LunaByteGirl"
#define MyAppURL "https://github.com/LunaByteGirl/YPlayer"
#define MyAppExeName "YPlayer.exe"

[Setup]
; NOTE: "{{" is the escape for a literal "{". The doubled closing brace is not
; an escape, so the effective AppId is "{D1A2E4B5-...-2F5A6C8B1E3D}}" (with two
; closing braces). That is cosmetically wrong, but v1.0.0 shipped with exactly
; this value and the AppId is what links an upgrade to the existing install
; (uninstall registry key). DO NOT "fix" it - changing it would leave a second,
; orphaned installation behind for every existing user.
AppId={{D1A2E4B5-7C8F-4A9B-9E3D-2F5A6C8B1E3D}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}/issues
AppUpdatesURL={#MyAppURL}/releases
; With PrivilegesRequired=lowest, {autopf} resolves to the per-user programs
; folder (%LOCALAPPDATA%\Programs); when the user elevates via the dialog it
; resolves to "C:\Program Files".
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
OutputDir=.
OutputBaseFilename=YPlayer-Setup-x64
SetupIconFile=yplayer.ico
LicenseFile=LICENSE
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
; The bundled executable is 64-bit only: refuse to install on 32-bit Windows
; instead of installing something that cannot start.
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Qt 6 requires Windows 10 1809 or newer.
MinVersion=10.0.17763
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; Offer to close a running YPlayer (Restart Manager) so files can be replaced;
; do not silently relaunch it afterwards - the [Run] entry below offers that.
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "german"; MessagesFile: "compiler:Languages\German.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "dist\YPlayer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "yplayer.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
; Licences of the bundled third-party components (Qt, FFmpeg, Python packages).
Source: "THIRD_PARTY_LICENSES.md"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; PyInstaller's file set changes between versions (renamed/removed modules and
; DLLs). Remove the previous bundle so stale files cannot shadow new ones.
; Only when the target directory already holds a YPlayer: the user can pick any
; directory, and "_internal" is the folder name of EVERY PyInstaller program -
; without the check this would wipe another program's files.
Type: filesandordirs; Name: "{app}\_internal"; Check: IsExistingYPlayerDir

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\yplayer.ico"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\yplayer.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

; Uninstall intentionally leaves user data untouched:
;   %APPDATA%\YPlayer            (favorites, history, settings, sessions)
;   %LOCALAPPDATA%\YPlayer\cache (thumbnails, audio cache)

[Code]
// True if the chosen directory contains a previous YPlayer installation.
// [InstallDelete] is processed before any file is copied, so at that point
// YPlayer.exe can only stem from an earlier install (or an unpacked portable ZIP).
function IsExistingYPlayerDir(): Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\{#MyAppExeName}'));
end;
