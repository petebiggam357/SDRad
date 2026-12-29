@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "OPENBLAS_NUM_THREADS=1"
set "OMP_NUM_THREADS=1"
set "MKL_NUM_THREADS=1"
set "PYTHONPATH=%SCRIPT_DIR%;%PYTHONPATH%"

if exist "%SCRIPT_DIR%.venv\Scripts\python.exe" (
    "%SCRIPT_DIR%.venv\Scripts\python.exe" -m sdrad %*
    exit /b %ERRORLEVEL%
)

where py >nul 2>nul
if %ERRORLEVEL%==0 (
    py -3 -m sdrad %*
    exit /b %ERRORLEVEL%
)

python -m sdrad %*
exit /b %ERRORLEVEL%
