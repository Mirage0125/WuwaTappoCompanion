[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$ExecutablePath,
    [Parameter(Mandatory = $true)][ValidateRange(1, 65535)][int]$Port,
    [Parameter(Mandatory = $true)][string]$StatusPath,
    [Parameter(Mandatory = $true)][string]$DiagnosticPath,
    [string]$CloseProcessIds = ''
)

$ErrorActionPreference = 'Stop'
$registryPath = 'Software\Policies\Microsoft\Edge\WebView2\AdditionalBrowserArguments'
$valueName = 'WuwaTappo.exe'
$expectedValue = "--remote-debugging-port=$Port"
$registryValueWritten = $false
$process = $null
$launchError = $null
$failureStatus = 'error'
$cleanupResult = 'not-needed'
$registryRoot = $null
$script:CdpEndpointResponded = $false
$script:LastCdpTargetSummary = 'цели CDP пока не получены'

function Write-HelperTrace([string]$Message) {
    $line = "[{0}] PID={1} {2}{3}" -f (Get-Date).ToString('yyyy-MM-dd HH:mm:ss.fff'), $PID, $Message, [Environment]::NewLine
    try {
        $diagParent = Split-Path -Parent $DiagnosticPath
        if (-not (Test-Path -LiteralPath $diagParent)) {
            [System.IO.Directory]::CreateDirectory($diagParent) | Out-Null
        }
        [System.IO.File]::AppendAllText($DiagnosticPath, $line, [System.Text.Encoding]::UTF8)
    }
    catch {
        try {
            [System.IO.File]::AppendAllText("$StatusPath.trace", $line, [System.Text.Encoding]::UTF8)
        } catch { }
    }
}

function Write-LaunchStatus([hashtable]$Data) {
    try {
        $parent = Split-Path -Parent $StatusPath
        if (-not (Test-Path -LiteralPath $parent)) {
            [System.IO.Directory]::CreateDirectory($parent) | Out-Null
        }
        $temporary = "$StatusPath.tmp"
        $json = $Data | ConvertTo-Json -Compress
        [System.IO.File]::WriteAllText($temporary, $json, [System.Text.UTF8Encoding]::new($false))
        Move-Item -LiteralPath $temporary -Destination $StatusPath -Force
        Write-HelperTrace ("STATUS written: " + [string]$Data.status)
        return $true
    }
    catch {
        Write-HelperTrace ("STATUS WRITE FAILED: " + $_.Exception.Message)
        return $false
    }
}

function Get-TargetField($Target, [string]$Name) {
    if ($null -eq $Target) { return $null }
    if ($Target -is [System.Collections.IDictionary]) {
        return $Target[$Name]
    }
    $property = $Target.PSObject.Properties[$Name]
    if ($null -ne $property) { return $property.Value }
    return $null
}

function Get-TargetStrings($Value) {
    $result = New-Object System.Collections.ArrayList
    if ($null -eq $Value) { return }
    if ($Value -is [string]) {
        if (-not [string]::IsNullOrWhiteSpace($Value)) { [void]$result.Add($Value.Trim()) }
    }
    elseif ($Value -is [System.Collections.IEnumerable]) {
        foreach ($item in $Value) {
            if ($item -is [string] -and -not [string]::IsNullOrWhiteSpace($item)) {
                [void]$result.Add($item.Trim())
            }
        }
    }
    else {
        $text = [string]$Value
        if (-not [string]::IsNullOrWhiteSpace($text)) { [void]$result.Add($text.Trim()) }
    }
    return $result.ToArray()
}

