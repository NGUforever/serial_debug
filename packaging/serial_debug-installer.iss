; Inno Setup 脚本 - EDS（嵌入式开发集成工具）Windows 安装包
;
; 用法：
;   1. 先运行 build_win.bat（或 pyinstaller --clean packaging/serial_debug.spec）生成 dist\serial_debug\ 目录
;   2. 安装 Inno Setup 6: https://jrsoftware.org/isdl.php
;   3. 用 Inno Setup Compiler 打开此 .iss 文件，编译生成安装 exe
;      命令行: iscc packaging\serial_debug-installer.iss
;   4. 输出：dist\serial_debug-windows-x64-setup.exe
;
; CI 用法（GitHub Actions windows-latest）：
;   choco install innosetup -y --no-progress
;   iscc packaging\serial_debug-installer.iss
;
; 功能：
;   - 安装到 %LOCALAPPDATA%\serial_debug（无需管理员权限）
;   - 开始菜单创建"EDS"快捷方式（v1.3.0 起串口调试 + 日志查看器
;     合并为集成工具，原"日志查看器"独立快捷方式移除——
;     文件关联打开后自动落在集成窗口的"日志查看器"Tab）
;   - 自动注册 PATH，命令行 serial_debug 可用
;   - 文件管理器右键 .log/.txt → 打开方式 → EDS（自动进日志查看器 Tab）
;   - 控制面板可卸载
;
; 版本对齐：AppVersion 必须与 pyproject.toml [project].version 一致（当前 1.3.0）
; AppId（GUID）一经发布固定不变，升级安装时 Inno Setup 据此识别同一应用
; （沿用 v1.2.x 的 AppId，升级安装原地覆盖，用户数据/配置保留）

[Setup]
AppName=EDS
AppVersion=1.3.0
AppId={{B8F3A1D2-7E5C-4F9A-9B6E-3D2C1A0B5E7F}
AppPublisher=Ninebot
AppPublisherURL=https://www.ninebot.com
AppSupportURL=https://www.ninebot.com
AppUpdatesURL=https://www.ninebot.com
DefaultDirName={localappdata}\serial_debug
DefaultGroupName=EDS
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=serial_debug-windows-x64-setup
Compression=lzma2/ultra64
SolidCompression=yes
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
PrivilegesRequired=lowest
UninstallDisplayIcon={app}\serial_debug.exe
UninstallDisplayName=EDS
VersionInfoVersion=1.3.0.0
VersionInfoProductVersion=1.3.0.0
LicenseFile=
InfoBeforeFile=

[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加选项:"; Flags: checkedonce
Name: "associate"; Description: "关联 .log/.txt 文件到 EDS（打开后自动进日志查看器 Tab）"; GroupDescription: "附加选项:"; Flags: checkedonce

[Files]
; 整个 dist\serial_debug 目录（iss 在 packaging/ 下，相对路径回到仓库根）
Source: "..\dist\serial_debug\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; 开始菜单：EDS 单一入口（串口调试 Tab + 日志查看器 Tab 集成于一个窗口）
Name: "{group}\EDS"; Filename: "{app}\serial_debug.exe"; IconFilename: "{app}\_internal\serial_debug\resources\assets\icon_eds.ico"; Comment: "嵌入式开发集成工具：串口调试 / AT 命令 / 日志查看 / 数据曲线"
; 桌面快捷方式（可选，{userdesktop} 对应 PrivilegesRequired=lowest 用户级安装）
Name: "{userdesktop}\EDS"; Filename: "{app}\serial_debug.exe"; IconFilename: "{app}\_internal\serial_debug\resources\assets\icon_eds.ico"; Tasks: desktopicon
; 旧版快捷方式清理（v1.2.x 升级安装：卸载"串口调试助手"/"日志查看器"两项）
[InstallDelete]
Type: files; Name: "{group}\串口调试助手.lnk"
Type: files; Name: "{group}\日志查看器.lnk"
Type: files; Name: "{userdesktop}\串口调试助手.lnk"
Type: files; Name: "{userdesktop}\日志查看器.lnk"

[Registry]
; 注册 PATH（用户级，无需管理员）
Root: HKCU; Subkey: "Environment"; ValueType: expandsz; ValueName: "Path"; ValueData: "{olddata};{localappdata}\serial_debug"; Flags: dontcreatekey
; 文件关联（可选）：.log/.txt → EDS ProgId
Root: HKCU; Subkey: "Software\Classes\.log"; ValueType: string; ValueName: ""; ValueData: "eds logfile"; Flags: uninsdeletevalue; Tasks: associate
Root: HKCU; Subkey: "Software\Classes\.txt\OpenWithList\eds"; ValueType: string; ValueName: ""; ValueData: ""; Flags: uninsdeletekey; Tasks: associate
Root: HKCU; Subkey: "Software\Classes\eds logfile"; ValueType: string; ValueName: ""; ValueData: "日志文件 (EDS)"; Flags: uninsdeletekey; Tasks: associate
Root: HKCU; Subkey: "Software\Classes\eds logfile\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\_internal\serial_debug\resources\assets\icon_eds.ico"; Flags: uninsdeletekey; Tasks: associate
Root: HKCU; Subkey: "Software\Classes\eds logfile\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\serial_debug.exe"" --view ""%1"""; Flags: uninsdeletekey; Tasks: associate
; 旧版 ProgId 清理（v1.2.x 升级安装）
Root: HKCU; Subkey: "Software\Classes\serial_debug_log"; Flags: uninsdeletekey dontcreatekey
Root: HKCU; Subkey: "Software\Classes\.log"; ValueType: string; ValueName: "eds_backup"; ValueData: ""; Flags: dontcreatekey

[Run]
; 安装后直接启动主程序（可选）
Filename: "{app}\serial_debug.exe"; Description: "立即启动 EDS"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 清理用户配置（可选，默认保留）
; Type: filesandordirs; Name: "{userappdata}\serial_debug"

[Code]
function InitializeSetup(): Boolean;
begin
  Result := True;
end;
