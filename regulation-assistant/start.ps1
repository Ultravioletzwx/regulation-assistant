param(
    [ValidateRange(1, 65535)][int]$Port = 8768,
    [string]$DataDirectory,
    [string]$SampleDirectory
)

$ErrorActionPreference = "Stop"
$portProbe = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $Port)
$portProbe.ExclusiveAddressUse = $true
try {
    $portProbe.Start()
} catch {
    throw "本机端口 $Port 无法监听。若工作台已运行，可打开 http://127.0.0.1:$Port/，或通过 -Port 指定其他端口。"
} finally {
    $portProbe.Stop()
}

$previousDataDirectory = $env:REGULATION_DATA_DIR
$previousSampleDirectory = $env:REGULATION_SAMPLE_DIR
try {
    if ($DataDirectory) {
        $env:REGULATION_DATA_DIR = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DataDirectory)
    }
    if ($SampleDirectory) {
        if (-not (Test-Path -LiteralPath $SampleDirectory -PathType Container)) {
            throw "样本目录不存在，请指定包含 2023 和 2026 子目录的 C-IASI 资料目录。"
        }
        $env:REGULATION_SAMPLE_DIR = (Resolve-Path -LiteralPath $SampleDirectory).Path
    }

    Push-Location -LiteralPath $PSScriptRoot
    try {
        $taskPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
        if (-not (Test-Path -LiteralPath $taskPython)) {
            python -m venv .venv
            if ($LASTEXITCODE) { exit $LASTEXITCODE }
        }
        & $taskPython -m pip install --disable-pip-version-check -r requirements.txt
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
        if (-not (Test-Path -LiteralPath "frontend\node_modules\.bin\vite.cmd")) {
            npm.cmd --prefix frontend ci --no-audit --no-fund
            if ($LASTEXITCODE) { exit $LASTEXITCODE }
        }
        npm.cmd --prefix frontend run build
        if ($LASTEXITCODE) { exit $LASTEXITCODE }
        & $taskPython -m uvicorn backend.main:app --host 127.0.0.1 --port $Port
        exit $LASTEXITCODE
    } finally {
        Pop-Location
    }
} finally {
    $env:REGULATION_DATA_DIR = $previousDataDirectory
    $env:REGULATION_SAMPLE_DIR = $previousSampleDirectory
}
