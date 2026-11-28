param([Parameter(Mandatory=$true)][string]$Version)
$ErrorActionPreference = 'Stop'
$patchPartsDir = ".github/patches/v$Version.parts"
$logoPartsDir = "assets/logo-chunks/v$Version"
$patchPath = ".github/patches/v$Version.patch"
function Join-Base64Parts([string]$Directory) {
    if (-not (Test-Path -LiteralPath $Directory)) { throw "Missing release chunks: $Directory" }
    $files = @(Get-ChildItem -LiteralPath $Directory -Filter '*.b64' -File | Sort-Object Name)
    if ($files.Count -eq 0) { throw "No release chunks found: $Directory" }
    return (($files | ForEach-Object { (Get-Content -LiteralPath $_.FullName -Raw).Trim() }) -join '')
}
$patchGzip = [Convert]::FromBase64String((Join-Base64Parts $patchPartsDir))
$logoBytes = [Convert]::FromBase64String((Join-Base64Parts $logoPartsDir))
$input = [System.IO.MemoryStream]::new($patchGzip)
$gzip = [System.IO.Compression.GZipStream]::new($input, [System.IO.Compression.CompressionMode]::Decompress)
$output = [System.IO.MemoryStream]::new()
$gzip.CopyTo($output)
[System.IO.File]::WriteAllBytes($patchPath, $output.ToArray())
[System.IO.File]::WriteAllBytes('assets/WuwaTappoLogo.png', $logoBytes)
$gzip.Dispose(); $input.Dispose(); $output.Dispose()
git apply $patchPath
if ($LASTEXITCODE -ne 0) { throw 'git apply failed.' }
Remove-Item -LiteralPath $patchPath -Force
Remove-Item -LiteralPath $patchPartsDir -Recurse -Force
Remove-Item -LiteralPath $logoPartsDir -Recurse -Force
git add -A
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
git commit -m "Apply source patch for v$Version"
if ($LASTEXITCODE -ne 0) { throw 'git commit failed.' }
git push
if ($LASTEXITCODE -ne 0) { throw 'git push failed.' }