@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo === Installation de Clipper ===
where python >nul 2>nul || (echo Installe Python 3.11+ depuis python.org ^(coche "Add to PATH"^) puis relance. & pause & exit /b 1)
where ffmpeg >nul 2>nul || (echo Installation de ffmpeg... & winget install -e --id Gyan.FFmpeg)
where deno >nul 2>nul || (echo Installation de Deno ^(requis par yt-dlp pour YouTube^)... & winget install -e --id DenoLand.Deno)
python -m venv .venv
call .venv\Scripts\activate.bat
python -m pip install --upgrade pip
pip install -r requirements.txt
if not exist config.yaml copy config.example.yaml config.yaml
if not exist .env copy .env.example .env
echo.
echo OK. Ferme et rouvre ce terminal si ffmpeg/deno viennent d'etre installes.
echo Ensuite : remplis config.yaml et .env, puis lance  clipper.bat doctor
pause
