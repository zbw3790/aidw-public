@echo off
setlocal
where py.exe >nul 2>nul
if errorlevel 1 (
    python.exe -I -B -X utf8 "%~dp0launch.py" %*
) else (
    py.exe -3 -I -B -X utf8 "%~dp0launch.py" %*
)
exit /b %errorlevel%
