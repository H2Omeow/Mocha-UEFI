@echo off
setlocal EnableExtensions
wpeinit
set "D="
for %%V in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%V:\WITNESS.TAG set "D=%%V:"
if not defined D exit /b 2
if exist %D%\TESTNEXT.TAG (set "PHASE=TEST") else (set "PHASE=BASE")
set "LOG=%D%\%PHASE%.TXT"
set "T=%D%\tools"
set "BCD=%D%\EFI\Microsoft\Boot\BCD"
call :probe >%LOG% 2>&1
if /i "%PHASE%"=="TEST" goto done
bcdedit /store %BCD% /set {default} testsigning on >>%LOG% 2>&1
set "BCDRC=%errorlevel%"
echo BCDEdit_SET_EXIT=%BCDRC% >>%LOG%
bcdedit /store %BCD% /enum {default} >>%LOG% 2>&1
if not "%BCDRC%"=="0" goto done
echo Requested BCDEdit TESTSIGNING ON on private WinPE loader. >%D%\TESTNEXT.TAG
:done
echo %PHASE% complete >%D%\%PHASE%.END
wpeutil shutdown
exit /b

:probe
ver
echo PHASE=%PHASE% SystemDrive=%SystemDrive% SystemRoot=%SystemRoot%
bcdedit /enum {current}
bcdedit /store %BCD% /enum {default}
reg query HKLM\SYSTEM\CurrentControlSet\Control\SecureBoot\State /v UEFISecureBootEnabled
%T%\ci.exe
echo CI_QUERY_EXIT=%errorlevel%
%T%\certutil.exe -addstore -f Root %T%\test.cer
echo ROOT_IMPORT_EXIT=%errorlevel%
%T%\certutil.exe -addstore -f TrustedPublisher %T%\test.cer
echo PUBLISHER_IMPORT_EXIT=%errorlevel%
copy /y %T%\probe.sys %SystemRoot%\System32\drivers\WdmProof.sys
%T%\sc.exe create WdmProof type= kernel start= demand binPath= System32\drivers\WdmProof.sys
echo SC_CREATE_EXIT=%errorlevel%
reg query HKLM\SYSTEM\CurrentControlSet\Services\WdmProof /v ProbeEntry
%T%\sc.exe start WdmProof
echo SC_START_EXIT=%errorlevel%
%T%\sc.exe query WdmProof
echo SC_QUERY_EXIT=%errorlevel%
reg query HKLM\SYSTEM\CurrentControlSet\Services\WdmProof /v ProbeEntry
echo ENTRY_MARKER_QUERY_EXIT=%errorlevel%
wevtutil qe Microsoft-Windows-CodeIntegrity/Operational /rd:true /c:6 /f:text
%T%\sc.exe stop WdmProof
echo SC_STOP_EXIT=%errorlevel%
exit /b
