# Setup guide (no secrets required)

## 1. Requirements

- Ubuntu 22.04 or 24.04 x86_64 machine with sudo access and outbound TCP to `public-pool.io` (ports `3333`, `4333`, `23330`) and `mempool.space:443`.
- A compatible Bitcoin miner binary (ASIC vendor cgminer/bfminer build, or `cpuminer-opt` for a low-hashrate smoke test) from a trusted source with a published SHA-256 digest.
- A GitHub repository with Actions enabled and a mainnet Bitcoin payout address.

> GitHub-hosted `ubuntu-latest` runners are ephemeral (6-hour limit) and cryptocurrency mining is not permitted by GitHub's Acceptable Use Policy. Actions handles validation, bundle build, Stratum/pool checks, monitoring, and payout verification; the miner itself runs on your Ubuntu machine via `sudo`. **No SSH keys, tokens, or repository secrets are needed.**

## 2. Configure GitHub repository variables

**Settings → Secrets and variables → Actions → Variables**

| Variable | Value |
| --- | --- |
| `VBM_BTC_ADDRESS` | `bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs` |
| `VBM_WORKER_NAME` | `worker1` |

**Secrets:** none. **Environments:** none required.

Create the `vbm-alert` label (Settings → Issues → Labels) so the monitor workflow can deduplicate alerts. See `github-settings.txt` for a copyable summary.

## 3. Build the deployment bundle on GitHub Actions

Every push to `main` automatically runs **Build and Deployment** with no inputs or prompts. It validates the config, verifies the release SHA-256, renders `config.json` and `miner.env` from the repository variables, runs a live Stratum/pool self-check, and uploads `ubuntu-deploy-bundle`.

**Actions → Monitoring Automation** runs every 15 minutes with `--pool-only --stratum-check`, verifies on-chain payouts, uploads reports, and creates/updates/closes a `vbm-alert` issue.

## 4. One-command quickstart on your Ubuntu machine

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/<owner>/virgin-btc-miner.git
cd virgin-btc-miner
sudo bash scripts/quickstart-ubuntu.sh
```

With no binary supplied, quickstart sets `miner.kind = "cpu-python"` and starts the built-in Python Stratum V1 CPU miner under the hardened `virgin-btc-miner.service`. It connects to `stratum+tcp://public-pool.io:3333` as `bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs.worker1`, performs real SHA-256d hashing, and submits shares. Your wallet page at `https://web.public-pool.io/#miner/bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs` will show an active worker once connected.

> CPU mining is for verifying the pipeline only: at current Bitcoin difficulty it will not realistically find a block or earn a payout. For real mining, pass a checksum-verified ASIC binary:
> ```bash
> sudo env VBM_MINER_BINARY_URL='https://...' VBM_MINER_BINARY_SHA256='<64-hex-digest>' \
>   bash scripts/quickstart-ubuntu.sh
> ```

## 5. Manual provisioning and ASIC deployment

```bash
sudo apt-get update && sudo apt-get install -y git
git clone https://github.com/<owner>/virgin-btc-miner.git
cd virgin-btc-miner
sudo bash scripts/install-ubuntu.sh
```

The installer:

- installs `python3`, `ca-certificates`, `curl`, `tar`, `jq`;
- creates the unprivileged `vbtc` system user and directories under `/opt/virgin-btc-miner`, `/etc/virgin-btc-miner`, `/var/lib/virgin-btc-miner`, `/var/log/virgin-btc-miner`;
- installs the Python package, config (`config.json`), and initial `miner.env` (mode `0640`);
- installs and enables `virgin-btc-monitor.timer` (15-minute local health checks);
- optionally configures UFW when `VBM_CONFIGURE_UFW=1` (allows OpenSSH first, denies external miner API ports).

Install the verified miner binary and start the service:

```bash
sudo env \
  VBM_MINER_BINARY_URL='https://...' \
  VBM_MINER_BINARY_SHA256='<64-char-hex-digest>' \
  /opt/virgin-btc-miner/scripts/deploy-miner.sh --json
```

If the binary is already on the machine, use `VBM_MINER_BINARY_SOURCE=/path/to/binary` instead. The deploy script validates the config, verifies the SHA-256, backs up the old `miner.env`, restarts the systemd unit, checks the local miner API, and rolls back on failure.

To use the exact config rendered by GitHub Actions, download the `ubuntu-deploy-bundle` artifact and install its `config.json`:

