<#
.SYNOPSIS
  Đóng gói ứng dụng desktop bằng PyInstaller rồi tự kiểm bản vừa build.

.DESCRIPTION
  1. Cài đúng phụ thuộc theo uv.lock (kèm nhóm "build" chứa PyInstaller).
  2. Build dạng thư mục vào build\dist\ContractReviewer.
  3. Chạy ContractReviewer.exe với CR_SMOKE_TEST=1 trên thư mục dữ liệu tạm: phải mở được
     CSDL (chạy migration Alembic) và một hợp đồng mẫu, mã thoát 0; tệp không tồn tại phải trả 3.
  4. Ghi SHA-256 của exe để đối chiếu khi phát hành.

  Thêm -Console để build bản có cửa sổ console (đọc traceback khi gỡ lỗi).
  Thêm -Installer để dựng thêm trình cài đặt build\installer\ContractReviewer-<phiên bản>-setup.exe
  bằng Inno Setup 6 (ISCC.exe; đường dẫn khác thì đặt CR_ISCC), rồi tự kiểm: cài im lặng vào thư
  mục tạm, chạy tự kiểm exe đã cài, gỡ cài đặt.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File packaging\build.ps1
  powershell -ExecutionPolicy Bypass -File packaging\build.ps1 -Installer
#>
param([switch]$Console, [switch]$Installer)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

uv sync --locked --group build
if ($LASTEXITCODE -ne 0) { throw "uv sync thất bại" }

if ($Console) { $env:CR_BUILD_CONSOLE = "1" } else { Remove-Item Env:CR_BUILD_CONSOLE -ErrorAction SilentlyContinue }
uv run --group build pyinstaller packaging\contract_reviewer.spec --noconfirm --distpath build\dist --workpath build\work
if ($LASTEXITCODE -ne 0) { throw "PyInstaller thất bại" }

function Test-Exe([string]$exe) {
    $data = Join-Path ([IO.Path]::GetTempPath()) ("cr-smoke-" + [guid]::NewGuid())
    $env:CR_DATA_DIR = $data
    $env:CR_SMOKE_TEST = "1"
    $env:QT_QPA_PLATFORM = "offscreen"
    try {
        $doc = Join-Path $root "tests\fixtures\contracts\hd_dich_vu.docx"
        $p = Start-Process -FilePath $exe -ArgumentList "`"$doc`"" -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "Tự kiểm thất bại: mã thoát $($p.ExitCode) (build lại với -Console để xem lỗi)" }
        if (-not (Test-Path (Join-Path $data "app.db"))) { throw "Tự kiểm thất bại: không tạo được app.db" }
        $p = Start-Process -FilePath $exe -ArgumentList "`"$data\khong-co.docx`"" -Wait -PassThru
        if ($p.ExitCode -ne 3) { throw "Tự kiểm thất bại: tệp không tồn tại phải trả mã 3, nhận $($p.ExitCode)" }
    } finally {
        Remove-Item Env:CR_SMOKE_TEST, Env:CR_DATA_DIR -ErrorAction SilentlyContinue
        if (Test-Path $data) { Remove-Item -Recurse -Force $data }
    }
}

$exe = Join-Path $root "build\dist\ContractReviewer\ContractReviewer.exe"
Test-Exe $exe

$hash = (Get-FileHash $exe -Algorithm SHA256).Hash
"$hash  ContractReviewer.exe" | Out-File -Encoding ascii (Join-Path $root "build\dist\ContractReviewer.sha256")
Write-Host "Đã build và tự kiểm: $exe"
Write-Host "SHA-256: $hash"

if ($Installer) {
    $iscc = @($env:CR_ISCC,
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe",
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $iscc) { throw "Không tìm thấy ISCC.exe (Inno Setup 6): winget install JRSoftware.InnoSetup hoặc đặt CR_ISCC" }
    $version = (Select-String -Path (Join-Path $root "client\pyproject.toml") -Pattern '^version = "(.+)"').Matches[0].Groups[1].Value
    & $iscc /Q "/DAppVersion=$version" (Join-Path $root "packaging\installer.iss")
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup thất bại" }
    $setup = Join-Path $root "build\installer\ContractReviewer-$version-setup.exe"

    # Tự kiểm trình cài đặt: cài im lặng cho riêng người dùng vào thư mục tạm, chạy exe đã cài, gỡ.
    $dir = Join-Path ([IO.Path]::GetTempPath()) ("cr-install-" + [guid]::NewGuid())
    $p = Start-Process -FilePath $setup -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CURRENTUSER", "/TASKS=", "/DIR=`"$dir`"" -Wait -PassThru
    if ($p.ExitCode -ne 0) { throw "Cài đặt im lặng thất bại: mã $($p.ExitCode)" }
    try {
        Test-Exe (Join-Path $dir "ContractReviewer.exe")
    } finally {
        $p = Start-Process -FilePath (Join-Path $dir "unins000.exe") -ArgumentList "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART" -Wait -PassThru
        if ($p.ExitCode -ne 0) { throw "Gỡ cài đặt thất bại: mã $($p.ExitCode)" }
    }
    for ($i = 0; $i -lt 20 -and (Test-Path (Join-Path $dir "ContractReviewer.exe")); $i++) { Start-Sleep -Milliseconds 500 }
    if (Test-Path (Join-Path $dir "ContractReviewer.exe")) { throw "Gỡ cài đặt còn để lại ContractReviewer.exe" }
    if (Test-Path $dir) { Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue }

    $h = (Get-FileHash $setup -Algorithm SHA256).Hash
    "$h  $(Split-Path -Leaf $setup)" | Out-File -Encoding ascii "$setup.sha256"
    Write-Host "Đã dựng và tự kiểm trình cài đặt: $setup ($([math]::Round((Get-Item $setup).Length / 1MB)) MB)"
    Write-Host "SHA-256: $h"
}
