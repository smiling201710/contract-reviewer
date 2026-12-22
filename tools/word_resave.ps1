# Mở tệp .docx bằng Microsoft Word rồi lưu thành tệp mới, để có mẫu kiểm thử mang đúng
# đặc điểm XML do Word sinh ra (run bị chia vụn, rsid, numbering được Word viết lại).
#
#   powershell -NoProfile -File tools/word_resave.ps1 -Path in.docx -Out in_word.docx
param(
    [Parameter(Mandatory = $true)][string]$Path,
    [Parameter(Mandatory = $true)][string]$Out
)
$ErrorActionPreference = "Stop"
$src = (Resolve-Path -LiteralPath $Path).Path
$dst = [IO.Path]::GetFullPath($Out)
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
try {
    $doc = $word.Documents.Open($src, $false, $true, $false)
    $doc.SaveAs2($dst, 16)   # 16 = wdFormatDocumentDefault (.docx)
    $doc.Close($false)
}
finally {
    $word.Quit()
}
