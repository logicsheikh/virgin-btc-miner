# Security model

## Secrets and credentials

- **No GitHub secrets are required.** Actions uses only the two public repository variables (`VBM_BTC_ADDRESS`, `VBM_WORKER_NAME`) and the automatic `github.token` (read-only contents + issues write). Do not add personal access tokens, SSH keys, or wallet keys as repository secrets.
- **Never commit** wallet seed phrases, wallet private keys, or filled-in `miner.env` files. `.gitignore` excludes `*.env` (except `config/miner.example.env`) and `config/config.json`.
- The Bitcoin payout address is public information and is used as the Stratum username; it is not a secret.
- Workflow inputs are passed via `env` (never interpolated directly into `run:` scripts).

## Worker isolation

- The miner runs as unprivileged system user `vbtc` (`/usr/sbin/nologin`), never as root.
- `virgin-btc-miner.service` sets `NoNewPrivileges=true`, `ProtectSystem=strict`, `ProtectHome=true`, `ProtectKernelTunables=true`, `ProtectControlGroups=true`, `ProtectClock=true`, `RestrictSUIDSGID=true`, `RestrictNamespaces=true`, and `PrivateTmp=true`.
- `/etc/virgin-btc-miner/miner.env` is mode `0640` owned by `root:vbtc`; `/etc/virgin-btc-miner/config.json` is `0640`.
- The miner API binds to loopback only (`127.0.0.1`, `::1`, or `localhost`); validation rejects any other bind host. Optional UFW config denies inbound `4028/tcp` and `4048/tcp`.

## Binary and archive integrity

- Remote miner installs require an HTTPS URL plus a 64-character SHA-256 digest (`VBM_MINER_BINARY_URL` + `VBM_MINER_BINARY_SHA256`); mismatches abort deployment.
- Tarball extraction rejects absolute paths, `..` traversal, symlinks, devices, and other non-regular members, and enforces `0755`/`0644` modes regardless of host umask.
- `miner_runner.py` refuses root-owned group/world-writable binaries and uses `os.execv` (no shell interpolation).
- Failed deployments restore the previous `miner.env` backup and restart the service.

## Recommended hardening

1. Keep the Ubuntu worker's SSH access limited to your own key and firewall rules limiting inbound traffic to SSH.
2. Keep the worker OS and miner firmware updated; apply UFW (`VBM_CONFIGURE_UFW=1`) to block external access to miner API ports.
3. If you manage significant hashrate or funds, monitor alert issues and confirm payouts with independent on-chain data before trusting pool summaries.

## Reporting vulnerabilities

Open a private GitHub security advisory for this repository rather than a public issue.
