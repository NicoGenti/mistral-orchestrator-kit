#!/usr/bin/env bash
# Refresh the contracts snapshot baked into the managed worker image.
set -euo pipefail
cd "$(dirname "$0")/.."
rm -rf port-studio/src/contracts
mkdir -p port-studio/src/contracts/board
cp -r contracts/agents contracts/skills port-studio/src/contracts/
cp contracts/README.md port-studio/src/contracts/
cp contracts/board/PLAN-BOARD.md port-studio/src/contracts/board/
