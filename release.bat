@echo off
REM Builds SpaceFlex, bumps the version and publishes it to GitHub Releases.
REM Double-click this, or point it at a version: release.bat 3.0.0
cd /d "%~dp0"
REM make gh reachable even in a window opened before the GitHub CLI was installed
if exist "%ProgramFiles%\GitHub CLI\gh.exe" set "PATH=%ProgramFiles%\GitHub CLI;%PATH%"
python release.py %*
if errorlevel 1 pause
