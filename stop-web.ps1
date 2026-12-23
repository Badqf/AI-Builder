param(
    [switch]$KeepModel
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$webScript = Join-Path $root 'tools\web_app.py'
$stopped = 0

# The venv launcher and the real interpreter can both appear as python.exe.
# Match only this project's web_app.py process tree, never unrelated Python work.
$candidates = @()
$pidFile = Join-Path $root 'runtime\web-server.pid'
if (Test-Path -LiteralPath $pidFile) {
    $recorded = 0
    if ([int]::TryParse((Get-Content -LiteralPath $pidFile -Raw).Trim(), [ref]$recorded)) {
        $candidates += $recorded
    }
}
$processes = Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object {
    $_.CommandLine -and $_.CommandLine -like "*$webScript*"
}
foreach ($item in $processes) { $candidates += [int]$item.ProcessId }

foreach ($processId in ($candidates | Sort-Object -Unique)) {
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId=$processId" -ErrorAction SilentlyContinue
    if ($proc -and $proc.Name -eq 'python.exe' -and $proc.CommandLine -like '*web_app.py*') {
        Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
        $stopped++
    }
}
if (Test-Path -LiteralPath $pidFile) { Remove-Item -LiteralPath $pidFile -Force }
if ($stopped -gt 0) { Write-Host "Stopped AI-Builder web service ($stopped process entries)." }
else { Write-Host 'AI-Builder web service is not running.' }

if (-not $KeepModel) {
    $hostExe = (Get-Process -Id $PID).Path
    & $hostExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'stop-model.ps1')
    if ($LASTEXITCODE -ne 0) { throw 'Could not stop the local model; check stop-model.ps1.' }
}
