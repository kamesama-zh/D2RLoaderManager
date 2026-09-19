@echo off
rem ConfigView WebUI 打包脚本（需先完成 venv 与 pyinstaller 安装）
rem 用法: build.bat
setlocal
set VENV=%~dp0.venv
if not exist "%VENV%\Scripts\python.exe" (
  echo [1/4] 创建虚拟环境...
  C:\Python314\python.exe -m venv "%VENV%"
)
echo [2/4] 安装依赖...
"%VENV%\Scripts\python.exe" -m pip install --quiet fastapi uvicorn websockets pywebview python-multipart pyinstaller
echo [3/4] 打包...
cd /d "%~dp0"
"%VENV%\Scripts\python.exe" -m PyInstaller --onefile --noconsole --clean ^
  --add-data "web\static;web\static" ^
  --hidden-import uvicorn.logging ^
  --hidden-import uvicorn.protocols ^
  --hidden-import uvicorn.protocols.http ^
  --hidden-import uvicorn.protocols.websockets ^
  --hidden-import uvicorn.protocols.websockets.websockets_impl ^
  --hidden-import uvicorn.lifespan.online ^
  --hidden-import websockets ^
  --name ConfigView run.py
echo [4/4] 完成: dist\ConfigView.exe
echo.
endlocal
