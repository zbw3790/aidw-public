@echo off
setlocal
where py.exe >nul 2>nul
if not errorlevel 1 goto :launcher
where python.exe >nul 2>nul
if not errorlevel 1 goto :path_python
>&2 echo AIDW Orchestrator requires Python 3.12 or newer. Install Python and enable the launcher or add python.exe to PATH.
exit /b 2

:launcher
py.exe -3 -I -B -X utf8 "%~dp0launch.py" %*
exit /b %errorlevel%

:path_python
python.exe -I -B -X utf8 "%~dp0launch.py" %*
exit /b %errorlevel%
