@echo off
rem Starts the processor driver, tests it for about three and a half minutes, and stops it again.
title CPU test
cd /d %SystemDrive%\MochaCpu || goto end
set "BAD="
echo.
echo   Temperatures and speed of the processors. This takes three and a half minutes:
echo   rest, two minutes of hard work, rest. The tablet gets warm; that is the purpose.
echo   Please leave it alone until this window turns green or red.
echo.
sc start mochacpu
echo.
cputest.exe test log || set "BAD=1"
echo.
sc stop mochacpu || set "BAD=1"
echo.
if defined BAD (
  color 4F
  echo   NOT ALL GOOD. Some lines above begin with NOT.
) else (
  color 2F
  echo   ALL GOOD.
)
echo.
echo   Please take a photo of this window. All lines are also in %SystemDrive%\MochaCpu\result.txt
echo   The screen stays on for ten minutes. You can close this window at any time.
cputest.exe hold
:end
echo.
pause
