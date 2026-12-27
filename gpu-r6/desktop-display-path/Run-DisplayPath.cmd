@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "base=%~dp0"
if "%base:~0,2%"=="\\" goto nonlocal
if not exist "%~dp0DisplayPath.exe" goto missing
if exist "%~dp0DisplayPath.txt" goto exists
"%~dp0DisplayPath.exe" > "%~dp0DisplayPath.txt"
set "rc=%errorlevel%"
if not exist "%~dp0DisplayPath.txt" goto failed
if "%rc%"=="0" goto done
if "%rc%"=="1" goto partial
if "%rc%"=="2" goto queryerror
:failed
echo Could not run or write the report. Do not change system policy.
pause
exit /b 3
:done
echo Saved DisplayPath.txt in this folder.
pause
exit /b 0
:partial
echo Saved DisplayPath.txt. Some path or mode details were unavailable.
pause
exit /b 1
:queryerror
echo Saved DisplayPath.txt. The display query did not complete.
pause
exit /b 2
:nonlocal
echo Extract all files to a writable local folder, not a share.
pause
exit /b 3
:exists
echo DisplayPath.txt already exists. To run again, rename the previous report first.
pause
exit /b 3
:missing
echo DisplayPath.exe not found. Extract all files from the ZIP first.
pause
exit /b 3
