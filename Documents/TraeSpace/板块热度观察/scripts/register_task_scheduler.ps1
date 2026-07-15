# 板块热度观察 - Windows任务计划程序注册脚本
# 以管理员权限运行此脚本，自动创建每日15:30执行的定时任务
#
# 使用方法:
#   1. 以管理员身份打开 PowerShell
#   2. 执行: .\scripts\register_task_scheduler.ps1
#   3. 如需删除任务: .\scripts\register_task_scheduler.ps1 -Action Remove
#
param(
    [ValidateSet('Register', 'Remove', 'Status')]
    [string]$Action = 'Register',

    [string]$TaskName = '板块热度观察_每日数据更新',
    [string]$DailyTime = '15:30',  # 格式: HH:mm
    [string]$PythonPath = 'C:\Users\Admin\AppData\Roaming\TRAE SOLO CN\ModularData\ai-agent\vm\tools\python\python.exe',
    [string]$WorkingDir = $PSScriptRoot\..  # 项目根目录
)

function Write-Header($text) {
    Write-Host "`n========================================" -ForegroundColor Cyan
    Write-Host $text -ForegroundColor Cyan
    Write-Host "========================================" -ForegroundColor Cyan
}

function Get-TaskInfo {
    $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    return $task
}

# 注册任务
function Register-DataUpdateTask {
    Write-Header "注册任务计划: $TaskName"

    # 检查是否已存在
    $existing = Get-TaskInfo
    if ($existing) {
        Write-Host "任务已存在，将更新配置..." -ForegroundColor Yellow
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    }

    # 解析时间
    $hour, $minute = $DailyTime -split ':'

    # 构建执行命令
    $scriptPath = Join-Path $WorkingDir 'scripts\run_full_pipeline.py'
    $action = New-ScheduledTaskAction `
        -Execute $PythonPath `
        -Argument "`"$scriptPath`"" `
        -WorkingDirectory $WorkingDir

    # 触发器: 周一至周五 15:30
    $trigger = New-ScheduledTaskTrigger `
        -Daily -At $DailyTime `
        -DaysInterval 1

    # 设置: 只在工作日运行
    $settings = New-ScheduledTaskSettingsSet `
        -StartWhenAvailable `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit (New-TimeSpan -Hours 2) `
        -RestartCount 2 `
        -RestartInterval (New-TimeSpan -Minutes 5)

    # 注册任务
    try {
        Register-ScheduledTask `
            -TaskName $TaskName `
            -Action $action `
            -Trigger $trigger `
            -Settings $settings `
            -Description "板块热度观察项目 - 每日盘后数据全量更新 (daily_update → auto_repair → morning_report)" `
            -Force

        Write-Host "✓ 任务注册成功!" -ForegroundColor Green
        Write-Host "  任务名称: $TaskName" -ForegroundColor Gray
        Write-Host "  执行时间: 每天 $DailyTime (周一至周五需配合设置)" -ForegroundColor Gray
        Write-Host "  执行命令: $PythonPath $scriptPath" -ForegroundColor Gray
        Write-Host "  工作目录: $WorkingDir" -ForegroundColor Gray
        Write-Host "`n提示: 打开 任务计划程序 可查看和管理此任务" -ForegroundColor Cyan
    }
    catch {
        Write-Host "✗ 注册失败: $_" -ForegroundColor Red
        Write-Host "请确保以管理员身份运行 PowerShell" -ForegroundColor Yellow
        exit 1
    }
}

# 删除任务
function Remove-DataUpdateTask {
    Write-Header "删除任务计划: $TaskName"

    $existing = Get-TaskInfo
    if (-not $existing) {
        Write-Host "任务不存在，无需删除" -ForegroundColor Yellow
        return
    }

    try {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "✓ 任务已删除" -ForegroundColor Green
    }
    catch {
        Write-Host "✗ 删除失败: $_" -ForegroundColor Red
        exit 1
    }
}

# 查看状态
function Show-TaskStatus {
    Write-Header "任务状态: $TaskName"

    $existing = Get-TaskInfo
    if (-not $existing) {
        Write-Host "任务未注册" -ForegroundColor Yellow
        return
    }

    Write-Host "状态: $($existing.State)" -ForegroundColor Green
    Write-Host "最后运行时间: $($existing.LastRunTime)" -ForegroundColor Gray
    Write-Host "下次运行时间: $($existing.NextRunTime)" -ForegroundColor Gray
    Write-Host "执行命令: $($existing.Actions.Execute) $($existing.Actions.Arguments)" -ForegroundColor Gray
}

# 主逻辑
switch ($Action) {
    'Register' { Register-DataUpdateTask }
    'Remove'   { Remove-DataUpdateTask }
    'Status'   { Show-TaskStatus }
}