function Test-TappoCdpPage([int]$CandidatePort) {
    $script:LastCdpProbe = 'порт пока не отвечает'
    $response = $null
    $reader = $null
    try {
        $request = [System.Net.HttpWebRequest]::Create("http://127.0.0.1:$CandidatePort/json/list")
        $request.Proxy = $null
        $request.Timeout = 1800
        $request.ReadWriteTimeout = 1800
        $response = $request.GetResponse()
        $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
        $body = $reader.ReadToEnd()
        # Preserve the running app if discovery JSON parsing fails after the endpoint answered.
        $script:CdpEndpointResponded = $true

        # Use the .NET Framework JSON serializer instead of pipeline-based
        # ConvertFrom-Json. Windows PowerShell 5.1 can enumerate/flatten nested
        # JSON arrays, which made a real `type: "page"` arrive as `"page page"`.
        Add-Type -AssemblyName System.Web.Extensions -ErrorAction Stop
        $serializer = New-Object System.Web.Script.Serialization.JavaScriptSerializer
        $serializer.MaxJsonLength = 4194304
        $parsed = $serializer.DeserializeObject($body)

        $targets = @()
        if ($parsed -is [System.Array]) {
            $targets = $parsed
        }
        elseif ($parsed -is [System.Collections.IDictionary]) {
            foreach ($wrapperName in @('targetInfos', 'targets', 'result')) {
                if ($parsed.Contains($wrapperName) -and $parsed[$wrapperName] -is [System.Array]) {
                    $targets = $parsed[$wrapperName]
                    break
                }
            }
            if ($targets.Count -eq 0 -and $parsed.Contains('type')) {
                $targets = @($parsed)
            }
        }
        elseif ($null -ne $parsed) {
            $targets = @($parsed)
        }

        $pageCount = 0
        $localPageCount = 0
        $summaries = New-Object System.Collections.ArrayList

        foreach ($target in $targets) {
            if ($null -eq $target) { continue }
            $typeValues = @(Get-TargetStrings (Get-TargetField $target 'type'))
            $typeTokens = New-Object System.Collections.ArrayList
            foreach ($typeValue in $typeValues) {
                foreach ($token in ($typeValue -split '[\s,;]+')) {
                    if (-not [string]::IsNullOrWhiteSpace($token)) { [void]$typeTokens.Add($token) }
                }
            }
            $isPage = $typeTokens -contains 'page'
            $typeSummary = if ($typeValues.Count -gt 0) { [string]::Join(',', $typeValues) } else { '(тип не указан)' }

            $urlValues = @(Get-TargetStrings (Get-TargetField $target 'url'))
            $origin = '(URL не указана)'
            $isTauriMainPage = $false
            foreach ($candidateUrl in $urlValues) {
                try {
                    $pageUri = [Uri]$candidateUrl
                    if (-not [string]::IsNullOrEmpty($pageUri.Scheme)) {
                        $origin = ($pageUri.Scheme + '://' + $pageUri.Host)
                        # WebView2/Tauri builds have returned an inconsistent
                        # `type` field through CDP discovery. The canonical
                        # tauri.localhost origin plus a matching local page
                        # WebSocket is a stronger signal than that field.
                        $hasExplicitNonPageType = ($typeTokens.Count -gt 0 -and -not $isPage)
                        if (($pageUri.Host -ieq 'tauri.localhost') -and ($pageUri.Scheme -in @('http', 'https')) -and -not $hasExplicitNonPageType) {
                            $isTauriMainPage = $true
                        }
                        break
                    }
                } catch { }
            }

            $webSocketValues = @(Get-TargetStrings (Get-TargetField $target 'webSocketDebuggerUrl'))
            $matchedSocket = $false
            $socketSummary = '(WebSocket не указан)'
            foreach ($socketValue in $webSocketValues) {
                $wsHost = ''
                $wsPort = -1
                $wsValid = $false
                try {
                    $wsUri = [Uri]$socketValue
                    $wsHost = $wsUri.Host.ToLowerInvariant()
                    $wsPort = $wsUri.Port
                    $isLoopback = $wsUri.IsLoopback -or ($wsHost -in @('127.0.0.1', 'localhost', '::1', '[::1]'))
                    $wsValid = ($wsUri.Scheme -eq 'ws' -and $isLoopback -and $wsPort -eq $CandidatePort)
                } catch { }
                $socketSummary = "wsHost=$wsHost wsPort=$wsPort"
                if ($wsValid) {
                    $matchedSocket = $true
                    break
                }
            }

            $isPageCandidate = ($isPage -or $isTauriMainPage)
            if ($isPageCandidate) {
                $pageCount++
                if ($matchedSocket) {
                    $localPageCount++
                    $pageKind = if ($isPage) { 'page' } else { 'tauri-origin' }
                    [void]$summaries.Add("$pageKind origin=$origin ws=loopback:$CandidatePort")
                    $script:LastCdpTargetSummary = "$pageKind origin=$origin ws=loopback:$CandidatePort"
                    $script:LastCdpProbe = 'CDP отвечает; найдена страница Tauri с WebSocket на назначенном локальном порту; Companion проверит интерфейс Tappo'
                    return $true
                }
                [void]$summaries.Add("page origin=$origin $socketSummary")
            }
            else {
                [void]$summaries.Add("type=$typeSummary origin=$origin $socketSummary")
            }
        }

        $script:LastCdpTargetSummary = if ($summaries.Count -gt 0) { [string]::Join('; ', [string[]]$summaries.ToArray()) } else { 'список CDP-целей пуст' }
        $script:LastCdpProbe = "CDP отвечает; targets=$($targets.Count), pageTargets=$pageCount, localPageTargets=$localPageCount; $script:LastCdpTargetSummary"
    } catch { $script:LastCdpProbe = 'ошибка HTTP/CDP discovery: ' + $_.Exception.Message }
    finally {
        if ($null -ne $reader) { $reader.Dispose() }
        if ($null -ne $response) { $response.Dispose() }
    }
    return $false
}

