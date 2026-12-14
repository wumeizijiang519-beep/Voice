# Run from PowerShell. All Python packages stay in this project's .venv.
[CmdletBinding()]
param(
    [ValidateSet('cu128', 'cu126', 'cpu')]
    [string]$Torch = 'cu128',
    [string]$Python = ''
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

function Invoke-Checked {
    param(
        [Parameter(Mandatory = $true)][string]$Command,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )
    & $Command @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $Command"
    }
}

$projectDir = Split-Path -Parent $PSScriptRoot
$pythonPrefix = @()
if ($Python) {
    $pythonCommand = $Python
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $pythonCommand = 'py'
    $pythonPrefix = @('-3.12')
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $pythonCommand = 'python'
} else {
    throw 'Install Python 3.12 first, then rerun this script.'
}

$checkVersion = "import sys; assert sys.version_info[:2] == (3, 12), 'VoicePQR requires Python 3.12.'"
Invoke-Checked -Command $pythonCommand -Arguments ($pythonPrefix + @('-c', $checkVersion))
$venvDir = Join-Path $projectDir '.venv'
$venvPython = Join-Path $venvDir 'Scripts\python.exe'

Push-Location $projectDir
try {
    if (Test-Path -LiteralPath $venvDir) {
        if (-not ((Test-Path -LiteralPath (Join-Path $venvDir 'pyvenv.cfg')) -and
                  (Test-Path -LiteralPath $venvPython))) {
            throw '.venv exists but is not a usable Windows virtual environment. It was left unchanged.'
        }
    } else {
        Invoke-Checked -Command $pythonCommand -Arguments ($pythonPrefix + @('-m', 'venv', $venvDir))
    }
    Invoke-Checked -Command $venvPython -Arguments @('-c', $checkVersion)
    $env:PYTHONUTF8 = '1'
    $env:HF_HUB_DISABLE_TELEMETRY = '1'
    $env:DO_NOT_TRACK = '1'
    $env:GRADIO_ANALYTICS_ENABLED = 'False'
    Invoke-Checked -Command $venvPython -Arguments @('-m', 'pip', 'install', '--upgrade', 'pip')
    # Explicit local version suffix switches builds if an older run used CPU/CUDA.
    Invoke-Checked -Command $venvPython -Arguments @(
        '-m', 'pip', 'install', "torch==2.9.1+$Torch", "torchaudio==2.9.1+$Torch",
        '--index-url', "https://download.pytorch.org/whl/$Torch"
    )
    Invoke-Checked -Command $venvPython -Arguments @('-m', 'pip', 'install', '-e', '.[tts]')
    Invoke-Checked -Command $venvPython -Arguments @('-m', 'pip', 'check')

    if (-not (Test-Path -LiteralPath '.env')) {
        if (Test-Path -LiteralPath '.env.example') {
            Copy-Item -LiteralPath '.env.example' -Destination '.env'
            Write-Host 'Created .env from .env.example.'
        }
    } else {
        Write-Host 'Kept your existing .env unchanged.'
    }

    if ((Test-Path -LiteralPath '.git') -and
        (Test-Path -LiteralPath '.githooks\pre-commit') -and
        (Get-Command git -ErrorAction SilentlyContinue)) {
        Invoke-Checked -Command 'git' -Arguments @('config', '--local', 'core.hooksPath', '.githooks')
        Write-Host 'Enabled the repository privacy pre-commit hook.'
    }

    foreach ($audioTool in @('ffmpeg', 'sox')) {
        if (-not (Get-Command $audioTool -ErrorAction SilentlyContinue)) {
            Write-Host "Missing system command: $audioTool. See docs/DEPLOYMENT.md."
        }
    }
    $voicepqrCommand = Join-Path $venvDir 'Scripts\voicepqr.exe'
    Invoke-Checked -Command $voicepqrCommand -Arguments @('doctor')
    Write-Host ''
    Write-Host 'Installation complete. Download public model files and activate offline use:'
    if ($Torch -eq 'cpu') {
        Write-Host '.\.venv\Scripts\voicepqr.exe download --size 0.6B --source huggingface --output models/qwen3-tts-0.6b --activate'
    } else {
        Write-Host '.\.venv\Scripts\voicepqr.exe download --size 1.7B --source huggingface --output models/qwen3-tts-1.7b --activate'
    }
    Write-Host 'Then start locally: .\scripts\start.ps1'
} finally {
    Pop-Location
}
