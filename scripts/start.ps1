[CmdletBinding()]
param(
    [string]$BindHost = '127.0.0.1',
    [ValidateRange(1, 65535)][int]$Port = 7860
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$projectDir = Split-Path -Parent $PSScriptRoot
$voicepqrCommand = Join-Path $projectDir '.venv\Scripts\voicepqr.exe'
if (-not (Test-Path -LiteralPath $voicepqrCommand)) {
    throw 'Install first: .\scripts\install.ps1 -Torch cu128 (or cpu)'
}

Push-Location $projectDir
try {
    $env:PYTHONUTF8 = '1'
    $env:HF_HUB_DISABLE_TELEMETRY = '1'
    $env:DO_NOT_TRACK = '1'
    $env:GRADIO_ANALYTICS_ENABLED = 'False'
    & $voicepqrCommand serve --host $BindHost --port $Port
    if ($LASTEXITCODE -ne 0) {
        throw "VoicePQR exited with code $LASTEXITCODE. Read the error above."
    }
} finally {
    Pop-Location
}
