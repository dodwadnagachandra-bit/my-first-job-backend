@echo off
rem Checks only the Workday companies from this PC (Workday refuses GitHub's servers).
cd /d "%~dp0"
set ONLY_ATS=workday
python run_once.py >> workday_log.txt 2>&1
