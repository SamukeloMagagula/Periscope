# Periscope installer — Windows PowerShell.
#
# Creates a .venv next to the script, installs periscope in editable
# mode, and runs `periscope init`. Does not touch your profile or the
# system Python. Re-running is safe.

$ErrorActionPreference = "Stop"

$here = Split-Path -Parent (Split-Path -Parent $PSCommandPath)
Set-Location $here

$python = if (Get-Command py -ErrorAction SilentlyContinue) { "py -3" } `
          elseif (Get-Command python -ErrorAction SilentlyContinue) { "python" } `
          else { throw "Python 3.10+ not found. Install from python.org, then rerun." }

$venv = Join-Path $here ".venv"
if (-not (Test-Path $venv)) {
    Write-Host "==> creating virtualenv at $venv"
    & $python.Split(" ")[0] $python.Split(" ")[1..99] -m venv $venv
}

$activate = Join-Path $venv "Scripts\Activate.ps1"
if (-not (Test-Path $activate)) {
    throw "Virtualenv activate script not found at $activate"
}
. $activate

Write-Host "==> installing periscope"
python -m pip install --quiet --upgrade pip
python -m pip install --quiet -e .

Write-Host "==> running periscope init"
periscope init

Write-Host ""
Write-Host "Installed. To use it:"
Write-Host ""
Write-Host "    . `"$activate`""
Write-Host '    $env:ANTHROPIC_API_KEY = ''sk-ant-...''   # or edit config.toml for Ollama'
Write-Host "    periscope chat"
Write-Host ""
Write-Host "To fire reminders at their scheduled time, run in another console:"
Write-Host ""
Write-Host "    periscope schedule-runner"
Write-Host ""
Write-Host "If PowerShell refuses to run this script, you can allow local"
Write-Host "scripts for your user once with:"
Write-Host ""
Write-Host "    Set-ExecutionPolicy -Scope CurrentUser RemoteSigned"
