@echo off
rem ============================================================
rem  D2RLoader Manager - build script (single-file exe)
rem  Usage: build.bat
rem
rem  NOTE: keep this file ASCII-only. cmd.exe reads .bat in the
rem  console codepage (cp936 here), so UTF-8 CJK comments corrupt
rem  the script and break command parsing.
rem
rem  All packaging options live in D2RLoaderManager.spec - the
rem  single source of truth. This script only installs deps and
rem  calls PyInstaller.
rem ============================================================
setlocal
cd /d "%~dp0"
set VENV=%~dp0.venv

if not exist "%VENV%\Scripts\python.exe" (
  echo [1/3] creating venv...
  C:\Python314\python.exe -m venv "%VENV%"
)

echo [2/3] installing dependencies...
rem pillow  : required by PyInstaller to write the exe icon resource
rem py7zr    : runtime dependency for .7z import
"%VENV%\Scripts\python.exe" -m pip install --quiet --upgrade fastapi uvicorn websockets pywebview python-multipart py7zr pillow pyinstaller
if errorlevel 1 (
  echo dependency install failed
  exit /b 1
)

echo [3/3] generating icon and building...
"%VENV%\Scripts\python.exe" tools\make_icon.py
if errorlevel 1 (
  echo icon generation failed
  exit /b 1
)
"%VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean D2RLoaderManager.spec
if errorlevel 1 (
  echo build failed
  exit /b 1
)

echo.
echo done. built:
for %%f in (dist\*.exe) do echo   %%f
endlocal
