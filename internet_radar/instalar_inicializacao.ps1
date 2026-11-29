[CmdletBinding()]
param([switch]$Repair)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$monitorTaskName = 'InternetRadar-Monitor'
$audioTaskName = 'InternetRadar-Audio'
$projectRoot = Split-Path -Parent $PSScriptRoot
$radarScript = Join-Path $PSScriptRoot 'radar.py'
$audioScript = Join-Path $PSScriptRoot 'audio_worker.py'
$python = (Get-Command python.exe -ErrorAction Stop).Source
$pythonw = Join-Path (Split-Path -Parent $python) 'pythonw.exe'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$dashboardPort = 8765
$dashboardUrl = "http://127.0.0.1:$dashboardPort/"

foreach ($path in @($radarScript, $audioScript, $pythonw)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Arquivo necessario nao encontrado: $path"
    }
}

$existingTasks = @(Get-ScheduledTask -TaskPath '\' -ErrorAction Stop)
$existingNames = @($existingTasks | ForEach-Object { $_.TaskName })
$monitorExists = $monitorTaskName -in $existingNames
$audioExists = $audioTaskName -in $existingNames
$installMonitor = $Repair -or -not $monitorExists
$installAudio = $Repair -or -not $audioExists

if ($installMonitor) {
    $credential = Get-Credential -UserName $user -Message 'Informe a senha da sua conta Windows (nao o PIN) para iniciar o monitor antes do login.'
    if ($null -eq $credential -or $credential.UserName -ne $user) {
        throw "Informe as credenciais da conta $user. Nenhuma tarefa foi criada."
    }
}

$monitorAction = New-ScheduledTaskAction -Execute $pythonw -Argument ('-B "{0}" --no-audio --dashboard-port {1}' -f $radarScript, $dashboardPort) -WorkingDirectory $projectRoot
$audioAction = New-ScheduledTaskAction -Execute $pythonw -Argument ('-B "{0}"' -f $audioScript) -WorkingDirectory $projectRoot
$audioTrigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$monitorTriggers = @((New-ScheduledTaskTrigger -AtStartup), $audioTrigger)
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$audioPrincipal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited

$passwordPointer = [IntPtr]::Zero
$password = $null
try {
    if ($installMonitor) {
        $passwordPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($credential.Password)
        $password = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($passwordPointer)
        Register-ScheduledTask -TaskName $monitorTaskName -Action $monitorAction -Trigger $monitorTriggers -Settings $settings -User $user -Password $password -RunLevel Limited -Description 'Inicia monitoramento e servidor HTTP do Internet Radar no boot ou login, sem janela.' -Force:$Repair | Out-Null
    }
    if ($installAudio) {
        Register-ScheduledTask -TaskName $audioTaskName -Action $audioAction -Trigger $audioTrigger -Settings $settings -Principal $audioPrincipal -Description 'Toca os alertas pendentes na sessao do usuario, sem janela.' -Force:$Repair | Out-Null
    }
} finally {
    $password = $null
    if ($passwordPointer -ne [IntPtr]::Zero) {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($passwordPointer)
    }
}

foreach ($name in @($monitorTaskName, $audioTaskName)) {
    $task = Get-ScheduledTask -TaskName $name -TaskPath '\'
    if ($task.State -eq 'Disabled') {
        Enable-ScheduledTask -TaskName $name -TaskPath '\' | Out-Null
    }
    if ($task.State -ne 'Running') {
        Start-ScheduledTask -TaskName $name -TaskPath '\'
    }
}

$dashboardReady = $false
for ($attempt = 0; $attempt -lt 15; $attempt++) {
    try {
        $response = Invoke-WebRequest -Uri $dashboardUrl -UseBasicParsing -TimeoutSec 2
        if ($response.StatusCode -eq 200 -and $response.Content -match '<title>Internet Radar') {
            foreach ($endpoint in @('api/status', 'api/timeline?days=30', 'api/runs')) {
                $apiResponse = Invoke-WebRequest -Uri ($dashboardUrl + $endpoint) -UseBasicParsing -TimeoutSec 5
                if ($apiResponse.StatusCode -ne 200) {
                    throw "API indisponivel: $endpoint (HTTP $($apiResponse.StatusCode))"
                }
            }
            $dashboardReady = $true
            break
        }
    } catch {
        # O processo pode ainda estar inicializando.
    }
    Start-Sleep -Seconds 2
}

foreach ($name in @($monitorTaskName, $audioTaskName)) {
    $task = Get-ScheduledTask -TaskName $name -TaskPath '\'
    $info = Get-ScheduledTaskInfo -TaskName $name -TaskPath '\'
    Write-Output "${name}: $($task.State); ultimo resultado: $($info.LastTaskResult); ultima execucao: $($info.LastRunTime)"
}
if (-not $dashboardReady) {
    throw "Dashboard ou API nao respondeu em $dashboardUrl. Verifique o estado das tarefas e o log em $PSScriptRoot\logs\radar.log."
}
Write-Output "Internet Radar ONLINE: $dashboardUrl (dashboard e APIs HTTP 200)."
