@echo off
chcp 65001 >nul
title HiyoConvert - Setup
setlocal enabledelayedexpansion

:: Always work from the folder this script lives in. "Run as administrator"
:: starts cmd in System32, which used to break every relative path below.
cd /d "%~dp0"

echo.
echo  ===============================================
echo     HIYOCONVERT - Auto Setup
echo     Batch Audio Converter (multithreaded)
echo  ===============================================
echo.

:: ------------------------------------------------------------
:: Check / Install Python
:: ------------------------------------------------------------
:: Do not trust "where python": the Microsoft Store stub also matches but
:: cannot run. Executing code is the only reliable check.
python -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo [..] Python not found - installing via winget...
    where winget >nul 2>&1
    if errorlevel 1 (
        echo [!] winget not available. Install Python from: https://python.org/downloads
        pause
        exit /b 1
    )
    winget install -e --id Python.Python.3.14 --silent --accept-package-agreements --accept-source-agreements
    if !errorlevel! neq 0 (
        echo [!] winget failed. Install Python from: https://python.org/downloads
        pause
        exit /b 1
    )
    :: Refresh PATH for this session. cmd does not expand "*" inside PATH,
    :: so locate the real directory first.
    set "PYDIR="
    for /d %%i in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\Python.Python.*") do (
        if exist "%%i\python.exe" set "PYDIR=%%i"
    )
    if not defined PYDIR (
        for /d %%i in ("%LOCALAPPDATA%\Programs\Python\Python3*") do (
            if exist "%%i\python.exe" set "PYDIR=%%i"
        )
    )
    if defined PYDIR set "PATH=!PYDIR!;!PYDIR!\Scripts;%PATH%"
    python -c "import sys" >nul 2>&1
    if errorlevel 1 (
        echo [!] Python installed but not found on PATH.
        echo     Please restart this script or log out and back in.
        pause
        exit /b 1
    )
)
echo [OK] Python:
python --version
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
if %errorlevel% neq 0 (
    echo [!] Python 3.11 or newer is required.
    pause
    exit /b 1
)

:: ------------------------------------------------------------
:: Check / Install ffmpeg
:: ------------------------------------------------------------
:: "ffmpeg -version", not "where ffmpeg": a stale WinGet shim can exist while
:: the package behind it is gone.
ffmpeg -version >nul 2>&1
if %errorlevel% neq 0 (
    echo [..] ffmpeg not found - installing via winget...
    winget install -e --id Gyan.FFmpeg --silent --accept-package-agreements --accept-source-agreements
    :: winget does not refresh PATH for the current session.
    set "FFDIR="
    for /d %%i in ("%LOCALAPPDATA%\Microsoft\WinGet\Packages\Gyan.FFmpeg_*") do (
        if exist "%%i\bin\ffmpeg.exe" set "FFDIR=%%i\bin"
        if exist "%%i\ffmpeg.exe" set "FFDIR=%%i"
    )
    if defined FFDIR call :add_to_path "!FFDIR!"
    ffmpeg -version >nul 2>&1
    if !errorlevel! neq 0 (
        echo [!] winget install did not provide a working ffmpeg.
        echo.
        echo     Choose an option:
        echo     [1] Auto-detect ffmpeg on this computer
        echo     [2] Enter ffmpeg path manually
        echo     [3] Download ffmpeg automatically (verified)
        echo     [4] Exit and install manually
        echo.
        set /p FF_OPT="> "
        if "!FF_OPT!"=="1" goto :autodetect_ffmpeg
        if "!FF_OPT!"=="2" goto :manual_ffmpeg
        if "!FF_OPT!"=="3" goto :download_ffmpeg
        goto :ffmpeg_fail
    )
) else (
    echo [OK] ffmpeg found
)
echo ffmpeg:
ffmpeg -version 2>&1 | findstr "ffmpeg version"
goto :install_pkg

:autodetect_ffmpeg
echo [..] Searching common install locations for ffmpeg.exe...
for %%d in (
    "%LOCALAPPDATA%\Microsoft\WinGet\Packages"
    "%ProgramFiles%"
    "%ProgramFiles(x86)%"
    "C:\ffmpeg"
    "C:\ProgramData\chocolatey"
) do (
    for /f "delims=" %%i in ('dir /s /b "%%~d\ffmpeg.exe" 2^>nul') do (
        set "FFDIR=%%~dpi"
        goto :found_ffmpeg
    )
)
echo [!] Could not auto-detect ffmpeg.
goto :manual_ffmpeg

:found_ffmpeg
echo [OK] Found ffmpeg at: !FFDIR!
call :add_to_path "!FFDIR!"
goto :install_pkg

:manual_ffmpeg
echo.
echo     Enter the full path to the folder containing ffmpeg.exe
echo     (e.g. C:\ffmpeg\bin)
set /p FFDIR="> "
if not exist "!FFDIR!\ffmpeg.exe" (
    echo [!] ffmpeg.exe not found in !FFDIR!
    goto :ffmpeg_fail
)
call :add_to_path "!FFDIR!"
goto :install_pkg

