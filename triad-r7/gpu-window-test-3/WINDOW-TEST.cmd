@echo off
title Window test
rem An ordinary user may not write into C:\MochaGpu, so the lines are written down in the user's own folder.
set "OUT=%LOCALAPPDATA%\MochaGpu"
md "%OUT%" 2>nul
cd /d "%OUT%" || goto end
echo.
echo   Windows with one color open and close now, for about one minute.
echo   Please do not touch the screen until this window turns green, yellow or red.
echo.
"%~dp0window-test.exe" go
set "CODE=%ERRORLEVEL%"
copy /y "%TEMP%\mochaum-window-test.exe.log" window-test.log >nul 2>nul
echo.
if "%CODE%"=="0" (
  color 2F
  echo   ALL GOOD.
) else if "%CODE%"=="1" (
  color 6F
  echo   SOMETHING WAS NOT SHOWN. Some lines above begin with NOT.
) else (
  color 4F
  echo   THE TEST DID NOT RUN TO ITS END, code %CODE%.
)
echo.
echo   Please take a photo of this window. All lines are also written down for the computer.
if exist "%~dp0gputest.exe" "%~dp0gputest.exe" hold
:end
echo.
pause