function Close-ExistingTappoNormally([string]$ProcessIdCsv) {
    if ([string]::IsNullOrWhiteSpace($ProcessIdCsv)) { return }

    $targetIds = @($ProcessIdCsv.Split(',') | ForEach-Object {
        $parsed = 0
        if ([int]::TryParse($_, [ref]$parsed) -and $parsed -gt 0) { $parsed }
    } | Select-Object -Unique)
    if ($targetIds.Count -eq 0) {
        throw 'Не удалось определить PID внешнего Wuwa Tappo для штатного закрытия.'
    }

    Write-HelperTrace ("Graceful close requested for external Tappo PIDs: " + [string]::Join(',', [string[]]$targetIds))
    if (-not ('TappoGracefulWindowCloser' -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class TappoGracefulWindowCloser {
    private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll", SetLastError=true)]
    private static extern bool EnumWindows(EnumWindowsProc callback, IntPtr lParam);
    [DllImport("user32.dll", SetLastError=true)]
    private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
    [DllImport("user32.dll", SetLastError=true)]
    private static extern bool PostMessageW(IntPtr hWnd, uint message, IntPtr wParam, IntPtr lParam);

    public static int RequestCloseForProcess(int targetPid) {
        int sent = 0;
        EnumWindows(delegate(IntPtr hWnd, IntPtr lParam) {
            uint windowPid;
            GetWindowThreadProcessId(hWnd, out windowPid);
            if (windowPid == (uint)targetPid && PostMessageW(hWnd, 0x0010, IntPtr.Zero, IntPtr.Zero)) {
                sent++;
            }
            return true;
        }, IntPtr.Zero);
        return sent;
    }
}
"@ -ErrorAction Stop
    }

    $activeIds = New-Object System.Collections.ArrayList
    $closeSignals = 0
    foreach ($targetId in $targetIds) {
        $targetProcess = Get-Process -Id $targetId -ErrorAction SilentlyContinue
        if ($null -eq $targetProcess) { continue }
        if ($targetProcess.ProcessName -notin @('WuwaTappo', 'Wuwa Tappo')) {
            throw "PID $targetId больше не принадлежит Wuwa Tappo (обнаружен процесс $($targetProcess.ProcessName)); закрытие отменено."
        }
        [void]$activeIds.Add([int]$targetId)
        $sent = [TappoGracefulWindowCloser]::RequestCloseForProcess([int]$targetId)
        if ($sent -eq 0) {
            try { if ($targetProcess.CloseMainWindow()) { $sent = 1 } } catch { }
        }
        $closeSignals += $sent
        Write-HelperTrace ("Graceful WM_CLOSE requests for PID={0}: {1}" -f $targetId, $sent)
    }

    if ($activeIds.Count -eq 0) {
        Write-HelperTrace 'External Tappo exited while UAC was being confirmed; continuing with clean launch.'
        return
    }
    if ($closeSignals -eq 0) {
        $script:failureStatus = 'close-failed'
        throw 'Не удалось отправить штатный запрос закрытия Wuwa Tappo: у процесса может не быть доступного окна (в логах это отмечается как окон=0). Tappo оставлен работающим. Если окно не появляется, открой Диспетчер задач → Подробности, найди WuwaTappo.exe и заверши зависший процесс вручную, затем повтори запуск.'
    }

    $deadline = [DateTime]::UtcNow.AddSeconds(20)
    do {
        $remaining = @($activeIds | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue })
        if ($remaining.Count -eq 0) { break }
        Start-Sleep -Milliseconds 300
    } while ([DateTime]::UtcNow -lt $deadline)

    $remaining = @($activeIds | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue })
    if ($remaining.Count -gt 0) {
        $script:failureStatus = 'close-failed'
        throw ("Wuwa Tappo не завершился после штатного запроса WM_CLOSE за 20 секунд (PID: " + [string]::Join(',', [string[]]$remaining) + "). Процесс оставлен работать; принудительное завершение не выполнялось.")
    }

    $remainingTappo = @(Get-Process -Name 'WuwaTappo', 'Wuwa Tappo' -ErrorAction SilentlyContinue)
    if ($remainingTappo.Count -gt 0) {
        $script:failureStatus = 'close-failed'
        throw 'После закрытия старых PID обнаружен новый процесс Wuwa Tappo. Повторный запуск отменён, чтобы не создавать второй экземпляр.'
    }
    Write-HelperTrace 'External Tappo processes closed normally; proceeding with Companion launch.'
}

