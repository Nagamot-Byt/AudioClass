#define MyAppName "AudioClass"
#define MyAppVersion "9.2.1"
#define MyAppPublisher "AudioClass"
#define MyAppURL "https://github.com/Nagamot-Byt/AudioClass"
#define MyAppExeName "AudioClass.exe"
#define SourceExe "..\dist\AudioClass.exe"
#define OutputDir "installer\output"
#define OutputName "AudioClass_9.2.1_Setup.exe"

[Setup]
AppId={{0BB5EEED-D2D7-4FA8-A561-116CC9B5041B}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\AudioClass
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
LicenseFile=LICENCIA.txt
OutputDir={#OutputDir}
OutputBaseFilename={#OutputName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
MinVersion=10.0
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequiredOverridesAllowed=dialog
UninstallDisplayIcon={app}\{#MyAppExeName}
VersionInfoVersion=9.2.1.0
VersionInfoProductName={#MyAppName}

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear icono en el escritorio"; GroupDescription: "Iconos adicionales:"

[Files]
Source: "{#SourceExe}"; DestDir: "{app}"; DestName: "{#MyAppExeName}"; Flags: ignoreversion
Source: "LEEME.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "LICENCIA.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "EULA.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "AVISO_DE_PRIVACIDAD.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "TERCEROS_Y_LICENCIAS.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "GUIA_DE_USO.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Abrir AudioClass"; Flags: nowait postinstall skipifsilent
