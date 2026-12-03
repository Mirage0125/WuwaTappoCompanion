param(
    [Parameter(Mandatory = $true)][string]$TargetExePath,
    [Parameter(Mandatory = $true)][string]$ArchivePath,
    [Parameter(Mandatory = $true)][string]$ExpectedSha256,
    [Parameter(Mandatory = $true)][long]$ExpectedSize,
    [Parameter(Mandatory = $true)][int]$ParentProcessId,
    [Parameter(Mandatory = $true)][string]$ExpectedVersion,
    [Parameter(Mandatory = $true)][string]$BackupRoot,
    [Parameter(Mandatory = $true)][string]$LogPath,
    [Parameter(Mandatory = $true)][string]$ReadyPath
)

$ErrorActionPreference = 'Stop'
$backupPath = $null
$incomingPath = "$TargetExePath.incoming"
$rollbackPath = "$TargetExePath.rollback"
$targetMovedAside = $false
$replacementStarted = $false
$newProcess = $null

function Write-UpdateLog([string]$Message) {
    try {
        $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Message"
        Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
    } catch { }
}

function Assert-ExecutableFile(
    [string]$Path,
    [string]$ExpectedHash,
    [long]$ExpectedLength
) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "Executable file was not found: $Path"
    }

    $file = Get-Item -LiteralPath $Path
    if ($file.Length -ne $ExpectedLength) {
        throw "Executable size mismatch for $Path"
    }
    if ($file.Length -lt 1048576) {
        throw "Executable is smaller than the minimum accepted size"
    }

    $stream = [System.IO.File]::OpenRead($Path)
    try {
        $signature = New-Object byte[] 2
        if ($stream.Read($signature, 0, 2) -ne 2) {
            throw "Could not read executable signature: $Path"
        }
        if ($signature[0] -ne 0x4D -or $signature[1] -ne 0x5A) {
            throw "Executable signature is not MZ: $Path"
        }
    }
    finally {
        $stream.Dispose()
    }

    $actualHash = (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
    if ($actualHash -ne $ExpectedHash) {
        throw "Executable SHA-256 mismatch for $Path"
    }
}

function Start-Companion {
    # The updater inherits the old onefile process environment. Do not pass its
    # temporary Tcl/Tk paths to the replacement process after the old app exits.
    $environmentNames = @('TCL_LIBRARY', 'TK_LIBRARY', 'TCLLIBPATH')
    $previousValues = @{}
    foreach ($name in $environmentNames) {
        $previousValues[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    }
    $previousResetValue = [Environment]::GetEnvironmentVariable('PYINSTALLER_RESET_ENVIRONMENT', 'Process')

    try {
        $env:PYINSTALLER_RESET_ENVIRONMENT = '1'
        foreach ($name in $environmentNames) {
            [Environment]::SetEnvironmentVariable($name, $null, 'Process')
        }

        return Start-Process -FilePath $TargetExePath -WorkingDirectory (Split-Path -Parent $TargetExePath) -PassThru
    }
    finally {
        if ($null -eq $previousResetValue) {
            [Environment]::SetEnvironmentVariable('PYINSTALLER_RESET_ENVIRONMENT', $null, 'Process')
        }
        else {
            [Environment]::SetEnvironmentVariable('PYINSTALLER_RESET_ENVIRONMENT', $previousResetValue, 'Process')
        }

        foreach ($name in $environmentNames) {
            [Environment]::SetEnvironmentVariable($name, $previousValues[$name], 'Process')
        }
    }
}

function Wait-ForCompanionWindow([System.Diagnostics.Process]$Process, [int]$TimeoutSeconds = 35) {
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)

    while ((Get-Date) -lt $deadline) {
        $Process.Refresh()
        if ($Process.HasExited) {
            throw "The updated Companion exited during startup (exit code $($Process.ExitCode))."
        }

        $windowHandle = $Process.MainWindowHandle
        $windowTitle = $Process.MainWindowTitle
        if ($windowHandle -ne [IntPtr]::Zero -and $windowTitle -like 'Wuwa Tappo Companion v*') {
            return
        }

        Start-Sleep -Milliseconds 500
    }

    $Process.Refresh()
    if ($Process.HasExited) {
        throw "The updated Companion exited during startup (exit code $($Process.ExitCode))."
    }
    throw "The updated Companion did not show its main window within $TimeoutSeconds seconds."
}

