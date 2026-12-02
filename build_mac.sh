#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

VENV_DIR=".venv"
VENV_PY="$VENV_DIR/bin/python"

if [ ! -f "$VENV_PY" ]; then
  if ! command -v python3 >/dev/null 2>&1; then
    echo "[ERROR] python3 not found. Install Python 3 first."
    exit 1
  fi
  echo "[INFO] Creating virtual environment: $VENV_DIR"
  python3 -m venv "$VENV_DIR"
fi

echo "[INFO] Python: $VENV_PY"
"$VENV_PY" -m pip install --upgrade pip -q
"$VENV_PY" -m pip install -r requirements.txt -q
"$VENV_PY" -c "import sqlcipher3, werkzeug.security"

# Unhide Qt plugin dylibs on some macOS environments.
find "$VENV_DIR/lib" -path "*/site-packages/PySide6/Qt/plugins/*" -name "*.dylib" -exec chflags nohidden {} \; 2>/dev/null || true

if [ ! -f "image/app.icns" ] && [ -f "image/app.ico" ] && command -v sips >/dev/null 2>&1; then
  echo "[INFO] Generating image/app.icns from image/app.ico"
  sips -s format icns "image/app.ico" --out "image/app.icns" >/dev/null 2>&1 || true
fi

echo "[INFO] Building TravelDiary.app ..."
rm -rf build
mkdir -p dist
rm -rf dist/TravelDiary.app dist/TravelDiary
PYTHONPATH="$PWD" "$VENV_PY" -m PyInstaller TravelDiary_mac.spec --noconfirm --clean

echo ""
echo "[DONE] Build completed: dist/TravelDiary.app"
