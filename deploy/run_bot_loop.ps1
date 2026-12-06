$ErrorActionPreference = "Stop"

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $ProjectDir

$PythonExe = Join-Path $ProjectDir ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    throw ".venv\Scripts\python.exe topilmadi: $ProjectDir"
}
if (-not (Test-Path (Join-Path $ProjectDir ".env"))) {
    throw ".env fayli topilmadi: $ProjectDir"
}

$AlreadyRunning = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -like "python*" -and
    $_.CommandLine -like "*bot.py*" -and
    $_.ExecutablePath -like ($ProjectDir + "*")
}
if ($AlreadyRunning) {
    exit 0
}

while ($true) {
    & $PythonExe -u bot.py
    if ($LASTEXITCODE -eq 0) {
        break
    }
    Start-Sleep -Seconds 5
}
