param(
    [int]$Port = 8081,
    [int]$ContextSize = 8192,
    [int]$GpuLayers = 99,
    [int]$Threads = 12
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$exe = Join-Path $root 'runtime\llama.cpp\llama-server.exe'
$model = Join-Path $root 'models\Qwen2.5-VL-3B-Instruct-Q4_K_M.gguf'
$mmproj = Join-Path $root 'models\mmproj-Qwen2.5-VL-3B-Instruct-Q8_0.gguf'
if (-not (Test-Path -LiteralPath $exe)) { throw "Missing runtime: $exe" }
if (-not (Test-Path -LiteralPath $model)) { throw "Missing vision model: $model" }
if (-not (Test-Path -LiteralPath $mmproj)) { throw "Missing vision projector: $mmproj" }

$logDir = Join-Path $root 'builds\logs'
New-Item -ItemType Directory -Path $logDir -Force | Out-Null
$outLog = Join-Path $logDir "vision-$Port.out.log"
$errLog = Join-Path $logDir "vision-$Port.err.log"
$serverArgs = @(
    '--model', $model,
    '--mmproj', $mmproj,
    '--alias', 'ai-builder-vision',
    '--host', '127.0.0.1',
    '--port', "$Port",
    '--ctx-size', "$ContextSize",
    '--n-gpu-layers', "$GpuLayers",
    '--threads', "$Threads",
    '--no-webui'
)
$proc = Start-Process -FilePath $exe -ArgumentList $serverArgs -PassThru -WindowStyle Hidden -RedirectStandardOutput $outLog -RedirectStandardError $errLog
$pidFile = Join-Path $root 'runtime\vision-server.pid'
Set-Content -LiteralPath $pidFile -Value $proc.Id -Encoding ascii
Write-Host "Started vision llama-server PID $($proc.Id); waiting for model to load..."
$deadline = (Get-Date).AddSeconds(180)
while ((Get-Date) -lt $deadline) {
    if ($proc.HasExited) {
        Get-Content -LiteralPath $errLog -Tail 25 -ErrorAction SilentlyContinue
        throw "vision llama-server exited with code $($proc.ExitCode)"
    }
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 2
        if ($health.status -eq 'ok') {
            Write-Host "Ready: http://127.0.0.1:$Port/v1 (alias ai-builder-vision)"
            exit 0
        }
    } catch { }
    Start-Sleep -Milliseconds 500
}
throw "Timed out waiting for vision llama-server; inspect $errLog"
