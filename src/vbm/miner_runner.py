"""Exec wrapper used by systemd: safely execs VBM_MINER_ARGV without a shell."""

from __future__ import annotations

import json
import os
import stat
import sys


def main() -> int:
    raw = os.environ.get("VBM_MINER_ARGV")
    if not raw:
        print("VBM_MINER_ARGV is not set", file=sys.stderr)
        return 2
    try:
        argv = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"invalid VBM_MINER_ARGV JSON: {exc}", file=sys.stderr)
        return 2
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        print("VBM_MINER_ARGV must be a non-empty list of strings", file=sys.stderr)
        return 2
    binary = argv[0]
    if not os.path.isabs(binary) or "\x00" in binary:
        print("miner binary path must be absolute", file=sys.stderr)
        return 2
    try:
        info = os.stat(binary)
    except OSError as exc:
        print(f"miner binary {binary} not accessible: {exc}", file=sys.stderr)
        return 2
    if not stat.S_ISREG(info.st_mode) or not os.access(binary, os.X_OK):
        print(f"miner binary {binary} is not an executable regular file", file=sys.stderr)
        return 2
    if info.st_uid == 0 and (info.st_mode & stat.S_IWGRP or info.st_mode & stat.S_IWOTH):
        print(f"refusing to execute root-owned world/group-writable binary {binary}", file=sys.stderr)
        return 2
    os.execv(binary, argv)
    return 127  # unreachable


if __name__ == "__main__":
    raise SystemExit(main())
