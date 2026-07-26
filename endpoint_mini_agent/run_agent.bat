@echo off
setlocal EnableExtensions

if "%PYTHON_EXE%"=="" set "PYTHON_EXE=python"
if "%AGENT_ROOT%"=="" set "AGENT_ROOT=C:\CollabDemo\agent"
if "%LOG_DIR%"=="" set "LOG_DIR=C:\CollabDemo\logs"
if "%AGENT_PACKAGE%"=="" set "AGENT_PACKAGE=endpoint_mini_agent"

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>&1

set "PYTHONPATH=%AGENT_ROOT%;%PYTHONPATH%"
set "STDOUT_LOG=%LOG_DIR%\mini_agent_stdout.log"

echo Starting endpoint mini agent package %AGENT_PACKAGE% from %AGENT_ROOT%
cd /d "%AGENT_ROOT%"

where "%PYTHON_EXE%" >nul 2>&1
if errorlevel 1 (
  where py >nul 2>&1
  if errorlevel 1 (
    echo ERROR: Python runtime not found. Set PYTHON_EXE in environment.
    exit /b 1
  )
  set "PYTHON_CMD=py -3"
) else (
  set "PYTHON_CMD=%PYTHON_EXE%"
)

%PYTHON_CMD% -m %AGENT_PACKAGE%.mini_agent >> "%STDOUT_LOG%" 2>&1

endlocal
