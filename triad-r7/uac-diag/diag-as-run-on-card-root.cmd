@echo off
rem Mocha: read-only diagnostics for "The parameter is incorrect" on elevated programs.
rem Changes no setting. Writes only C:\diag-out.txt. Run from a normal cmd: C:\diag
set O=C:\diag-out.txt
echo ==== diag 1 %date% %time% > %O%
ver >> %O% 2>&1
echo ---- whoami >> %O%
whoami >> %O% 2>&1
whoami /groups >> %O% 2>&1
whoami /priv >> %O% 2>&1
echo ---- env >> %O%
echo COMPAT=[%__COMPAT_LAYER%] NPROC=%NUMBER_OF_PROCESSORS% SESSION=%SESSIONNAME% >> %O%
echo TEMP=%TEMP% >> %O%
echo ---- services >> %O%
sc query appinfo >> %O% 2>&1
sc query seclogon >> %O% 2>&1
sc query luafv >> %O% 2>&1
tasklist /svc /fi "services eq appinfo" >> %O% 2>&1
echo ---- policy >> %O%
reg query HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System >> %O% 2>&1
echo ---- A: CreateProcess taskmgr, no shell (expect 740 = needs elevation) >> %O%
powershell -NoProfile -Command "$p=New-Object Diagnostics.ProcessStartInfo 'C:\Windows\System32\Taskmgr.exe'; $p.UseShellExecute=$false; try{$x=[Diagnostics.Process]::Start($p); 'STARTED pid '+$x.Id}catch{'ERR '+$_.Exception.InnerException.NativeErrorCode+' '+$_.Exception.InnerException.Message}" >> %O% 2>&1
echo ---- B: same with RunAsInvoker >> %O%
set __COMPAT_LAYER=RunAsInvoker
powershell -NoProfile -Command "$p=New-Object Diagnostics.ProcessStartInfo 'C:\Windows\System32\Taskmgr.exe'; $p.UseShellExecute=$false; try{$x=[Diagnostics.Process]::Start($p); 'STARTED pid '+$x.Id}catch{'ERR '+$_.Exception.InnerException.NativeErrorCode+' '+$_.Exception.InnerException.Message}" >> %O% 2>&1
set __COMPAT_LAYER=
echo ---- C: ShellExecute taskmgr (auto elevation) >> %O%
powershell -NoProfile -Command "try{$x=Start-Process 'C:\Windows\System32\Taskmgr.exe' -PassThru -ErrorAction Stop; 'STARTED pid '+$x.Id}catch{'ERR '+$_.Exception.NativeErrorCode+' '+$_.Exception.Message}" >> %O% 2>&1
echo ---- D: ShellExecute runas cmd (a prompt may appear: choose Yes) >> %O%
powershell -NoProfile -Command "try{$x=Start-Process cmd.exe -ArgumentList '/c whoami /groups >C:\diag-elev.txt 2>&1' -Verb RunAs -PassThru -ErrorAction Stop; 'STARTED pid '+$x.Id}catch{'ERR '+$_.Exception.NativeErrorCode+' '+$_.Exception.Message}" >> %O% 2>&1
echo ---- E: mmc >> %O%
powershell -NoProfile -Command "try{$x=Start-Process mmc.exe -PassThru -ErrorAction Stop; 'STARTED pid '+$x.Id}catch{'ERR '+$_.Exception.NativeErrorCode+' '+$_.Exception.Message}" >> %O% 2>&1
echo ---- after >> %O%
tasklist /fi "imagename eq consent.exe" >> %O% 2>&1
tasklist /fi "imagename eq Taskmgr.exe" >> %O% 2>&1
sc query appinfo >> %O% 2>&1
echo ==== end %time% >> %O%
echo Done. Result: %O%
