param(
    [Parameter(Mandatory = $true)]
    [int]$ParentProcessId,

    [Parameter(Mandatory = $true)]
    [string]$ExecutablePath,

    [Parameter(Mandatory = $true)]
    [string]$WorkingDirectory,

    [Parameter(Mandatory = $false)]
    [string]$ArgumentLine = "",

    [Parameter(Mandatory = $true)]
    [string]$ReadyPath,

    [Parameter(Mandatory = $true)]
    [string]$LogPath
)

$ErrorActionPreference = 'Stop'

function Write-RestartLog([string]$Message) {
    $line = "[{0}] {1}" -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.fff'), $Message
    try {
        $parent = Split-Path -Parent $LogPath
        if ($parent -and -not (Test-Path -LiteralPath $parent)) {
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
        }
        Add-Content -LiteralPath $LogPath -Value $line -Encoding UTF8
    } catch { }
}

try {
    $ExecutablePath = [System.IO.Path]::GetFullPath($ExecutablePath)
    $WorkingDirectory = [System.IO.Path]::GetFullPath($WorkingDirectory)
    $ReadyPath = [System.IO.Path]::GetFullPath($ReadyPath)

    if (-not (Test-Path -LiteralPath $ExecutablePath -PathType Leaf)) {
        throw "Исполняемый файл Companion не найден: $ExecutablePath"
    }
    if (-not (Test-Path -LiteralPath $WorkingDirectory -PathType Container)) {
        throw "Рабочая папка Companion не найдена: $WorkingDirectory"
    }

    $parentProcess = Get-Process -Id $ParentProcessId -ErrorAction Stop
    $readyDirectory = Split-Path -Parent $ReadyPath
    if ($readyDirectory -and -not (Test-Path -LiteralPath $readyDirectory)) {
        New-Item -ItemType Directory -Path $readyDirectory -Force | Out-Null
    }
    [System.IO.File]::WriteAllText(
        $ReadyPath,
        "ready",
        [System.Text.UTF8Encoding]::new($false)
    )
    Write-RestartLog "Restart helper ready; waiting for Companion PID=$ParentProcessId"

    if (-not $parentProcess.WaitForExit(60000)) {
        throw "Companion PID=$ParentProcessId не завершился за 60 секунд; новая копия не запущена."
    }

    $newProcess = Start-Process -FilePath $ExecutablePath -ArgumentList $ArgumentLine -WorkingDirectory $WorkingDirectory -PassThru
    Start-Sleep -Seconds 5
    $newProcess.Refresh()
    if ($newProcess.HasExited) {
        throw "Новый процесс Companion завершился сразу после запуска (код $($newProcess.ExitCode))."
    }
    Write-RestartLog "Manual Companion restart succeeded; PID=$($newProcess.Id)"
}
catch {
    $message = $_.Exception.Message
    Write-RestartLog "Manual Companion restart failed: $message"
    try {
        $shell = New-Object -ComObject WScript.Shell
        $null = $shell.Popup(
            "Не удалось перезапустить Wuwa Tappo Companion." +
            [Environment]::NewLine + [Environment]::NewLine + $message +
            [Environment]::NewLine + [Environment]::NewLine + "Журнал: " + $LogPath,
            15,
            "Wuwa Tappo Companion",
            16
        )
    } catch { }
    exit 1
}