try {
    if ($ExpectedSha256 -notmatch '^[A-Fa-f0-9]{64}$') {
        throw 'Expected SHA-256 value is invalid.'
    }
    if ($ExpectedSize -lt 1048576) {
        throw 'Expected executable size is below the minimum accepted size.'
    }

    if (-not (Test-Path -LiteralPath $TargetExePath -PathType Leaf)) {
        throw 'Installed Companion EXE was not found.'
    }

    # The Python downloader has already verified the published GitHub checksum.
    # Validate that exact file again before shutting down the currently running app.
    Assert-ExecutableFile -Path $ArchivePath -ExpectedHash $ExpectedSha256 -ExpectedLength $ExpectedSize

    [System.IO.File]::WriteAllText($ReadyPath, 'ready', [System.Text.Encoding]::ASCII)

    $parentDeadline = (Get-Date).AddSeconds(35)
    while (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue) {
        if ((Get-Date) -ge $parentDeadline) {
            throw 'Timed out waiting for the previous Companion process to close.'
        }
        Start-Sleep -Milliseconds 250
    }

    New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null
    $backupPath = Join-Path $BackupRoot 'previous.exe'
    Remove-Item -LiteralPath $backupPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $incomingPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $rollbackPath -Force -ErrorAction SilentlyContinue

    $previousHash = (Get-FileHash -LiteralPath $TargetExePath -Algorithm SHA256).Hash
    Copy-Item -LiteralPath $TargetExePath -Destination $backupPath -Force
    $backupHash = (Get-FileHash -LiteralPath $backupPath -Algorithm SHA256).Hash
    if ($backupHash -ne $previousHash) {
        throw 'Backup verification failed; the installed EXE was not changed.'
    }

    # Stage beside the destination so the final rename stays on the same volume.
    Copy-Item -LiteralPath $ArchivePath -Destination $incomingPath -Force
    Assert-ExecutableFile -Path $incomingPath -ExpectedHash $ExpectedSha256 -ExpectedLength $ExpectedSize

    Move-Item -LiteralPath $TargetExePath -Destination $rollbackPath
    $targetMovedAside = $true
    Move-Item -LiteralPath $incomingPath -Destination $TargetExePath
    $replacementStarted = $true

    $newProcess = Start-Companion
    Wait-ForCompanionWindow -Process $newProcess -TimeoutSeconds 35

    Remove-Item -LiteralPath $rollbackPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $backupPath -Force -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $ArchivePath -Force -ErrorAction SilentlyContinue
    Write-UpdateLog "Companion updated to v$ExpectedVersion and its main window became available; PID=$($newProcess.Id)"
    Write-Output "Companion updated to v$ExpectedVersion."
}
catch {
    $message = $_.Exception.Message
    Write-UpdateLog "EXE update failed: $message"
    Write-Output "EXE update failed: $message"

    if ($newProcess) {
        try {
            $newProcess.Refresh()
            if (-not $newProcess.HasExited) {
                Stop-Process -Id $newProcess.Id -Force -ErrorAction SilentlyContinue
                $newProcess.WaitForExit(5000) | Out-Null
            }
        } catch { }
    }

    if ($targetMovedAside -or $replacementStarted) {
        try {
            if (Test-Path -LiteralPath $TargetExePath -PathType Leaf) {
                Remove-Item -LiteralPath $TargetExePath -Force
            }

            $restored = $false
            if (Test-Path -LiteralPath $rollbackPath -PathType Leaf) {
                try {
                    Move-Item -LiteralPath $rollbackPath -Destination $TargetExePath
                    $restored = $true
                }
                catch {
                    Write-UpdateLog ("Could not move rollback file; trying verified backup: " + $_.Exception.Message)
                }
            }

            if (-not $restored -and $backupPath -and (Test-Path -LiteralPath $backupPath -PathType Leaf)) {
                Copy-Item -LiteralPath $backupPath -Destination $TargetExePath -Force
                $restored = $true
            }

            if (-not $restored) {
                throw 'No verified previous EXE is available for rollback.'
            }

            Write-UpdateLog 'Previous EXE restored from backup'
            Write-Output 'Previous EXE restored from backup.'
        }
        catch {
            Write-UpdateLog ("Could not restore previous EXE: " + $_.Exception.Message)
            Write-Output ("Could not restore previous EXE: " + $_.Exception.Message)
        }
    }

    Remove-Item -LiteralPath $incomingPath -Force -ErrorAction SilentlyContinue

    if (-not (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue)) {
        try {
            if (Test-Path -LiteralPath $TargetExePath -PathType Leaf) {
                Start-Companion | Out-Null
                Write-UpdateLog 'Companion restarted after update failure'
                Write-Output 'Companion restarted after update failure.'
            }
        }
        catch {
            Write-UpdateLog ("Could not restart Companion: " + $_.Exception.Message)
            Write-Output ("Could not restart Companion: " + $_.Exception.Message)
        }
    }

    exit 1
}
