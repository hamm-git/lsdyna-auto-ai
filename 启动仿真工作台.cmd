@echo off
setlocal
cd /d "%~dp0"
python -m tools.compression_workbench
if errorlevel 1 pause
