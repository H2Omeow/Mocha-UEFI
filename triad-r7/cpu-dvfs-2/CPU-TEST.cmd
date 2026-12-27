@echo off
rem Starts the processor driver, tries its higher speeds for about 26 minutes, and stops it again.
title CPU test
cd /d %SystemDrive%\MochaCpu || goto end
set "BAD="
echo.
echo   1224 and 1428 MHz instead of 1020. This takes about 26 minutes:
echo   one minute of hard work at 1020 MHz, ten at 1224, ten at 1428, and a try whether
echo   it slows down by itself. The tablet gets warm; that is the purpose.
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
echo   The screen stays on for forty minutes. You can close this window at any time.
cputest.exe hold
:end
echo.
pause
