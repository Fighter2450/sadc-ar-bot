@echo off
echo.
echo  ========================================
echo   NEXUS - Starting up...
echo  ========================================
echo.

cd /d "%~dp0.."

REM Check for .env
if not exist ".env" (
    echo  ERROR: .env file not found in repo root.
    echo  Copy .env.example to .env and fill in your API keys.
    echo.
    pause
    exit /b 1
)

REM Install dependencies if needed
pip show fastapi >nul 2>&1
if errorlevel 1 (
    echo  Installing NEXUS dependencies...
    pip install -r nexus\requirements.txt
)

echo  NEXUS running at http://localhost:8000
echo  Press Ctrl+C to stop.
echo.

uvicorn nexus.main:app --host 0.0.0.0 --port 8000 --reload
