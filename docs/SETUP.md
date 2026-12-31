# Setup guide

## 1. Requirements

- Ubuntu 22.04 or 24.04 x86_64 worker with sudo access and outbound TCP to `public-pool.io` (ports `3333`, `4333`, `23330`) and `mempool.space:443`.
- A compatible Bitcoin miner binary (ASIC vendor cgminer/bfminer build, or `cpuminer-opt` for a low-hashrate smoke test) obtained from a trusted source with a published SHA-256 digest.
- A GitHub repository with Actions enabled and a mainnet Bitcoin payout address (default: `bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs`).

> A CPU miner will not realistically find a block at current Bitcoin difficulty. It is useful only to verify the full Stratum/share pipeline end-to-end. Real payouts require ASIC-grade hashrate or a suitable mining setup.

## 2. Configure GitHub repository settings

**Settings → Secrets and variables → Actions → Variables**

| Variable | Value |
| --- | --- |
| `VBM_BTC_ADDRESS` | `bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs` (or your own valid mainnet address) |
| `VBM_WORKER_NAME` | `worker1` (or a unique short name for this worker) |

**Settings → Secrets and variables → Actions → Secrets**

| Secret | Value |
| --- | --- |
| `WORKER_HOST` | Worker hostname or IP |
| `WORKER_USER` | Non-root SSH user with sudo |
| `WORKER_SSH_KEY` | Ed25519 private key authorized on the worker |
| `WORKER_KNOWN_HOSTS` | Pinned `~/.ssh/known_hosts` line for `WORKER_HOST` (strongly recommended) |
| `WORKER_SSH_PORT` | SSH port, defaults to `22` if omitted |

**Settings → Environments → New environment: `production`**

- Add required reviewers so deployment cannot run silently.
- Optionally restrict deployment branches/tags.

Create the `vbm-alert` label (Settings → Issues → Labels) so the monitor workflow can deduplicate alerts.

## 3. Provision the Ubuntu worker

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
- installs and enables the `virgin-btc-monitor.timer` (15-minute interval);
- optionally configures UFW when `VBM_CONFIGURE_UFW=1` (allows OpenSSH first, denies external miner API ports).

Verify the rendered miner command:

```bash
PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm miner-argv \
  --config /etc/virgin-btc-miner/config.json
```

## 4. Deploy via GitHub Actions

1. **Actions → Configuration Validation and Build** — confirm tests, ShellCheck, and address validation pass.
2. **Actions → Build and Deployment → Run workflow** with `dry_run: true` — validates config and prints the exact miner argv without touching the worker.
3. Run again with `dry_run: false`. If you need to install a miner binary, supply:
   - `miner_binary_url`: HTTPS URL to a binary or `.tar.gz` containing the binary named in `miner.binary`;
   - `miner_binary_sha256`: its exact 64-character SHA-256 digest.

   Alternatively place the verified binary on the worker and pass `VBM_MINER_BINARY_SOURCE=/path/to/binary` locally.

The workflow copies the release tarball and rendered config to `/tmp`, installs the code and binary atomically, backs up the old `miner.env`, restarts `virgin-btc-miner`, and checks health. On failure it restores the previous environment file.

## 5. Verify real pool connectivity

```bash
# Validate config and payout address checksum
PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm validate \
  --config /etc/virgin-btc-miner/config.json --json

# Real Stratum V1 subscribe + mining.authorize against public-pool.io:3333
PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm check-stratum \
  --config /etc/virgin-btc-miner/config.json --json

# Pool statistics and address statistics
PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm check-pool \
  --config /etc/virgin-btc-miner/config.json --json

# Combined self-check (config + pool API + Stratum authorization)
PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm self-check \
  --config /etc/virgin-btc-miner/config.json --json

# On-chain payout verification
PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm verify-payouts \
  --config /etc/virgin-btc-miner/config.json --json
```

`check-stratum` confirms the pool accepts `<address>.<worker1>` with password `x` and reports the difficulty assigned by the pool. A `true` authorization means your worker credentials are valid; it does not by itself mean you have found shares or blocks.

## 6. Worker operations

```bash
sudo systemctl status virgin-btc-miner
sudo systemctl restart virgin-btc-miner
sudo journalctl -u virgin-btc-miner -f

sudo systemctl list-timers virgin-btc-monitor.timer
sudo journalctl -u virgin-btc-monitor.service -n 50

sudo /opt/virgin-btc-miner/scripts/monitor.sh --json
```

Monitoring state lives in `/var/lib/virgin-btc-miner/`: `report.json`, `monitor.jsonl`, `payouts.json`, `deploy.json`.

## 7. TLS and Stratum V2

- **V1 TLS:** set `"pool": { "tls": true }` in `/etc/virgin-btc-miner/config.json` to use `stratum+ssl://public-pool.io:4333`. Your miner binary must support TLS.
- **Stratum V2:** set `"pool": { "stratum_protocol": "v2" }` to use `stratum2+tcp://public-pool.io:23330/9c4zpyJ2ndm4e8sP2uNc1VNCGxYjqaxWS6wUCjk8zFj6njFquH6`. Only use this with an SV2-capable miner; verify the authority public key with the pool operator before connecting. `vbm check-stratum` tests V1 specifically.

After any manual config edit, re-run `vbm validate` and restart the worker (or re-run the deployment workflow).

## 8. Miner kinds

`miner.kind` controls generated CLI arguments:

| Kind | Typical binary | API |
| --- | --- | --- |
| `cgminer` | Antminer cgminer forks | Socket API on `127.0.0.1:4028` (JSON or text) |
| `bfminer` | bfminer-based firmware | Socket API on `127.0.0.1:4028` |
| `cpuminer` | `cpuminer-opt` | HTTP API on `127.0.0.1:4048` (`--api-bind`) |
| `custom` | Any miner | `miner.extra_args` placeholders: `{stratum_url}`, `{username}`, `{password}`, `{address}`, `{api_bind}`, `{api_host}`, `{api_port}` |

Firmware flags vary by vendor. Inspect the rendered argv with `vbm miner-argv` and adjust `miner.kind` / `extra_args` to match your binary before deploying.

## 9. Troubleshooting

| Symptom | Check |
| --- | --- |
| `STRATUM_AUTH_FAILED` | Confirm address checksum, worker name, and outbound port 3333; run `vbm check-stratum` |
| `LOCAL_MINER_UNREACHABLE` | Confirm `--api-listen` / `--api-bind` and loopback port; check `journalctl -u virgin-btc-miner` |
| `MINER_SERVICE_INACTIVE` | Check binary path, permissions, and `systemctl status virgin-btc-miner` |
| `HIGH_REJECT_RATIO` | Check pool difficulty, network stability, and hardware stability |
| `POOL_API_UNREACHABLE` | Check outbound HTTPS to `https://public-pool.io`; monitoring still records local miner health |
| No payouts yet | Solo mining pays only when your worker finds a block; verify hash contribution in pool stats |
