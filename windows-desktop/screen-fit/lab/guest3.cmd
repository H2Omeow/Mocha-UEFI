@echo off
wpeinit
set "D="
for %%d in (C D E F G H I J K L M N O P Q R S T U V W Y Z) do if exist %%d:\MOCHACI.TAG set "D=%%d:"
if not defined D goto :shell
cd /d "%D%\"
echo started with the saved landscape setting
ScreenFit info > OUT.TXT
reg query HKLM\SYSTEM\CurrentControlSet\Control\GraphicsDrivers\Configuration /s > REG0.TXT 2>&1
echo FINISHED > DONE.TXT
:shell
cmd /k prompt $g