:download_ffmpeg
echo [..] Downloading ffmpeg (release build)...
set "FFURL=https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
set "FFZIP=%TEMP%\hiyoconvert-ffmpeg.zip"
set "FFTMP=%TEMP%\hiyoconvert-ffmpeg-extract"
:: Per-user install: no administrator rights needed.
set "FFDIR=%LOCALAPPDATA%\ffmpeg"
if exist "%FFZIP%" del "%FFZIP%" >nul 2>&1
:: -f: an HTTP error page must not be saved as a "zip".
curl.exe -fL --retry 3 --retry-delay 2 -o "%FFZIP%" "%FFURL%"
if errorlevel 1 goto :download_failed
curl.exe -fsSL -o "%FFZIP%.sha256" "%FFURL%.sha256"
if errorlevel 1 (
    echo [!] Could not download the checksum; refusing to install an unverified archive.
    goto :ffmpeg_fail
)
set "FFEXPECT="
set /p FFEXPECT=<"%FFZIP%.sha256"
set "FFHASH="
for /f "delims=" %%h in ('powershell -NoProfile -Command "(Get-FileHash -LiteralPath $env:FFZIP -Algorithm SHA256).Hash.ToLower()"') do set "FFHASH=%%h"
if /i not "!FFHASH!"=="!FFEXPECT!" (
    echo [!] Checksum mismatch. Expected !FFEXPECT!, got !FFHASH!.
    del "%FFZIP%" >nul 2>&1
    goto :ffmpeg_fail
)
echo [OK] Checksum verified
echo [..] Extracting...
if exist "%FFTMP%" rmdir /s /q "%FFTMP%"
powershell -NoProfile -Command "Expand-Archive -LiteralPath $env:FFZIP -DestinationPath $env:FFTMP -Force"
if errorlevel 1 (
    echo [!] Extraction failed.
    goto :ffmpeg_fail
)
for /d %%i in ("%FFTMP%\*") do (
    if exist "%%i\bin\ffmpeg.exe" (
        if not exist "!FFDIR!" mkdir "!FFDIR!"
        copy /y "%%i\bin\ffmpeg.exe" "!FFDIR!\ffmpeg.exe" >nul
        copy /y "%%i\bin\ffprobe.exe" "!FFDIR!\ffprobe.exe" >nul
        copy /y "%%i\bin\ffplay.exe" "!FFDIR!\ffplay.exe" >nul
    )
)
if not exist "!FFDIR!\ffmpeg.exe" (
    echo [!] Extraction failed.
    goto :ffmpeg_fail
)
call :add_to_path "!FFDIR!"
echo [OK] ffmpeg downloaded and installed to !FFDIR!
del "%FFZIP%" >nul 2>&1
del "%FFZIP%.sha256" >nul 2>&1
rmdir /s /q "%FFTMP%" 2>nul
goto :install_pkg

:download_failed
echo [!] Download failed. Check your internet connection.
goto :ffmpeg_fail

rem Add a dir to this session's PATH and, permanently, to the User PATH.
rem Never do `setx PATH "!D!;%PATH%"` -- %PATH% is Machine+User merged and
rem setx truncates at 1024 chars, silently corrupting the system PATH.
:add_to_path
set "PATH=%~1;%PATH%"
:: Pass the path through the environment, not through PowerShell source:
:: a folder named  it's & (admin)  must not be able to break the command.
set "FFDIR_ARG=%~1"
powershell -NoProfile -Command ^
    "$d=$env:FFDIR_ARG; $p=[Environment]::GetEnvironmentVariable('Path','User');" ^
    "if($p -and $p.Split(';') -notcontains $d){[Environment]::SetEnvironmentVariable('Path',(\"$d;$p\"),'User');'added'}" ^
    "elseif($p){'already'}else{[Environment]::SetEnvironmentVariable('Path',$d,'User');'added'}" 2>nul | findstr /i "added" >nul && echo [OK] ffmpeg added to PATH permanently || echo [WARN] could not update PATH permanently
goto :eof

:ffmpeg_fail
echo.
echo [!] ffmpeg could not be installed automatically.
echo.
echo     Manual installation:
echo     1. Download from: https://ffmpeg.org/download.html
echo     2. Extract to a folder, e.g. %LOCALAPPDATA%\ffmpeg
echo     3. Add its bin folder to your PATH
echo.
pause
exit /b 1

:: ------------------------------------------------------------
:: Install Python packages
:: ------------------------------------------------------------
:install_pkg
echo.
echo [..] Installing Python packages...
python -m pip install --disable-pip-version-check -r "%~dp0requirements.txt" --quiet
if %errorlevel% neq 0 (
    echo [!] pip install failed. Try: python -m pip install --upgrade pip
    pause
    exit /b 1
)
echo [OK] Packages installed

:: ------------------------------------------------------------
:: Done
:: ------------------------------------------------------------
echo.
echo  ===============================================
echo     Setup complete!
echo.
echo     Quick start:
echo       Double-click  convert.bat
echo       Or run:       python hiyo-convert.py
echo       Or with path: python hiyo-convert.py "D:\Music"
echo  ===============================================
echo.
pause
