@echo off
setlocal
set "APP_DIR=%~dp0"
where pythonw >nul 2>nul
if %ERRORLEVEL%==0 (
    start "" pythonw "%APP_DIR%app.py" %*
) else (
    python "%APP_DIR%app.py" %*
)
