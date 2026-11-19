#!/usr/bin/env bash
# Codespaces / dev container setup (runs once when the container is created).
# 1. uv and the project's Python environment.
# 2. The Linux libraries a headless Chrome needs.
# 3. A browser for kaleido (the ⤓ Export of SVG / PDF / PNG / TIFF renders on this server): Chrome for Testing, downloaded by kaleido;
#    the Debian Chromium package if that download fails.
# 4. A check that kaleido can render with it (it prints which browser it found).
set -euo pipefail

echo "== uv and the Python environment"
if ! command -v uv >/dev/null 2>&1; then
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
export PATH="$HOME/.local/bin:$PATH"
uv sync

echo "== Linux libraries for a headless Chrome"
sudo apt-get update
sudo apt-get install -y --no-install-recommends \
  ca-certificates fonts-liberation libnss3 libnspr4 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libdbus-1-3 \
  libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libxshmfence1 libgbm1 libpango-1.0-0 libcairo2 libexpat1
# the sound library is named libasound2 on Debian 12 and libasound2t64 on Ubuntu 24.04
sudo apt-get install -y --no-install-recommends libasound2 || sudo apt-get install -y --no-install-recommends libasound2t64

echo "== a browser for kaleido"
if ! uv run kaleido_get_chrome; then
  echo "Chrome for Testing could not be downloaded: installing the Debian Chromium package instead"
  sudo apt-get install -y --no-install-recommends chromium
fi

echo "== check: render a small figure on this server"
uv run python .devcontainer/check_export.py
