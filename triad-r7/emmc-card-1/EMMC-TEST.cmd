@echo off
rem Switches the internal storage on for Windows (it was installed switched off) and tests whether it can be read. Nothing is written to it.
title Internal storage test
cd /d %SystemDrive%\MochaEmmc || goto end
echo.
echo   The internal storage is being switched on and read. This takes about two minutes.
echo   Nothing is written to it. Please leave the tablet on until this window turns green or red.
echo.
emmctest.exe on log
if errorlevel 1 (
  color 4F
  echo.
  echo   NOT ALL GOOD. Some lines above begin with NOT.
) else (
  color 2F
  echo.
  echo   ALL GOOD.
)
echo.
echo   Please take a photo of this window. All lines are also in %SystemDrive%\MochaEmmc\result.txt
echo   The screen stays on for ten minutes. You can close this window at any time.
emmctest.exe hold
:end
echo.
pause
