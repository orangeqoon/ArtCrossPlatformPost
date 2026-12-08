@echo off
cd /d "%~dp0"
echo Starting CrossPost Studio...
"%~dp0..\..\.venv\Scripts\python.exe" main.py
pause

