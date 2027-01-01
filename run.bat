@echo off
setlocal EnableExtensions DisableDelayedExpansion
set "ERRORLEVEL="
set "STEP=Opening the project directory"
echo [run] %STEP%...
cd /d "%~dp0" || goto fail
set "PY=.venv\Scripts\python.exe"
echo [run] Checking for an existing virtual environment...
if exist "%PY%" goto check_deps

set "STEP=Creating .venv with py -3.12"
echo [run] %STEP%...
py -3.12 -m venv .venv
if "%ERRORLEVEL%"=="0" goto check_deps
echo [run] %STEP% failed with exit code %ERRORLEVEL%. Trying py -3.
py -3 -m venv .venv
if "%ERRORLEVEL%"=="0" goto check_deps
echo [run] Creating .venv with py -3 failed with exit code %ERRORLEVEL%. Trying python.
set "STEP=Creating .venv with python"
python -m venv .venv
if not "%ERRORLEVEL%"=="0" goto fail

:check_deps
echo [run] Checking dependencies...
"%PY%" -c "import fastapi, uvicorn, httpx, openai" >nul 2>&1
if "%ERRORLEVEL%"=="0" goto launch
set "STEP=Installing dependencies"
echo [run] %STEP%...
"%PY%" -m pip install -r requirements.txt
if not "%ERRORLEVEL%"=="0" goto fail

:launch
set "STEP=Starting YuanxiAPI"
echo [run] %STEP%...
"%PY%" -m yuanxi_api
if not "%ERRORLEVEL%"=="0" goto fail
exit /b 0

:fail
set "EXIT_CODE=%ERRORLEVEL%"
echo [ERROR] %STEP% failed with exit code %EXIT_CODE%.
echo Check your Python installation and the messages above.
pause
exit /b %EXIT_CODE%
