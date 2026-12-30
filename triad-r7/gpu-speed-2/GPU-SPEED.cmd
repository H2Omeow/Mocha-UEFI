@echo off
rem Does the GPU count right at every speed, how much faster is it, and does it stay cool enough? An ordinary double click is enough.
rem An ordinary user may not write into C:\MochaGpu, so everything that is written down goes to the user's own folder.
title GPU speed test
cd /d "%~dp0" || goto end
set "OUT=%LOCALAPPDATA%\MochaGpu"
md "%OUT%" 2>nul
(echo not run yet>"%OUT%\speed.txt") 2>nul || set "OUT=%TEMP%"
echo.
echo   The GPU works at every speed for some seconds, and then as hard as it can for four minutes.
echo   The tablet gets warm; that is the purpose. Slower because of the heat is all right.
echo   Please leave it alone until this window turns green, yellow or red. This takes about six minutes.
echo.
gpu-speed.exe "%OUT%\speed.txt"
set "HOW=%ERRORLEVEL%"
echo.
if "%HOW%"=="0" (
  color 2F
  echo   ALL GOOD. The GPU goes by the work and by the heat, by itself.
) else if "%HOW%"=="2" (
  color 6F
  echo   NOTHING IS WRONG, BUT NOT EVERYTHING COULD BE TRIED. The lines above say what to do.
) else (
  color 4F
  echo   NOT ALL GOOD. Some lines above begin with NOT.
)
echo.
echo   Please take a photo of this window. All lines are also written down for the computer.
echo   You can close this window at any time.
:end
echo.
pause
