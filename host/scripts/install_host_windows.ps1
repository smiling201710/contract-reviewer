#Requires -RunAsAdministrator
<#
.SYNOPSIS
  Cài nền tảng cho máy chủ suy luận trên Windows 10/11: WSL 2 + Docker Desktop (GPU NVIDIA).

.DESCRIPTION
  Chạy trong PowerShell "Run as Administrator", theo thứ tự:
    1) .\install_host_windows.ps1 -Step wsl      # cài WSL 2, sau đó KHỞI ĐỘNG LẠI máy
    2) .\install_host_windows.ps1 -Step docker   # cài Docker Desktop, chương trình + dữ liệu ở ổ F:
    3) .\install_host_windows.ps1 -Step check    # kiểm tra WSL, Docker và GPU trong container

  Nguồn tải và cách xác minh:
    - WSL: wsl.exe --web-download tải bản phát hành từ GitHub microsoft/WSL.
    - Docker Desktop: desktop.docker.com; script từ chối chạy nếu chữ ký Authenticode
      không hợp lệ hoặc người ký không phải "Docker Inc".
    - Ảnh kiểm GPU: nvcr.io/nvidia/k8s/cuda-sample:nbody (theo docs.docker.com/desktop/features/gpu).
#>
param(
    [ValidateSet("wsl", "docker", "check")]
    [string]$Step = "check",
    [string]$SetupDir = "F:\host-setup",
    [string]$DockerRoot = "F:\Docker"
)
$ErrorActionPreference = "Stop"
$InstallerUrl = "https://desktop.docker.com/win/main/amd64/Docker%20Desktop%20Installer.exe"

function Assert-DockerSignature([string]$Path) {
    $sig = Get-AuthenticodeSignature $Path
    if ($sig.Status -ne "Valid" -or $sig.SignerCertificate.Subject -notlike "CN=Docker Inc,*") {
        throw "Chữ ký của $Path không hợp lệ ($($sig.Status), $($sig.SignerCertificate.Subject)). Dừng."
    }
    Write-Host "Chữ ký hợp lệ: $($sig.SignerCertificate.Subject.Split(',')[0]); phiên bản $((Get-Item $Path).VersionInfo.ProductVersion)"
}

switch ($Step) {
    "wsl" {
        wsl.exe --install --no-distribution --web-download
        Write-Host ""
        Write-Host "Xong bước WSL. Hãy KHỞI ĐỘNG LẠI máy, rồi chạy: .\install_host_windows.ps1 -Step docker"
    }
    "docker" {
        $free = [math]::Round((Get-PSDrive ($DockerRoot.Substring(0, 1))).Free / 1GB, 1)
        if ($free -lt 60) { Write-Warning "Ổ chứa $DockerRoot chỉ còn $free GB (nên >= 60 GB cho mô hình và image)." }
        # Dù cài chương trình sang ổ khác, trình cài vẫn đòi ~3,3 GB trống trên ổ hệ thống
        # (dữ liệu ProgramData, AppData và WSL); để dưới mức này nó thoát với mã 8.
        $sysDrive = $env:SystemDrive.TrimEnd(":")
        $sysFree = [math]::Round((Get-PSDrive $sysDrive).Free / 1GB, 1)
        if ($sysFree -lt 5) {
            throw ("Ổ ${sysDrive}: chỉ còn $sysFree GB; trình cài Docker Desktop cần >= 3,3 GB " +
                "(nên để >= 10 GB). Giải phóng ổ ${sysDrive}: rồi chạy lại bước này.")
        }
        New-Item -ItemType Directory -Force $SetupDir, "$DockerRoot\wsl" | Out-Null
        $inst = Join-Path $SetupDir "DockerDesktopInstaller.exe"
        if (-not (Test-Path $inst)) {
            $ProgressPreference = "SilentlyContinue"
            Invoke-WebRequest -Uri $InstallerUrl -OutFile $inst -UseBasicParsing
        }
        Assert-DockerSignature $inst
        $installArgs = @(
            "install", "--quiet", "--accept-license", "--backend=wsl-2",
            "--installation-dir=$DockerRoot\Program",
            "--wsl-default-data-root=$DockerRoot\wsl"
        )
        # Trình cài giải nén ~600 MB vào TEMP: chuyển TEMP sang $SetupDir để không tốn ổ hệ thống.
        $tmp = Join-Path $SetupDir "tmp"
        New-Item -ItemType Directory -Force $tmp | Out-Null
        $oldTemp, $oldTmp = $env:TEMP, $env:TMP
        $env:TEMP, $env:TMP = $tmp, $tmp
        try {
            $p = Start-Process -FilePath $inst -ArgumentList $installArgs -Wait -PassThru
        } finally {
            $env:TEMP, $env:TMP = $oldTemp, $oldTmp
        }
        if ($p.ExitCode -ne 0) {
            $log = Join-Path $env:LOCALAPPDATA "Docker\log\host\DockerDesktopInstaller.exe.log"
            throw "Trình cài Docker Desktop trả mã $($p.ExitCode). Xem dòng [E] cuối trong $log"
        }
        # Người dùng hiện tại cần thuộc nhóm docker-users để dùng docker không cần quyền admin.
        $user = "$env:USERDOMAIN\$env:USERNAME"
        $members = (Get-LocalGroupMember -Group "docker-users" -ErrorAction SilentlyContinue).Name
        if ($members -notcontains $user) { Add-LocalGroupMember -Group "docker-users" -Member $user }
        Write-Host ""
        Write-Host "Đã cài Docker Desktop vào $DockerRoot\Program, dữ liệu WSL ở $DockerRoot\wsl."
        Write-Host "Đăng xuất/đăng nhập lại (để nhận nhóm docker-users), mở Docker Desktop một lần,"
        Write-Host "rồi chạy: .\install_host_windows.ps1 -Step check"
    }
    "check" {
        wsl.exe --version
        docker version
        docker info --format "Docker root: {{.DockerRootDir}}  |  OS: {{.OperatingSystem}}"
        docker run --rm --gpus=all nvcr.io/nvidia/k8s/cuda-sample:nbody nbody -gpu -benchmark
    }
}
