; ============================================================
;  恋爱日志 v1.9.0 安装包脚本 (Inno Setup 6)
;  编译：ISCC.exe setup.iss
;  产物：..\release\恋爱日志_安装包_v1.9.0.exe
; ============================================================

#define MyAppName "恋爱日志"
#define MyAppVersion "1.9.0"
#define MyAppVerName "恋爱日志 1.9.0"
#define MyAppPublisher "恋爱日志"
#define MyAppExeName "恋爱日志.exe"
#define MyAppGUID "E0A6CF01-9DA4-44DE-BA0A-F7B48298DEAD"
#define MyDataDirName "OurLittleUniverse"
#define MyOutputBase "OurLittleUniverse-Setup-v1.9.0"

[Setup]
; AppId 固定不变，后续版本升级安装时会自动覆盖旧版本
AppId={{{#MyAppGUID}}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppVerName}
AppPublisher={#MyAppPublisher}
VersionInfoVersion=1.9.0.0
VersionInfoCompany={#MyAppPublisher}
VersionInfoDescription=恋爱日志 安装程序
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
VersionInfoOriginalFileName={#MyOutputBase}.exe

; 默认按当前用户安装（无需管理员权限，双击即可装），用户也可选择为所有用户安装
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
AllowNoIcons=yes
UsePreviousAppDir=yes

; 输出
OutputDir=..\release
OutputBaseFilename={#MyOutputBase}
SetupIconFile=..\app\web\assets\app.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppVerName}

; 压缩与外观
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
DisableWelcomePage=no
DisableReadyPage=no

; 运行环境：64 位 Windows 10 及以上
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

; 安装/卸载时检测软件是否正在运行（与软件内置单实例互斥量一致）
AppMutex=Local\OurLittleUniverse_Singleton_v1
CloseApplications=yes
CloseApplicationsFilter=*.exe
RestartApplications=no

; 语言与日志
ShowLanguageDialog=no
SetupLogging=yes

[Languages]
Name: "chs"; MessagesFile: "ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce

[Files]
Source: "..\dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\使用说明.md"; DestDir: "{app}"; DestName: "使用说明.md"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#MyAppName}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Comment: "启动{#MyAppName}"
Name: "{autoprograms}\{#MyAppName}\卸载{#MyAppName}"; Filename: "{uninstallexe}"; Comment: "卸载{#MyAppName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon; Comment: "启动{#MyAppName}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent shellexec

[Registry]
; 卸载时清除软件写入的开机自启项（若用户开启过）
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "{#MyAppName}"; Flags: uninsdeletevalue

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  DataDir: String;
  Msg: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    DataDir := ExpandConstant('{userappdata}\{#MyDataDirName}');
    if DirExists(DataDir) and (not UninstallSilent) then
    begin
      Msg := '是否同时删除{#MyAppName}的个人数据？' + #13#10 + #13#10 +
             '数据位置：' + DataDir + #13#10 +
             '其中包含你们的回忆、照片、纪念日、密码与同步设置。' + #13#10 + #13#10 +
             '选择“否”将保留这些数据（推荐：以后重新安装可继续使用）；' + #13#10 +
             '选择“是”将永久删除全部数据，无法恢复。';
      if MsgBox(Msg, mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      begin
        if MsgBox('再次确认：真的要永久删除全部个人数据吗？' + #13#10 + '此操作不可恢复。',
                  mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
          DelTree(DataDir, True, True, True);
      end;
    end;
  end;
end;
