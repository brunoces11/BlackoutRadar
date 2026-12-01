$ErrorActionPreference = 'Stop'
$clientRoot = $PSScriptRoot
$radarRoot = Split-Path $clientRoot -Parent
$buildRoot = Join-Path $clientRoot 'build'
$downloadRoot = Join-Path $radarRoot 'downloads'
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
$resources = @("/resource:$(Join-Path $buildRoot 'radar.ico'),radar.ico")
foreach ($soundName in @('apito_04_subida.wav','apito_03_grave.wav','apito_09_harmonico.wav')) {
    $resources += "/resource:$(Join-Path $radarRoot "sounds\$soundName"),$soundName"
}
$resources += "/resource:$(Join-Path $clientRoot 'flag-brazil.png'),flag-brazil.png", "/resource:$(Join-Path $clientRoot 'flag-usa.png'),flag-usa.png"
$references = @('/reference:System.dll','/reference:System.Core.dll','/reference:System.Drawing.dll','/reference:System.Windows.Forms.dll','/reference:System.Web.Extensions.dll')
$output = Join-Path $downloadRoot 'BlackoutRadar.exe'
& $compiler /nologo /optimize+ /target:winexe /platform:anycpu "/win32icon:$(Join-Path $buildRoot 'radar.ico')" "/out:$output" @references @resources (Join-Path $clientRoot 'Program.cs')
if ($LASTEXITCODE -ne 0) { throw 'Falha ao compilar o cliente Windows.' }
& $compiler /nologo /optimize+ /target:exe /platform:anycpu /main:BlackoutRadar.ClientTests "/out:$(Join-Path $buildRoot 'ClientTests.exe')" @references @resources (Join-Path $clientRoot 'Program.cs') (Join-Path $clientRoot 'ClientTests.cs')
if ($LASTEXITCODE -ne 0) { throw 'Falha ao compilar os testes do cliente.' }
& (Join-Path $buildRoot 'ClientTests.exe')
if ($LASTEXITCODE -ne 0) { throw 'Falha nos testes do cliente Windows.' }
$hash = (Get-FileHash -Algorithm SHA256 -LiteralPath $output).Hash.ToLowerInvariant()
[System.IO.File]::WriteAllText("$output.sha256", "$hash  BlackoutRadar.exe`n", [System.Text.UTF8Encoding]::new($false))
Write-Output "Cliente portátil compilado e validado: $output"
