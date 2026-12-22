"""The container's start command: migrate, then serve, trusting proxy headers only from
the proxies named.

The script runs for real under /bin/sh, with `alembic` and `uvicorn` replaced by stubs that
record how they were called.
"""

import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENTRYPOINT = ROOT / "docker-entrypoint.sh"


def _stub(bin_dir: Path, name: str, log: Path, *, fail: bool = False) -> None:
    script = bin_dir / name
    script.write_text(f'#!/bin/sh\necho "{name} $*" >> "{log}"\n' + ("exit 3\n" if fail else ""))
    script.chmod(script.stat().st_mode | stat.S_IEXEC)


def run(
    tmp_path: Path, *, alembic_fails: bool = False, **env: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "calls.log"
    _stub(bin_dir, "alembic", log, fail=alembic_fails)
    _stub(bin_dir, "uvicorn", log)
    result = subprocess.run(
        ["/bin/sh", str(ENTRYPOINT)],
        env={"PATH": f"{bin_dir}:/usr/bin:/bin", **env},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    calls = log.read_text().splitlines() if log.exists() else []
    return result, calls


def test_the_entrypoint_is_executable():
    assert os.access(ENTRYPOINT, os.X_OK)


def test_it_migrates_then_serves_on_port(tmp_path: Path):
    result, calls = run(tmp_path, PORT="10000", TRUSTED_PROXY_HOPS="0")
    assert result.returncode == 0, result.stderr
    assert calls[0] == "alembic upgrade head"
    assert calls[1].startswith("uvicorn --factory twiggy.api.app:create_app --host 0.0.0.0")
    assert "--port 10000" in calls[1]
    # No trusted proxy: forwarded headers are ignored.
    assert "--no-proxy-headers" in calls[1] and "--forwarded-allow-ips" not in calls[1]


def test_behind_a_proxy_it_trusts_only_the_named_addresses(tmp_path: Path):
    result, calls = run(tmp_path, TRUSTED_PROXY_HOPS="1", FORWARDED_ALLOW_IPS="10.0.0.0/8,10.1.2.3")
    assert result.returncode == 0, result.stderr
    assert calls[1].endswith("--proxy-headers --forwarded-allow-ips 10.0.0.0/8,10.1.2.3")


def test_the_forwarded_allow_list_defaults_to_loopback(tmp_path: Path):
    _, calls = run(tmp_path, TRUSTED_PROXY_HOPS="1")
    assert calls[1].endswith("--proxy-headers --forwarded-allow-ips 127.0.0.1")
    assert "--port 8000" in calls[1]


@pytest.mark.parametrize("allow", ["*", "10.0.0.1,*"])
def test_a_wildcard_allow_list_is_refused(tmp_path: Path, allow: str):
    result, calls = run(tmp_path, TRUSTED_PROXY_HOPS="1", FORWARDED_ALLOW_IPS=allow)
    assert result.returncode != 0
    assert "FORWARDED_ALLOW_IPS" in result.stderr
    assert calls == []  # refused before migrating or serving


def test_a_failed_migration_does_not_start_the_server(tmp_path: Path):
    result, calls = run(tmp_path, alembic_fails=True)
    assert result.returncode != 0
    assert calls == ["alembic upgrade head"]


def test_the_dockerfile_starts_through_the_entrypoint():
    dockerfile = (ROOT / "Dockerfile").read_text()
    assert "docker-entrypoint.sh" in dockerfile and "ENTRYPOINT" in dockerfile
    assert "forwarded-allow-ips '*'" not in dockerfile and '"*"' not in dockerfile
