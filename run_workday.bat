@echo off
rem Checks ONLY the Workday companies and the government companies (psu): they refuse GitHub's servers, not your PC.
rem Both are normally checked by Supabase (Edge Functions workday-checker and psu-checker); this run then leaves those
rem companies out and takes them over by itself when Supabase has not checked them for 45 minutes
rem (WORKDAY_BACKUP_MINUTES). BEL and any company Supabase cannot check fully stay with this run.
rem %~dp0 = the folder this .bat file is in, so it works wherever the project folder lives.
cd /d "%~dp0"
set ONLY_ATS=workday,psu
echo ===== %date% %time% ===== >> workday_log.txt
python code\run_once.py >> workday_log.txt 2>&1
