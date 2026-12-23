@echo off
setlocal
cd /d "%~dp0"
if not exist engine\.venv\Scripts\python.exe (echo Run Deploy.cmd first & pause & exit /b 1)
engine\.venv\Scripts\python.exe -u Scripts\PLE8-run.py
if errorlevel 1 pause
