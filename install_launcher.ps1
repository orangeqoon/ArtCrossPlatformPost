$ErrorActionPreference = "Stop"

$studioDir = $PSScriptRoot
$vbsPath = Join-Path $studioDir "start_background.vbs"
if (-not (Test-Path $vbsPath)) {
    throw "start_background.vbs not found: $vbsPath"
}

$baseKey = "HKCU:\Software\Classes\crosspost-studio"
$cmdKey = Join-Path $baseKey "shell\open\command"

New-Item -Path $baseKey -Force | Out-Null
Set-ItemProperty -Path $baseKey -Name "(Default)" -Value "URL:CrossPost Studio Protocol"
New-ItemProperty -Path $baseKey -Name "URL Protocol" -Value "" -PropertyType String -Force | Out-Null

New-Item -Path $cmdKey -Force | Out-Null
$cmdValue = "wscript.exe `"$vbsPath`""
Set-ItemProperty -Path $cmdKey -Name "(Default)" -Value $cmdValue

Write-Host "Registered crosspost-studio:// protocol -> $cmdValue" -ForegroundColor Green
