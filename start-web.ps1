param(
    [int]$WebPort = 8765,
    [switch]$NoBrowser
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$base = "http://127.0.0.1:$WebPort"

function Test-BuilderReady {
    try {
        $response = Invoke-WebRequest -Uri "$base/api/health" -UseBasicParsing -TimeoutSec 2
        return ($response.StatusCode -eq 200)
    } catch {
        return $false
    }
}

if (Test-BuilderReady) {
    Write-Host "AI-Builder is already running: $base"
    if (-not $NoBrowser) { Start-Process $base }
    exit 0
}

$modelReady = $false
try {
    $health = Invoke-RestMethod -Uri 'http://127.0.0.1:8080/health' -TimeoutSec 2
    if ($health.status -eq 'ok') { $modelReady = $true }
} catch { }

if (-not $modelReady) {
    Write-Host 'Local model is not ready; loading Ornith-1.5-9B (this can take a little while)...'
    $hostExe = (Get-Process -Id $PID).Path
    & $hostExe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'start-model.ps1')
    if ($LASTEXITCODE -ne 0) {
        throw 'The local model did not start. Check builds\logs\server-8080.*.log'
    }
} else {
    Write-Host 'Local model is already ready.'
}

$python = Join-Path $root 'tools\.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw "Missing project Python: $python" }
$logDir = Join-Path $root 'runtime\logs'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$outLog = Join-Path $logDir 'web.out.log'
$errLog = Join-Path $logDir 'web.err.log'

$webScript = Join-Path $root 'tools\web_app.py'
$proc = Start-Process -FilePath $python `
    -ArgumentList @('-u', "`"$webScript`"", '--no-browser', '--port', "$WebPort") `
    -WorkingDirectory $root -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog
Set-Content -LiteralPath (Join-Path $root 'runtime\web-server.pid') -Value $proc.Id -Encoding ascii

$ready = $false
for ($i = 0; $i -lt 50; $i++) {
    Start-Sleep -Milliseconds 300
    if (Test-BuilderReady) { $ready = $true; break }
}
if (-not $ready) {
    Get-Content -LiteralPath $errLog -Tail 20 -ErrorAction SilentlyContinue
    throw "AI-Builder web service did not become ready on port $WebPort."
}

$info = Invoke-RestMethod -Uri "$base/api/health" -TimeoutSec 5
Write-Host "AI-Builder is ready: $base"
Write-Host "Local model: $($info.model_label) (online=$($info.model_online))"
Write-Host 'Keep this service running while you use the page. Stop it with stop-web.ps1 when finished.'
if (-not $NoBrowser) { Start-Process $base }
