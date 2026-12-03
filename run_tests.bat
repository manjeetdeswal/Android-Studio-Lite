@echo off
rem Runs the end-to-end tests (opens the IDE window for about a minute).
cd /d "%~dp0"
python tests\run_tests.py
pause
