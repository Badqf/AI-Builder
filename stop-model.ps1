$ErrorActionPreference = 'Stop'
$pidFile = Join-Path $PSScriptRoot 'runtime\llama-server.pid'
if (-not (Test-Path -LiteralPath $pidFile)) {
    Write-Host 'No llama-server PID file; nothing to stop.'
    exit 0
}
$serverPid = [int](Get-Content -LiteralPath $pidFile -Raw).Trim()
$proc = Get-Process -Id $serverPid -ErrorAction SilentlyContinue
if ($proc -and $proc.ProcessName -eq 'llama-server') {
    Stop-Process -Id $serverPid -Force
    Write-Host "Stopped llama-server PID $serverPid."
} else {
    Write-Host 'Recorded process is not running.'
}
Remove-Item -LiteralPath $pidFile -Force
