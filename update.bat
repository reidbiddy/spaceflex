@echo off
REM SpaceFlex manual updater - for when the app itself cannot start or update.
REM Put this next to SpaceFlex.exe and double-click it. Close SpaceFlex first.
setlocal
set "URL=https://github.com/reidbiddy/spaceflex/releases/latest/download/SpaceFlex.exe"
set "EXE=%~dp0SpaceFlex.exe"
set "NEW=%~dp0SpaceFlex.new.exe"

where curl >nul 2>&1 || goto nocurl

echo Downloading the newest SpaceFlex build...
curl -fL --retry 3 --retry-delay 2 -o "%NEW%" "%URL%"
if errorlevel 1 goto fail

for %%A in ("%NEW%") do if %%~zA LSS 500000 goto small

if exist "%EXE%" (
    move /y "%EXE%" "%EXE%.old" >nul 2>&1
    if errorlevel 1 goto locked
)
move /y "%NEW%" "%EXE%" >nul 2>&1
if errorlevel 1 goto undo
del "%EXE%.old" >nul 2>&1

echo Updated. Starting SpaceFlex...
start "" "%EXE%"
exit /b 0

:small
del "%NEW%" >nul 2>&1
echo The downloaded file looks too small - aborted. Nothing was changed.
goto fail

:locked
del "%NEW%" >nul 2>&1
echo SpaceFlex is still running (or the folder is read-only). Close it and run this again.
goto fail

:undo
move /y "%EXE%.old" "%EXE%" >nul 2>&1
echo Could not put the new build in place - your old exe was restored.
goto fail

:nocurl
echo curl.exe was not found. Windows 10 1803 or newer includes it.
goto fail

:fail
pause
exit /b 1
