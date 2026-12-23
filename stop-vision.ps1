$root = $PSScriptRoot
$pidFile = Join-Path $root 'runtime\vision-server.pid'
if (Test-Path -LiteralPath $pidFile) {
    $serverPid = [int](Get-Content -LiteralPath $pidFile -Raw).Trim()
    $proc = Get-Process -Id $serverPid -ErrorAction SilentlyContinue
    if ($proc -and $proc.ProcessName -eq 'llama-server') {
        Stop-Process -Id $serverPid -Force
        Write-Host "Stopped vision server PID $serverPid."
    } else {
        Write-Host 'Vision server is not running.'
    }
    Remove-Item -LiteralPath $pidFile -Force -ErrorAction SilentlyContinue
} else {
    Write-Host 'No vision server PID file; nothing to stop.'
}
