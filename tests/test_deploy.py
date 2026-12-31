import io
import os
import stat
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from vbm.config import load_config
from vbm.deploy import DeployError, install_code_archive, install_miner_binary, render_env_file, sha256_file

EXAMPLE = Path(__file__).resolve().parents[1] / "config" / "config.example.json"


def make_tarball(path: Path, files: dict[str, bytes]) -> Path:
    with tarfile.open(path, "w:gz") as tar:
        for name, content in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(content))
    return path


class TestDeploy(unittest.TestCase):
    def setUp(self):
        self.config = load_config(EXAMPLE)

    def test_sha256_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a.bin"
            path.write_bytes(b"hello")
            self.assertEqual(sha256_file(path), "2cf24dba5fb0a30e26e83b2ac5b9e29e1b161e5c1fa7425e73043362938b9824")

    def test_install_miner_binary_from_local_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "cgminer"
            source.write_bytes(b"#!/bin/sh\necho miner\n")
            source.chmod(0o755)
            target = root / "bin" / "cgminer"
            cfg = load_config(EXAMPLE)
            cfg["miner"]["binary"] = str(target)
            digest = sha256_file(source)
            result = install_miner_binary(cfg, source=source, sha256=digest)
            self.assertEqual(result, target)
            self.assertTrue(os.access(target, os.X_OK))
            self.assertEqual(sha256_file(target), digest)

    def test_reject_checksum_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "cgminer"
            source.write_bytes(b"binary")
            with self.assertRaises(DeployError):
                install_miner_binary(self.config, source=source, sha256="0" * 64)

    def test_reject_path_traversal_in_tarball(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = make_tarball(root / "evil.tar.gz", {"../../escaped": b"x"})
            with self.assertRaises(DeployError):
                install_miner_binary(self.config, source=archive, sha256=sha256_file(archive))

    def test_install_miner_from_tarball(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = make_tarball(root / "miner.tar.gz", {"bin/cgminer": b"\x7fELFfake"})
            target = root / "installed" / "cgminer"
            cfg = load_config(EXAMPLE)
            cfg["miner"]["binary"] = str(target)
            install_miner_binary(cfg, source=archive, sha256=sha256_file(archive))
            self.assertEqual(target.read_bytes(), b"\x7fELFfake")

    def test_render_env_file_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / "miner.env"
            render_env_file(self.config, env)
            mode = stat.S_IMODE(env.stat().st_mode)
            self.assertEqual(mode, 0o640)
            self.assertIn("VBM_BTC_ADDRESS=" + self.config["address"], env.read_text())

    def test_cli_deploy_dry_run_with_empty_env_inputs(self):
        import contextlib
        import io as stringio
        import json
        from vbm.__main__ import main
        out = stringio.StringIO()
        with (
            patch.dict(os.environ, {"VBM_MINER_BINARY_URL": "", "VBM_MINER_BINARY_SHA256": ""}),
            contextlib.redirect_stdout(out),
        ):
            code = main(["deploy", "--config", str(EXAMPLE), "--dry-run", "--json"])
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out.getvalue())["dry_run"])

    def test_install_code_archive(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = make_tarball(root / "release.tar.gz", {"src/vbm/__init__.py": b"# vbm\n"})
            package = install_code_archive(archive, root / "prefix")
            self.assertTrue((package / "__init__.py").is_file())


if __name__ == "__main__":
    unittest.main()
