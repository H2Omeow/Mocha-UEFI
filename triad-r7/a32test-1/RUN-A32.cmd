@echo off
title A32 test
cd /d "%~dp0"
echo.>WRITE.TST || cd /d "%USERPROFILE%\Desktop"
del WRITE.TST 2>nul
ver > INFO.TXT
>> INFO.TXT echo %DATE% %TIME% processors %NUMBER_OF_PROCESSORS%
echo This takes about three minutes. Please leave the window open.
echo.
"%~dp0a32fp.exe"
>> INFO.TXT echo a32fp exit %errorlevel%
echo.
call "%~dp0arm32-tests\run.cmd"
