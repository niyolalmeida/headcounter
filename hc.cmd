@echo off
rem Headcounter commands for Windows. Run "hc help" in this folder.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\windows\hc.ps1" %*
