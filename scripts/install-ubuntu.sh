#!/usr/bin/env bash
# Idempotent Ubuntu 22.04/24.04 provisioning for Virgin BTC Miner.
# Usage: sudo bash scripts/install-ubuntu.sh
set -euo pipefail

VBM_USER="${VBM_USER:-vbtc}"
VBM_PREFIX="${VBM_PREFIX:-/opt/virgin-btc-miner}"
VBM_CONFIG_DIR="${VBM_CONFIG_DIR:-/etc/virgin-btc-miner}"
VBM_STATE_DIR="${VBM_STATE_DIR:-/var/lib/virgin-btc-miner}"
VBM_LOG_DIR="${VBM_LOG_DIR:-/var/log/virgin-btc-miner}"
VBM_CONFIG_SRC="${VBM_CONFIG_SRC:-config/config.example.json}"
VBM_CONFIGURE_UFW="${VBM_CONFIGURE_UFW:-0}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

log() { printf '[install] %s\n' "$*"; }
die() { printf '[install] ERROR: %s\n' "$*" >&2; exit 1; }

[[ $EUID -eq 0 ]] || die "run as root (sudo bash scripts/install-ubuntu.sh)"
[[ -r /etc/os-release ]] || die "/etc/os-release not found; Ubuntu is required"
# shellcheck disable=SC1091
. /etc/os-release
[[ "${ID:-}" == "ubuntu" ]] || die "this installer supports Ubuntu only (detected: ${ID:-unknown})"
[[ "${VERSION_ID:-}" == "22.04" || "${VERSION_ID:-}" == "24.04" ]] || log "untested Ubuntu version ${VERSION_ID:-unknown}; continuing"

[[ -d "$REPO_ROOT/src/vbm" ]] || die "repository source not found at $REPO_ROOT/src/vbm"
[[ -f "$REPO_ROOT/$VBM_CONFIG_SRC" ]] || die "config template not found: $VBM_CONFIG_SRC"

log "installing required packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 ca-certificates curl tar jq

if ! id -u "$VBM_USER" >/dev/null 2>&1; then
    log "creating unprivileged system user $VBM_USER"
    useradd --system --home-dir "$VBM_STATE_DIR" --shell /usr/sbin/nologin "$VBM_USER"
fi

log "creating directories"
install -d -m 0755 -o root -g root "$VBM_PREFIX" "$VBM_PREFIX/src" "$VBM_PREFIX/scripts" "$VBM_CONFIG_DIR"
install -d -m 0750 -o "$VBM_USER" -g "$VBM_USER" "$VBM_STATE_DIR" "$VBM_LOG_DIR"

log "installing Python package to $VBM_PREFIX/src/vbm"
rm -rf "$VBM_PREFIX/src/vbm"
cp -a "$REPO_ROOT/src/vbm" "$VBM_PREFIX/src/vbm"
find "$VBM_PREFIX/src/vbm" -type d -name __pycache__ -prune -exec rm -rf {} +
chown -R root:root "$VBM_PREFIX/src/vbm"
chmod -R a+rX "$VBM_PREFIX/src/vbm"
install -m 0755 -o root -g root "$REPO_ROOT/scripts/deploy-miner.sh" "$VBM_PREFIX/scripts/deploy-miner.sh"

if [[ ! -f "$VBM_CONFIG_DIR/config.json" ]]; then
    log "installing config from $VBM_CONFIG_SRC"
    install -m 0640 -o root -g "$VBM_USER" "$REPO_ROOT/$VBM_CONFIG_SRC" "$VBM_CONFIG_DIR/config.json"
else
    log "keeping existing $VBM_CONFIG_DIR/config.json"
fi

if [[ ! -f "$VBM_CONFIG_DIR/miner.env" ]]; then
    log "generating initial $VBM_CONFIG_DIR/miner.env"
    PYTHONPATH="$VBM_PREFIX/src" python3 -m vbm render-env --config "$VBM_CONFIG_DIR/config.json" > "$VBM_CONFIG_DIR/miner.env"
    chmod 0640 "$VBM_CONFIG_DIR/miner.env"
    chown root:"$VBM_USER" "$VBM_CONFIG_DIR/miner.env"
fi

PYTHONPATH="$VBM_PREFIX/src" python3 -m vbm validate --config "$VBM_CONFIG_DIR/config.json" --json

log "installing systemd units"
install -m 0644 -o root -g root "$REPO_ROOT/systemd/virgin-btc-miner.service" /etc/systemd/system/
install -m 0644 -o root -g root "$REPO_ROOT/systemd/virgin-btc-monitor.service" /etc/systemd/system/
install -m 0644 -o root -g root "$REPO_ROOT/systemd/virgin-btc-monitor.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now virgin-btc-monitor.timer

if [[ "${VBM_CONFIGURE_UFW}" == "1" ]]; then
    log "configuring UFW (SSH allowed first, miner API loopback-only)"
    ufw allow OpenSSH
    ufw deny 4028/tcp
    ufw deny 4048/tcp
    ufw --force enable
fi

log "installation complete"
log "payout address: $(PYTHONPATH="$VBM_PREFIX/src" python3 -m vbm validate --config "$VBM_CONFIG_DIR/config.json" | grep '^address:')"
log "next: install a verified miner binary, then run: sudo $VBM_PREFIX/scripts/deploy-miner.sh"
