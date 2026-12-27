@echo off
rem First the Direct3D half of the graphics driver alone. If that is good, the same scenes through Windows' own Direct3D; for that the
rem driver file stands in System32 for a minute, where only mochad3d.exe may use it, and is taken away again.
title Direct3D test
cd /d %SystemDrive%\MochaGpu || goto end
set "BAD="
set "BAD2="
set "UMD=%SystemRoot%\System32\mochaum"
del d3d-*.txt d3d-*.log 2>nul
echo.
echo   The GPU draws test pictures now. This takes some minutes.
echo   Please leave the tablet on until this window turns green, yellow or red.
echo.
mochad3d.exe direct || set "BAD=1"
copy /y "%TEMP%\mochad3d.txt" d3d-1.txt >nul
if defined BAD goto done
echo.
echo   Part 1 is good. Now part 2: the same through Windows' own Direct3D.
echo.
copy /y mochaum.dll "%UMD%.dll" >nul || goto nocopy
echo log>"%UMD%.ini"
mochad3d.exe runtime || set "BAD2=1"
copy /y "%TEMP%\mochad3d.txt" d3d-2.txt >nul
copy /y "%TEMP%\mochaum-mochad3d.exe.log" d3d-2.log >nul 2>nul
if defined BAD2 goto away
echo.
echo   Part 2 is good. Now a window with a turning cube, for 15 seconds.
echo.
mochad3d.exe window || set "BAD2=1"
copy /y "%TEMP%\mochad3d.txt" d3d-3.txt >nul
copy /y "%TEMP%\mochaum-mochad3d.exe.log" d3d-3.log >nul 2>nul
goto away
:nocopy
echo NOT the driver file could not be copied to System32
set "BAD2=1"
:away
del "%UMD%.ini" 2>nul
del "%UMD%.dll" 2>nul
if exist "%UMD%.dll" (
  ping -n 6 127.0.0.1 >nul
  del "%UMD%.dll" 2>nul
)
if exist "%UMD%.dll" echo   Note: mochaum.dll is still in System32, some program holds it. That does no harm.
:done
echo.
if defined BAD (
  color 4F
  echo   PART 1 IS NOT GOOD. Some lines above begin with NOT.
) else if defined BAD2 (
  color 6F
  echo   PART 1 IS GOOD, PART 2 IS NOT. Some lines above begin with NOT.
) else (
  color 2F
  echo   ALL GOOD.
)
echo.
echo   Please take a photo of this window. All lines are also in %SystemDrive%\MochaGpu, files d3d-1 to d3d-3.
echo   The screen stays on for ten minutes. You can close this window at any time.
if exist gputest.exe gputest.exe hold
:end
echo.
pause
