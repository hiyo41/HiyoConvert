@echo off
chcp 65001 >nul
title HiyoConvert
setlocal enabledelayedexpansion

:: Check ffmpeg. "ffmpeg -version" also catches a stale WinGet shim whose
:: target was removed; "where ffmpeg" reports that shim as present.
ffmpeg -version >nul 2>&1
if errorlevel 1 (
    echo [!] ffmpeg not found!
    echo     Run setup.bat first, or install ffmpeg manually.
    pause
    exit /b 1
)

:: Drag-and-drop support: if a folder is dropped onto this .bat, use it.
:: A root like "D:\" ends in a backslash, which would escape the closing
:: quote in argv. Doubling it keeps the trailing separator intact.
if not "%~1"=="" (
    set "ARG=%~1"
    if "!ARG:~-1!"=="\" set "ARG=!ARG!\"
    python "%~dp0hiyo-convert.py" "!ARG!"
) else (
    python "%~dp0hiyo-convert.py"
)

:: Pause so window stays open
echo.
pause
