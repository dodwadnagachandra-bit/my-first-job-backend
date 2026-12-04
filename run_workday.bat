@echo off
rem Checks ONLY the Workday companies and the government companies (psu): they refuse GitHub's servers, not your PC.
rem %~dp0 = the folder this .bat file is in, so it works wherever the project folder lives.
cd /d "%~dp0"
set ONLY_ATS=workday,psu
echo ===== %date% %time% ===== >> workday_log.txt
python code\run_once.py >> workday_log.txt 2>&1
