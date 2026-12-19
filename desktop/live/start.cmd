@echo off
setlocal
set "runtime=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%runtime%" goto found
set "runtime="
for /f "delims=" %%P in ('where.exe python.exe 2^>nul ^| findstr.exe /i /v "\\WindowsApps\\"') do if not defined runtime set "runtime=%%P"
if defined runtime goto found
echo Continuum requires Python 3.11 or later. No changes were made.
exit /b 1
:found
"%runtime%" -E -s -B -X utf8 "%~dp0launch.py" %*
set "code=%errorlevel%"
if not "%code%"=="0" if "%~1"=="" pause
exit /b %code%
