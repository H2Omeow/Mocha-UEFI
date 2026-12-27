@echo off
rem Portrait 1536x2048, text 200% (looks like 768x1024): the way the tablet was set before.
"%~dp0ScreenFit.exe" portrait /y
"%~dp0ScreenFit.exe" scale 200
if errorlevel 1 pause
