param(
    [Parameter(Mandatory = $true)][string]$TargetExePath,
    [Parameter(Mandatory = $true)][string]$ArchivePath,
    [Parameter(Mandatory = $true)][int]$ParentProcessId,
    [Parameter(Mandatory = $true)][ValidatePattern('^\d+(?:\.\d+){1,2}$')][string]$ExpectedVersion,
    [Parameter(Mandatory = $true)][string]$BackupRoot,
    [Parameter(Mandatory = $true)][string]$LogPath,
    [Parameter(Mandatory = $true)][string]$ReadyPath,
    [Parameter(Mandatory = $true)][string]$StatusPath
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
function Write-UpdateLog([string]$Message) {
    $line = "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] $Message"
    $parent = Split-Path -Parent $LogPath
    if ($parent) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
    Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
}
function Write-UpdateStatus([string]$Status, [string]$Stage, [string]$Detail = '') {
    $payload = @{ status = $Status; stage = $Stage; detail = $Detail; pid = $PID; time = (Get-Date).ToString('o') } | ConvertTo-Json -Compress
    [System.IO.File]::WriteAllText($StatusPath, $payload, [System.Text.UTF8Encoding]::new($false))
}
$backup = $null
$replacementStarted = $false
$restartProcess = $null
try {
    Write-UpdateLog "EXE updater script started; pid=$PID; version=$ExpectedVersion; target=$TargetExePath; archive=$ArchivePath; ready=$ReadyPath"
    Write-UpdateStatus 'helper-started' 'script-start'
    $TargetExePath = [System.IO.Path]::GetFullPath($TargetExePath)
    $ArchivePath = [System.IO.Path]::GetFullPath($ArchivePath)
    if (-not (Test-Path -LiteralPath $TargetExePath -PathType Leaf)) { throw "Установленный Companion EXE не найден: $TargetExePath" }
    if (-not (Test-Path -LiteralPath $ArchivePath -PathType Leaf)) { throw "Загруженная EXE-сборка не найдена: $ArchivePath" }
    $archiveItem = Get-Item -LiteralPath $ArchivePath
    if ($archiveItem.Length -lt 1MB) { throw 'Файл обновления слишком мал для EXE-сборки.' }
    $signature = [System.IO.File]::OpenRead($ArchivePath)
    try {
        $magic = New-Object byte[] 2
        if ($signature.Read($magic, 0, 2) -ne 2 -or $magic[0] -ne 0x4D -or $magic[1] -ne 0x5A) { throw 'Загруженный файл не имеет сигнатуру Windows EXE.' }
    } finally { $signature.Dispose() }
    $readyParent = Split-Path -Parent $ReadyPath
    if ($readyParent) { New-Item -ItemType Directory -Path $readyParent -Force | Out-Null }
    [System.IO.File]::WriteAllText($ReadyPath, 'ready', [System.Text.Encoding]::UTF8)
    Write-UpdateStatus 'ready' 'preflight'
    Write-UpdateLog "EXE updater preflight passed for v$ExpectedVersion; target=$TargetExePath"
    $deadline = (Get-Date).AddSeconds(180)
    while (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue) {
        if ((Get-Date) -ge $deadline) { throw 'Companion не завершился за 180 секунд; EXE не заменён.' }
        Start-Sleep -Milliseconds 500
    }
    $targetFull = [System.IO.Path]::GetFullPath($TargetExePath)
    $sameName = [System.IO.Path]::GetFileName($TargetExePath)
    $otherInstances = @(Get-CimInstance Win32_Process -Filter ("Name='{0}'" -f $sameName.Replace("'", "''")) -ErrorAction SilentlyContinue | Where-Object {
        $_.ProcessId -ne $ParentProcessId -and $_.ExecutablePath -and [System.IO.Path]::GetFullPath($_.ExecutablePath).Equals($targetFull, [System.StringComparison]::OrdinalIgnoreCase)
    })
    if ($otherInstances.Count -gt 0) { throw 'Обнаружен ещё один запущенный экземпляр Companion. Закрой его и повтори запуск.' }
    New-Item -ItemType Directory -Path $BackupRoot -Force | Out-Null
    $backup = Join-Path $BackupRoot ("WuwaTappoCompanion_" + (Get-Date -Format 'yyyyMMdd_HHmmss') + ".exe")
    Copy-Item -LiteralPath $TargetExePath -Destination $backup -Force
    $replacementStarted = $true
    Copy-Item -LiteralPath $ArchivePath -Destination $TargetExePath -Force
    $installed = Get-Item -LiteralPath $TargetExePath
    if ($installed.Length -ne $archiveItem.Length) { throw 'Размер установленного EXE не совпал с проверенным файлом обновления.' }
    Write-UpdateLog "EXE v$ExpectedVersion заменён; запускаю новую версию"
    $restartProcess = Start-Process -FilePath $TargetExePath -WorkingDirectory (Split-Path -Parent $TargetExePath) -PassThru
    Start-Sleep -Seconds 8
    $restartProcess.Refresh()
    if ($restartProcess.HasExited) { throw "Новая версия завершилась сразу после запуска (код $($restartProcess.ExitCode))." }
    Write-UpdateStatus 'success' 'restart' ("PID=" + $restartProcess.Id)
    Write-UpdateLog "Автоматическое обновление EXE до v$ExpectedVersion успешно завершено; PID=$($restartProcess.Id)"
    Remove-Item -LiteralPath $ArchivePath -Force -ErrorAction SilentlyContinue
    $oldBackups = @(Get-ChildItem -LiteralPath $BackupRoot -Filter '*.exe' -File | Sort-Object CreationTimeUtc -Descending | Select-Object -Skip 3)
    foreach ($old in $oldBackups) { Remove-Item -LiteralPath $old.FullName -Force -ErrorAction SilentlyContinue }
}
catch {
    $message = $_.Exception.Message
    try { Write-UpdateStatus 'error' 'update' $message } catch { }
    Write-UpdateLog "ОШИБКА EXE-обновления: $message"
    if ($restartProcess -and -not $restartProcess.HasExited) { try { Stop-Process -Id $restartProcess.Id -Force -ErrorAction SilentlyContinue } catch {} }
    if ($replacementStarted -and $backup -and (Test-Path -LiteralPath $backup -PathType Leaf)) {
        try {
            Copy-Item -LiteralPath $backup -Destination $TargetExePath -Force
            Write-UpdateLog 'Предыдущий EXE восстановлен из резервной копии'
        } catch { Write-UpdateLog ("Не удалось восстановить предыдущий EXE: " + $_.Exception.Message) }
    }
    if (-not (Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue)) {
        try {
            $restartProcess = Start-Process -FilePath $TargetExePath -WorkingDirectory (Split-Path -Parent $TargetExePath) -PassThru
            Write-UpdateLog "Запущена текущая версия Companion после ошибки; PID=$($restartProcess.Id)"
        } catch { Write-UpdateLog ("Не удалось перезапустить Companion: " + $_.Exception.Message) }
    }
    try {
        $shell = New-Object -ComObject WScript.Shell
        $popupText = "Автоматическое обновление Companion не завершилось. Предыдущий EXE восстановлен, если замена уже началась." + [Environment]::NewLine + [Environment]::NewLine + $message + [Environment]::NewLine + [Environment]::NewLine + "Журнал: " + $LogPath
        $null = $shell.Popup($popupText, 15, 'Wuwa Tappo Companion', 16)
    } catch {}
    exit 1
}
