@echo off
setlocal DisableDelayedExpansion
set "runtime=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%runtime%" (
  "%runtime%" -I -B -c "import sys,sqlite3;sys.exit(sys.version_info < (3,11))" >nul 2>nul
  if not errorlevel 1 goto found
)
set "runtime="
for /f "delims=" %%P in ('%SystemRoot%\System32\where.exe "$PATH:python.exe" 2^>nul ^| %SystemRoot%\System32\findstr.exe /i /v /l /c:"\WindowsApps" /c:"\.private" ^| %SystemRoot%\System32\findstr.exe /r "^[a-zA-Z]:"') do if not defined runtime (
  if exist "%%~fP" (
    "%%~fP" -I -B -c "import sys,sqlite3;sys.exit(sys.version_info < (3,11))" >nul 2>nul
    if not errorlevel 1 set "runtime=%%~fP"
  )
)
if defined runtime goto found
echo Continuum needs local Python 3.11 or later with SQLite.
echo Check your Python installation and README.md, then try start.cmd --check.
echo No installation or sign-in was attempted.
if "%~1"=="" pause
exit /b 1
:found
if "%~1"=="" (
  "%runtime%" -E -s -B -X utf8 "%~dp0launch.py" --window
  goto finished
)
"%runtime%" -E -s -B -X utf8 "%~dp0launch.py" %*
:finished
set "code=%errorlevel%"
if not "%code%"=="0" if "%~1"=="" pause
exit /b %code%
