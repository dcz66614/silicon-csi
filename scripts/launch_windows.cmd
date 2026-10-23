@echo off
setlocal
if not exist ".venv\Scripts\python.exe" (
  echo Missing .venv. Run: uv sync --extra dev
  exit /b 2
)
".venv\Scripts\python.exe" -m streamlit run app.py
exit /b %errorlevel%
