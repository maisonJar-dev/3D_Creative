#!/usr/bin/env bash
# One-time setup on Linux: Python env, web UI, Inter font, Blender check. Safe to re-run.
set -euo pipefail
cd "$(dirname "$0")"

BLENDER_VERSION="${BLENDER_VERSION:-5.3.0}"
say() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m!!\033[0m %s\n' "$*"; }
need() { command -v "$1" >/dev/null || { warn "$1 is missing. $2"; MISSING=1; }; }

MISSING=0
need python3 "Install Python 3.10+ (sudo apt install python3 python3-venv)."
need ffmpeg "Install it: sudo apt install ffmpeg"
need npm "Install Node.js 18+ (https://nodejs.org or your package manager)."
need curl "sudo apt install curl"
need unzip "sudo apt install unzip"
[ "$MISSING" = 0 ] || exit 1

say "Python environment (.venv)"
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -e ".[dev]"

say "Web UI"
(cd web && npm install --silent && npm run build --silent)

if ! ls blender/fonts/Inter-*.ttf >/dev/null 2>&1; then
  say "Inter font (SIL Open Font Licence)"
  tmp="$(mktemp -d)"
  if curl -fsSL -o "$tmp/inter.zip" https://github.com/rsms/inter/releases/download/v4.1/Inter-4.1.zip; then
    mkdir -p blender/fonts
    unzip -q -j -o "$tmp/inter.zip" extras/ttf/Inter-Regular.ttf extras/ttf/Inter-Bold.ttf LICENSE.txt -d blender/fonts
  else
    warn "Could not download Inter; titles will use a system font."
  fi
  rm -rf "$tmp"
fi

say "Blender"
BLENDER="$(.venv/bin/python -c 'from studio.config import find_blender; print(find_blender())')"
if "$BLENDER" --version >/dev/null 2>&1; then
  echo "    found: $("$BLENDER" --version 2>/dev/null | head -1)  ($BLENDER)"
else
  warn "Blender not found."
  read -r -p "    Download Blender $BLENDER_VERSION into ~/Applications (~400 MB)? [y/N] " yn
  if [[ "$yn" =~ ^[Yy] ]]; then
    series="${BLENDER_VERSION%.*}"
    mkdir -p ~/Applications
    curl -fL "https://download.blender.org/release/Blender${series}/blender-${BLENDER_VERSION}-linux-x64.tar.xz" \
      | tar -xJ -C ~/Applications
    echo "    installed: ~/Applications/blender-${BLENDER_VERSION}-linux-x64 (auto-detected)"
  else
    echo "    Install Blender 5.x yourself and either put it on PATH or set BLENDER_BIN in .env"
  fi
fi

[ -f .env ] || cp .env.example .env
command -v claude >/dev/null || warn "Claude Code ('claude') not found: the studio terminal will open a plain shell. Install it from https://claude.com/claude-code or set STUDIO_AGENT in .env."

say "Done. Start the studio with:  make run   (then open http://localhost:8000)"
