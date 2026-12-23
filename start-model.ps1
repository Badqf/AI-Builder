param(
    [int]$Port = 8080,
    [int]$ContextSize = 32768
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$exe = Join-Path $root 'runtime\llama.cpp\llama-server.exe'
$model = Join-Path $root 'models\Ornith-1.5-9B-Q5_K_M.gguf'
if (-not (Test-Path -LiteralPath $exe)) { throw "Missing runtime: $exe" }
if (-not (Test-Path -LiteralPath $model)) { throw "Missing model: $model" }

$logDir = Join-Path $root 'builds\logs'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$outLog = Join-Path $logDir "server-$Port.out.log"
$errLog = Join-Path $logDir "server-$Port.err.log"
$serverArgs = @(
    '--model', $model,
    '--alias', 'ornith-1.5-9b',
    '--host', '127.0.0.1',
    '--port', "$Port",
    '--ctx-size', "$ContextSize",
    '--n-gpu-layers', '99',
    '--reasoning-budget', '0',
    '--no-webui'
)
$proc = Start-Process -FilePath $exe -ArgumentList $serverArgs -PassThru -WindowStyle Hidden -RedirectStandardOutput $outLog -RedirectStandardError $errLog
$pidFile = Join-Path $root 'runtime\llama-server.pid'
Set-Content -LiteralPath $pidFile -Value $proc.Id -Encoding ascii
Write-Host "Started llama-server PID $($proc.Id); waiting for model to load..."
$deadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $deadline) {
    if ($proc.HasExited) {
        Get-Content -LiteralPath $errLog -Tail 20 -ErrorAction SilentlyContinue
        throw "llama-server exited with code $($proc.ExitCode)"
    }
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2
        if ($health.status -eq 'ok') {
            Write-Host "Ready: http://127.0.0.1:$Port/v1 (alias ornith-1.5-9b)"
            exit 0
        }
    } catch { }
    Start-Sleep -Milliseconds 500
}
throw "Timed out waiting for llama-server; inspect $errLog"
