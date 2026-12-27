@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :shell
cd /d "%D%\"
set G=HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers
echo == start > OUT.TXT
ScreenFit info >> OUT.TXT
reg query %G%\Configuration /s > REG1.TXT 2>&1
reg query %G%\ScaleFactors /s >> REG1.TXT 2>&1
for %%o in (landscape portrait2 landscape2 portrait) do (
echo == %%o >> OUT.TXT
ScreenFit %%o /y >> OUT.TXT
echo exit ? >> OUT.TXT
ScreenFit info >> OUT.TXT
echo now %%o
ping -n 7 127.0.0.1 > nul
)
for %%s in (100 125 150 175 200 225 250 300 500 90) do (
echo == scale %%s >> OUT.TXT
ScreenFit scale %%s >> OUT.TXT
ScreenFit info >> OUT.TXT
)
echo == fit >> OUT.TXT
ScreenFit fit >> OUT.TXT
ScreenFit info >> OUT.TXT
reg query %G%\Configuration /s > REG2.TXT 2>&1
reg query %G%\ScaleFactors /s >> REG2.TXT 2>&1
reg query "HKCU\Control Panel\Desktop\PerMonitorSettings" /s >> REG2.TXT 2>&1
echo FINISHED > DONE.TXT
:shell
cmd /k prompt $g