try {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $driveRoot = [System.IO.Path]::GetPathRoot($ExecutablePath)
    $driveReady = $false
    try { $driveReady = Test-Path -LiteralPath $driveRoot } catch { }
    Write-HelperTrace ("HELPER STARTED; identity=$identity; PS=$($PSVersionTable.PSVersion); executable=$ExecutablePath; drive=$driveRoot; driveVisible=$driveReady; status=$StatusPath")
    [void](Write-LaunchStatus @{ status = 'helper-started'; port = $Port; time = (Get-Date).ToString('o') })
    if (-not (Test-Path -LiteralPath $ExecutablePath -PathType Leaf)) {
        throw "Не найден файл Wuwa Tappo в повышенном процессе: $ExecutablePath (диск $driveRoot доступен: $driveReady). Если это подключённый сетевой диск, повышенный процесс может его не видеть."
    }
    Write-HelperTrace 'EXE path check passed'
    if ([IO.Path]::GetFileName($ExecutablePath) -ine 'WuwaTappo.exe') {
        throw 'Выбранный файл не называется WuwaTappo.exe.'
    }

    if (-not [string]::IsNullOrWhiteSpace($CloseProcessIds)) {
        $failureStatus = 'close-failed'
        [void](Write-LaunchStatus @{ status = 'closing-existing'; pids = $CloseProcessIds; time = (Get-Date).ToString('o') })
        Close-ExistingTappoNormally -ProcessIdCsv $CloseProcessIds
        $failureStatus = 'error'
    }

    # Tappo is an elevated host. WebView2 can ignore per-user environment/HKCU
    # overrides for elevated apps; use the per-app HKLM policy value instead.
    # Only the exact temporary value is managed; the policy-key hierarchy is
    # intentionally left in place to avoid races with concurrent key cleanup.
    $registryRoot = [Microsoft.Win32.Registry]::LocalMachine
    $registryConfigured = $false
    for ($attempt = 1; $attempt -le 6; $attempt++) {
        $key = $null
        try {
            # Always acquire a fresh handle. A previous helper may have removed
            # this key after deleting its value, leaving an old handle marked
            # for deletion in the Windows registry.
            $key = $registryRoot.CreateSubKey($registryPath)
            if ($null -eq $key) {
                throw 'Не удалось открыть или создать раздел временной настройки WebView2 в HKLM.'
            }

            $existing = $key.GetValue($valueName, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            if ($null -ne $existing) {
                $existingText = [string]$existing
                if ($existingText -notmatch '^--remote-debugging-port=([1-9][0-9]{0,4})$' -or [int]$Matches[1] -gt 65535) {
                    throw "В HKLM обнаружена неизвестная настройка WebView2 для WuwaTappo.exe ($existingText). Companion не будет её изменять."
                }
                $runningBeforeRecovery = @(Get-Process -Name 'WuwaTappo', 'Wuwa Tappo' -ErrorAction SilentlyContinue)
                if ($runningBeforeRecovery.Count -gt 0) {
                    $runningIds = [string]::Join(',', [string[]]@($runningBeforeRecovery | ForEach-Object { [string]$_.Id }))
                    throw "Найдена старая CDP-запись ($existingText), но Wuwa Tappo ещё работает (PID: $runningIds). Запись не изменена; сначала штатно закрой Tappo."
                }
                # Recover only the exact orphaned Companion argument. Close this
                # handle and reopen the key on the next pass before writing.
                $key.DeleteValue($valueName, $false)
                Write-HelperTrace ("Recovered stale exact CDP registry value before launch: " + $existingText)
                continue
            }

            $key.SetValue($valueName, $expectedValue, [Microsoft.Win32.RegistryValueKind]::String)
            $registryValueWritten = $true
            $key.Flush()
            $verified = $key.GetValue($valueName, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
            if ($verified -cne $expectedValue) {
                throw 'Windows не подтвердила временную настройку WebView2 в HKLM.'
            }
            $registryConfigured = $true
            Write-HelperTrace ("Temporary HKLM value created: $valueName=$expectedValue")
            break
        }
        catch {
            $registryError = $_.Exception.Message
            $keyMarkedForDeletion = ($registryError -match 'marked for deletion' -or $registryError -match 'отмеченн.*для удаления')
            if ($keyMarkedForDeletion -and $attempt -lt 6) {
                Write-HelperTrace ("Registry key is marked for deletion; reopening and retrying ($attempt/6).")
                Start-Sleep -Milliseconds ([Math]::Min(900, 150 * $attempt))
                continue
            }
            throw
        }
        finally {
            if ($null -ne $key) {
                try { $key.Dispose() } catch { }
                $key = $null
            }
        }
    }
    if (-not $registryConfigured) {
        throw 'Не удалось подготовить временную настройку WebView2 в HKLM после нескольких попыток.'
    }

    [void](Write-LaunchStatus @{ status = 'preparing'; port = $Port; registry = 'HKLM temporary'; time = (Get-Date).ToString('o') })
    $workingDirectory = Split-Path -Parent $ExecutablePath
    Write-HelperTrace ("Starting EXE with working directory: $workingDirectory")
    $process = Start-Process -FilePath $ExecutablePath -WorkingDirectory $workingDirectory -PassThru
    Write-HelperTrace ("Start-Process returned PID=$($process.Id)")
    [void](Write-LaunchStatus @{ status = 'started'; pid = $process.Id; port = $Port; registry = 'HKLM temporary'; started = (Get-Date).ToString('o') })

    # Do not report success just because the EXE process exists. Wait until a
    # page target exposes a loopback WebSocket on the assigned port. The
    # Companion separately verifies the Vue/Pinia application signature.
    $deadline = [DateTime]::UtcNow.AddSeconds(60)
    $launchStart = [DateTime]::UtcNow
    $cdpReady = $false
    while ([DateTime]::UtcNow -lt $deadline) {
        if ($process.HasExited) {
            throw "Wuwa Tappo завершился до открытия CDP-порта (код $($process.ExitCode))."
        }
        if (Test-TappoCdpPage -CandidatePort $Port) {
            $cdpReady = $true
            break
        }
        if (([DateTime]::UtcNow - $launchStart).TotalSeconds % 10 -lt 0.8) {
            Write-HelperTrace ("Waiting for CDP: $script:LastCdpProbe")
        }
        Start-Sleep -Milliseconds 700
    }
    if (-not $cdpReady) {
        if ($script:CdpEndpointResponded) {
            # CDP is alive, but this Tappo build did not expose a recognizable
            # page target on the assigned loopback port. Do not kill a working
            # Tappo window solely because its WebView target metadata differs.
            $diagnostic = "CDP endpoint ответил, но проверка WebView-страницы не завершилась: $script:LastCdpProbe. Tappo оставлен открытым; Companion пока не подтвердил интерфейс."
            [void](Write-LaunchStatus @{ status = 'unverified'; pid = $process.Id; port = $Port; registry = 'HKLM temporary'; error = $diagnostic; probe = $script:LastCdpProbe; targets = $script:LastCdpTargetSummary; time = (Get-Date).ToString('o') })
            Write-HelperTrace ("CDP ENDPOINT RESPONDED, PAGE NOT VERIFIED; leaving Tappo running. " + $script:LastCdpProbe)
            $process.WaitForExit()
        }
        else {
            throw "Не удалось подключиться к CDP Tappo на временном порту 127.0.0.1:$Port за 60 секунд ($script:LastCdpProbe). Запуск отменён, временная настройка HKLM удалена."
        }
    }
    else {
        [void](Write-LaunchStatus @{ status = 'ready'; pid = $process.Id; port = $Port; registry = 'HKLM temporary'; probe = $script:LastCdpProbe; target = $script:LastCdpTargetSummary; ready = (Get-Date).ToString('o') })
        Write-HelperTrace ("CDP PAGE ENDPOINT READY; " + $script:LastCdpTargetSummary)
        $process.WaitForExit()
    }
    Write-HelperTrace ("Tappo process exited with code $($process.ExitCode)")
}
catch {
    $launchError = $_.Exception.Message
    Write-HelperTrace ("LAUNCH ERROR: " + $launchError)
    # If CDP never responded, fail closed and stop the child process. If CDP
    # responded but the page metadata was unfamiliar, the app is left open and
    # handled by the unverified branch above; only the exact temporary registry
    # value is removed when the process exits.
    if ($null -ne $process) {
        try {
            if (-not $process.HasExited) {
                Stop-Process -Id $process.Id -Force -ErrorAction Stop
                $process.WaitForExit()
            }
        } catch { }
    }
}
finally {
    if ($registryValueWritten -and $null -ne $registryRoot) {
        try {
            $key = $registryRoot.OpenSubKey($registryPath, $true)
            if ($null -ne $key) {
                try {
                    $current = $key.GetValue($valueName, $null, [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
                    if ($current -ceq $expectedValue) {
                        $key.DeleteValue($valueName, $false)
                        $key.Flush()
                        $cleanupResult = 'removed'
                        Write-HelperTrace 'Temporary HKLM value removed'
                    }
                    elseif ($null -eq $current) {
                        $cleanupResult = 'already-removed'
                    }
                    else {
                        $cleanupResult = 'changed-by-other-process-not-removed'
                    }
                }
                finally { $key.Dispose() }
            }
            else {
                $cleanupResult = 'key-already-removed'
            }

            # Empty policy keys are harmless. Do not delete the key hierarchy:
            # another elevated helper may still hold a handle to it.
        }
        catch {
            $cleanupResult = 'cleanup-error: ' + $_.Exception.Message
            Write-HelperTrace ("REGISTRY CLEANUP ERROR: " + $_.Exception.Message)
        }
    }

    if ($null -ne $launchError) {
        [void](Write-LaunchStatus @{ status = $failureStatus; error = $launchError; registryCleanup = $cleanupResult; time = (Get-Date).ToString('o') })
        try {
            Add-Type -AssemblyName PresentationFramework -ErrorAction Stop
            [System.Windows.MessageBox]::Show(
                $launchError + "`n`nОчистка временной настройки HKLM: $cleanupResult",
                'Wuwa Tappo Companion — ошибка запуска',
                [System.Windows.MessageBoxButton]::OK,
                [System.Windows.MessageBoxImage]::Error
            ) | Out-Null
        } catch { }
    }
    elseif ($null -ne $process) {
        [void](Write-LaunchStatus @{ status = 'exited'; pid = $process.Id; exitCode = $process.ExitCode; registryCleanup = $cleanupResult; ended = (Get-Date).ToString('o') })
    }
    Write-HelperTrace ("HELPER FINISHED; cleanup=$cleanupResult")
}
