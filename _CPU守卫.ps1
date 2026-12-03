# -*- coding: utf-8 -*-
<#
CPU 守卫：跑批量视频任务时把总 CPU 占用压在阈值以下。

原理：每 N 秒采样总 CPU；超过高水位就挂起所有 ffmpeg/ffprobe 进程，
回落到低水位再恢复。挂起用 ntdll 的 NtSuspendProcess / NtResumeProcess。

用法（与被守护的任务并行跑）：
  powershell -File _CPU守卫.ps1 -High 70 -Low 55
  或者：& .\_CPU守卫.ps1 -High 70 -Low 55 -DurationMin 120
#>
param(
  [int]$High = 70,          # 超过这个总占用率就挂起
  [int]$Low  = 55,          # 回落到这个值以下就恢复
  [int]$IntervalSec = 5,
  [int]$DurationMin = 0,    # 0 = 一直跑
  [string[]]$Names = @('ffmpeg','ffprobe')
)

Add-Type -Namespace Win32 -Name NtApi -MemberDefinition @'
[DllImport("ntdll.dll")] public static extern int NtSuspendProcess(System.IntPtr h);
[DllImport("ntdll.dll")] public static extern int NtResumeProcess(System.IntPtr h);
'@

function Get-Load {
  (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
}

$suspended = @{}
$t0 = Get-Date
$peak = 0
$pauses = 0

Write-Host "[guard] 高水位 $High% / 低水位 $Low% / 采样 ${IntervalSec}s" -ForegroundColor Cyan

while ($true) {
  if ($DurationMin -gt 0 -and ((Get-Date) - $t0).TotalMinutes -ge $DurationMin) {
    Write-Host "[guard] 到时退出，解除全部挂起"
    break
  }

  $load = Get-Load
  if ($load -gt $peak) { $peak = $load }
  $procs = @(Get-Process -Name $Names -ErrorAction SilentlyContinue)

  if ($load -ge $High -and $procs.Count -gt 0) {
    foreach ($p in $procs) {
      if (-not $suspended.ContainsKey($p.Id)) {
        try { [Win32.NtApi]::NtSuspendProcess($p.Handle) | Out-Null; $suspended[$p.Id] = $p.ProcessName } catch {}
      }
    }
    $pauses++
    Write-Host ("[guard] {0:HH:mm:ss} load={1}% → 挂起 {2} 个进程" -f (Get-Date), $load, $suspended.Count) -ForegroundColor Yellow
  }
  elseif ($load -le $Low -and $suspended.Count -gt 0) {
    foreach ($id in @($suspended.Keys)) {
      $p = Get-Process -Id $id -ErrorAction SilentlyContinue
      if ($p) { try { [Win32.NtApi]::NtResumeProcess($p.Handle) | Out-Null } catch {} }
      $suspended.Remove($id)
    }
    Write-Host ("[guard] {0:HH:mm:ss} load={1}% → 恢复" -f (Get-Date), $load) -ForegroundColor Green
  }

  # 清理已退出的进程记录
  foreach ($id in @($suspended.Keys)) {
    if (-not (Get-Process -Id $id -ErrorAction SilentlyContinue)) { $suspended.Remove($id) }
  }

  Start-Sleep -Seconds $IntervalSec
}

# 退出前恢复
foreach ($id in @($suspended.Keys)) {
  $p = Get-Process -Id $id -ErrorAction SilentlyContinue
  if ($p) { try { [Win32.NtApi]::NtResumeProcess($p.Handle) | Out-Null } catch {} }
}
Write-Host "[guard] 结束：峰值 ${peak}% · 触发挂起 $pauses 次" -ForegroundColor Cyan
