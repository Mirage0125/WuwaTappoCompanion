[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][ValidateSet('HKLM','HKCU')][string]$Hive,
    [Parameter(Mandatory = $true)][string]$ExpectedValue
)

$ErrorActionPreference = 'Stop'
$subKey = 'Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments'
$valueName = 'WuwaTappo.exe'
$base = if ($Hive -eq 'HKLM') { 'HKLM:' } else { 'HKCU:' }
$registryPath = Join-Path $base $subKey

try {
    if ($ExpectedValue -notmatch '^--remote-debugging-port=([1-9][0-9]{0,4})$') {
        throw 'Ожидаемое значение не соответствует точному формату старой настройки Companion. Ничего не удалено.'
    }
    $port = [int]$Matches[1]
    if ($port -lt 1 -or $port -gt 65535) {
        throw 'Номер порта вне допустимого диапазона. Ничего не удалено.'
    }
    $runningTappo = @(Get-Process -Name 'WuwaTappo', 'Wuwa Tappo' -ErrorAction SilentlyContinue)
    if ($runningTappo.Count -gt 0) {
        $runningIds = [string]::Join(',', [string[]]@($runningTappo | ForEach-Object { [string]$_.Id }))
        throw "Wuwa Tappo сейчас запущен (PID: $runningIds). Очистка отменена, чтобы не нарушить активное CDP-подключение. Закрой Tappo и повтори проверку."
    }
    if (-not (Test-Path -LiteralPath $registryPath)) {
        throw 'Раздел уже отсутствует. Ничего не удалено.'
    }
    $key = Get-ItemProperty -LiteralPath $registryPath -ErrorAction Stop
    $property = $key.PSObject.Properties[$valueName]
    if ($null -eq $property) {
        throw 'Значение WuwaTappo.exe уже отсутствует. Ничего не удалено.'
    }
    if ([string]$property.Value -cne $ExpectedValue) {
        throw 'Значение изменилось после проверки. Из соображений безопасности удаление отменено.'
    }

    Remove-ItemProperty -LiteralPath $registryPath -Name $valueName -ErrorAction Stop
    $after = Get-ItemProperty -LiteralPath $registryPath -ErrorAction SilentlyContinue
    if ($null -ne $after -and $null -ne $after.PSObject.Properties[$valueName]) {
        throw 'Проверка после удаления не пройдена: значение всё ещё существует.'
    }

    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show(
        "$Hive`:\$subKey`n`nУдалено только значение $valueName = $ExpectedValue. Остальные параметры реестра не затронуты.",
        'Wuwa Tappo Companion — очистка завершена',
        [System.Windows.MessageBoxButton]::OK,
        [System.Windows.MessageBoxImage]::Information
    ) | Out-Null
}
catch {
    try {
        Add-Type -AssemblyName PresentationFramework -ErrorAction Stop
        [System.Windows.MessageBox]::Show(
            $_.Exception.Message,
            'Wuwa Tappo Companion — очистка не выполнена',
            [System.Windows.MessageBoxButton]::OK,
            [System.Windows.MessageBoxImage]::Warning
        ) | Out-Null
    } catch {}
    exit 1
}
