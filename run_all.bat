@echo off
chcp 65001 > nul
set PYTHONIOENCODING=utf-8
cd /d C:\parsers
if not exist logs mkdir logs
echo. >> logs\run_all.log
echo ===== %date% %time% ===== >> logs\run_all.log
C:\parsers\.venv\Scripts\python.exe run_all.py >> logs\run_all.log 2>&1