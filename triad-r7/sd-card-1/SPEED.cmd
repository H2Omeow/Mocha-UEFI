@echo off
rem One of four files with the same content. The digit in the name of the file is the level: SPEED-0 to SPEED-3.
rem It only sets the value "Speed" of the TF card driver, mochasd3. The driver reads it when Windows starts.
title TF card speed
setlocal EnableExtensions
set "KEY=HKLM\SYSTEM\CurrentControlSet\Services\mochasd3"
set "LEVEL=%~n0"
set "LEVEL=%LEVEL:~-1%"
set "KNOWN="
for %%L in (0 1 2 3) do if "%LEVEL%"=="%%L" set "KNOWN=1"
echo.
if not defined KNOWN goto name
call :read
set /a NEXT=NOW+1
if %LEVEL% GTR %NEXT% goto jump
reg add "%KEY%" /v Speed /t REG_DWORD /d %LEVEL% /f >nul 2>nul
if errorlevel 1 goto admin
set "BEFORE=%NOW%"
call :read
if not "%NOW%"=="%LEVEL%" goto bad
color 2F
echo   DONE. The TF card speed level was %BEFORE% and is now %LEVEL%.
echo.
echo   Restart Windows from the Start menu. The new level works from then on.
if not "%LEVEL%"=="0" echo   If anything is wrong afterwards, open SPEED-0 and restart again.
goto end

:jump
color 6F
echo   NOT changed. The level is %NOW% now. Go up one level at a time:
echo   open SPEED-%NEXT% first, restart, and use Windows for a while.
goto end

:admin
if "%~1"=="again" goto bad
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList 'again' -Verb RunAs" >nul 2>nul
if errorlevel 1 goto bad
exit /b

:bad
color 4F
echo   NOT changed. Windows did not allow it.
echo   Press and hold the file, then choose to run it as administrator.
goto end

:name
color 4F
echo   NOT changed. The name of this file must end in 0, 1, 2 or 3.
goto end

:read
set "NOW=0"
for /f "tokens=3" %%V in ('reg query "%KEY%" /v Speed 2^>nul ^| find "REG_DWORD"') do set /a NOW=%%V
exit /b

:end
echo.
pause
