@echo off
REM 板块热度观察 - 完整数据流水线批处理脚本
REM 用于Windows任务计划程序调用
REM 执行: daily_update(9步) → auto_repair → morning_report

cd /d "%~dp0.."

echo ============================================
echo 板块热度观察 完整数据流水线
echo 时间: %date% %time%
echo ============================================

REM 设置Python路径（根据实际环境修改）
set PYTHON_PATH=python

REM 执行完整流水线脚本
%PYTHON_PATH% scripts\run_full_pipeline.py

REM 记录日志
echo 任务完成于 %date% %time% >> logs\task_log.txt

echo ============================================
echo 任务执行完毕
echo ============================================
