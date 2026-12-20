$ErrorActionPreference = 'Stop'
$clientRoot = $PSScriptRoot
$radarRoot = Split-Path $clientRoot -Parent
$buildRoot = Join-Path $clientRoot 'build'
$downloadRoot = Join-Path $radarRoot 'downloads'
if ($env:RADAR_BUILD_OUTPUT) { $downloadRoot = $env:RADAR_BUILD_OUTPUT }
$iconsRoot = Join-Path $radarRoot 'icons'
New-Item -ItemType Directory -Force -Path $buildRoot,$downloadRoot,$iconsRoot | Out-Null
Add-Type -AssemblyName System.Drawing
foreach ($iconSize in @(192,512)) {
    $bitmap = New-Object System.Drawing.Bitmap($iconSize,$iconSize)
    $canvas = [System.Drawing.Graphics]::FromImage($bitmap)
    $canvas.SmoothingMode = 'AntiAlias'
    $canvas.Clear([System.Drawing.ColorTranslator]::FromHtml('#09111d'))
    $pen = New-Object System.Drawing.Pen([System.Drawing.ColorTranslator]::FromHtml('#41d8cc'),($iconSize * 0.055))
    $canvas.DrawArc($pen,($iconSize * 0.17),($iconSize * 0.17),($iconSize * 0.66),($iconSize * 0.66),60,290)
    $brush = New-Object System.Drawing.SolidBrush([System.Drawing.ColorTranslator]::FromHtml('#ffdb45'))
    $points = @([System.Drawing.PointF]::new($iconSize*.57,$iconSize*.20),[System.Drawing.PointF]::new($iconSize*.34,$iconSize*.53),[System.Drawing.PointF]::new($iconSize*.49,$iconSize*.53),[System.Drawing.PointF]::new($iconSize*.43,$iconSize*.82),[System.Drawing.PointF]::new($iconSize*.70,$iconSize*.44),[System.Drawing.PointF]::new($iconSize*.54,$iconSize*.44))
    $canvas.FillPolygon($brush,[System.Drawing.PointF[]]$points)
    $bitmap.Save((Join-Path $iconsRoot "radar-$iconSize.png"),[System.Drawing.Imaging.ImageFormat]::Png)
    $brush.Dispose(); $pen.Dispose(); $canvas.Dispose(); $bitmap.Dispose()
}
# PNG-compressed ICO is supported by Windows 10/11 and preserves the original design.
$iconPng = [System.IO.File]::ReadAllBytes((Join-Path $iconsRoot 'radar-192.png'))
$iconStream = [System.IO.File]::Create((Join-Path $buildRoot 'radar.ico'))
$writer = [System.IO.BinaryWriter]::new($iconStream)
$writer.Write([uint16]0); $writer.Write([uint16]1); $writer.Write([uint16]1)
$writer.Write([byte]192); $writer.Write([byte]192); $writer.Write([byte]0); $writer.Write([byte]0)
$writer.Write([uint16]1); $writer.Write([uint16]32); $writer.Write([uint32]$iconPng.Length); $writer.Write([uint32]22); $writer.Write($iconPng)
$writer.Dispose(); $iconStream.Dispose()
$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw 'Compilador .NET Framework não encontrado.' }
$packages = @(
    @{ Name='notifications'; Id='microsoft.toolkit.uwp.notifications'; Version='7.1.3'; Hash='B328139AD101CCB810E9D8741E9ABF0B3F71F9D70397BDFEF6668EBD9BCD6C5E'; Dll='Microsoft.Toolkit.Uwp.Notifications.dll' },
    @{ Name='valuetuple'; Id='system.valuetuple'; Version='4.5.0'; Hash='9E21FA9767D4E76BC0CEE065C1D40CC34384A114BFEC4D70E6C981168A926802'; Dll='System.ValueTuple.dll' }
)
Add-Type -AssemblyName System.IO.Compression.FileSystem
foreach ($package in $packages) {
    $archive = Join-Path $buildRoot ($package.Name + '.nupkg')
    if (-not (Test-Path -LiteralPath $archive)) {
        Invoke-WebRequest -Uri "https://api.nuget.org/v3-flatcontainer/$($package.Id)/$($package.Version)/$($package.Id).$($package.Version).nupkg" -OutFile $archive
    }
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $archive).Hash -ne $package.Hash) { throw "Pacote $($package.Name) com hash inválido." }
    $dllPath = Join-Path $buildRoot $package.Dll
    $licensePath = Join-Path $buildRoot ($package.Name + '.license.txt')
    if (-not (Test-Path -LiteralPath $dllPath) -or -not (Test-Path -LiteralPath $licensePath)) {
        $zip = [System.IO.Compression.ZipFile]::OpenRead($archive)
        try {
            $entry = $zip.GetEntry('lib/net461/' + $package.Dll)
            if ($null -eq $entry) { throw "DLL ausente no pacote $($package.Name)." }
            if (-not (Test-Path -LiteralPath $dllPath)) { [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $dllPath) }
            $licenseName = if ($package.Name -eq 'notifications') { 'License.md' } else { 'LICENSE.TXT' }
            $license = $zip.GetEntry($licenseName)
            if ($null -eq $license) { throw "Licença ausente no pacote $($package.Name)." }
            if (-not (Test-Path -LiteralPath $licensePath)) { [System.IO.Compression.ZipFileExtensions]::ExtractToFile($license, $licensePath) }
        } finally { $zip.Dispose() }
    }
}
$contracts = Join-Path $buildRoot 'sdkcontracts.nupkg'
if (-not (Test-Path -LiteralPath $contracts)) { Invoke-WebRequest -Uri 'https://api.nuget.org/v3-flatcontainer/microsoft.windows.sdk.contracts/10.0.19041.1/microsoft.windows.sdk.contracts.10.0.19041.1.nupkg' -OutFile $contracts }
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $contracts).Hash -ne '7DC674587605F02B0B22266071834DD6E23EFAEED0D615C2A7F1C2601C18698D') { throw 'Contratos Windows SDK com hash inválido.' }
$zip = [System.IO.Compression.ZipFile]::OpenRead($contracts)
try {
    foreach ($name in @('Windows.Foundation.FoundationContract.winmd', 'Windows.Foundation.UniversalApiContract.winmd')) {
        $entry = $zip.GetEntry('ref/netstandard2.0/' + $name)
        if ($null -eq $entry) { throw "Contrato Windows ausente: $name" }
        $contractPath = Join-Path $buildRoot $name
        if (-not (Test-Path -LiteralPath $contractPath)) { [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $contractPath) }
    }
} finally { $zip.Dispose() }
$resources = @("/resource:$(Join-Path $buildRoot 'radar.ico'),radar.ico")
foreach ($soundName in @('apito_04_subida.wav','apito_03_grave.wav','apito_09_harmonico.wav')) {
    $resources += "/resource:$(Join-Path $radarRoot "sounds\$soundName"),$soundName"
}
$resources += "/resource:$(Join-Path $clientRoot 'flag-brazil.png'),flag-brazil.png", "/resource:$(Join-Path $clientRoot 'flag-usa.png'),flag-usa.png"
$resources += "/resource:$(Join-Path $buildRoot 'Microsoft.Toolkit.Uwp.Notifications.dll'),Microsoft.Toolkit.Uwp.Notifications.dll", "/resource:$(Join-Path $buildRoot 'System.ValueTuple.dll'),System.ValueTuple.dll"
$resources += "/resource:$(Join-Path $buildRoot 'notifications.license.txt'),notifications.license.txt", "/resource:$(Join-Path $buildRoot 'valuetuple.license.txt'),valuetuple.license.txt"
$references = @('/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll','/reference:System.Windows.Forms.dll','/reference:System.Web.Extensions.dll')
$references += "/reference:$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\WPF\WindowsBase.dll", "/reference:$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\WPF\UIAutomationClient.dll", "/reference:$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\WPF\UIAutomationTypes.dll"
$references += "/reference:$(Join-Path $buildRoot 'Windows.Foundation.FoundationContract.winmd')", "/reference:$(Join-Path $buildRoot 'Windows.Foundation.UniversalApiContract.winmd')", '/reference:System.Runtime.WindowsRuntime.dll', '/reference:System.Runtime.dll', "/reference:$(Join-Path $buildRoot 'Microsoft.Toolkit.Uwp.Notifications.dll')", "/reference:$(Join-Path $buildRoot 'System.ValueTuple.dll')"
$sources = @((Join-Path $clientRoot 'Program.cs'), (Join-Path $clientRoot 'TaskbarAlert.cs'))
$stagedOutput = Join-Path $buildRoot 'BlackoutRadar.staged.exe'
& $compiler /nologo /optimize+ /target:winexe /platform:anycpu "/win32icon:$(Join-Path $buildRoot 'radar.ico')" "/out:$stagedOutput" @references @resources @sources
if ($LASTEXITCODE -ne 0) { throw 'Falha ao compilar o cliente Windows.' }
& $compiler /nologo /optimize+ /target:exe /platform:anycpu /main:BlackoutRadar.ClientTests "/out:$(Join-Path $buildRoot 'ClientTests.exe')" @references @resources @sources (Join-Path $clientRoot 'ClientTests.cs')
if ($LASTEXITCODE -ne 0) { throw 'Falha ao compilar os testes do cliente.' }
$previousTemp = $env:TEMP
$previousTmp = $env:TMP
try {
    $env:TEMP = $buildRoot
    $env:TMP = $buildRoot
    & (Join-Path $buildRoot 'ClientTests.exe')
    $testExitCode = $LASTEXITCODE
} finally {
    $env:TEMP = $previousTemp
    $env:TMP = $previousTmp
}
if ($testExitCode -ne 0) { throw 'Falha nos testes do cliente Windows.' }
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $stagedOutput).Hash.ToLowerInvariant()
$existingVersion = Get-ChildItem -LiteralPath $downloadRoot -Filter 'BlackoutRadar-V*.exe' -File | Where-Object {
    (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash.ToLowerInvariant() -eq $hash
} | Select-Object -First 1
if ($existingVersion) {
    $versionedOutput = $existingVersion.FullName
    $version = [int]([regex]::Match($existingVersion.BaseName, '^BlackoutRadar-V(\d+)$').Groups[1].Value)
} else {
    $version = 1
    do {
        $versionedOutput = Join-Path $downloadRoot "BlackoutRadar-V$version.exe"
        $versionedHashPath = "$versionedOutput.sha256"
        $version++
    } while ((Test-Path -LiteralPath $versionedOutput) -or (Test-Path -LiteralPath $versionedHashPath))
    $version--
    $versionedOutput = Join-Path $downloadRoot "BlackoutRadar-V$version.exe"
    Copy-Item -LiteralPath $stagedOutput -Destination $versionedOutput
}
$versionedHashPath = "$versionedOutput.sha256"
[System.IO.File]::WriteAllText($versionedHashPath, "$hash  BlackoutRadar-V$version.exe`n", [System.Text.UTF8Encoding]::new($false))
Write-Output "Cliente portátil validado e versionado: $versionedOutput"
Write-Output "SHA-256: $versionedHashPath"
Write-Output 'Arquivo canônico downloads/BlackoutRadar.exe preservado sem alterações.'
