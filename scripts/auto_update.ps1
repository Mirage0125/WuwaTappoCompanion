param(
    [Parameter(Mandatory = $true)][string]$InstallRoot,
    [Parameter(Mandatory = $true)][string]$ArchivePath,
    [Parameter(Mandatory = $true)][int]$ParentProcessId,
    [Parameter(Mandatory = $true)][ValidatePattern('^\d+(?:\.\d+){1,3},
    [Parameter(Mandatory = $true)][string]$RestartPython,
    [Parameter(Mandatory = $true)][string]$RestartScript,
    [Parameter(Mandatory = $true)][string]$BackupRoot,
    [Parameter(Mandatory = $true)][string]$LogPath
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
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

$stage = Join-Path ([System.IO.Path]::GetTempPath()) ("WuwaTappoUpdate_" + [guid]::NewGuid().ToString('N'))
$backup = Join-Path $BackupRoot ("v" + $ExpectedVersion + "_" + (Get-Date -Format 'yyyyMMdd_HHmmss'))
$backedUpFiles = New-Object System.Collections.Generic.List[string]
$newFiles = New-Object System.Collections.Generic.List[string]
$applyStarted = $false
$restartProcess = $null
$resultCode = 0

try {
    $InstallRoot = [System.IO.Path]::GetFullPath($InstallRoot)
    $ArchivePath = [System.IO.Path]::GetFullPath($ArchivePath)
    $RestartPython = [System.IO.Path]::GetFullPath($RestartPython)
    $RestartScript = [System.IO.Path]::GetFullPath($RestartScript)
    if (-not (Test-Path -LiteralPath $InstallRoot -PathType Container)) { throw "Папка Companion не найдена: $InstallRoot" }
    if (-not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) { throw "Архив обновления не найден: $ArchivePath" }
    if (-not (Test-Path -LiteralPath $RestartPython -PathType Leaf)) { throw "Интерпретатор Python не найден: $RestartPython" }
    if (-not (Test-Path -LiteralPath $RestartScript -PathType Leaf)) { throw "Файл запуска Companion не найден: $RestartScript" }

    Write-UpdateLog "Ожидаю завершения Companion PID=$ParentProcessId"
    $deadline = (Get-Date).AddSeconds(180)
    while (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue) {
        if ((Get-Date) -ge $deadline) { throw 'Companion не завершился за 180 секунд; файлы не изменены.' }
        Start-Sleep -Milliseconds 500
    }

    $tappo = Get-CimInstance Win32_Process -Filter "Name='WuwaTappo.exe' OR Name='Wuwa Tappo.exe'" -ErrorAction SilentlyContinue
    if ($tappo) { throw 'Wuwa Tappo всё ещё запущен. Обновление отложено; закрой Tappo и запусти Companion снова.' }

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

    Expand-Archive -LiteralPath $ArchivePath -DestinationPath $stage -Force
    $versionFile = Join-Path $stage 'VERSION.txt'
    $newEntry = Join-Path $stage 'wuwa_tappo_companion.py'
    $newUpdater = Join-Path $stage 'scripts\auto_update.ps1'
    if (-not (Test-Path -LiteralPath $versionFile -PathType Leaf) -or
        -not (Test-Path -LiteralPath $newEntry -PathType Leaf) -or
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
            Copy-Item -LiteralPath $target -Destination $backupFile -Force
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
    if ($restartProcess -and -not $restartProcess.HasExited) {
        try { Stop-Process -Id $restartProcess.Id -Force -ErrorAction SilentlyContinue } catch {}
    }
    if ($applyStarted) {
        Write-UpdateLog 'Выполняю откат изменённых файлов'
        foreach ($target in $backedUpFiles) {
            try {
                $rootPrefix = [System.IO.Path]::GetFullPath($InstallRoot).TrimEnd([char[]]@('\', '/')) + [System.IO.Path]::DirectorySeparatorChar
                $relative = $target.Substring($rootPrefix.Length)
                $backupFile = Join-Path $backup $relative
                Copy-Item -LiteralPath $backupFile -Destination $target -Force
            } catch { Write-UpdateLog ("Не удалось восстановить {0}: {1}" -f $target, $_.Exception.Message) }
        }
        foreach ($target in $newFiles) {
            try { Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue } catch {}
        }
    }
    if (-not (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue)) {
        try {
            $rollbackProcess = Start-Companion
            Write-UpdateLog "Предыдущая версия запущена после неудачи обновления; PID=$($rollbackProcess.Id)"
        } catch { Write-UpdateLog ("Не удалось перезапустить Companion: " + $_.Exception.Message) }
    }
    try {
        $shell = New-Object -ComObject WScript.Shell
        $null = $shell.Popup("Автоматическое обновление не завершилось. Companion восстановил предыдущие файлы, если установка уже началась.`n`n$message`n`nЖурнал: $LogPath", 15, 'Wuwa Tappo Companion', 16)
    } catch {}
}
finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
}
exit $resultCode
)][string]$ExpectedVersion,
    [Parameter(Mandatory = $true)][string]$RestartPython,
    [Parameter(Mandatory = $true)][string]$RestartScript,
    [Parameter(Mandatory = $true)][string]$BackupRoot,
    [Parameter(Mandatory = $true)][string]$LogPath
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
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

$stage = Join-Path ([System.IO.Path]::GetTempPath()) ("WuwaTappoUpdate_" + [guid]::NewGuid().ToString('N'))
$backup = Join-Path $BackupRoot ("v" + $ExpectedVersion + "_" + (Get-Date -Format 'yyyyMMdd_HHmmss'))
$backedUpFiles = New-Object System.Collections.Generic.List[string]
$newFiles = New-Object System.Collections.Generic.List[string]
$applyStarted = $false
$restartProcess = $null
$resultCode = 0

try {
    $InstallRoot = [System.IO.Path]::GetFullPath($InstallRoot)
    $ArchivePath = [System.IO.Path]::GetFullPath($ArchivePath)
    $RestartPython = [System.IO.Path]::GetFullPath($RestartPython)
    $RestartScript = [System.IO.Path]::GetFullPath($RestartScript)
    if (-not (Test-Path -LiteralPath $InstallRoot -PathType Container)) { throw "Папка Companion не найдена: $InstallRoot" }
    if (-not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) { throw "Архив обновления не найден: $ArchivePath" }
    if (-not (Test-Path -LiteralPath $RestartPython -PathType Leaf)) { throw "Интерпретатор Python не найден: $RestartPython" }
    if (-not (Test-Path -LiteralPath $RestartScript -PathType Leaf)) { throw "Файл запуска Companion не найден: $RestartScript" }

    Write-UpdateLog "Ожидаю завершения Companion PID=$ParentProcessId"
    $deadline = (Get-Date).AddSeconds(180)
    while (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue) {
        if ((Get-Date) -ge $deadline) { throw 'Companion не завершился за 180 секунд; файлы не изменены.' }
        Start-Sleep -Milliseconds 500
    }

    $tappo = Get-CimInstance Win32_Process -Filter "Name='WuwaTappo.exe' OR Name='Wuwa Tappo.exe'" -ErrorAction SilentlyContinue
    if ($tappo) { throw 'Wuwa Tappo всё ещё запущен. Обновление отложено; закрой Tappo и запусти Companion снова.' }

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

    Expand-Archive -LiteralPath $ArchivePath -DestinationPath $stage -Force
    $versionFile = Join-Path $stage 'VERSION.txt'
    $newEntry = Join-Path $stage 'wuwa_tappo_companion.py'
    $newUpdater = Join-Path $stage 'scripts\auto_update.ps1'
    if (-not (Test-Path -LiteralPath $versionFile -PathType Leaf) -or
        -not (Test-Path -LiteralPath $newEntry -PathType Leaf) -or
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
            Copy-Item -LiteralPath $target -Destination $backupFile -Force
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
    if ($restartProcess -and -not $restartProcess.HasExited) {
        try { Stop-Process -Id $restartProcess.Id -Force -ErrorAction SilentlyContinue } catch {}
    }
    if ($applyStarted) {
        Write-UpdateLog 'Выполняю откат изменённых файлов'
        foreach ($target in $backedUpFiles) {
            try {
                $rootPrefix = [System.IO.Path]::GetFullPath($InstallRoot).TrimEnd([char[]]@('\', '/')) + [System.IO.Path]::DirectorySeparatorChar
                $relative = $target.Substring($rootPrefix.Length)
                $backupFile = Join-Path $backup $relative
                Copy-Item -LiteralPath $backupFile -Destination $target -Force
            } catch { Write-UpdateLog ("Не удалось восстановить {0}: {1}" -f $target, $_.Exception.Message) }
        }
        foreach ($target in $newFiles) {
            try { Remove-Item -LiteralPath $target -Force -ErrorAction SilentlyContinue } catch {}
        }
    }
    if (-not (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue)) {
        try {
            $rollbackProcess = Start-Companion
            Write-UpdateLog "Предыдущая версия запущена после неудачи обновления; PID=$($rollbackProcess.Id)"
        } catch { Write-UpdateLog ("Не удалось перезапустить Companion: " + $_.Exception.Message) }
    }
    try {
        $shell = New-Object -ComObject WScript.Shell
        $null = $shell.Popup("Автоматическое обновление не завершилось. Companion восстановил предыдущие файлы, если установка уже началась.`n`n$message`n`nЖурнал: $LogPath", 15, 'Wuwa Tappo Companion', 16)
    } catch {}
}
finally {
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
}
exit $resultCode
