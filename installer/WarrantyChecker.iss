; Inno Setup 6 script for Bulk Warranty Checker (Windows 10 & Windows 11 x64)
; Matches MSI-Packaging-Book guidelines: no unnecessary URL/Readme shortcuts,
; standard-user safe runtime paths (%LOCALAPPDATA%\Bulk Warranty Checker),
; clean uninstall and x64 Program Files install.

#define MyAppName "Bulk Warranty Checker"
#define MyAppVersion "0.1.0"
#define MyAppPublisher "Bulk Warranty Checker"
#define MyAppExeName "WarrantyChecker.exe"

[Setup]
AppId={{7E4A6D12-5B39-4C81-9F2A-118C4E5D90A1}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
PrivilegesRequired=admin
OutputDir=..\releases
OutputBaseFilename=BulkWarrantyChecker-0.1.0-Setup
SetupIconFile=..\assets\WarrantyChecker.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
VersionInfoVersion=0.1.0.0
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion=0.1.0
VersionInfoDescription={#MyAppName} Windows 11 x64 Setup
Compression=lzma2/normal
SolidCompression=no
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\WarrantyChecker\*"; DestDir: "{app}"; Excludes: "warranty_checker.log,warranty_checkpoint.json,*_warranty_results.csv"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent runasoriginaluser
