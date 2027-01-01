@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
set "STEP=Opening the project directory"
echo [build] %STEP%...
cd /d "%~dp0" || goto fail
set "PY=.venv\Scripts\python.exe"
if exist "%PY%" goto install
set "STEP=Creating the virtual environment"
echo [build] %STEP%...
py -3.12 -m venv .venv
if "%ERRORLEVEL%"=="0" goto install
py -3 -m venv .venv
if "%ERRORLEVEL%"=="0" goto install
python -m venv .venv
if not "%ERRORLEVEL%"=="0" goto fail

:install
set "STEP=Installing build dependencies"
echo [build] %STEP%...
"%PY%" -m pip install -r requirements.txt "pyinstaller>=6.5"
if not "%ERRORLEVEL%"=="0" goto fail

set "ICON_ARGS="
for %%I in (YuanxiAPI.ico app.ico assets\YuanxiAPI.ico) do (
    if not defined ICON_ARGS if exist "%%I" if not exist "%%I\" (
        set ICON_ARGS=--icon "%%I" --add-data "%%I;."
    )
)
if not defined ICON_ARGS echo No icon found. To use a custom icon, put YuanxiAPI.ico next to build.bat and rebuild.
set "STEP=Building YuanxiAPI with PyInstaller"
echo [build] %STEP%...
"%PY%" -m PyInstaller --noconfirm --clean --onedir --windowed --name YuanxiAPI ^
    --paths . %ICON_ARGS% --collect-all uvicorn --collect-all fastapi --collect-all openai ^
    --collect-submodules anyio._backends ^
    --hidden-import uvicorn.protocols.http.h11_impl --hidden-import uvicorn.loops.asyncio ^
    --hidden-import uvicorn.lifespan.off --hidden-import uvicorn.logging ^
    --hidden-import h11 --collect-data certifi yuanxi_api\__main__.py
if not "%ERRORLEVEL%"=="0" goto fail

set "STEP=Renaming the executable"
echo [build] %STEP%...
"%PY%" -c "from pathlib import Path; from yuanxi_api import APP_NAME; exe = Path('dist/YuanxiAPI/YuanxiAPI.exe'); exe.replace(exe.with_name(APP_NAME + '.exe'))"
if not "%ERRORLEVEL%"=="0" goto fail
echo Build complete. Distribute the entire dist\YuanxiAPI folder.
pause
exit /b 0

:fail
set "EXIT_CODE=%ERRORLEVEL%"
echo [ERROR] %STEP% failed with exit code %EXIT_CODE%.
echo Check the messages above and close any running copy of the packaged app.
pause
exit /b %EXIT_CODE%
