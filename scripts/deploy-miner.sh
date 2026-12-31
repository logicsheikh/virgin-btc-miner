#!/usr/bin/env bash
# Deploy configuration, verified miner binary, and restart the systemd worker.
# Called locally on the Ubuntu worker or remotely by the GitHub Actions deploy workflow.
# Environment inputs: VBM_MINER_BINARY_URL, VBM_MINER_BINARY_SHA256, VBM_MINER_BINARY_SOURCE.
set -euo pipefail

VBM_PREFIX="${VBM_PREFIX:-/opt/virgin-btc-miner}"
CONFIG="${VBM_CONFIG:-/etc/virgin-btc-miner/config.json}"
ENV_FILE="${VBM_ENV_FILE:-/etc/virgin-btc-miner/miner.env}"
STATE_DIR="${VBM_STATE_DIR:-/var/lib/virgin-btc-miner}"

PYTHONPATH="$VBM_PREFIX/src" python3 -m vbm deploy \
    --config "$CONFIG" \
    --env-file "$ENV_FILE" \
    --prefix "$VBM_PREFIX" \
    --state-dir "$STATE_DIR" \
    "${@}"
