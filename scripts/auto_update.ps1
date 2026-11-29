param(
    [Parameter(Mandatory = $true)][string]$InstallRoot,
    [Parameter(Mandatory = $true)][string]$ArchivePath,
    [Parameter(Mandatory = $true)][ValidatePattern('^[0-9a-fA-F]{64}\z')][string]$ExpectedSha256,
    [Parameter(Mandatory = $true)][int]$ParentProcessId,
    [Parameter(Mandatory = $true)][ValidatePattern('^\d+(?:\.\d+){1,3}\z')][string]$ExpectedVersion,
    [Parameter(Mandatory = $true)][string]$RestartPython,
    [Parameter(Mandatory = $true)][string]$RestartScript,
    [Parameter(Mandatory = $true)][string]$BackupRoot,
    [Parameter(Mandatory = $true)][string]$LogPath,
    [Parameter(Mandatory = $true)][string]$ReadyPath
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$bootstrapDirectory = Split-Path -Parent $PSCommandPath
Add-Type -AssemblyName System.IO.Compression.FileSystem

function Write-UpdateLog([string]$Message) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Message"
    $parent = Split-Path -Parent $LogPath
    if ($parent) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
}

function Start-Companion {
    $quotedScript = '"' + $RestartScript.Replace('"', '\"') + '"'
    return Start-Process -FilePath $RestartPython -ArgumentList $quotedScript -WorkingDirectory $InstallRoot -PassThru
}

function Stop-CompanionProcessTree([System.Diagnostics.Process]$Process) {
    if (-not $Process) { return $true }

    try {
        $Process.Refresh()
        if ($Process.HasExited) { return $true }
    }
    catch {
        return $false
    }

    $systemRoot = $env:SystemRoot
    if (-not $systemRoot) { return $false }
    $taskkillPath = Join-Path $systemRoot 'System32\taskkill.exe'
    if (-not (Test-Path -LiteralPath $taskkillPath -PathType Leaf)) { return $false }

    try {
        $killer = Start-Process -FilePath $taskkillPath -ArgumentList @('/PID', [string]$Process.Id, '/T', '/F') -PassThru -Wait -WindowStyle Hidden
        $Process.Refresh()
        return ($killer.ExitCode -eq 0 -and $Process.HasExited)
    }
    catch {
        return $false
    }
}

function Get-FileSha256([string]$Path) {
    $sha256 = [System.Security.Cryptography.SHA256]::Create()
    $stream = $null
    try {
        $stream = [System.IO.File]::OpenRead($Path)
        return ([System.BitConverter]::ToString($sha256.ComputeHash($stream))).Replace('-', '')
    }
    finally {
        if ($stream) { $stream.Dispose() }
        $sha256.Dispose()
    }
}

function Assert-ArchiveSha256 {
    $actualSha256 = Get-FileSha256 $ArchivePath
    if ($actualSha256 -ne $ExpectedSha256) {
        throw 'Контрольная сумма Update.zip не совпала с проверенной загрузкой; установка отменена.'
    }
}

$stage = Join-Path ([System.IO.Path]::GetTempPath()) ("WuwaTappoUpdate_" + [guid]::NewGuid().ToString('N'))
$backup = Join-Path $BackupRoot ("v" + $ExpectedVersion + "_" + (Get-Date -Format 'yyyyMMdd_HHmmss'))
$backedUpFiles = New-Object System.Collections.Generic.List[string]
$newFiles = New-Object System.Collections.Generic.List[string]
$backupHashes = @{}
$applyStarted = $false
$restartProcess = $null
$sourceUpdateLock = $null
$resultCode = 0

