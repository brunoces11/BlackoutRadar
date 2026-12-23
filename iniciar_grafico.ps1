$ErrorActionPreference = 'Stop'
$project = $PSScriptRoot
$python = Join-Path $project '.venv\Scripts\python.exe'
$vite = Join-Path $project 'frontend\node_modules\vite\bin\vite.js'
$node = (Get-Command node.exe -ErrorAction Stop).Source
if (-not (Test-Path -LiteralPath $python)) { throw 'Ambiente .venv nao encontrado. Instale as dependencias Python conforme o README.' }
if (-not (Test-Path -LiteralPath $vite)) { throw 'Dependencias do frontend ausentes. Execute npm install na pasta frontend.' }
& $python -c 'import fastapi, uvicorn' 2>$null
if ($LASTEXITCODE -ne 0) { throw 'FastAPI ou Uvicorn ausente no ambiente .venv.' }
foreach ($port in @(8765, 5173)) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) { throw "A porta $port ja esta ocupada. Nenhum processo foi encerrado." }
}
$api = $null
$ui = $null
function Stop-StartedTree([int]$processId) {
    $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $processId" -ErrorAction SilentlyContinue)
    foreach ($child in $children) { Stop-StartedTree ([int]$child.ProcessId) }
    Stop-Process -Id $processId -ErrorAction SilentlyContinue
}
try {
    $api = Start-Process -FilePath $python -ArgumentList '-m', 'uvicorn', 'api_grafico:app', '--host', '127.0.0.1', '--port', '8765' -WorkingDirectory $project -WindowStyle Hidden -PassThru
    $ui = Start-Process -FilePath $node -ArgumentList ('"' + $vite + '"') -WorkingDirectory (Join-Path $project 'frontend') -WindowStyle Hidden -PassThru
    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        if ($api.HasExited -or $ui.HasExited) { throw 'Um dos servidores encerrou durante a inicializacao.' }
        try {
            $health = Invoke-RestMethod 'http://127.0.0.1:8765/api/health' -TimeoutSec 1
            $response = Invoke-WebRequest 'http://127.0.0.1:5173/' -UseBasicParsing -TimeoutSec 1
            if ($health.status -eq 'ok' -and $response.StatusCode -eq 200) { $ready = $true; break }
        } catch { Start-Sleep -Milliseconds 500 }
    }
    if (-not $ready) { throw 'Os servidores nao responderam no prazo esperado.' }
    Write-Host 'BTC Graph: http://127.0.0.1:5173/'
    Write-Host 'Mantenha esta janela aberta. Pressione Ctrl+C para encerrar os servidores iniciados aqui.'
    while (-not $api.HasExited -and -not $ui.HasExited) { Start-Sleep -Seconds 1 }
    throw 'Um dos servidores encerrou.'
} finally {
    foreach ($process in @($ui, $api)) {
        if ($null -ne $process -and -not $process.HasExited) { Stop-StartedTree $process.Id }
    }
}
