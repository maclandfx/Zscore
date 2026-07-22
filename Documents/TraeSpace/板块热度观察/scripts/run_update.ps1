# 板块热度观察 - 完整数据流水线 PowerShell 脚本
# 用于Windows任务计划程序调用
# 执行: daily_update(9步) → auto_repair → morning_report

# 设置工作目录
$scriptPath = Split-Path -Parent $MyInvocation.MyCommand.Path
$workDir = Split-Path -Parent $scriptPath
Set-Location $workDir

# 日志路径
$logPath = Join-Path $workDir "logs\task_log.txt"
$errorLogPath = Join-Path $workDir "logs\error_log.txt"

# 时间戳
$timestamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"

Write-Host "============================================" -ForegroundColor Cyan
Write-Host "板块热度观察 完整数据流水线" -ForegroundColor Cyan
Write-Host "时间: $timestamp" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan

# Python路径（根据实际环境修改）
$pythonPath = "python"

# 执行完整流水线脚本
$updateScript = Join-Path $workDir "scripts\run_full_pipeline.py"

try {
    $output = & $pythonPath $updateScript 2>&1
    $exitCode = $LASTEXITCODE
    
    # 记录日志
    Add-Content -Path $logPath -Value "[$timestamp] 任务执行完成，退出码: $exitCode" -Encoding UTF8
    
    if ($exitCode -eq 0) {
        Write-Host "✓ 任务执行成功" -ForegroundColor Green
        Add-Content -Path $logPath -Value "[$timestamp] ✓ 数据流水线执行成功" -Encoding UTF8
    } else {
        Write-Host "✗ 任务执行失败，退出码: $exitCode" -ForegroundColor Red
        Add-Content -Path $errorLogPath -Value "[$timestamp] 任务失败: $output" -Encoding UTF8
    }
    
} catch {
    $errorMsg = $_.Exception.Message
    Write-Host "✗ 执行异常: $errorMsg" -ForegroundColor Red
    Add-Content -Path $errorLogPath -Value "[$timestamp] 异常: $errorMsg" -Encoding UTF8
}

Write-Host "============================================" -ForegroundColor Cyan
Write-Host "任务执行完毕" -ForegroundColor Cyan
Write-Host "============================================" -ForegroundColor Cyan
