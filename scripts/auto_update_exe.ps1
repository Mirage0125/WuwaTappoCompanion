param(
    [Parameter(Mandatory = $true)][string]$TargetExePath,
    [Parameter(Mandatory = $true)][string]$ArchivePath,
    [Parameter(Mandatory = $true)][int]$ParentProcessId,
    [Parameter(Mandatory = $true)][string]$ExpectedVersion,
    [Parameter(Mandatory = $true)][string]$BackupRoot,
    [Parameter(Mandatory = $true)][string]$LogPath,
    [Parameter(Mandatory = $true)][string]$ReadyPath
)
$ErrorActionPreference = 'Stop'
$backupPath = $null
$replacementStarted = $false

function Start-Companion {
    # The updater is a child of the previous onefile EXE and inherits its
    # private PyInstaller environment. Mark this launch as a fresh instance.
    $previousResetValue = [Environment]::GetEnvironmentVariable('PYINSTALLER_RESET_ENVIRONMENT', 'Process')
    try {
        $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
        return Start-Process -FilePath $TargetExePath -WorkingDirectory (Split-Path -Parent $TargetExePath) -PassThru
    }
    finally {
        if ($null -eq $previousResetValue) {
            Remove-Item Env:\PYINSTALLER_RESET_ENVIRONMENT -ErrorAction SilentlyContinue
        } else {
            $env:PYINSTALLER_RESET_ENVIRONMENT = $previousResetValue
        }
    }
}

function Write-UpdateLog([string]$Message) {
    try {
        $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Message"
        Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
    } catch { }
}

try {
    if (-not (Test-Path -LiteralPath $TargetExePath -PathType Leaf)) { throw 'Installed Companion EXE was not found.' }
    if (-not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) { throw 'Downloaded update EXE was not found.' }
    [System.IO.File]::WriteAllText($ReadyPath, 'ready', [System.Text.Encoding]::ASCII)
    while (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue) {
        Start-Sleep -Milliseconds 250
    }

    $backupPath = Join-Path $BackupRoot 'previous.exe'
    New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null
    Copy-Item -LiteralPath $TargetExePath -Destination $backupPath -Force
    $replacementStarted = $true
    Copy-Item -LiteralPath $ArchivePath -Destination $TargetExePath -Force

    $newProcess = Start-Companion
    Start-Sleep -Seconds 8
    $newProcess.Refresh()
    if ($newProcess.HasExited) {
        throw "The updated Companion exited during startup (exit code $($newProcess.ExitCode))."
    }

    Remove-Item -LiteralPath $backupPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $ArchivePath -Force -ErrorAction SilentlyContinue
    Write-UpdateLog "Companion updated to v$ExpectedVersion and restarted; PID=$($newProcess.Id)"
}
catch {
    $message = $_.Exception.Message
    try { Write-UpdateLog "EXE update failed: $message" } catch { }

    if ($replacementStarted -and $backupPath -and (Test-Path -LiteralPath $backupPath -PathType Leaf)) {
        try {
            Copy-Item -LiteralPath $backupPath -Destination $TargetExePath -Force
            Write-UpdateLog 'Previous EXE restored from backup'
        } catch {
            try { Write-UpdateLog ("Could not restore previous EXE: " + $_.Exception.Message) } catch { }
        }
    }

    if (-not (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue)) {
        try {
            Start-Companion | Out-Null
            Write-UpdateLog 'Companion restarted after update failure'
        } catch {
            try { Write-UpdateLog ("Could not restart Companion: " + $_.Exception.Message) } catch { }
        }
    }
    exit 1
}
