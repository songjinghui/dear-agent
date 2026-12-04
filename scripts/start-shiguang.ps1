[CmdletBinding()]
param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8000,
    [switch]$Check
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$projectDirectory = Split-Path -Parent $PSScriptRoot
$pythonExecutable = Join-Path $projectDirectory 'backend\.venv\Scripts\python.exe'
$frontendDirectory = Join-Path $projectDirectory 'frontend\dist'
if ($env:COMPANION_FRONTEND_DIST) {
    $frontendDirectory = $env:COMPANION_FRONTEND_DIST
    if (-not [System.IO.Path]::IsPathRooted($frontendDirectory)) {
        $frontendDirectory = Join-Path $projectDirectory $frontendDirectory
    }
}

if (-not (Test-Path -LiteralPath $pythonExecutable -PathType Leaf)) {
    throw 'Python environment is missing. Follow the installation steps in README.md.'
}
if (-not (Test-Path -LiteralPath (Join-Path $frontendDirectory 'index.html') -PathType Leaf)) {
    throw 'Frontend build is missing. Run npm run build in the frontend directory first.'
}

$address = "http://127.0.0.1:$Port"
if ($Check) {
    Write-Output "Shiguang launcher configuration OK: $address (server not started)."
    return
}

$portProbe = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
try {
    $portProbe.Start()
}
catch [System.Net.Sockets.SocketException] {
    if ($_.Exception.SocketErrorCode -eq [System.Net.Sockets.SocketError]::AddressAlreadyInUse) {
        throw "Port $Port is already in use. No running service was stopped; use its terminal or choose -Port."
    }
    throw "Cannot verify port $Port is available: $($_.Exception.SocketErrorCode)."
}
finally {
    $portProbe.Stop()
}

Write-Host "Shiguang: $address"
Write-Host 'Keep this terminal open. Press Ctrl+C to stop the server.'
Push-Location -LiteralPath $projectDirectory
try {
    & $pythonExecutable -m uvicorn companion.main:app --app-dir backend --host 127.0.0.1 --port $Port
    $serverExitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}
exit $serverExitCode
