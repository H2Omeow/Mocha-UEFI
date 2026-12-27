@echo off
setlocal EnableExtensions
title Format drive D as exFAT
set "VOL=@GUID@"
set "T="
for %%L in (D E F G H I J K L M N O P Q R S T U V W Y Z) do mountvol %%L: /L 2>nul | find /i "%VOL%" >nul && set "T=%%L:"
if not defined T (
  echo The empty 42 GB partition has no drive letter. Nothing was changed.
  goto :end
)
fsutil fsinfo volumeinfo %T%\ >nul 2>&1 && (
  echo Drive %T% has a file system already. Nothing was changed.
  goto :end
)
echo Drive %T% is the empty 42 GB partition. Type Y and press Enter to format it.
echo.
format %T% /fs:exfat /q /v:Data
if errorlevel 1 (echo NOT formatted. Take a photo of this window.) else (echo DONE. Drive %T% is ready.)
:end
echo.
pause
