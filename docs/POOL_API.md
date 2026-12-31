# public-pool.io endpoints and verification

## Published connection details

| Purpose | Endpoint |
| --- | --- |
| Stratum V1 TCP | `stratum+tcp://public-pool.io:3333` |
| Stratum V1 TLS | `stratum+ssl://public-pool.io:4333` |
| Stratum V2 | `stratum2+tcp://public-pool.io:23330/9c4zpyJ2ndm4e8sP2uNc1VNCGxYjqaxWS6wUCjk8zFj6njFquH6` |
| V2 authority public key | `9c4zpyJ2ndm4e8sP2uNc1VNCGxYjqaxWS6wUCjk8zFj6njFquH6` |
| Web/API base | `https://public-pool.io` |
| Username | `<mainnet_address>.<worker_name>` |
| Password | `x` (V1 automatic difficulty) |

Default configuration uses payout address `bc1qj4cp09d3cevuazqmv5n97pszluxz0mgvgl4pfs` with worker `worker1`.

## HTTP API client behavior

`vbm.pool.PoolClient` queries:

- `GET /api/pool/info` — aggregate pool statistics (hashrate, difficulty, height, blocks found, fee, miners).
- `GET /api/miner/<address>/stats` — per-address statistics (hashrate, accepted/rejected shares, best share, workers).
- `GET /api/miner/<address>/payouts` — best-effort payout listing; ignored if unavailable.

Because public-pool.io deployments may evolve field names, `normalize_pool_info()` and `normalize_miner_stats()` flatten common wrappers (`data`, `pool`, `miner`, `result`, `stats`), match camelCase and snake_case aliases, and parse human-readable hashrates (`H/s` through `ZH/s`). Unknown fields are preserved under `raw`.

To inspect live API responses from a machine with internet access:

```bash
PYTHONPATH=src python3 -m vbm check-pool --json
```

If a field is reported as `null`, check the raw response and add the new alias in `src/vbm/pool.py`.

## Stratum V1 self-check

`vbm check-stratum` performs a real Stratum handshake over TCP or TLS:

1. `mining.subscribe` with client version `virgin-btc-miner/0.1.0`.
2. Reads any `mining.set_difficulty` notification (reports assigned difficulty).
3. `mining.authorize` with `<address>.<worker>` and password `x`, asserting a `true` result.

Exit code `0` means the pool accepted your credentials; `2` means connection or authorization failed. Note that this check proves pool authentication, not that your ASIC is hashing.

## Payout verification

`vbm verify-payouts` combines two independent sources:

1. **On-chain:** mempool.space public REST API (`/api/blocks/tip/height`, `/api/address/<address>/txs`), computing net incoming sats per transaction, confirmation count from block height, and deduplicating new payouts against `state/payouts.json`.
2. **Pool:** public-pool.io miner statistics and payout listing (when available), for cross-checking.

Solo pool payouts are the full block reward plus transaction fees; the tool never estimates or invents payouts. A successful verification shows actual `txid`, `amount_sats`, `block_height`, `block_timestamp`, and `confirmations`.

## Local miner telemetry

- cgminer/bfminer: loopback socket API (`127.0.0.1:4028`) using `summary` and `pools` commands, supporting both JSON and legacy text formats.
- cpuminer: loopback HTTP API (`127.0.0.1:4048`, `--api-bind`).
- cpu-python (built-in): writes `cpu-miner.json` in the state directory with hashrate, accepted/rejected shares, difficulty, active pool, and freshness timestamp.

All paths normalize hashrate to H/s, accepted/rejected share counts, and active pool URL so alert rules work uniformly.
