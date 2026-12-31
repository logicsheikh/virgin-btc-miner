# Virgin BTC Miner

Automated, real Bitcoin mining management for Ubuntu Linux and [public-pool.io](https://public-pool.io).

Virgin BTC Miner does **not** fake hashes or simulate payouts. It provisions an unprivileged Ubuntu worker, installs a checksum-verified miner binary, connects it to public-pool.io's Stratum endpoint, and continuously verifies pool shares, worker health, Stratum authorization, and on-chain payouts to your Bitcoin address.

public-pool.io is a solo mining pool with no pool fee: when your worker finds a block, the full block reward plus transaction fees is paid directly to your configured mainnet address.

## Architecture

```
GitHub Repository
       |
       v
GitHub Actions
       |
       +---- Configuration Validation (validate.yml)
       |
       +---- Build and Deployment (deploy.yml -> SSH + systemd)
       |
       +---- Monitoring Automation (monitor.yml -> pool/API/payouts/issues)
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
| `src/vbm/` | Stdlib-only Python package: address validation, pool/Stratum client, miner API, monitor, payouts, deploy |
| `scripts/install-ubuntu.sh` | Idempotent Ubuntu 22.04/24.04 provisioning (user, dirs, packages, systemd) |
| `scripts/deploy-miner.sh` | Worker-side deployment entry point |
| `scripts/monitor.sh` | Worker-side health snapshot |
| `systemd/` | Hardened miner service + monitor service/timer |
| `.github/workflows/` | Validation/build, protected SSH deploy, scheduled monitoring |
| `tests/` | 46 unit tests covering address/checksum rules, config, APIs, monitoring, payouts, deploy safety |

## Quick start

1. Follow [docs/SETUP.md](docs/SETUP.md) to configure GitHub secrets/variables and the production environment.
2. On the Ubuntu worker: `sudo bash scripts/install-ubuntu.sh`.
3. Run the **Build and Deployment** workflow with `dry_run: true` first, then with `dry_run: false` and a verified `miner_binary_url` + `miner_binary_sha256`.
4. Verify from the worker:
   ```bash
   sudo /opt/virgin-btc-miner/scripts/monitor.sh --json
   PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm check-stratum --config /etc/virgin-btc-miner/config.json
   PYTHONPATH=/opt/virgin-btc-miner/src python3 -m vbm verify-payouts --config /etc/virgin-btc-miner/config.json
   ```

Local development (no Ubuntu worker required):

```bash
make test
make validate
make lint
PYTHONPATH=src python3 -m vbm check-pool --json
PYTHONPATH=src python3 -m vbm self-check --json
```

`check-pool`, `check-stratum`, `self-check`, and `verify-payouts` perform real network calls. They report connection errors honestly instead of returning fabricated mining data.

## Monitoring and exit codes

`vbm monitor` writes `state/report.json` and appends to `state/monitor.jsonl`:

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
- SSH host key pinning via `WORKER_KNOWN_HOSTS`, GitHub environment protection, and automatic secret masking.
- No wallet private keys, no root mining, no unauthenticated remote control.

See [docs/SECURITY.md](docs/SECURITY.md) for details and [docs/POOL_API.md](docs/POOL_API.md) for endpoint notes.

## License

MIT — see [LICENSE](LICENSE).
