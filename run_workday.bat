@echo off
rem Checks the Workday companies, the government companies (psu) and the three named below: they refuse GitHub's servers, not your PC.
rem The Workday and government companies are normally checked by Supabase (Edge Functions workday-checker and
rem psu-checker); this run then leaves those companies out and takes them over by itself when Supabase has not checked them for 45 minutes
rem (WORKDAY_BACKUP_MINUTES). BEL and any company Supabase cannot check fully stay with this run.
rem %~dp0 = the folder this .bat file is in, so it works wherever the project folder lives.
cd /d "%~dp0"
set ONLY_ATS=workday,psu
rem These three refuse GitHub's servers (RTX only sometimes, so GitHub checks it too). Exact names, commas between.
rem Keep the quotes: without them a name with an "and" sign would break this line.
set "ALSO_COMPANIES=Merck KGaA,Tata AIG,RTX"
echo ===== %date% %time% ===== >> workday_log.txt
python code\run_once.py >> workday_log.txt 2>&1
