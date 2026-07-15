param(
    [ValidateSet("Register", "Remove", "Status")]
    $Action = "Register"
)

$TaskName = "板块热度观察_每日早报推送"
$DailyTime = "08:00"
$PythonPath = "C:\Users\Admin\AppData\Roaming\TRAE SOLO CN\ModularData\ai-agent\vm\tools\python\python.exe"
$WorkingDir = $PSScriptRoot\..
$scriptPath = Join-Path $PSScriptRoot "daily_digest.py"

switch ($Action) {
    "Register" {
        $trigger = New-ScheduledTaskTrigger -Daily -At $DailyTime -DaysInterval 1
        $taskAction = New-ScheduledTaskAction -Execute $PythonPath -Argument "`"$scriptPath`"" -WorkingDirectory $WorkingDir
        $settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 1) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 5)

        Register-ScheduledTask -TaskName $TaskName -Action $taskAction -Trigger $trigger -Settings $settings -Description "每日08:00推送波动率早报到Telegram" -Force
        Write-Host "已注册任务: $TaskName (每日 $DailyTime)"
        Write-Host "  Python: $PythonPath"
        Write-Host "  工作目录: $WorkingDir"
        Write-Host "  脚本: $scriptPath"
    }
    "Remove" {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
        Write-Host "已删除任务: $TaskName"
    }
    "Status" {
        $task = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
        if ($task) {
            $nextRun = ($task.Triggers | Select-Object -First 1).StartBoundary
            Write-Host "任务: $TaskName | 下次运行: $nextRun | 状态: $($task.State)"
            $task.Actions | Format-List Execute, Arguments, WorkingDirectory
        } else {
            Write-Host "任务不存在: $TaskName"
        }
    }
}