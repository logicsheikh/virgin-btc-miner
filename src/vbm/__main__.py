"""Command-line interface for Virgin BTC Miner."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any

from . import __version__, state
from .config import ConfigError, assert_valid, load_config, redacted, stratum_url, stratum_username, validate_config
from .miner_cmd import build_miner_argv, render_env_lines
from .monitor import EXIT_CRITICAL, EXIT_WARNING, run_monitor
from .payouts import verify_payouts
from .pool import PoolClient

DEFAULT_CONFIG = "config/config.example.json"


def _emit(payload: Any, as_json: bool) -> None:
    if as_json or isinstance(payload, list):
        print(json.dumps(payload, indent=2, sort_keys=True))
    elif isinstance(payload, str):
        print(payload)
    else:
        for key, value in payload.items():
            print(f"{key}: {json.dumps(value, sort_keys=True)}" if isinstance(value, (dict, list)) else f"{key}: {value}")


def build_parser() -> argparse.ArgumentParser:
    # Global options work both before and after the subcommand.
    def add_common(target: argparse.ArgumentParser, *, suppressed: bool) -> None:
        default = argparse.SUPPRESS if suppressed else DEFAULT_CONFIG
        target.add_argument("--config", default=default, help="path to config JSON")
        target.add_argument("--json", action="store_true", default=argparse.SUPPRESS if suppressed else False, help="emit JSON")
        target.add_argument("--timeout", type=float, default=argparse.SUPPRESS if suppressed else 12.0, help="network timeout in seconds")
        target.add_argument("--state-dir", default=argparse.SUPPRESS if suppressed else "state", help="directory for monitoring state")

    parser = argparse.ArgumentParser(prog="vbm", description="Virgin BTC Miner management CLI")
    parser.add_argument("--version", action="version", version=__version__)
    add_common(parser, suppressed=False)
    sub = parser.add_subparsers(dest="command", required=True)

    commands = {
        "validate": "validate configuration and payout address",
        "check-pool": "query public-pool.io API for pool and address stats",
        "check-stratum": "open a Stratum V1 session and authorize the payout address",
        "status": "query pool API and local miner API",
        "monitor": "collect health snapshot, persist it, and exit with status code",
        "verify-payouts": "verify on-chain payouts to the configured address",
        "sessions": "list recorded mining-session and share events",
        "render-env": "print rendered /etc/virgin-btc-miner/miner.env lines",
        "miner-argv": "print the exact miner argv",
        "self-check": "run config validation + Stratum + pool API checks",
    }
    for name, help_text in commands.items():
        child = sub.add_parser(name, help=help_text)
        add_common(child, suppressed=True)
        if name in ("monitor", "status"):
            child.add_argument("--pool-only", action="store_true", help="check pool API/Stratum/payouts only (no local miner)")
        if name == "monitor":
            child.add_argument("--stratum-check", action="store_true", help="include a live Stratum V1 authorization check")
        if name == "sessions":
            child.add_argument("--limit", type=int, default=100, help="maximum number of latest events")
    cpu_parser = sub.add_parser("cpu-miner", help="run the built-in Stratum V1 SHA-256d CPU miner")
    add_common(cpu_parser, suppressed=True)
    cpu_parser.add_argument("--max-hashes", type=int, default=None, help="stop after N hashes (for testing)")
    deploy_parser = sub.add_parser("deploy", help="install miner binary, render env, and restart systemd unit")
    add_common(deploy_parser, suppressed=True)
    deploy_parser.add_argument("--source", help="local miner binary or tarball")
    deploy_parser.add_argument("--url", help="https URL of miner binary or tarball")
    deploy_parser.add_argument("--sha256", help="required SHA-256 checksum for --url (optional for --source)")
    deploy_parser.add_argument("--code-archive", help="release tarball containing src/vbm/")
    deploy_parser.add_argument("--env-file", default="/etc/virgin-btc-miner/miner.env")
    deploy_parser.add_argument("--prefix", default="/opt/virgin-btc-miner")
    deploy_parser.add_argument("--no-restart", action="store_true")
    deploy_parser.add_argument("--dry-run", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        config = assert_valid(load_config(args.config))
    except ConfigError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    command = args.command
    try:
        if command == "validate":
            errors = validate_config(config)
            _emit({"valid": not errors, "errors": errors, "address": config["address"],
                   "stratum_username": stratum_username(config)}, args.json)
            return 0 if not errors else 2

        if command == "check-pool":
            client = PoolClient(config, timeout=args.timeout)
            payload = {"pool": client.pool_info(), "miner": client.miner_stats()}
            # Strip raw blobs for readable CLI output.
            payload = {k: {ik: iv for ik, iv in v.items() if ik != "raw"} for k, v in payload.items()}
            _emit(payload, args.json)
            return 0

        if command == "check-stratum":
            result = PoolClient(config, timeout=args.timeout).check_stratum(timeout=args.timeout)
            _emit(result, args.json)
            return 0 if result["authorized"] else EXIT_CRITICAL

        if command == "status":
            from .monitor import collect
            _emit(collect(config, timeout=args.timeout, pool_only=getattr(args, "pool_only", False)), args.json)
            return 0

        if command == "monitor":
            report, code = run_monitor(
                config,
                args.state_dir,
                timeout=args.timeout,
                stratum_check=getattr(args, "stratum_check", False),
                pool_only=getattr(args, "pool_only", False),
            )
            _emit(report, args.json)
            return code

        if command == "verify-payouts":
            report = verify_payouts(config, args.state_dir, timeout=args.timeout)
            _emit(report, args.json)
            return 0 if not report["errors"] else EXIT_WARNING

        if command == "sessions":
            events = state.read_jsonl(
                os.path.join(args.state_dir, "sessions.jsonl"),
                limit=max(0, args.limit),
            )
            _emit(events, args.json)
            return 0

        if command == "render-env":
            argv_list = build_miner_argv(config)
            env = render_env_lines(config, argv_list)
            if args.json:
                _emit(env, True)
            else:
                for key, value in env.items():
                    print(f"{key}={value}")
            return 0

        if command == "miner-argv":
            _emit(build_miner_argv(config), args.json)
            return 0

        if command == "cpu-miner":
            from .cpu_miner import run_cpu_miner
            return run_cpu_miner(args.config, args.state_dir, max_hashes=args.max_hashes)

        if command == "deploy":
            from .deploy import DeployError, deploy
            summary = deploy(
                args.config,
                env_file=args.env_file,
                prefix=args.prefix,
                state_dir=args.state_dir,
                source=args.source or os.environ.get("VBM_MINER_BINARY_SOURCE") or None,
                url=args.url or os.environ.get("VBM_MINER_BINARY_URL") or None,
                sha256=args.sha256 or os.environ.get("VBM_MINER_BINARY_SHA256") or None,
                code_archive=args.code_archive,
                restart=not args.no_restart,
                dry_run=args.dry_run,
            )
            _emit(summary, args.json)
            return 0

        if command == "self-check":
            client = PoolClient(config, timeout=args.timeout)
            errors: list[str] = []
            pool_ok = True
            try:
                pool_info = client.pool_info()
                pool_stats = client.miner_stats()
            except Exception as exc:  # noqa: BLE001 - report all self-check errors
                pool_ok = False
                errors.append(str(exc))
                pool_info = pool_stats = None
            stratum = client.check_stratum(timeout=args.timeout)
            if not stratum["authorized"]:
                errors.append(stratum["error"] or "Stratum authorization failed")
            payload = {
                "valid_config": True,
                "address": config["address"],
                "stratum_url": stratum_url(config),
                "stratum_username": stratum_username(config),
                "pool_api_ok": pool_ok,
                "pool_hashrate_hs": (pool_info or {}).get("hashrate_hs"),
                "miner_stats": {k: v for k, v in (pool_stats or {}).items() if k != "raw"},
                "stratum": stratum,
                "errors": errors,
                "config": redacted(config),
            }
            _emit(payload, args.json)
            return 0 if not errors else EXIT_CRITICAL
    except Exception as exc:  # noqa: BLE001 - CLI boundary
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_CRITICAL
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
