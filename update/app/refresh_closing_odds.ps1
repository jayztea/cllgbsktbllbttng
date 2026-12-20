param(
    [double]$Bankroll = 100.0,
    [int]$Season = 2027,
    [string]$League = "ALL"
)

$ErrorActionPreference = "Stop"
$APP_DIR   = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot  = Split-Path -Parent (Split-Path -Parent $APP_DIR)
$VENV_PY   = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$LOG_DIR   = Join-Path $APP_DIR "logs"
New-Item -ItemType Directory -Force -Path $LOG_DIR | Out-Null
$LogFile   = Join-Path $LOG_DIR ("closing_odds_" + (Get-Date -Format "yyyyMMdd") + ".log")

"[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] START closing odds refresh (league=$League)" |
    Tee-Object -FilePath $LogFile -Append

& $VENV_PY -W ignore (Join-Path $APP_DIR "bankroll_cli.py") `
    --bankroll $Bankroll --season $Season --league $League --refresh-odds *>&1 |
    Tee-Object -FilePath $LogFile -Append

"[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] COMPLETE closing odds refresh" |
    Tee-Object -FilePath $LogFile -Append
