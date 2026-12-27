@echo off
rem Landscape 2048x1536, text 150% (looks like 1365x1024). No activation, no administrator. Undo: the other script.
"%~dp0ScreenFit.exe" landscape /y
"%~dp0ScreenFit.exe" scale 150
if errorlevel 1 pause
