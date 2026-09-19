@echo off
rem ConfigView 打包脚本（需先完成 venv 与 pyinstaller 安装）
rem 用法: build.bat
setlocal
set VENV=%~dp0.venv
if not exist "%VENV%\Scripts\python.exe" (
  echo [1/3] 创建虚拟环境...
  C:\Python314\python.exe -m venv "%VENV%"
)
echo [2/3] 安装/更新 PyInstaller...
"%VENV%\Scripts\python.exe" -m pip install --upgrade pyinstaller
echo [3/3] 打包...
cd /d "%~dp0"
"%VENV%\Scripts\python.exe" -m PyInstaller --onefile --noconsole --clean ^
  --name ConfigView run.py
echo.
echo 完成: dist\ConfigView.exe
endlocal
