#define AppName "DB Migration Tool MFC"
#define Exe "DBMigrationTool-MFC.exe"
#define Payload "build\DBMigrationTool-MFC-x64"
#define Version GetStringFileInfo(Payload + "\" + Exe, "ProductVersion")
#if Version == ""
  #error Missing product version
#endif

[Setup]
AppId={{B5509D6A-A79E-4F36-A7A4-D76F38CD02AE}
AppName={#AppName}
AppVersion={#Version}
AppPublisher=LGeTech
VersionInfoVersion={#Version}.0
VersionInfoTextVersion={#Version}
VersionInfoProductVersion={#Version}.0
VersionInfoProductTextVersion={#Version}
DefaultDirName={localappdata}\Programs\LGeTech\DBMigrationTool-MFC
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=6.3
OutputDir=build
OutputBaseFilename=DBMigrationTool-MFC-Setup-{#Version}
SetupIconFile=..\db_migration_tool\assets\icon\db_mig.ico
UninstallDisplayIcon={app}\{#Exe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "{#Payload}\DBMTCore.dll"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\{#Exe}"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\mfc-errors.png"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\mfc.png"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#Payload}\licenses\*"; DestDir: "{app}\licenses"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\{#AppName}"; Filename: "{app}\{#Exe}"
Name: "{userdesktop}\{#AppName}"; Filename: "{app}\{#Exe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#Exe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
