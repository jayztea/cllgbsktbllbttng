param(
    [Parameter(Mandatory = $true)]
    [double]$Bankroll,
    [int]$Season = 2027,
    [ValidateSet("ALL", "NCAAM", "NCAAW")]
    [string]$League = "ALL"
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$EngineDir = Split-Path -Parent $ScriptDir
$ProjectRoot = Split-Path -Parent $EngineDir
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$CliScript = Join-Path $ProjectRoot "update\app\bankroll_cli.py"
$LogDir = Join-Path $EngineDir "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

$Stamp = Get-Date -Format "yyyy-MM-dd_HHmm"
$LogFile = Join-Path $LogDir "slate_$Stamp.log"

Set-Location $EngineDir
& $PythonExe $CliScript --bankroll $Bankroll --season $Season --league $League *>&1 | Tee-Object -FilePath $LogFile