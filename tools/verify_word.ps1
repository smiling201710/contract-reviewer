# Mở tệp .docx bằng Microsoft Word (chỉ đọc), ghi số comment và phạm vi neo của từng comment
# ra JSON UTF-8. Dùng để kiểm chứng tiêu chí "Word mở không lỗi, comment đúng đoạn" (M3).
#
#   powershell -NoProfile -File tools/verify_word.ps1 -Path out.docx -Out result.json
param(
    [Parameter(Mandatory = $true)][string]$Path,
    [Parameter(Mandatory = $true)][string]$Out
)
$ErrorActionPreference = "Stop"
$full = (Resolve-Path -LiteralPath $Path).Path
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
$result = [ordered]@{ path = $full; opened = $false; comments = @(); paragraphs = 0; error = $null }
try {
    # Open(FileName, ConfirmConversions, ReadOnly, AddToRecentFiles, ..., Visible, OpenAndRepair=false)
    $doc = $word.Documents.Open($full, $false, $true, $false)
    $result.opened = $true
    $result.paragraphs = $doc.Paragraphs.Count
    foreach ($c in $doc.Comments) {
        $result.comments += [ordered]@{
            scope  = $c.Scope.Text
            text   = $c.Range.Text
            author = $c.Author
        }
    }
    $doc.Close($false)
}
catch {
    $result.error = $_.Exception.Message
}
finally {
    $word.Quit()
}
$json = $result | ConvertTo-Json -Depth 4
[IO.File]::WriteAllText($Out, $json, (New-Object Text.UTF8Encoding $false))
