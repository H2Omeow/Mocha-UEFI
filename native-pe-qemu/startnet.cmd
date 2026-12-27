@echo off
setlocal
set "sys=%SystemRoot%\System32"
set "log=%TEMP%\pe-personalization.log"
title Windows PE 17763 - native startup
color 1F
mode con cols=74 lines=9 >nul
>"%log%" echo Microsoft Windows PE ARM - startup
"%sys%\wpeinit.exe"
>>"%log%" echo wpeinit exit code %ERRORLEVEL%
"%sys%\reg.exe" add "HKCU\Control Panel\Desktop" /v WallpaperStyle /t REG_SZ /d 2 /f >>"%log%" 2>&1
"%sys%\reg.exe" add "HKCU\Control Panel\Desktop" /v TileWallpaper /t REG_SZ /d 0 /f >>"%log%" 2>&1
"%sys%\reg.exe" query "HKLM\SYSTEM\CurrentControlSet\Services\Themes" >>"%log%" 2>&1
if exist "%sys%\devmgmt.msc" if exist "%sys%\mmc.exe" start "" "%sys%\mmc.exe" "%sys%\devmgmt.msc"
if exist "%SystemRoot%\explorer.exe" (
    "%sys%\PeNativeStart.exe" /wallpaper >>"%log%" 2>&1
    start "" "%SystemRoot%\explorer.exe" shell:MyComputerFolder
    goto :end
)
echo This PC uses Microsoft Notepad's Open dialog.
"%sys%\PeNativeStart.exe" >>"%log%" 2>&1
set "viewrc=%ERRORLEVEL%"
>>"%log%" echo startup helper exit code %viewrc%
if "%viewrc%"=="10" start "" "%sys%\notepad.exe"
:end
endlocal
