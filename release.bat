@echo off
rem Rebuilds BOTH the exe and the installer in one click.
cd /d "%~dp0"

echo [1/2] Building dist\SpaceFlex.exe ...
pyinstaller --noconfirm SpaceFlex.spec
if errorlevel 1 goto err

echo [2/2] Building the installer ...
set "ISCC=C:\Program Files\Inno Setup 7\ISCC.exe"
if not exist "%ISCC%" set "ISCC=C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=C:\Program Files\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo Inno Setup not found. Install it, or edit the ISCC path in release.bat.
  pause
  exit /b 1
)
"%ISCC%" installer.iss
if errorlevel 1 goto err

echo.
echo Done. Installer is in the installer folder.
pause
exit /b 0

:err
echo.
echo BUILD FAILED - see the messages above.
pause
exit /b 1
