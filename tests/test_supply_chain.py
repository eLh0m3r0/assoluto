"""Build, deploy and backup inputs are verified (audit 2026-12-22).

F-SEC-012 (Tailwind checksum, locked dependencies, SSH host key),
F-SEC-013 (the rclone path must not ship plaintext dumps) and
F-LIVE-003 (dependency audit).
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_tailwind_download_is_verified_with_the_same_checksums_everywhere() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text()
    script = (ROOT / "scripts/build_tailwind.sh").read_text()
    version = re.search(r"^ARG TAILWIND_VERSION=(\S+)$", dockerfile, flags=re.M).group(1)
    assert f"TAILWIND_VERSION:-{version}" in script
    for arch in ("x64", "arm64"):
        digest = re.search(
            rf"^ARG TAILWIND_SHA256_{arch.upper()}=([0-9a-f]{{64}})$", dockerfile, flags=re.M
        ).group(1)
        line = re.search(rf"{re.escape(version)}/tailwindcss-linux-{arch}\).*", script).group(0)
        assert digest in line
    # Checked before the binary becomes executable.
    assert dockerfile.index("sha256sum -c -") < dockerfile.index(
        "chmod +x /usr/local/bin/tailwindcss"
    )


def test_image_build_uses_the_lock_file_as_is() -> None:
    dockerfile = (ROOT / "Dockerfile").read_text()
    commands = re.findall(r"^\s*uv sync .*$", dockerfile, flags=re.M)
    assert len(commands) == 2
    assert all("--locked" in c for c in commands)


def test_deploy_stops_without_the_host_key_fingerprint() -> None:
    workflow = (ROOT / ".github/workflows/deploy-production.yml").read_text()
    guard = workflow.index("Require the SSH host key fingerprint")
    assert guard < workflow.index("Build and push") < workflow.index("Roll web service on VPS")


def test_ignored_pillow_advisory_stays_irrelevant() -> None:
    """dependency-audit.yml ignores CVE-2026-137940 because nothing uses ImageMath."""
    workflow = (ROOT / ".github/workflows/dependency-audit.yml").read_text()
    assert re.findall(r"--ignore-vuln (\S+)", workflow) == ["CVE-2026-137940"]
    users = [
        str(p.relative_to(ROOT))
        for p in (ROOT / "app").rglob("*.py")
        if "ImageMath" in p.read_text()
    ]
    assert users == []


@pytest.fixture
def backup_env(tmp_path: Path) -> dict[str, str]:
    """backup.sh with docker, gpg, stat and rclone replaced by stubs."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stubs = {
        "docker": "head -c 4096 /dev/urandom | od -An -tx1",
        # gpg ... --output FILE --encrypt
        "gpg": 'while [ $# -gt 0 ]; do [ "$1" = --output ] && out="$2"; shift; done; cat > "$out"',
        "stat": "echo 4096",
        "rclone": f'printf "%s\\n" "$@" > "{tmp_path}/rclone.args"',
    }
    for name, body in stubs.items():
        stub = bin_dir / name
        stub.write_text(f"#!/bin/sh\n{body}\n")
        stub.chmod(0o755)
    return {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "PORTAL_BACKUP_DIR": str(tmp_path / "backups"),
        "PORTAL_ENV_FILE": str(tmp_path / "no-env-file"),
        "RCLONE_REMOTE": "remote:bucket",
    }


def _run_backup(env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(ROOT / "scripts/backup.sh")], env=env, capture_output=True, text=True
    )


def test_rclone_refuses_plaintext_dumps(backup_env, tmp_path) -> None:
    result = _run_backup(backup_env)
    assert result.returncode == 1
    assert "refusing to ship plaintext" in result.stderr
    assert not (tmp_path / "rclone.args").exists()
    # The local dump is still there.
    assert list((tmp_path / "backups").glob("portal-*.sql.gz"))


def test_rclone_copies_only_encrypted_dumps(backup_env, tmp_path) -> None:
    result = _run_backup({**backup_env, "BACKUP_GPG_RECIPIENT": "backups@example.com"})
    assert result.returncode == 0, result.stderr
    args = (tmp_path / "rclone.args").read_text().splitlines()
    assert args[0] == "copy"
    assert args[args.index("--include") + 1] == "portal-*.sql.gz.gpg"
