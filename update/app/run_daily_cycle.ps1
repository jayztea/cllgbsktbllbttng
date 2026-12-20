param(
    [double]$Bankroll = 100,
    [int]$Season = 2027,
    [string]$League = "ALL",
    [switch]$RefreshOdds,
    [switch]$SaveSlate
)

$ErrorActionPreference = "Stop"
$env:PYTHONWARNINGS = "ignore"
$VENV_PY = "C:\Users\jayztea\Documents\GitHub\cllgbsktbllbttng\.venv\Scripts\python.exe"
$APP_DIR = "C:\Users\jayztea\Documents\GitHub\cllgbsktbllbttng\update\app"
$DB_PATH = "C:\Users\jayztea\Documents\GitHub\cllgbsktbllbttng\ncaa-bet-engine\data\ncaab_betting.db"
$BACKUP_DIR = Join-Path $APP_DIR "backups"
$CHECK_PY = Join-Path $APP_DIR "check_books.py"
$LOG_DIR = Join-Path $APP_DIR "logs"
New-Item -ItemType Directory -Force -Path $LOG_DIR, $BACKUP_DIR | Out-Null
$LogFile = Join-Path $LOG_DIR ("cycle_" + (Get-Date -Format "yyyyMMdd") + ".log")

Set-Location $APP_DIR
"[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] START cycle (bankroll=$Bankroll, season=$Season, league=$League)" | Tee-Object -FilePath $LogFile -Append

if (Test-Path $DB_PATH) {
    $BackupFile = Join-Path $BACKUP_DIR ("ncaab_betting_" + (Get-Date -Format "yyyyMMdd_HHmmss") + ".db")
    Copy-Item -Path $DB_PATH -Destination $BackupFile -Force
    Get-ChildItem -Path $BACKUP_DIR -Filter "ncaab_betting_*.db" | Sort-Object LastWriteTime -Descending | Select-Object -Skip 14 | Remove-Item -Force
}
Get-ChildItem -Path $LOG_DIR -Filter "cycle_*.log" | Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-30) } | Remove-Item -Force

$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
$today = Get-Date
$startDay = $today.AddDays(-2).ToString("yyyyMMdd")
$endDay = $today.ToString("yyyyMMdd")
& $VENV_PY -W ignore ..\..\ncaa-bet-engine\src\jobs\backfill_history.py --start $startDay --end $endDay --sleep 0.10 *>&1 | Tee-Object -FilePath $LogFile -Append
$bfCode = $LASTEXITCODE
if ($bfCode -ne 0) { $ErrorActionPreference = $prevEap; throw "backfill_history.py failed with exit code $bfCode" }

& $VENV_PY -W ignore .\grade_recommendations.py *>&1 | Tee-Object -FilePath $LogFile -Append
$gradeCode = $LASTEXITCODE
if ($gradeCode -ne 0) { $ErrorActionPreference = $prevEap; throw "grade_recommendations.py failed with exit code $gradeCode" }

if ($RefreshOdds) {
    & $VENV_PY -W ignore .\bankroll_cli.py --bankroll $Bankroll --season $Season --league $League --refresh-odds *>&1 | Tee-Object -FilePath $LogFile -Append
} else {
    & $VENV_PY -W ignore .\bankroll_cli.py --bankroll $Bankroll --season $Season --league $League *>&1 | Tee-Object -FilePath $LogFile -Append
}
$cliCode = $LASTEXITCODE
if ($cliCode -ne 0) { $ErrorActionPreference = $prevEap; throw "bankroll_cli.py failed with exit code $cliCode" }

if ($SaveSlate) {
    $RepoRoot = Split-Path -Parent (Split-Path -Parent $APP_DIR)
    $PyCode = "import sys; sys.path.insert(0, r'$RepoRoot\ncaa-bet-engine\src\models'); sys.path.insert(0, r'$RepoRoot\spread_total_projections\portfolio'); import predict; [print(f'[save_slate] {lg}: persisted {len(predict.generate_slate_recommendations(league=lg, season=$Season, bankroll=$Bankroll, save_to_db=True)[0])} rows') for lg in ('NCAAM', 'NCAAW')]"
    & $VENV_PY -W ignore -c $PyCode *>&1 | Tee-Object -FilePath $LogFile -Append
}

"--- CYCLE SUMMARY ---" | Tee-Object -FilePath $LogFile -Append
& $VENV_PY -W ignore $CHECK_PY *>&1 | Tee-Object -FilePath $LogFile -Append
$chkCode = $LASTEXITCODE
$ErrorActionPreference = $prevEap
if ($chkCode -ne 0) { throw "check_books.py failed with exit code $chkCode" }

"[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] COMPLETE cycle" | Tee-Object -FilePath $LogFile -Append


