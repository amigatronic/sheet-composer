@echo off
setlocal EnableExtensions
rem  Always run from the repository root (this file lives in scripts\)
cd /d "%~dp0.."

rem ======================================================================
rem  Build sheet_composer.exe (Nuitka, standalone onefile, no external DLLs)
rem  Steps: environment check -> DLL pre-check -> Nuitka compile -> verify
rem ======================================================================

set "APP_SCRIPT=sheet_composer.py"
set "APP_NAME=SheetComposer"
set "APP_DESC=Sheet Composer (A5 / A4 / A3 / custom)"
set "APP_VERSION=0.0.0.0"
set "ICON_FILE=assets\sheet_composer.ico"
set "DLL_CHECK=scripts\check_dlls.py"
set "OUT_DIR=dist"
set "OUT_EXE=sheet_composer.exe"
set "CONSOLE_MODE=disable"
set "TEMPDIR_SPEC={CACHE_DIR}/{PRODUCT}/{VERSION}"

rem  "build_exe.bat debug" builds sheet_composer_debug.exe with a visible console.
rem  It extracts to a fresh temp folder on every run (never reuses the cache).
if /i "%~1"=="debug" (
    set "CONSOLE_MODE=force"
    set "OUT_EXE=sheet_composer_debug.exe"
    set "TEMPDIR_SPEC={TEMP}/{PRODUCT}_dbg_{PID}"
    echo [INFO] DEBUG build: console window enabled.
)

echo.
echo [1/4] Checking files and Python...
if not exist "%APP_SCRIPT%" (
    echo [ERROR] Script not found: %APP_SCRIPT%
    goto :fail
)
if not exist "%ICON_FILE%" (
    echo [ERROR] Icon not found: %ICON_FILE%
    goto :fail
)
if not exist "%DLL_CHECK%" (
    echo [ERROR] DLL checker not found: %DLL_CHECK%
    goto :fail
)

where python >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python was not found in PATH.
    goto :fail
)
python -c "import sys,struct; sys.exit(0 if sys.version_info>=(3,10) and struct.calcsize('P')==8 else 1)"
if errorlevel 1 (
    echo [ERROR] 64-bit Python 3.10 or newer is required.
    goto :fail
)

echo.
echo [2/4] Checking Python packages...
call :ensure_module nuitka nuitka
if errorlevel 1 goto :fail
call :ensure_module zstandard zstandard
if errorlevel 1 goto :fail
call :ensure_module pefile pefile
if errorlevel 1 goto :fail
call :ensure_module pymupdf pymupdf
if errorlevel 1 goto :fail
call :ensure_module PySide6 PySide6
if errorlevel 1 goto :fail

echo.
echo [3/4] DLL pre-check...
python "%DLL_CHECK%"
if errorlevel 1 (
    echo.
    echo [ERROR] DLL check failed. Fix the problems above before compiling.
    goto :fail
)

echo.
echo [4/4] Compiling with Nuitka (this can take several minutes)...
rem  pymupdf\mupdf.py is a ~2.7 MB generated file: MSVC runs out of heap space
rem  (C1002) when Nuitka turns it into C. Ship it as plain source instead.
set "PYMUPDF_DIR="
for /f "usebackq delims=" %%P in (`python -c "import importlib.util,os;print(os.path.dirname(importlib.util.find_spec('pymupdf').origin))"`) do set "PYMUPDF_DIR=%%P"
if not defined PYMUPDF_DIR (
    echo [ERROR] Could not locate the pymupdf package folder.
    goto :fail
)
if not exist "%PYMUPDF_DIR%\mupdf.py" (
    echo [ERROR] mupdf.py not found in the pymupdf package folder.
    goto :fail
)

rem  Version comes from __version__ in sheet_composer.py (X.Y.Z -> X.Y.Z.0 for the EXE metadata)
for /f "usebackq delims=" %%V in (`python -c "import re;print(re.search(r'__version__ = .([0-9.]+)', open('sheet_composer.py', encoding='utf-8').read()).group(1))"`) do set "APP_VERSION=%%V.0"
echo [INFO] Version: %APP_VERSION%

rem  Remove leftovers of a previous failed build
if exist "%OUT_DIR%\sheet_composer.build" rmdir /s /q "%OUT_DIR%\sheet_composer.build"
if exist "%OUT_DIR%\sheet_composer.onefile-build" rmdir /s /q "%OUT_DIR%\sheet_composer.onefile-build"

python -m nuitka ^
    --onefile ^
    --nofollow-import-to=pymupdf.mupdf ^
    --include-module=pymupdf._mupdf ^
    --include-module=inspect ^
    --include-module=weakref ^
    --include-module=traceback ^
    --include-module=codecs ^
    --include-module=typing ^
    --include-module=types ^
    --include-data-files="%PYMUPDF_DIR%\mupdf.py=pymupdf/mupdf.py" ^
    --assume-yes-for-downloads ^
    --enable-plugin=pyside6 ^
    --noinclude-dlls=*qpdf.dll ^
    --windows-console-mode=%CONSOLE_MODE% ^
    --windows-icon-from-ico="%ICON_FILE%" ^
    --company-name="%APP_NAME%" ^
    --product-name="%APP_NAME%" ^
    --file-description="%APP_DESC%" ^
    --file-version=%APP_VERSION% ^
    --product-version=%APP_VERSION% ^
    --onefile-tempdir-spec="%TEMPDIR_SPEC%" ^
    --output-dir="%OUT_DIR%" ^
    --output-filename="%OUT_EXE%" ^
    --remove-output ^
    "%APP_SCRIPT%"
if errorlevel 1 (
    echo.
    echo [ERROR] Nuitka compilation failed.
    goto :fail
)

if not exist "%OUT_DIR%\%OUT_EXE%" (
    echo [ERROR] Expected output not found: %OUT_DIR%\%OUT_EXE%
    goto :fail
)

echo.
echo ======================================================================
echo  BUILD OK: %OUT_DIR%\%OUT_EXE%
for %%F in ("%OUT_DIR%\%OUT_EXE%") do echo  Size: %%~zF bytes
echo ======================================================================
if not defined CI pause
exit /b 0

:ensure_module
rem  %1 = import name, %2 = pip package name
python -c "import %~1" >nul 2>&1
if not errorlevel 1 exit /b 0
echo [INFO] Installing %~2 ...
python -m pip install --upgrade %~2
if errorlevel 1 (
    echo [ERROR] Could not install %~2
    exit /b 1
)
exit /b 0

:fail
echo.
echo BUILD FAILED.
if not defined CI pause
exit /b 1
