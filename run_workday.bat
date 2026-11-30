@echo off
rem Checks ONLY the Workday companies (GitHub's servers are refused by Workday, your PC is not).
cd /d N:\My_First_Job
set ONLY_ATS=workday
python run_once.py >> workday_log.txt 2>&1
