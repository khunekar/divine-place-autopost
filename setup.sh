#!/usr/bin/env bash
# One command: installs what is needed, then connects everything. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")"
need=()
for c in git gh python3; do command -v "$c" >/dev/null || need+=("$c"); done
if ((${#need[@]})); then
  echo "Installing: ${need[*]} (your laptop password may be asked)"
  sudo apt-get update -q && sudo apt-get install -y "${need[@]}"
fi
gh auth status -h github.com >/dev/null 2>&1 || gh auth login -h github.com -p https --web -s workflow
gh auth setup-git
exec python3 setup.py
