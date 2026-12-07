@echo off
setlocal DisableDelayedExpansion
cd /d "%~dp0" || goto failed
set "ESTIMATE_DATA_DIR=%~dp0preview-data"
set "ESTIMATE_PORT=0"
set "ESTIMATE_ALLOW_PYPI="
if "%~1"=="" (
    call "%~dp0RUN_WIZARD.bat"
) else (
    call "%~dp0RUN_WIZARD.bat" "%~1"
)
if errorlevel 1 goto failed
exit /b 0

:failed
echo UI preview could not start. Check the preceding message and README.md.
pause
exit /b 1
