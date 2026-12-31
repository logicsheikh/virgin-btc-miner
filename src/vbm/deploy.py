"""Safe, testable helpers for deploying the miner binary and systemd env file."""

from __future__ import annotations

import hashlib
import inspect
import os
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen

from .config import assert_valid, load_config, stratum_username
from .miner import MinerApiError, get_miner_status
from .miner_cmd import build_miner_argv, render_env_lines
from .state import utc_now_iso, write_json_atomic


class DeployError(RuntimeError):
    """Raised when deployment fails a safety or verification check."""


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _extract_members(tar: tarfile.TarFile, destination: Path) -> list[Path]:
    """Extract regular files only, rejecting traversal, absolute paths and links."""
    extracted: list[Path] = []
    destination_root = destination.resolve()
    kwargs: dict[str, Any] = {}
    if "set_attrs" in inspect.signature(tar.extract).parameters:
        kwargs["set_attrs"] = False
    for member in tar.getmembers():
        name = member.name
        if name.startswith("/") or ".." in Path(name).parts:
            raise DeployError(f"unsafe path in archive: {name}")
        if not (member.isfile() or member.isdir()):
            raise DeployError(f"refusing non-regular archive member: {name}")
        target = (destination / name).resolve()
        if target != destination_root and not str(target).startswith(str(destination_root) + os.sep):
            raise DeployError(f"archive member escapes destination: {name}")
        tar.extract(member, path=str(destination), **kwargs)
        if member.isfile():
            # Enforce safe permissions regardless of the host umask.
            os.chmod(target, 0o755 if member.mode & 0o111 else 0o644)
            extracted.append(target)
    return extracted


def _safe_extract_tarball(archive: Path, destination: Path) -> list[Path]:
    with tarfile.open(archive, "r:gz") as tar:
        return _extract_members(tar, destination)


def _find_binary(candidates: list[Path], expected_name: str) -> Path:
    matches = [p for p in candidates if p.name == expected_name and p.stat().st_size > 0]
    if matches:
        return matches[0]
    executables = [
        p for p in candidates
        if p.stat().st_mode & stat.S_IXUSR and p.stat().st_size > 0 and not p.name.endswith((".txt", ".md", ".json"))
    ]
    if len(executables) == 1:
        return executables[0]
    raise DeployError(f"could not locate miner binary {expected_name!r} in source")


def install_miner_binary(
    config: dict[str, Any],
    *,
    source: str | Path | None = None,
    url: str | None = None,
    sha256: str | None = None,
    timeout: float = 120.0,
) -> Path:
    """Install the configured miner binary with checksum verification.

    If neither ``source`` nor ``url`` is given, verifies the already-installed
    binary at ``miner.binary`` instead.
    """
    assert_valid(config)
    target = Path(config["miner"]["binary"])
    expected_name = target.name
    if source is None and url is None:
        if not target.is_file() or not os.access(target, os.X_OK):
            raise DeployError(f"miner binary {target} is missing or not executable; provide VBM_MINER_BINARY_URL + VBM_MINER_BINARY_SHA256 or VBM_MINER_BINARY_SOURCE")
        return target
    if target.parent in (Path("/bin"), Path("/usr/bin"), Path("/sbin"), Path("/usr/sbin")):
        raise DeployError(f"refusing to install a miner binary over system directory {target.parent}")
    if url and not sha256:
        raise DeployError("VBM_MINER_BINARY_SHA256 is required when using VBM_MINER_BINARY_URL")
    if sha256 and len(sha256.strip()) != 64:
        raise DeployError("VBM_MINER_BINARY_SHA256 must be a 64-character hex SHA-256 digest")

    with tempfile.TemporaryDirectory(prefix="vbm-install-") as tmp:
        work = Path(tmp)
        if url:
            if not url.startswith("https://"):
                raise DeployError("VBM_MINER_BINARY_URL must use https://")
            archive = work / "download.bin"
            request = Request(url, headers={"User-Agent": "virgin-btc-miner/0.1.0"})
            try:
                with urlopen(request, timeout=timeout) as response, archive.open("wb") as out:
                    shutil.copyfileobj(response, out, length=1024 * 1024)
            except OSError as exc:
                raise DeployError(f"failed to download miner binary: {exc}") from exc
        else:
            archive = Path(source).expanduser().resolve()
            if not archive.is_file():
                raise DeployError(f"miner source not found: {archive}")
        actual = sha256_file(archive)
        if sha256 and actual.lower() != sha256.strip().lower():
            raise DeployError(f"SHA-256 mismatch: expected {sha256}, got {actual}")

        if tarfile.is_tarfile(archive):
            unpacked = work / "unpacked"
            unpacked.mkdir()
            candidates = _safe_extract_tarball(archive, unpacked)
            binary = _find_binary(candidates, expected_name)
        else:
            binary = _find_binary([archive], expected_name)

        if binary.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise DeployError("refusing to install group/world-writable miner binary")
        target.parent.mkdir(parents=True, exist_ok=True)
        staged = target.with_name(f".{target.name}.stage.{os.getpid()}")
        shutil.copy2(binary, staged)
        os.chmod(staged, 0o0755)
        if hasattr(os, "chown"):
            try:
                os.chown(staged, 0, 0)
            except PermissionError:
                pass
        os.replace(staged, target)
    return target


