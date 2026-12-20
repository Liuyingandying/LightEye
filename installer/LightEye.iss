; LightEye source-based setup. Compile via build.py --installer-only.
; Only files registered by Inno Setup belong to the uninstaller.
#define MyAppName "LightEye"
#define MyAppVersion "3.0.0"
#define MyAppPublisher "LightEye contributors"
#define MyAppExeName "LightEye.exe"

[Setup]
AppId={{325BA38A-B5B2-41CD-8C08-1663D7DBE6BA}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName=光眼 · {#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\LightEye
DefaultGroupName=LightEye
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=out
OutputBaseFilename=LightEye-Setup-{#MyAppVersion}
SetupIconFile=payload\resources\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=yes
RestartApplications=no
UsePreviousAppDir=yes
UsePreviousTasks=yes
SetupLogging=yes
VersionInfoVersion=3.0.0.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=LightEye source installer
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
InfoBeforeFile=payload\installer\FirstRun.txt

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "payload\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\LightEye"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{autodesktop}\LightEye"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,LightEye}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent

[Code]
function HasContents(const Folder: String): Boolean;
var
  Entry: TFindRec;
begin
  Result := False;
  if FindFirst(AddBackslash(Folder) + '*', Entry) then
  begin
    try
      repeat
        if (Entry.Name <> '.') and (Entry.Name <> '..') then
        begin
          Result := True;
          Break;
        end;
      until not FindNext(Entry);
    finally
      FindClose(Entry);
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if FileExists(ExpandConstant('{app}\OpticalDesignAssistant.exe')) or
     DirExists(ExpandConstant('{app}\_internal')) or
     FileExists(ExpandConstant('{app}\workspace.json')) or
     DirExists(ExpandConstant('{app}\Projects')) then
    Result := 'Choose a separate folder for LightEye. Existing frozen applications and workspaces must stay separate.'
  else if HasContents(ExpandConstant('{app}')) and
          not (FileExists(ExpandConstant('{app}\LightEye.exe')) and
               FileExists(ExpandConstant('{app}\Payload.json')) and
               FileExists(ExpandConstant('{app}\installer\bootstrap.py'))) then
    Result := 'Choose an empty folder or a previous LightEye source installation.';
end;
