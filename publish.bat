@echo off
title Facebook Video Downloader - publish
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0windows\publish.ps1"
echo.
pause
