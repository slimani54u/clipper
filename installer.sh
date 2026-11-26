#!/usr/bin/env bash
# Installation de Clipper (Mac / Linux)
set -e
cd "$(dirname "$0")"
echo "=== Installation de Clipper ==="
command -v python3 >/dev/null || { echo "Installe Python 3.11+"; exit 1; }
if ! command -v ffmpeg >/dev/null; then
  if command -v brew >/dev/null; then brew install ffmpeg; else sudo apt-get install -y ffmpeg; fi
fi
if ! command -v deno >/dev/null; then
  if command -v brew >/dev/null; then brew install deno; else curl -fsSL https://deno.land/install.sh | sh; fi
fi
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
[ -f config.yaml ] || cp config.example.yaml config.yaml
[ -f .env ] || cp .env.example .env
chmod +x clipper.sh
echo "OK. Remplis config.yaml et .env, puis lance : ./clipper.sh doctor"
