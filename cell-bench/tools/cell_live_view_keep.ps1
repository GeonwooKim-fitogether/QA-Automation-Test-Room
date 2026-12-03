<#
셀 실시간 화면(tools/cell_live_view.py, 포트 8770)을 늘 띄워 둔다 — 꺼지면 5초 뒤 다시 띄운다.

  띄우기(지금 창에서):         powershell -NoProfile -ExecutionPolicy Bypass -File tools\cell_live_view_keep.ps1
  로그온 때 저절로 띄우기 등록: powershell -NoProfile -ExecutionPolicy Bypass -File tools\cell_live_view_keep.ps1 -Install
  다른 폴더의 기록 읽기:       ... cell_live_view_keep.ps1 -Root C:\Dev\dynamic-bench\cell-bench
  등록 지우기:                 powershell -NoProfile -ExecutionPolicy Bypass -File tools\cell_live_view_keep.ps1 -Uninstall

- 포트 8770 을 다른 화면이 이미 쥐고 있으면 python 이 바로 끝나고, 이 스크립트는 5초마다 다시 시도한다.
  그 화면이 꺼지는 순간 이쪽이 이어받는다. UDP 60222(실시간 포트)는 잡지 않는다.
- 로그는 <cell-bench>\data\live_view_keep.log 에 남는다.
- -Install 은 이 컴퓨터의 작업 스케줄러에 '로그온 때 실행' 작업 하나(CellLiveView)를 만든다. 사용자 승인 뒤에만 쓴다.
#>
param([switch]$Install, [switch]$Uninstall, [string]$Root = '', [int]$Port = 8770)

$ErrorActionPreference = 'Continue'
$cb = Split-Path -Parent $PSScriptRoot                     # cell-bench 폴더(이 스크립트가 든 곳)
if (-not $Root) { $Root = $cb }                             # 기록(data/live_raw)을 읽을 cell-bench 폴더
$py = Join-Path (Split-Path -Parent $cb) '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { $py = 'python' }
$app = Join-Path $PSScriptRoot 'cell_live_view.py'
$logf = Join-Path $Root 'data\live_view_keep.log'
$task = 'CellLiveView'

if ($Uninstall) {
    Unregister-ScheduledTask -TaskName $task -Confirm:$false -ErrorAction SilentlyContinue
    Write-Output "작업 '$task' 를 지웠습니다"
    return
}
if ($Install) {
    $act = New-ScheduledTaskAction -Execute 'powershell.exe' `
        -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Root `"$Root`"" -WorkingDirectory $cb
    $trg = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) `
        -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $task -Action $act -Trigger $trg -Settings $set -Force | Out-Null
    Write-Output "작업 '$task' 를 등록했습니다 — 다음 로그온부터 저절로 뜹니다. 지금 띄우려면: Start-ScheduledTask $task"
    return
}

function Write-KeepLog([string]$m) { "$(Get-Date -Format 'MM-dd HH:mm:ss') $m" | Out-File -FilePath $logf -Append -Encoding utf8 }
Write-KeepLog "지킴이 시작 · $py $app"
$busy = $false
while ($true) {
    $p = Start-Process -FilePath $py -ArgumentList @('-X', 'utf8', "`"$app`"", '--port', "$Port", '--root', "`"$Root`"") -WorkingDirectory $cb `
        -WindowStyle Hidden -PassThru -RedirectStandardOutput "$logf.out" -RedirectStandardError "$logf.err"
    $t0 = Get-Date
    $p.WaitForExit()
    $ran = ((Get-Date) - $t0).TotalSeconds
    if ($ran -gt 10 -or -not $busy) {                     # 8770 을 다른 화면이 쥐고 있어 바로 끝나는 동안은 한 번만 적는다
        Write-KeepLog "화면이 끝남(종료 코드 $($p.ExitCode), $([int]$ran)초 돎) — 5초 뒤 다시 띄움"
    }
    $busy = ($ran -le 10)
    Start-Sleep -Seconds 5
}
