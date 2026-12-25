; Inno Setup script. build.ps1 runs it and passes Version and Source, the folder PyInstaller made.
; Installs for one user without administrator rights. Drivers and laps are elsewhere (~\.race-engineer) and are never touched.
#ifndef Name
  #define Name "Race Engineer"
#endif
#define Exe "Race Engineer.exe"

[Setup]
AppId={#StringChange(Name, " ", "")}
AppName={#Name}
AppVersion={#Version}
AppPublisher={#Name}
VersionInfoVersion={#Version}
DefaultDirName={autopf}\{#Name}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputBaseFilename=RaceEngineerSetup
SetupIconFile=app.ico
UninstallDisplayIcon={app}\{#Exe}
WizardStyle=modern dynamic
Compression=lzma2/normal
SolidCompression=yes
LZMANumBlockThreads=4
LZMAUseSeparateProcess=yes
CloseApplications=force
RestartApplications=no

[Tasks]
Name: desktopicon; Description: "Put a shortcut on the desktop"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{app}\{#Exe}"
Name: "{autodesktop}\{#Name}"; Filename: "{app}\{#Exe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#Exe}"; Description: "Start {#Name}"; Flags: nowait postinstall skipifsilent
; An update from inside the app runs silently, so open the app again.
Filename: "{app}\{#Exe}"; Flags: nowait skipifnotsilent
