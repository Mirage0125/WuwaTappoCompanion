param(
    [Parameter(Mandatory = $true)]
    [ValidatePattern('^\d+\.\d+(\.\d+){0,2}$')]
    [string]$Version
)

$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$dist = Join-Path $root 'dist'
$stage = Join-Path $dist "WuwaTappo_Companion_v$Version"

if (Test-Path $dist) {
    Remove-Item -LiteralPath $dist -Recurse -Force
}
New-Item -ItemType Directory -Path $stage -Force | Out-Null

$sourceItems = @(
    'assets', 'fonts', 'tests', 'scripts',
    'icon.png', 'icon.ico',
    'wuwa_tappo_companion.py', 'tappo_cdp.py', 'localization.py', 'update_checker.py',
    'VERSION.txt', 'README_RU.txt', 'CHANGELOG_RU.txt',
    'THIRD_PARTY_NOTICES.txt', 'PATCH_INSTRUCTIONS_RU.txt',
    'Build_EXE.bat', 'Start.bat', 'Start.vbs',
    'Launch_Tappo_Elevated.ps1', 'Cleanup_Legacy_CDP.ps1'
)
foreach ($item in $sourceItems) {
    $path = Join-Path $root $item
    if (Test-Path -LiteralPath $path) {
        Copy-Item -LiteralPath $path -Destination $stage -Recurse -Force
    }
}

if (-not (Test-Path -LiteralPath (Join-Path $root 'icon.png')) -or -not (Test-Path -LiteralPath (Join-Path $root 'icon.ico'))) {
    throw 'The application icon files icon.png and icon.ico are required for release packaging.'
}

$sourceZip = Join-Path $dist "WuwaTappo_Companion_v$Version`_Source.zip"
Compress-Archive -Path (Join-Path $stage '*') -DestinationPath $sourceZip -CompressionLevel Optimal

$patchStage = Join-Path $dist "WuwaTappo_Companion_v$Version`_Update"
New-Item -ItemType Directory -Path $patchStage -Force | Out-Null
$patchItems = @(
    'assets', 'fonts', 'icon.png', 'icon.ico',
    'wuwa_tappo_companion.py', 'tappo_cdp.py', 'localization.py', 'update_checker.py', 'VERSION.txt',
    'README_RU.txt', 'README.md', 'CHANGELOG_RU.txt', 'PATCH_INSTRUCTIONS_RU.txt',
    'tests/test_update_checker.py', 'tests/test_rounded_surfaces.py',
    'tests/test_ui_preferences.py', 'tests/test_elevation_helpers.py',
    'tests/test_font_bundle.py', 'tests/test_auto_update.py', 'tests/test_app_icon.py', 'tests/test_manual_restart.py',
    'tests/test_release_optimizations.py',
    'scripts/auto_update.ps1', 'scripts/auto_update_exe.ps1', 'scripts/restart_companion.ps1',
    'Build_EXE.bat', 'scripts/package_release.ps1'
)
foreach ($item in $patchItems) {
    $path = Join-Path $root $item
    $destination = Join-Path $patchStage $item
    $parent = Split-Path -Parent $destination
    New-Item -ItemType Directory -Path $parent -Force | Out-Null
    if (Test-Path -LiteralPath $path -PathType Container) {
        Copy-Item -LiteralPath $path -Destination $destination -Recurse -Force
    } else {
        Copy-Item -LiteralPath $path -Destination $destination -Force
    }
}
$updateZip = Join-Path $dist "WuwaTappo_Companion_v$Version`_Update.zip"
Compress-Archive -Path (Join-Path $patchStage '*') -DestinationPath $updateZip -CompressionLevel Optimal

Get-FileHash -LiteralPath $sourceZip -Algorithm SHA256 |
    ForEach-Object { "{0}  {1}" -f $_.Hash.ToLowerInvariant(), (Split-Path $sourceZip -Leaf) } |
    Set-Content -LiteralPath "$sourceZip.sha256" -Encoding ascii
Get-FileHash -LiteralPath $updateZip -Algorithm SHA256 |
    ForEach-Object { "{0}  {1}" -f $_.Hash.ToLowerInvariant(), (Split-Path $updateZip -Leaf) } |
    Set-Content -LiteralPath "$updateZip.sha256" -Encoding ascii

Write-Host "Created $sourceZip"
Write-Host "Created $updateZip"
