; SpaceFlex installer - compile with Inno Setup 6 (https://jrsoftware.org/isinfo.php)
; Build the exe first (build.bat), then in Inno Setup: File > Open > this file > Build.
; Bump AppVersion below to match APP_VERSION in spaceflex.py before each release.

#define AppName "SpaceFlex"
#define AppVersion "2.9.0"
#define AppPublisher "SpaceFlex"
#define AppExeName "SpaceFlex.exe"

[Setup]
AppId={{7C4E1B92-5D3A-4F86-9E21-8B0F6A2D4C71}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\SpaceFlex
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Per-user install: no admin prompt, and it lets the app update itself in place.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=installer
OutputBaseFilename=SpaceFlex-Setup-{#AppVersion}
SetupIconFile=spaceflex.ico
UninstallDisplayIcon={app}\{#AppExeName}
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "dist\SpaceFlex.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "spaceflex.ico"; DestDir: "{app}"; Flags: ignoreversion
#if FileExists("preview.jpg")
Source: "preview.jpg"; DestDir: "{app}"; Flags: ignoreversion
#endif
#if FileExists("preview.png")
Source: "preview.png"; DestDir: "{app}"; Flags: ignoreversion
#endif

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
