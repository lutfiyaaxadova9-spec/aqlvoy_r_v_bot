param(
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

$TaskName = "AqlvoyTelegramBot"
$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonExe = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$LoopScript = Join-Path $ProjectDir "deploy\run_bot_loop.ps1"

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Avtomatik ishga tushirish o'chirildi: $TaskName"
    } else {
        Write-Host "Vazifa topilmadi: $TaskName"
    }
    exit 0
}

if (-not (Test-Path $PythonExe)) {
    throw ".venv\Scripts\python.exe topilmadi: $ProjectDir"
}
if (-not (Test-Path (Join-Path $ProjectDir ".env"))) {
    throw ".env fayli topilmadi: $ProjectDir"
}
if (-not (Test-Path $LoopScript)) {
    throw "Loop skripti topilmadi: $LoopScript"
}

$Action = New-ScheduledTaskAction `
    -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$LoopScript`"" `
    -WorkingDirectory $ProjectDir

$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 999 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Days 0)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Aqlvoy Telegram botni Windows tizimiga kirganda fonda doimiy ishga tushirish" `
    -Force | Out-Null

Write-Host "Muvaffaqiyatli sozlandi: $TaskName"
Write-Host "Darhol ishga tushirish uchun: Start-ScheduledTask -TaskName $TaskName"
