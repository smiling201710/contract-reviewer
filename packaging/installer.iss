; Trình cài đặt Windows (Inno Setup 6) cho bản build dạng thư mục của PyInstaller.
;   powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Installer
; hoặc, khi đã có build\dist\ContractReviewer:
;   ISCC.exe /DAppVersion=0.1.0 packaging\installer.iss
;
; - Mặc định cài cho riêng người dùng (không cần quyền quản trị) vào
;   %LOCALAPPDATA%\Programs\ContractReviewer; hộp thoại cho chọn cài cho mọi người dùng.
; - Gỡ cài đặt KHÔNG xóa thư mục dữ liệu %LOCALAPPDATA%\ContractReviewer (lịch sử rà soát, bản
;   sao hợp đồng): người dùng tự xóa nếu muốn, tránh mất dữ liệu ngoài ý muốn.
; - Không cài gì của máy chủ suy luận; ứng dụng không tự tải hay cập nhật gì từ Internet.

#ifndef AppVersion
  #define AppVersion "0.1.0"
#endif
#define AppName "Contract Reviewer"
#define AppExe "ContractReviewer.exe"
#define SrcDir "..\build\dist\ContractReviewer"

[Setup]
; AppId cố định: bản mới cài đè lên bản cũ, gỡ cài đặt nhận đúng ứng dụng
AppId={{7C1E5A2B-4D3F-4B8A-9E61-2F0C8D4A7B15}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=Contract Reviewer project
DefaultDirName={autopf}\ContractReviewer
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\build\installer
OutputBaseFilename=ContractReviewer-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#AppExe}
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Tạo biểu tượng trên màn hình Desktop"; GroupDescription: "Biểu tượng:"; Flags: unchecked

[Files]
Source: "{#SrcDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; bản cũ có thể còn thư viện không còn dùng: xóa thư mục _internal trước khi chép bản mới
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Mở {#AppName}"; Flags: nowait postinstall skipifsilent
