# Virgin BTC Miner

Automated, real Bitcoin mining management for Ubuntu Linux and [public-pool.io](https://public-pool.io).

Virgin BTC Miner does **not** fake hashes or simulate payouts. It provisions an unprivileged Ubuntu worker, installs a checksum-verified miner binary, connects it to public-pool.io's Stratum endpoint, and continuously verifies pool shares, worker health, Stratum authorization, and on-chain payouts to your Bitcoin address.

public-pool.io is a solo mining pool with no pool fee: when your worker finds a block, the full block reward plus transaction fees is paid directly to your configured mainnet address.

## Architecture

```
GitHub Repository
       |
       v
GitHub Actions (`ubuntu-latest`, zero secrets)
       |
       +---- Configuration Validation (validate.yml)
       |
       +---- Build and Deployment (deploy.yml -> Ubuntu bundle + checksums)
       |
       +---- Monitoring Automation (monitor.yml -> pool/Stratum/payouts/issues)
       |
       v
Authorized Ubuntu Mining Worker (unprivileged `vbtc` user, systemd)
       |
       v
Compatible Bitcoin Miner (cgminer / bfminer / cpuminer / custom)
       |
       v
public-pool.io (stratum+tcp://public-pool.io:3333)
       |
       v
Accepted Shares / Pool Statistics
       |
       v
Bitcoin Payout Verification (mempool.space + pool cross-check)
```

## Pool connection details

Values published by public-pool.io's overview:

| Setting | Value |
| --- | --- |
| Stratum V1 | `stratum+tcp://public-pool.io:3333` |
| Stratum V1 TLS | `stratum+ssl://public-pool.io:4333` |
| Stratum V2 | `stratum2+tcp://public-pool.io:23330/9c4zpyJ2ndm4e8sP2uNc1VNCGxYjqaxWS6wUCjk8zFj6njFquH6` |
| V2 authority public key | `9c4zpyJ2ndm4e8sP2uNc1VNCGxYjqaxWS6wUCjk8zFj6njFquH6` |
| Stratum username | `<payout_address>.<worker_name>` |
| Stratum password | `x` (automatic difficulty on V1) |
| Payout address | `bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs` (P2WPKH, mainnet) |
| Worker name | `worker1` |

Resulting V1 username: `bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs.worker1`.

Never put wallet seed phrases or private keys in this repository or on the mining worker. The payout address is public by design.

## Repository layout

| Path | Purpose |
| --- | --- |
| `config/config.example.json` | Validated default configuration (address, pool, miner, monitor thresholds) |
| `src/vbm/` | Stdlib-only Python package: address validation, pool/Stratum client, built-in CPU miner, miner API, monitor, payouts, deploy |
| `scripts/quickstart-ubuntu.sh` | One-command Ubuntu provisioning + start mining (CPU miner or verified ASIC binary) |
| `scripts/install-ubuntu.sh` | Idempotent Ubuntu 22.04/24.04 provisioning (user, dirs, packages, systemd) |
| `scripts/deploy-miner.sh` | Worker-side deployment entry point |
| `scripts/monitor.sh` | Worker-side health snapshot |
| `systemd/` | Hardened miner service + monitor service/timer |
| `.github/workflows/` | Validation/build, secret-free Ubuntu deploy bundle, scheduled pool-only monitoring |
| `tests/` | Unit tests covering address/checksum rules, config, APIs, CPU miner, monitoring, payouts, and deployment safety |

## Quick start (no secrets required)

1. Set the two GitHub repository variables (see `github-settings.txt`):
   `VBM_BTC_ADDRESS=bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs` and `VBM_WORKER_NAME=worker1`. **No repository secrets, SSH keys, or environments are needed.**
2. Every push to `main` automatically runs **Build and Deployment** on `ubuntu-latest` (no inputs or prompts) and produces the `ubuntu-deploy-bundle` artifact.
3. On your own Ubuntu 22.04/24.04 machine, start mining with one command (no prompts or secrets):
   ```bash
   sudo apt-get update && sudo apt-get install -y git
   git clone https://github.com/<owner>/virgin-btc-miner.git && cd virgin-btc-miner
   sudo bash scripts/quickstart-ubuntu.sh
   ```
   This provisions the worker and starts the **built-in Stratum V1 CPU miner** (`cpu-python`), which immediately registers an active worker on `https://web.public-pool.io/#miner/bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs`. To deploy a checksum-verified ASIC binary instead:
   ```bash
   sudo env VBM_MINER_BINARY_URL='https://...' VBM_MINER_BINARY_SHA256='<64-hex-sha256>' \
     bash scripts/quickstart-ubuntu.sh
   ```
4. Verify from the worker:
   ```bash
   sudo /opt/virgin-btc-miner/scripts/monitor.sh --json
   PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm check-stratum --config /etc/virgin-btc-miner/config.json
   PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm verify-payouts --config /etc/virgin-btc-miner/config.json
   sudo journalctl -u virgin-btc-miner -f
   ```

> The built-in CPU miner performs real Stratum V1 hashing and share submissions, so the pool's "Active workers" counter updates. CPU hashrate is far too low to find a Bitcoin block at current difficulty — connect an ASIC (`cgminer`/`bfminer`) for actual earning potential.

> GitHub-hosted `ubuntu-latest` runners are ephemeral (6-hour job limit) and cryptocurrency mining is disallowed by GitHub's Acceptable Use Policy. Actions therefore validates, builds the deployment bundle, checks Stratum authorization, monitors pool shares, and verifies on-chain payouts — the actual miner runs on your Ubuntu machine via `sudo`, with no secrets.

Local development (no Ubuntu worker required):

```bash
make test
make validate
make lint
PYTHONPATH=src python3 -m vbm check-pool --json
PYTHONPATH=src python3 -m vbm monitor --pool-only --stratum-check --json
PYTHONPATH=src python3 -m vbm self-check --json
```

`check-pool`, `check-stratum`, `self-check`, `monitor`, and `verify-payouts` perform real network calls. They report connection errors honestly instead of returning fabricated mining data.

## Monitoring and exit codes

`vbm monitor` writes `state/report.json`, appends snapshots to `state/monitor.jsonl`, and records session/share events in `state/sessions.jsonl`. Use `vbm sessions --json` to inspect recent events. The built-in CPU miner logs its start, authorization, accepted/rejected shares, and exit; external miners contribute API counters and monitor snapshots.

Stratum V2 is passed to an SV2-capable external miner via `miner.kind = "custom"` and `{stratum_url}`; the built-in CPU miner and authorization probe are V1-only. GitHub Actions validates configuration and builds the bundle on Ubuntu, but actual mining is started only on the operator-authorized Ubuntu worker.

| Exit code | Status | Meaning |
| --- | --- | --- |
| `0` | `healthy` | Pool and worker reachable, hashrate above threshold, no alerts |
| `1` | `warning` | High reject ratio, pool mismatch, no accepted shares yet |
| `2` | `critical` | Pool/miner unreachable, systemd inactive, hashrate too low, Stratum auth rejected |

The scheduled GitHub Actions workflow runs every 15 minutes, uploads reports as artifacts, summarizes results in the job summary, and creates/updates/closes a deduplicated GitHub issue labeled `vbm-alert`.

## Security

- Miner runs as unprivileged `vbtc` user under a hardened systemd unit (`NoNewPrivileges`, `ProtectSystem=strict`, no setuid).
- Miner API bound to loopback only; systemd `EnvironmentFile` is mode `0640` root:`vbtc`.
- Miner binaries require SHA-256 verification; tarball extraction rejects traversal and symlinks.
- No GitHub secrets, SSH keys, or tokens required; Actions uses only repository variables plus the automatic `github.token`.
- No wallet private keys, no root mining, no unauthenticated remote control.

See [docs/SECURITY.md](docs/SECURITY.md) for details and [docs/POOL_API.md](docs/POOL_API.md) for endpoint notes.

## License

MIT — see [LICENSE](LICENSE).