try {
    Write-UpdateLog "PowerShell installer started; PID=$PID"

    $InstallRoot = [System.IO.Path]::GetFullPath($InstallRoot)
    $ArchivePath = [System.IO.Path]::GetFullPath($ArchivePath)
    $RestartPython = [System.IO.Path]::GetFullPath($RestartPython)
    $RestartScript = [System.IO.Path]::GetFullPath($RestartScript)
    if (-not (Test-Path -LiteralPath $InstallRoot -PathType Container)) { throw "Папка Companion не найдена: $InstallRoot" }
    if (-not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) { throw "Архив обновления не найден: $ArchivePath" }
    if (-not (Test-Path -LiteralPath $RestartPython -PathType Leaf)) { throw "Интерпретатор Python не найден: $RestartPython" }
    if (-not (Test-Path -LiteralPath $RestartScript -PathType Leaf)) { throw "Файл запуска Companion не найден: $RestartScript" }
    Assert-ArchiveSha256

    # Serialize source updates from multiple Companion instances. The lock file
    # is intentionally persistent; only the exclusive file handle represents ownership.
    New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null
    $sourceUpdateLockPath = Join-Path $BackupRoot '.source-update.lock'
    $sourceUpdateLock = [System.IO.File]::Open(
        $sourceUpdateLockPath,
        [System.IO.FileMode]::OpenOrCreate,
        [System.IO.FileAccess]::ReadWrite,
        [System.IO.FileShare]::None
    )

    # Signal readiness only after the installer has validated every launch path
    # and acquired the exclusive source-update lock.
    $readyParent = Split-Path -Parent $ReadyPath
    if ($readyParent) { New-Item -ItemType Directory -Path $readyParent -Force | Out-Null }
    [System.IO.File]::WriteAllText($ReadyPath, "ready", [System.Text.Encoding]::UTF8)
    Write-UpdateLog "Installer preflight passed; waiting for Companion shutdown"

    Write-UpdateLog "Ожидаю завершения Companion PID=$ParentProcessId"
    $deadline = (Get-Date).AddSeconds(180)
    while (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue) {
        if ((Get-Date) -ge $deadline) { throw 'Companion не завершился за 180 секунд; файлы не изменены.' }
        Start-Sleep -Milliseconds 500
    }

    # Wuwa Tappo is a separate application and may remain open while Companion
    # files are replaced. The restarted Companion restores it through its
    # elevated launcher when the pre-update settings requested a restart.

    # Recheck after the old Companion exits, immediately before reading the ZIP.
    Assert-ArchiveSha256
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    $zip = [System.IO.Compression.ZipFile]::OpenRead($ArchivePath)
    try {
        $stagePrefix = [System.IO.Path]::GetFullPath($stage).TrimEnd([char[]]@('\', '/')) + [System.IO.Path]::DirectorySeparatorChar
        foreach ($entry in $zip.Entries) {
            $name = $entry.FullName.Replace('\', '/')
            if (-not $name -or $name.StartsWith('/') -or $name -match '^[A-Za-z]:' -or ($name.Split('/') -contains '..')) {
                throw "Небезопасный путь в архиве: $name"
            }
            $destination = [System.IO.Path]::GetFullPath((Join-Path $stage $name.Replace('/', [System.IO.Path]::DirectorySeparatorChar)))
            if (-not $destination.StartsWith($stagePrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
                throw "Путь из архива выходит за пределы временной папки: $name"
            }
        }
    }
    finally { $zip.Dispose() }

    # The stage directory is new and empty; use the two-argument .NET Framework overload supported by Windows PowerShell 5.1.
    [System.IO.Compression.ZipFile]::ExtractToDirectory($ArchivePath, $stage)
    # Do not install extracted files unless the archive stayed byte-identical while expanding.
    Assert-ArchiveSha256
    $versionFile = Join-Path $stage 'VERSION.txt'
    $newEntry = Join-Path $stage 'wuwa_tappo_companion.py'
    $newCdp = Join-Path $stage 'tappo_cdp.py'
    $newLocalization = Join-Path $stage 'localization.py'
    $newLaunchHelper = Join-Path $stage 'Launch_Tappo_Elevated.ps1'
    $newCdpCleanupHelper = Join-Path $stage 'Cleanup_Legacy_CDP.ps1'
    $newUpdater = Join-Path $stage 'scripts\auto_update.ps1'
    if (-not (Test-Path -LiteralPath $versionFile -PathType Leaf) -or
        -not (Test-Path -LiteralPath $newEntry -PathType Leaf) -or
        -not (Test-Path -LiteralPath $newCdp -PathType Leaf) -or
        -not (Test-Path -LiteralPath $newLocalization -PathType Leaf) -or
        -not (Test-Path -LiteralPath $newLaunchHelper -PathType Leaf) -or
        -not (Test-Path -LiteralPath $newCdpCleanupHelper -PathType Leaf) -or
        -not (Test-Path -LiteralPath $newUpdater -PathType Leaf)) {
        throw 'Архив не содержит обязательные файлы Companion.'
    }
    $archiveVersion = (Get-Content -LiteralPath $versionFile -Raw -Encoding UTF8).Trim().TrimStart([char]0xFEFF)
    if ($archiveVersion -ne $ExpectedVersion) { throw "Версия в архиве ($archiveVersion) не совпадает с релизом ($ExpectedVersion)." }

    New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null
    New-Item -ItemType Directory -Path $backup -Force | Out-Null
    $stagePrefix = [System.IO.Path]::GetFullPath($stage).TrimEnd([char[]]@('\', '/')) + [System.IO.Path]::DirectorySeparatorChar
    $rootPrefix = [System.IO.Path]::GetFullPath($InstallRoot).TrimEnd([char[]]@('\', '/')) + [System.IO.Path]::DirectorySeparatorChar
    $files = @(Get-ChildItem -LiteralPath $stage -File -Recurse)
    if ($files.Count -eq 0) { throw 'Архив обновления пуст.' }

    $applyStarted = $true
    foreach ($file in $files) {
        $fullSource = [System.IO.Path]::GetFullPath($file.FullName)
        $relative = $fullSource.Substring($stagePrefix.Length)
        $target = [System.IO.Path]::GetFullPath((Join-Path $InstallRoot $relative))
        if (-not $target.StartsWith($rootPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "Целевой путь выходит за пределы папки Companion: $relative"
        }
        $targetParent = Split-Path -Parent $target
        New-Item -ItemType Directory -Path $targetParent -Force | Out-Null
        if (Test-Path -LiteralPath $target -PathType Leaf) {
            $backupFile = Join-Path $backup $relative
            New-Item -ItemType Directory -Path (Split-Path -Parent $backupFile) -Force | Out-Null
            Copy-Item -LiteralPath $target -Destination $backupFile -Force -ErrorAction Stop
            $originalHash = (Get-FileSha256 $target)
            $backupHash = (Get-FileSha256 $backupFile)
            if ($backupHash -ne $originalHash) {
                throw "Резервная копия файла не прошла проверку SHA-256: $relative"
            }
            $backupHashes[$target] = $backupHash
            $backedUpFiles.Add($target)
        } else {
            $newFiles.Add($target)
        }
        Copy-Item -LiteralPath $fullSource -Destination $target -Force
    }

    Write-UpdateLog "Файлы v$ExpectedVersion установлены; запускаю Companion"
    $restartProcess = Start-Companion
    Start-Sleep -Seconds 7
    $restartProcess.Refresh()
    if ($restartProcess.HasExited) { throw "Новая версия завершилась сразу после запуска (код $($restartProcess.ExitCode))." }

    Write-UpdateLog "Обновление v$ExpectedVersion успешно завершено; PID=$($restartProcess.Id)"
    Remove-Item -LiteralPath $ArchivePath -Force -ErrorAction SilentlyContinue
    $oldBackups = @(Get-ChildItem -LiteralPath $BackupRoot -Directory | Sort-Object CreationTimeUtc -Descending | Select-Object -Skip 3)
    foreach ($old in $oldBackups) { Remove-Item -LiteralPath $old.FullName -Recurse -Force -ErrorAction SilentlyContinue }
}
catch {
    $message = $_.Exception.Message
    $resultCode = 1
    Write-UpdateLog "ОШИБКА: $message"
    $rollbackErrors = New-Object System.Collections.Generic.List[string]
    $restartTreeStopped = $true
    if ($restartProcess) {
        $restartTreeStopped = Stop-CompanionProcessTree $restartProcess
        if (-not $restartTreeStopped) {
            $rollbackErrors.Add("Не удалось подтвердить остановку процесса Companion и его дочерних процессов; файлы не будут перезаписаны.")
            Write-UpdateLog 'Не удалось безопасно остановить новую копию Companion; сохраняю резервную копию без перезаписи файлов'
        }
    }

    if ($applyStarted -and $restartTreeStopped) {
        Write-UpdateLog 'Выполняю откат изменённых файлов'
    } elseif ($applyStarted) {
        Write-UpdateLog 'Откат файлов пропущен: новая копия Companion или её дочерний процесс может оставаться запущенным'
    }
    if ($applyStarted -and $restartTreeStopped) {
        foreach ($target in $backedUpFiles) {
            try {
                $rootPrefix = [System.IO.Path]::GetFullPath($InstallRoot).TrimEnd([char[]]@('\', '/')) + [System.IO.Path]::DirectorySeparatorChar
                $relative = $target.Substring($rootPrefix.Length)
                $backupFile = Join-Path $backup $relative
                if (-not (Test-Path -LiteralPath $backupFile -PathType Leaf)) {
                    throw "Резервная копия отсутствует: $backupFile"
                }
                $expectedHash = $backupHashes[$target]
                if (-not $expectedHash) {
                    throw "Для резервной копии отсутствует контрольная сумма: $backupFile"
                }
                Copy-Item -LiteralPath $backupFile -Destination $target -Force -ErrorAction Stop
                $restoredHash = (Get-FileSha256 $target)
                if ($restoredHash -ne $expectedHash) {
                    throw "Восстановленный файл не прошёл проверку SHA-256: $target"
                }
            } catch {
                $rollbackErrors.Add(("Не удалось восстановить {0}: {1}" -f $target, $_.Exception.Message))
            }
        }
        foreach ($target in $newFiles) {
            try {
                if (Test-Path -LiteralPath $target) {
                    Remove-Item -LiteralPath $target -Force -ErrorAction Stop
                }
                if (Test-Path -LiteralPath $target) {
                    throw 'Новый файл остался на месте после удаления.'
                }
            } catch {
                $rollbackErrors.Add(("Не удалось удалить новый файл {0}: {1}" -f $target, $_.Exception.Message))
            }
        }
    }

    if ($rollbackErrors.Count -gt 0) {
        Write-UpdateLog ("Откат не завершён: восстановление файлов не подтверждено. Companion оставлен закрытым; резервная копия сохранена: " + $backup)
        foreach ($rollbackError in $rollbackErrors) {
            Write-UpdateLog ("ОШИБКА ОТКАТА: " + $rollbackError)
        }
    } else {
        if ($applyStarted) {
            Write-UpdateLog 'Откат завершён; каждый восстановленный файл прошёл проверку SHA-256'
        }
        if (-not (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue)) {
            try {
                $rollbackProcess = Start-Companion
                Write-UpdateLog "Предыдущая версия запущена после неудачи обновления; PID=$($rollbackProcess.Id)"
            } catch { Write-UpdateLog ("Не удалось перезапустить Companion: " + $_.Exception.Message) }
        }
    }
    try {
        $shell = New-Object -ComObject WScript.Shell
        if ($rollbackErrors.Count -gt 0) {
            $popupMessage = "Автоматическое обновление не завершилось, и полный откат не подтверждён. Companion оставлен закрытым, чтобы не запускать файлы из смешанных версий.`n`nРезервная копия сохранена: $backup`n`n$message`n`nЖурнал: $LogPath"
        } else {
            $popupMessage = "Автоматическое обновление не завершилось. Предыдущие файлы восстановлены, если установка уже началась.`n`n$message`n`nЖурнал: $LogPath"
        }
        $null = $shell.Popup($popupMessage, 15, 'Wuwa Tappo Companion', 16)
    } catch {}
}
finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
    if ($sourceUpdateLock) {
        $sourceUpdateLock.Dispose()
        $sourceUpdateLock = $null
    }
    if ($bootstrapDirectory -and (Test-Path -LiteralPath $bootstrapDirectory -PathType Container)) {
        Remove-Item -LiteralPath $bootstrapDirectory -Recurse -Force -ErrorAction SilentlyContinue
    }
}
exit $resultCode