```bash
sudo install -m 0640 -o root -g vbtc config.json /etc/virgin-btc-miner/config.json
```

Verify the generated command before starting real hardware:

```bash
PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm miner-argv \
  --config /etc/virgin-btc-miner/config.json
```

## 6. Verify real pool connectivity

```bash
PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm validate \
  --config /etc/virgin-btc-miner/config.json --json

# Real Stratum V1 subscribe + mining.authorize against public-pool.io:3333
PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm check-stratum \
  --config /etc/virgin-btc-miner/config.json --json

PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm check-pool \
  --config /etc/virgin-btc-miner/config.json --json

PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm self-check \
  --config /etc/virgin-btc-miner/config.json --json

PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm verify-payouts \
  --config /etc/virgin-btc-miner/config.json --json
```

`check-stratum` confirms the pool accepts `<address>.<worker1>` with password `x`. That proves credentials are valid, not that shares or blocks have been found.

## 7. Worker operations

```bash
sudo systemctl status virgin-btc-miner
sudo systemctl restart virgin-btc-miner
sudo journalctl -u virgin-btc-miner -f

sudo systemctl list-timers virgin-btc-monitor.timer
sudo journalctl -u virgin-btc-monitor.service -n 50

sudo /opt/virgin-btc-miner/scripts/monitor.sh --json
```

State files: `/var/lib/virgin-btc-miner/{report.json,monitor.jsonl,sessions.jsonl,cpu-miner.json,payouts.json,deploy.json}`. `sessions.jsonl` records CPU miner starts, authorization, accepted/rejected shares, exits, and each monitor snapshot. Read recent events with `vbm sessions --state-dir /var/lib/virgin-btc-miner --limit 100 --json`. External miners report share counters through their API; those cumulative counts and health snapshots are recorded, but individual share events are only available when the miner exposes them.

## 8. TLS and Stratum V2

- **V1 TLS:** set `"pool": { "tls": true }` in `/etc/virgin-btc-miner/config.json` for `stratum+ssl://public-pool.io:4333`.
- **Stratum V2:** set `"pool": { "stratum_protocol": "v2" }` for `stratum2+tcp://public-pool.io:23330/9c4zpyJ2ndm4e8sP2uNc1VNCGxYjqaxWS6wUCjk8zFj6njFquH6` and `"miner": { "kind": "custom", ... }`. Configure `extra_args` for a miner that explicitly supports this SV2 endpoint and the `{stratum_url}`, `{username}`, and `{password}` placeholders. Verify the authority key with the pool operator. The built-in CPU miner and `check-stratum` authorization probe support V1 only; V2 health reports that limitation as a warning instead of claiming an authorization failure.

After manual edits, re-run `vbm validate` and restart the service.

## 9. Miner kinds

| Kind | Typical binary | API |
| --- | --- | --- |
| `cgminer` | Antminer cgminer forks | Socket API on `127.0.0.1:4028` (JSON or text) |
| `bfminer` | bfminer-based firmware | Socket API on `127.0.0.1:4028` |
| `cpuminer` | `cpuminer-opt` | HTTP API on `127.0.0.1:4048` (`--api-bind`) |
| `cpu-python` | Built-in `vbm cpu-miner` (`/usr/bin/python3`) | `cpu-miner.json` in the state directory |
| `custom` | Any miner | `extra_args` placeholders: `{stratum_url}`, `{username}`, `{password}`, `{address}`, `{api_bind}`, `{api_host}`, `{api_port}` |

Firmware flags vary by vendor; inspect `vbm miner-argv` and adjust `miner.kind` / `extra_args` to match your binary.

## 10. Troubleshooting

| Symptom | Check |
| --- | --- |
| `STRATUM_AUTH_FAILED` | Address checksum, worker name, outbound port 3333; run `vbm check-stratum` |
| `LOCAL_MINER_UNREACHABLE` | `--api-listen` / `--api-bind` and loopback port; check `journalctl -u virgin-btc-miner` |
| `MINER_SERVICE_INACTIVE` | Binary path, permissions, `systemctl status virgin-btc-miner` |
| `HIGH_REJECT_RATIO` | Pool difficulty, network stability, hardware stability |
| `POOL_API_UNREACHABLE` | Outbound HTTPS to `https://public-pool.io` |
| No payouts yet | Solo mining pays only when your worker finds a block; check pool stats |
