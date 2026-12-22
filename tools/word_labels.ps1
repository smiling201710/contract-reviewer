# Xuất nhãn đánh số mà Microsoft Word hiển thị cho từng đoạn (ListFormat.ListString) ra JSON,
# để đối chiếu với NumberingResolver (tests/unit/test_numbering_word.py).
#
#   powershell -NoProfile -File tools/word_labels.ps1 -Path in.docx -Out labels.json
param(
    [Parameter(Mandatory = $true)][string]$Path,
    [Parameter(Mandatory = $true)][string]$Out
)
$ErrorActionPreference = "Stop"
$full = (Resolve-Path -LiteralPath $Path).Path
$word = New-Object -ComObject Word.Application
$word.Visible = $false
$word.DisplayAlerts = 0
$items = @()
try {
    $doc = $word.Documents.Open($full, $false, $true, $false)
    foreach ($p in $doc.Paragraphs) {
        $text = $p.Range.Text -replace "[\r\a]", ""
        $label = $p.Range.ListFormat.ListString
        if ($text.Trim().Length -gt 0 -or $label) {
            $items += [ordered]@{ text = $text; label = $label }
        }
    }
    $doc.Close($false)
}
finally {
    $word.Quit()
}
$json = ConvertTo-Json -InputObject $items -Depth 3
[IO.File]::WriteAllText($Out, $json, (New-Object Text.UTF8Encoding $false))
