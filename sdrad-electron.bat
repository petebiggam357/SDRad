@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
set "OPENBLAS_NUM_THREADS=1"
set "OMP_NUM_THREADS=1"
set "MKL_NUM_THREADS=1"

if exist "%SCRIPT_DIR%electron\node_modules\.bin\electron.cmd" (
    call "%SCRIPT_DIR%electron\node_modules\.bin\electron.cmd" "%SCRIPT_DIR%electron" %*
    exit /b %ERRORLEVEL%
)

where electron >nul 2>nul
if %ERRORLEVEL%==0 (
    electron "%SCRIPT_DIR%electron" %*
    exit /b %ERRORLEVEL%
)

echo Electron not found. Run: cd "%SCRIPT_DIR%electron" ^&^& npm install
exit /b 1
