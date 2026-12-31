#!/usr/bin/env bash
# Run a health snapshot and print the JSON report.
# Exit codes: 0 healthy, 1 warning, 2 critical / unreachable.
set -euo pipefail

VBM_PREFIX="${VBM_PREFIX:-/opt/virgin-btc-miner}"
CONFIG="${VBM_CONFIG:-/etc/virgin-btc-miner/config.json}"
STATE_DIR="${VBM_STATE_DIR:-/var/lib/virgin-btc-miner}"

PYTHONPATH="$VBM_PREFIX/src" python3 -m vbm monitor \
    --config "$CONFIG" \
    --state-dir "$STATE_DIR" \
    --json "${@}"
