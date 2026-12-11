param(
    [string]$DbHost = "127.0.0.1",
    [string]$DbUser = "root",
    [string]$DbName = "web_tester",
    [string]$BackupDir = ".\backups",
    [int]$RetentionDays = 14
)

if (-not (Test-Path $BackupDir)) {
    New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
}

$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$outFile = Join-Path $BackupDir "${DbName}_${timestamp}.sql"
$mysqldump = "C:\xampp\mysql\bin\mysqldump.exe"

if (-not (Test-Path $mysqldump)) {
    Write-Error "mysqldump.exe not found at $mysqldump"
    exit 1
}

& $mysqldump -h $DbHost -u $DbUser --single-transaction --routines --triggers $DbName | Out-File -FilePath $outFile -Encoding utf8
if ($LASTEXITCODE -ne 0) {
    Write-Error "Database backup failed."
    exit $LASTEXITCODE
}

# Enforce retention policy
Get-ChildItem -Path $BackupDir -Filter "${DbName}_*.sql" |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$RetentionDays) } |
    Remove-Item -Force

Write-Output "Backup saved to $outFile"
