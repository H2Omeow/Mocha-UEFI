@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "outdir=%~dp0"
set "overall=2"
:pick
set "tag=%RANDOM%-%RANDOM%"
set "summary=%outdir%Mocha-Summary-%tag%.txt"
set "private=%outdir%Mocha-Private-%tag%.txt"
if exist "%summary%" goto pick
if exist "%private%" goto pick
call :clearstatus
(echo Mocha R6 - local desktop read-only inventory) > "%summary%" 2>nul
if not errorlevel 1 goto localdetail
if /i "%outdir%"=="%TEMP%\" goto nowrite
set "outdir=%TEMP%\"
goto pick
:localdetail
call :clearstatus
(echo PRIVATE: device instance IDs may include serial numbers. Do not share this file.) > "%private%" 2>nul
if errorlevel 1 goto nodetail
if not exist "%SystemRoot%\System32\findstr.exe" goto nofilter
"%~dp0MochaCompute.exe" inventory >> "%private%" 2>&1
set "crc=%errorlevel%"
>> "%summary%" echo inventory.exit=%crc%
"%SystemRoot%\System32\findstr.exe" /B /L /C:"probe=" /C:"target=" /C:"madt.gicc_count=" /C:"madt.unavailable=" /C:"madt.error=" /C:"cpu.arch=" /C:"cpu.core[" /C:"cpu.process_mask=" /C:"cpu.windows_core_records=" /C:"dxgi.index=" /C:"dxgi.count=" /C:"dxgi.unavailable=" /C:"dxgi.factory_hr=" /C:"dxgi.enum_hr=" /C:"dxgi.desc_hr=" /C:"inventory.cpu=" "%private%" >> "%summary%"
"%SystemRoot%\System32\findstr.exe" /X /L /C:"probe=MochaCompute/2 build=15035 arch=5 mode=inventory" "%private%" >nul
if errorlevel 1 goto notarget
"%~dp0MochaPnP.exe" >> "%private%" 2>&1
set "prc=%errorlevel%"
>> "%summary%" echo pnp.exit=%prc%
"%SystemRoot%\System32\findstr.exe" /B /L /C:"NODES=" /C:"RESULT=" "%private%" >> "%summary%"
if errorlevel 1 goto missing
"%SystemRoot%\System32\findstr.exe" /B /L /C:"RESULT=" "%private%" >nul
if errorlevel 1 goto missing
if not "%crc%"=="0" goto partial
if not "%prc%"=="0" goto partial
"%SystemRoot%\System32\findstr.exe" /B /L /C:"cpu.arch=" "%summary%" >nul
if errorlevel 1 goto gaps
"%SystemRoot%\System32\findstr.exe" /B /L /C:"cpu.windows_core_records=" "%summary%" >nul
if errorlevel 1 goto gaps
"%SystemRoot%\System32\findstr.exe" /B /L /C:"madt.gicc_count=" /C:"madt.unavailable=" /C:"madt.error=" "%summary%" >nul
if errorlevel 1 goto gaps
"%SystemRoot%\System32\findstr.exe" /B /L /C:"dxgi.count=" "%summary%" >nul
if errorlevel 1 goto gaps
"%SystemRoot%\System32\findstr.exe" /X /L /C:"inventory.cpu=0 display=0" "%summary%" >nul
if errorlevel 1 goto gaps
"%SystemRoot%\System32\findstr.exe" /B /L /C:"NODES=" "%summary%" >nul
if errorlevel 1 goto gaps
"%SystemRoot%\System32\findstr.exe" /X /L /C:"RESULT=RESOURCE_SHAPE_ONLY" /C:"RESULT=NO_MATCHING_ALLOCATED_SHAPE" "%summary%" >nul
if errorlevel 1 goto gaps
set "overall=0"
>> "%summary%" echo report=queries_completed_not_hardware_validation
goto show
:missing
>> "%summary%" echo report=missing_pnp_summary
goto show
:gaps
>> "%summary%" echo report=missing_expected_summary_fields
goto show
:partial
>> "%summary%" echo report=incomplete_keep_error_codes
goto show
:notarget
>> "%summary%" echo pnp=skipped_target_not_confirmed
goto show
:nofilter
>> "%summary%" echo report=missing_system_findstr
goto show
:nodetail
>> "%summary%" echo report=cannot_create_private_log
goto show
:show
>> "%summary%" echo launcher.exit=%overall%
start "" "%SystemRoot%\System32\notepad.exe" "%summary%"
exit /b %overall%
:nowrite
echo No writable report directory. Extract the full ZIP to a local folder under Documents.
pause
exit /b 5
:clearstatus
exit /b 0
