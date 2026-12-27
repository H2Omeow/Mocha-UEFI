@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :shell
cd /d "%D%\"
set G=HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers
ScreenFit info > OUT.TXT
probe > PROBE.TXT
ScreenFit scale 150 >> OUT.TXT
ScreenFit info >> OUT.TXT
ScreenFit scale 300 >> OUT.TXT
if errorlevel 2 echo exit2 >> OUT.TXT
ScreenFit scale 90 >> OUT.TXT
if errorlevel 1 echo exit1 >> OUT.TXT
ScreenFit scale 200 >> OUT.TXT
reg query %G%\Configuration /s > REG0.TXT 2>&1
ScreenFit landscape /y >> OUT.TXT
ScreenFit info >> OUT.TXT
reg query %G% /s > REG1.TXT 2>&1
ScreenFit portrait /y >> OUT.TXT
reg query %G%\Configuration /s > REG2.TXT 2>&1
echo FINISHED > DONE.TXT
ScreenFit
echo window closed >> OUT.TXT
ScreenFit info >> OUT.TXT
reg query %G%\Configuration /s > REG3.TXT 2>&1
:shell
cmd /k prompt $g
