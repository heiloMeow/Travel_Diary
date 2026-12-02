@echo off
setlocal
cd /d %~dp0

set "VENV_DIR=.venv"
set "VENV_PY=%VENV_DIR%\Scripts\python.exe"

if not exist "%VENV_PY%" (
    where python >nul 2>nul
    if errorlevel 1 (
        echo [ERROR] Python not found in PATH. Please install Python 3.10+ first.
        goto :end
    )
    echo [INFO] Creating virtual environment: %VENV_DIR%
    python -m venv "%VENV_DIR%"
    if errorlevel 1 (
        echo [ERROR] Failed to create virtual environment.
        goto :end
    )
)

echo [INFO] Using Python: %VENV_PY%
"%VENV_PY%" -m pip install --upgrade pip
if errorlevel 1 (
    echo [ERROR] Failed to upgrade pip.
    goto :end
)

"%VENV_PY%" -m pip install -r requirements.txt
if errorlevel 1 (
    echo [ERROR] Failed to install dependencies.
    goto :end
)

"%VENV_PY%" -c "import sqlcipher3, werkzeug.security" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] Required runtime modules not importable in venv: sqlcipher3 / werkzeug.security
    goto :end
)

set "ICON_ARG="
if exist "image\app.ico" (
    set "ICON_ARG=--icon image\app.ico"
) else if exist "image\icon.ico" (
    set "ICON_ARG=--icon image\icon.ico"
)

set "DATA_ARG="
if exist "image" (
    set "DATA_ARG=--add-data image;image"
)

if exist "build" (
    rmdir /s /q build
)
if not exist "dist" (
    mkdir dist
)
if exist "dist\TravelDiary.exe" (
    del /f /q "dist\TravelDiary.exe"
)

"%VENV_PY%" -m PyInstaller --noconsole --onefile --clean --noconfirm --paths . --hidden-import markdown --hidden-import sqlcipher3 --hidden-import sqlcipher3.dbapi2 --hidden-import werkzeug.security --name TravelDiary %ICON_ARG% %DATA_ARG% diary_app.py
if errorlevel 1 (
    echo [ERROR] Build failed.
    goto :end
)

echo [INFO] Build completed: dist\TravelDiary.exe
:end
pause
endlocal
