@echo off
rem Switches the graphics unit on (it was installed switched off) and tests it, then waits 40 seconds and tests it again.
title GPU test
cd /d %SystemDrive%\MochaGpu || goto end
set "BAD="
echo.
echo   The GPU is being switched on and tested. This takes about two minutes.
echo   Please leave the tablet on until this window turns green or red.
echo.
gputest.exe on log || set "BAD=1"
echo.
echo   Now 40 seconds of waiting, then the same tests once more...
echo.
gputest.exe later log || set "BAD=1"
echo.
if defined BAD (
  color 4F
  echo   NOT ALL GOOD. Some lines above begin with NOT.
) else (
  color 2F
  echo   ALL GOOD.
)
echo.
echo   Please take a photo of this window. All lines are also in %SystemDrive%\MochaGpu\result.txt
echo   The screen stays on for ten minutes. You can close this window at any time.
gputest.exe hold
:end
echo.
pause
