@echo off
rem One-click build: double-click this file. It rebuilds the exe and launches it.
cd /d "%~dp0"
echo Building Fettle...
pyinstaller --noconfirm SpaceFlex.spec
if errorlevel 1 (
  echo.
  echo BUILD FAILED - see the messages above.
  pause
  exit /b 1
)
echo.
echo Build OK: Fettle -^> dist\SpaceFlex.exe
start "" "dist\SpaceFlex.exe" %*