def render_env_file(config: dict[str, Any], env_path: str | Path, *, user: str = "vbtc") -> Path:
    """Atomically write the root-owned, group-readable systemd EnvironmentFile."""
    assert_valid(config)
    target = Path(env_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        backup = target.with_name(f"{target.name}.bak.{int(time.time())}")
        shutil.copy2(target, backup)
        os.chmod(backup, 0o600)
    argv = build_miner_argv(config)
    env = render_env_lines(config, argv)
    content = "".join(f"{key}={value}\n" for key, value in env.items())
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, 0o640)
        if hasattr(os, "chown"):
            import grp
            import pwd
            try:
                os.chown(temp_name, pwd.getpwnam("root").pw_uid, grp.getgrnam(user).gr_gid)
            except (KeyError, PermissionError):
                pass
        os.replace(temp_name, target)
    except BaseException:
        with __import__("contextlib").suppress(OSError):
            os.unlink(temp_name)
        raise
    return target


def verify_miner_api(config: dict[str, Any], timeout: float = 5.0) -> dict[str, Any]:
    try:
        return get_miner_status(config, timeout=timeout)
    except MinerApiError as exc:
        return {"reachable": False, "error": str(exc)}


def _systemctl(*args: str, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["systemctl", *args],
        check=False,
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def install_code_archive(archive: str | Path, prefix: str | Path) -> Path:
    """Install the ``src/vbm`` package from a GitHub Actions release tarball."""
    target = Path(prefix)
    with tempfile.TemporaryDirectory(prefix="vbm-code-") as tmp:
        unpacked = Path(tmp)
        with tarfile.open(archive, "r:gz") as tar:
            _extract_members(tar, unpacked)
        package = unpacked / "src" / "vbm"
        if not package.is_dir():
            raise DeployError("release archive must contain src/vbm/")
        destination = target / "src" / "vbm"
        destination.parent.mkdir(parents=True, exist_ok=True)
        staged = target / "src" / f".vbm.stage.{os.getpid()}"
        if staged.exists():
            shutil.rmtree(staged)
        shutil.copytree(package, staged)
        old = destination.with_name(f".vbm.prev.{int(time.time())}")
        if destination.exists():
            destination.rename(old)
        staged.rename(destination)
        if old.exists():
            shutil.rmtree(old, ignore_errors=True)
    return destination


def deploy(
    config_path: str | Path,
    *,
    env_file: str | Path = "/etc/virgin-btc-miner/miner.env",
    prefix: str | Path = "/opt/virgin-btc-miner",
    state_dir: str | Path = "/var/lib/virgin-btc-miner",
    source: str | Path | None = None,
    url: str | None = None,
    sha256: str | None = None,
    code_archive: str | Path | None = None,
    restart: bool = True,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Full deployment: validate, install code/binary, render env, (re)start service."""
    config = assert_valid(load_config(config_path))
    summary: dict[str, Any] = {
        "address": config["address"],
        "stratum_username": stratum_username(config),
        "binary": config["miner"]["binary"],
        "env_file": str(env_file),
        "service": config["systemd"]["service_name"],
        "dry_run": dry_run,
        "restarted": False,
        "api_reachable": False,
    }
    if dry_run:
        summary["argv"] = build_miner_argv(config)
        return summary

    if code_archive:
        install_code_archive(code_archive, prefix)
        summary["code_installed"] = True

    binary = install_miner_binary(config, source=source, url=url, sha256=sha256)
    rendered = render_env_file(config, env_file, user=config["systemd"]["user"])
    backups = sorted(rendered.parent.glob(f"{rendered.name}.bak.*"), key=lambda p: p.stat().st_mtime)
    summary["binary"] = str(binary)

    service = config["systemd"]["service_name"]
    if restart:
        if _systemctl("daemon-reload").returncode != 0:
            raise DeployError("systemctl daemon-reload failed")
        if _systemctl("restart", service).returncode != 0:
            raise DeployError(f"systemctl restart {service} failed")

        active = False
        api_ok = False
        for _ in range(15):
            active = _systemctl("is-active", "--quiet", service, timeout=10).returncode == 0
            api = verify_miner_api(config, timeout=2.0)
            api_ok = bool(api.get("reachable"))
            if active and api_ok:
                break
            time.sleep(2)
        summary["restarted"] = True
        summary["service_active"] = active
        summary["api_reachable"] = api_ok
        if not (active and api_ok):
            if backups:
                shutil.copy2(backups[-1], rendered)
                _systemctl("daemon-reload")
                _systemctl("restart", service)
            raise DeployError(f"{service} did not become healthy (active={active}, miner_api={api_ok}); rolled back previous env")
    else:
        summary["service_active"] = _systemctl("is-active", "--quiet", service, timeout=10).returncode == 0

    write_deploy_receipt(Path(state_dir) / "deploy.json", config, binary, rendered)
    return summary


def write_deploy_receipt(path: str | Path, config: dict[str, Any], binary: Path, env_file: Path) -> None:
    write_json_atomic(
        path,
        {
            "address": config["address"],
            "stratum_username": stratum_username(config),
            "binary": str(binary),
            "env_file": str(env_file),
            "service": config["systemd"]["service_name"],
            "deployed_at": utc_now_iso(),
        },
    )
