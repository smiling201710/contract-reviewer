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

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File packaging\build.ps1
#>
param([switch]$Console)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

uv sync --locked --group build
if ($LASTEXITCODE -ne 0) { throw "uv sync thất bại" }

if ($Console) { $env:CR_BUILD_CONSOLE = "1" } else { Remove-Item Env:CR_BUILD_CONSOLE -ErrorAction SilentlyContinue }
uv run --group build pyinstaller packaging\contract_reviewer.spec --noconfirm --distpath build\dist --workpath build\work
if ($LASTEXITCODE -ne 0) { throw "PyInstaller thất bại" }

$exe = Join-Path $root "build\dist\ContractReviewer\ContractReviewer.exe"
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

$hash = (Get-FileHash $exe -Algorithm SHA256).Hash
"$hash  ContractReviewer.exe" | Out-File -Encoding ascii (Join-Path $root "build\dist\ContractReviewer.sha256")
Write-Host "Đã build và tự kiểm: $exe"
Write-Host "SHA-256: $hash"
