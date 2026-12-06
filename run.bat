@echo off
rem Runs the CURRENT source. Any change is live immediately - no build needed.
rem Double-click this to test the latest code.
cd /d "%~dp0"
python spaceflex.py %*
if errorlevel 1 pause
