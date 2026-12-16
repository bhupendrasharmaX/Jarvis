#ifndef AppVersion
  #error AppVersion is supplied by the release builder
#endif
#ifndef Bundle
  #error Bundle is supplied by the release builder
#endif
#ifndef Output
  #error Output is supplied by the release builder
#endif

[Setup]
AppId={{8B6745CA-8396-4158-9D39-A334BE4B88AC}
AppName=JARVIS
AppVersion={#AppVersion}
AppPublisher=Project JARVIS
DefaultDirName={localappdata}\Programs\JARVIS
DefaultGroupName=JARVIS
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
CloseApplications=yes
RestartApplications=no
UninstallDisplayIcon={app}\JARVIS.exe
SetupIconFile=..\app\jarvis.ico
OutputDir={#Output}
OutputBaseFilename=JARVIS-{#AppVersion}-Setup-x64
Compression=lzma2
SolidCompression=yes

[Files]
Source: "{#Bundle}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\JARVIS"; Filename: "{app}\JARVIS.exe"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Value: String;
  Target: String;
begin
  if CurUninstallStep = usUninstall then begin
    Target := ExpandConstant('{app}\JARVIS.exe');
    if RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run',
      'Project JARVIS', Value) then
      if (CompareText(Value, Target) = 0) or (CompareText(Value, '"' + Target + '"') = 0) then
        RegDeleteValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\Run', 'Project JARVIS');
  end;
end;
