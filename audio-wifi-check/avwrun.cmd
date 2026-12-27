@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if exist done.txt exit /b 1
>guest.txt echo AVW_ENTERPRISE_CHECK_V1
if exist session.id type session.id >>guest.txt
ver >>guest.txt
reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v EditionID >>guest.txt 2>&1
reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v CurrentBuild >>guest.txt 2>&1
set /a mask=0
if exist stage.cmd call :stage
for %%s in (AudioEndpointBuilder Audiosrv WlanSvc) do call :service %%s
call :probe audio 1 render 0
call :probe enum 2 wlan enum
call :probe scan 4 wlan scan 0
call :probe join 8 wlan join Mocha-AVW-Lab 02:15:03:50:00:01 0
>>guest.txt echo batch.exit=%mask%
>done.txt echo AVW_COMPLETE=%mask%
if exist session.id type session.id >>done.txt
popd
exit /b %mask%

:stage
call "%~dp0stage.cmd"
set "install_rc=%errorlevel%"
>>guest.txt echo stage.install.exit=%install_rc%
if not "%install_rc%"=="0" set /a "mask|=16" >nul
exit /b %install_rc%

:service
>>guest.txt echo SERVICE %1 INITIAL
sc query %1 >>guest.txt 2>&1
net start %1 >>guest.txt 2>&1
>>guest.txt echo net.start.exit=%errorlevel%
sc query %1 >>guest.txt 2>&1
exit /b 0

:probe
>>guest.txt echo BEGIN %1
"%~dp0AvCheck.exe" %3 %4 %5 %6 %7 >>guest.txt 2>&1
set "rc=%errorlevel%"
>>guest.txt echo END %1 rc=%rc%
if not "%rc%"=="0" set /a "mask|=%2" >nul
exit /b %rc%
