$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$EngineDir = Split-Path -Parent $ScriptDir
$ProjectRoot = Split-Path -Parent $EngineDir
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$LogDir = Join-Path $EngineDir "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$Stamp = Get-Date -Format "yyyy-MM-dd_HHmm"
$LogFile = Join-Path $LogDir "morning_$Stamp.log"

Set-Location $EngineDir
& $PythonExe -m src.jobs.morning_job *>&1 | Tee-Object -FilePath $LogFile