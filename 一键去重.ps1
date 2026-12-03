# -*- coding: utf-8 -*-
<#
一键视频去重（带 CPU 限速）

用法：
  # 1) 只扫描、出报告，不碰 immich（安全预览）
  .\一键去重.ps1 -Root "J:\抖音视频"

  # 2) 扫描 + 把重复组推成 immich 标签
  .\一键去重.ps1 -Root "J:\抖音视频" -Push

  # 3) 严格一点（只抓几乎一模一样的）
  .\一键去重.ps1 -Root "H:\AV" -Cover 0.92 -Push

  # 4) 限得更狠（别让电脑卡）
  .\一键去重.ps1 -Root "H:\AV" -GuardHigh 55 -Workers 2

产出：
  重建车间\数据\去重_<目录名>\重复报告.md   ← 人看的
  重建车间\数据\去重_<目录名>\重复报告.json ← 脚本用的
#>
param(
  [Parameter(Mandatory=$true)][string]$Root,
  [double]$Cover = 0.85,
  [double]$Tol = 2.0,
  [int]$Workers = 3,
  [int]$Threads = 2,
  [int]$GuardHigh = 70,
  [switch]$Push,
  [switch]$Apply
)

$here = $PSScriptRoot
$py = 'F:\pyenvs\douyin\Scripts\python.exe'
$dedup = Join-Path $here '_视频去重.py'
$guard = Join-Path $here '_CPU守卫.ps1'
$pushScript = Join-Path $here '_去重接入immich.py'

if (-not (Test-Path $Root)) { Write-Host "目录不存在: $Root" -ForegroundColor Red; exit 1 }

Write-Host "=== 视频去重 ===" -ForegroundColor Cyan
Write-Host "目录: $Root"
Write-Host "判据: 画面覆盖率 >= $([int]($Cover*100))% · 时长容差 ±${Tol}s"
Write-Host "限速: $Workers 并发 × $Threads 线程 · CPU 上限 $GuardHigh%"
Write-Host ""

# 1) 起 CPU 守卫（后台，跟着本次任务跑）
$guardProc = $null
if (Test-Path $guard) {
  Write-Host "[1/3] 启动 CPU 守卫..." -ForegroundColor Yellow
  $guardProc = Start-Process -FilePath 'powershell.exe' `
    -ArgumentList "-NoProfile","-ExecutionPolicy","Bypass","-File","`"$guard`"","-High",$GuardHigh,"-Low",($GuardHigh-15) `
    -WindowStyle Hidden -PassThru
  Start-Sleep -Seconds 2
} else {
  Write-Host "[1/3] 未找到 CPU 守卫脚本，跳过" -ForegroundColor DarkYellow
}

# 2) 去重主流程
Write-Host "[2/3] 扫描与比对（低优先级，可以同时干别的）..." -ForegroundColor Yellow
$args = @($dedup, '--root', $Root, '--stage', 'full',
          '--cover', $Cover, '--tol', $Tol, '--workers', $Workers, '--threads', $Threads)
if ($Apply) { $args += '--apply' }
& $py @args

# 3) 收工
if ($guardProc -and -not $guardProc.HasExited) {
  Stop-Process -Id $guardProc.Id -Force -ErrorAction SilentlyContinue
  Write-Host "[3/3] CPU 守卫已停止" -ForegroundColor Yellow
}

$outDir = Join-Path $here ("数据\去重_" + (Split-Path $Root -Leaf))
$report = Join-Path $outDir '重复报告.md'
$json   = Join-Path $outDir '重复报告.json'

if (Test-Path $report) {
  Write-Host ""
  Write-Host "报告: $report" -ForegroundColor Green
  Get-Content $report -TotalCount 6 | ForEach-Object { Write-Host "  $_" }
}

# 4) 推到 immich（可选）
if ($Push) {
  if (-not (Test-Path $json)) { Write-Host "没有 JSON 报告，跳过推送" -ForegroundColor Red; exit 1 }
  Write-Host ""
  Write-Host "[附加] 把重复组推成 immich 标签..." -ForegroundColor Yellow
  & $py $push --report $json
}

Write-Host ""
Write-Host "完成。打开 http://127.0.0.1:2283 按标签筛选即可。" -ForegroundColor Cyan
