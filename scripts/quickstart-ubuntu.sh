#!/usr/bin/env bash
# One-command Ubuntu quickstart: provision, configure, start mining, verify.
# No secrets, no prompts.
#   sudo bash scripts/quickstart-ubuntu.sh
# Optional ASIC binary install:
#   sudo env VBM_MINER_BINARY_URL='https://...' VBM_MINER_BINARY_SHA256='<sha256>' bash scripts/quickstart-ubuntu.sh
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PREFIX="${VBM_PREFIX:-/opt/virgin-btc-miner}"
CONFIG="${VBM_CONFIG:-/etc/virgin-btc-miner/config.json}"
STATE_DIR="${VBM_STATE_DIR:-/var/lib/virgin-btc-miner}"
SERVICE="virgin-btc-miner"

log() { printf '[quickstart] %s\n' "$*"; }
die() { printf '[quickstart] ERROR: %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "run with sudo: sudo bash scripts/quickstart-ubuntu.sh"

bash "$REPO_ROOT/scripts/install-ubuntu.sh"

if [[ -n "${VBM_MINER_BINARY_URL:-}" || -n "${VBM_MINER_BINARY_SOURCE:-}" ]]; then
    log "installing checksum-verified miner binary"
    python3 - <<'PY'
import json
from pathlib import Path
path = Path("/etc/virgin-btc-miner/config.json")
cfg = json.loads(path.read_text())
if cfg["miner"]["kind"] == "cpu-python":
    cfg["miner"]["kind"] = "cgminer"
    cfg["miner"]["binary"] = "/opt/virgin-btc-miner/bin/cgminer"
    path.write_text(json.dumps(cfg, indent=2) + "\n")
PY
    bash "$REPO_ROOT/scripts/deploy-miner.sh" --json
else
    log "no miner binary supplied; enabling built-in Stratum V1 CPU miner"
    python3 - <<'PY'
import json
from pathlib import Path
path = Path("/etc/virgin-btc-miner/config.json")
cfg = json.loads(path.read_text())
cfg["miner"]["kind"] = "cpu-python"
cfg["miner"]["binary"] = "/usr/bin/python3"
path.write_text(json.dumps(cfg, indent=2) + "\n")
PY
    PYTHONPATH="$PREFIX/src" python3 -m vbm validate --config "$CONFIG"
    PYTHONPATH="$PREFIX/src" python3 -m vbm deploy --config "$CONFIG" --no-restart --json
    systemctl daemon-reload
    systemctl enable --now "$SERVICE"
    systemctl restart "$SERVICE"
fi

sleep 5
systemctl is-active --quiet "$SERVICE" || {
    journalctl -u "$SERVICE" -n 40 --no-pager
    die "$SERVICE is not active"
}
log "$SERVICE is active"

PYTHONPATH="$PREFIX/src" python3 -m vbm check-stratum --config "$CONFIG" --json || true
PYTHONPATH="$PREFIX/src" python3 -m vbm monitor --config "$CONFIG" --state-dir "$STATE_DIR" --json || true

ADDR="$(python3 -c 'import json; print(json.load(open("/etc/virgin-btc-miner/config.json"))["address"])')"
log "payout address: $ADDR"
log "public-pool.io web UI: https://web.public-pool.io/#miner/$ADDR"
log "follow live logs: sudo journalctl -u $SERVICE -f"
