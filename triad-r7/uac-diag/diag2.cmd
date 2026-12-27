@echo off
rem Mocha diag 2: which step of elevation fails. Changes no setting; one scheduled task and two
rem temporary files are created and removed again.
rem Writes only %USERPROFILE%\diag2-out.txt. Run from a normal cmd: C:\diag2
set O=%USERPROFILE%\diag2-out.txt
set S=C:\Windows\System32
echo ==== diag 2 %date% %time% > "%O%"
echo ---- 1 service >> "%O%"
sc queryex appinfo >> "%O%" 2>&1
sc qc appinfo >> "%O%" 2>&1
sc sdshow appinfo >> "%O%" 2>&1
echo ---- 2 taskmgr direct, no compat layer (cmd falls back to the shell) >> "%O%"
set __COMPAT_LAYER=
start "" "%S%\Taskmgr.exe" >> "%O%" 2>&1
echo errorlevel=%errorlevel% >> "%O%"
ping -n 4 127.0.0.1 > nul
tasklist /fi "imagename eq Taskmgr.exe" >> "%O%" 2>&1
taskkill /im Taskmgr.exe >> "%O%" 2>&1
echo ---- 3 taskmgr direct with RunAsInvoker (no elevation asked) >> "%O%"
set __COMPAT_LAYER=RunAsInvoker
start "" "%S%\Taskmgr.exe" >> "%O%" 2>&1
echo errorlevel=%errorlevel% >> "%O%"
ping -n 4 127.0.0.1 > nul
tasklist /fi "imagename eq Taskmgr.exe" >> "%O%" 2>&1
taskkill /im Taskmgr.exe >> "%O%" 2>&1
echo ---- 4 mmc devmgmt with RunAsInvoker >> "%O%"
start "" "%S%\mmc.exe" "%S%\devmgmt.msc" >> "%O%" 2>&1
echo errorlevel=%errorlevel% >> "%O%"
ping -n 6 127.0.0.1 > nul
tasklist /fi "imagename eq mmc.exe" >> "%O%" 2>&1
taskkill /im mmc.exe >> "%O%" 2>&1
set __COMPAT_LAYER=
echo ---- 5 runas verb on a copy of cmd.exe outside System32 >> "%O%"
copy /y "%S%\cmd.exe" "%USERPROFILE%\cmdcopy.exe" >> "%O%" 2>&1
powershell -NoProfile -Command "try{$x=Start-Process $env:USERPROFILE\cmdcopy.exe -ArgumentList '/c exit' -Verb RunAs -PassThru -ErrorAction Stop; 'STARTED pid '+$x.Id}catch{'ERR '+$_.Exception.Message}" >> "%O%" 2>&1
del "%USERPROFILE%\cmdcopy.exe" >> "%O%" 2>&1
echo ---- 6 runas verb on notepad, from C:\ as current directory >> "%O%"
pushd C:\
powershell -NoProfile -Command "try{$x=Start-Process notepad.exe -Verb RunAs -PassThru -ErrorAction Stop; 'STARTED pid '+$x.Id}catch{'ERR '+$_.Exception.Message}" >> "%O%" 2>&1
popd
taskkill /im notepad.exe >> "%O%" 2>&1
echo ---- 7 a service starts a process in this session (scheduled task, not elevated) >> "%O%"
schtasks /create /f /tn MochaDiag /sc once /st 23:59 /tr "%S%\cmd.exe /c echo task-ran>%USERPROFILE%\diag2-task.txt" >> "%O%" 2>&1
schtasks /run /tn MochaDiag >> "%O%" 2>&1
ping -n 6 127.0.0.1 > nul
schtasks /query /tn MochaDiag /fo list /v >> "%O%" 2>&1
if exist "%USERPROFILE%\diag2-task.txt" (type "%USERPROFILE%\diag2-task.txt" >> "%O%") else (echo task output missing >> "%O%")
schtasks /delete /f /tn MochaDiag >> "%O%" 2>&1
del "%USERPROFILE%\diag2-task.txt" > nul 2>&1
echo ---- 8 WMI creates taskmgr (ReturnValue is the CreateProcess result class) >> "%O%"
wmic process call create "%S%\Taskmgr.exe" >> "%O%" 2>&1
ping -n 3 127.0.0.1 > nul
taskkill /im Taskmgr.exe >> "%O%" 2>&1
echo ---- 9 event logs readable by this user >> "%O%"
wevtutil el | findstr /i "uac lua appinfo consent codeintegrity applocker" >> "%O%" 2>&1
wevtutil qe Application /c:12 /rd:true /f:text >> "%O%" 2>&1
wevtutil qe System /c:12 /rd:true /f:text >> "%O%" 2>&1
wevtutil qe Microsoft-Windows-CodeIntegrity/Operational /c:12 /rd:true /f:text >> "%O%" 2>&1
wevtutil qe Microsoft-Windows-UAC/Operational /c:12 /rd:true /f:text >> "%O%" 2>&1
echo ---- 10 lockdown >> "%O%"
powershell -NoProfile -Command "$ExecutionContext.SessionState.LanguageMode" >> "%O%" 2>&1
reg query "HKLM\SYSTEM\CurrentControlSet\Control\CI" /s >> "%O%" 2>&1
reg query "HKLM\SYSTEM\CurrentControlSet\Control\Session Manager\Environment" /v __PSLockdownPolicy >> "%O%" 2>&1
echo ==== end %time% >> "%O%"
echo Done. Result: %O%
