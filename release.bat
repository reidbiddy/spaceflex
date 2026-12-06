@echo off
rem One-click release: bumps the version, rebuilds the exe and installer,
rem commits, tags, and pushes. GitHub then publishes the release automatically,
rem so every installed copy can update itself.
setlocal
cd /d "%~dp0"

set "VER="
for /f "delims=" %%v in ('python bump_version.py') do set "VER=%%v"
if not defined VER (
  echo Could not work out the version number.
  pause
  exit /b 1
)
echo Releasing SpaceFlex %VER%
echo.

rem A running copy locks dist\SpaceFlex.exe and the build fails.
taskkill /IM SpaceFlex.exe /F >nul 2>&1
if not errorlevel 1 echo Closed the running copy so it can be replaced.

echo [1/4] Building dist\SpaceFlex.exe ...
pyinstaller --noconfirm SpaceFlex.spec >nul
if errorlevel 1 goto err

echo [2/4] Building the installer ...
set "ISCC=C:\Program Files\Inno Setup 7\ISCC.exe"
if not exist "%ISCC%" set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo Inno Setup not found. Install it, or edit the ISCC path in release.bat.
  pause
  exit /b 1
)
"%ISCC%" installer.iss >nul
if errorlevel 1 goto err

echo [3/4] Committing and tagging ...
git add -A
git diff --cached --quiet || git commit -q -m "SpaceFlex %VER%"
git tag v%VER% 2>nul
if not errorlevel 1 echo     tagged v%VER%

echo [4/4] Pushing to GitHub ...
git push -q origin main
if errorlevel 1 goto err
git push -q origin v%VER% 2>nul

echo.
echo Done.
echo   exe       : dist\SpaceFlex.exe
echo   installer : installer\SpaceFlex-Setup-%VER%.exe
echo   published : https://github.com/reidbiddy/spaceflex/releases/tag/v%VER%
echo.
echo GitHub builds the release in about 2 minutes. After that, any older
echo installed copy shows "UPDATE %VER% - CLICK TO INSTALL" in its status bar.
pause
exit /b 0

:err
echo.
echo BUILD FAILED - see the messages above.
pause
exit /b 1
