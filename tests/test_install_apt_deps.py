"""scripts/install_apt_deps.sh: the per-attempt bound, the single retry, and the final failure.

sudo, apt-get and dpkg are stubs on PATH; timeout is the real one, so a hung apt-get really
is cut off at APT_TIMEOUT_SEC.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import ROOT

SCRIPT = ROOT / "scripts" / "install_apt_deps.sh"

# GNU timeout, as on the ubuntu runner; macOS has it only as Homebrew's gtimeout.
pytestmark = pytest.mark.skipif(
    shutil.which("timeout", path="/usr/bin:/bin") is None,
    reason="no GNU timeout in /usr/bin or /bin",
)

STUBS = {
    # The real sudo resets PATH; the stub keeps it so the apt-get stub is found. It swallows
    # the config write (into $STUB_CONF) so the test never touches /etc.
    "sudo": """#!/bin/bash
echo "sudo $*" >>"$STUB_LOG"
case "$1" in
tee) cat >"$STUB_CONF" ;;
*) exec "$@" ;;
esac
""",
    # STUB_PLAN holds one action per attempt (ok, fail or hang), read on each apt-get update.
    "apt-get": """#!/bin/bash
echo "apt-get $1" >>"$STUB_LOG"
n=$(grep -c '^apt-get update' "$STUB_LOG")
IFS=, read -ra plan <<<"$STUB_PLAN"
action=${plan[$((n - 1))]}
case "$1:$action" in
update:hang) sleep 30 ;;
install:fail) exit 100 ;;
esac
exit 0
""",
    "dpkg": """#!/bin/bash
echo "dpkg $*" >>"$STUB_LOG"
""",
}


def run(
    tmp_path: Path, plan: str, *pkgs: str, bound: int = 60
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    """Run the script; bound is APT_TIMEOUT_SEC, short only where an attempt must hang."""
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, body in STUBS.items():
        (stubs / name).write_text(body)
        (stubs / name).chmod(0o755)
    log = tmp_path / "log"
    log.touch()
    env = {
        "PATH": f"{stubs}:/usr/bin:/bin",
        "STUB_LOG": str(log),
        "STUB_PLAN": plan,
        "STUB_CONF": str(tmp_path / "apt.conf"),
        "APT_TIMEOUT_SEC": str(bound),
        "APT_RETRY_SLEEP": "0",
    }
    result = subprocess.run(
        ["bash", str(SCRIPT), *pkgs], env=env, capture_output=True, text=True, timeout=60
    )
    return result, log.read_text().splitlines()


def apt_calls(log: list[str]) -> list[str]:
    return [line for line in log if line.startswith("apt-get")]


def test_first_attempt_ok_installs_once(tmp_path: Path):
    result, log = run(tmp_path, "ok", "poppler-utils", "ffmpeg")
    assert result.returncode == 0, result.stderr
    assert apt_calls(log) == ["apt-get update", "apt-get install"]
    assert not any(line.startswith("dpkg") for line in log)
    conf = (tmp_path / "apt.conf").read_text()
    for key in ('Acquire::http::Timeout "20";', 'Acquire::https::Timeout "20";'):
        assert key in conf


def test_failed_attempt_repairs_and_retries_once(tmp_path: Path):
    result, log = run(tmp_path, "fail,ok", "ffmpeg")
    assert result.returncode == 0, result.stderr
    assert apt_calls(log) == ["apt-get update", "apt-get install"] * 2
    assert "dpkg --configure -a" in log
    assert not any(" rm " in f" {line} " for line in log)
    assert "WARN: apt-get attempt 1 failed" in result.stderr


def test_hung_update_is_cut_off_and_second_failure_fails(tmp_path: Path):
    result, log = run(tmp_path, "hang,hang", "ffmpeg", bound=2)
    assert result.returncode == 124
    assert apt_calls(log) == ["apt-get update", "apt-get update"]
    assert "FAIL: apt-get install failed after 2 attempts (exit 124)" in result.stderr


@pytest.mark.parametrize("plan", ["fail,fail", "hang,fail"])
def test_never_a_third_attempt(tmp_path: Path, plan: str):
    result, log = run(tmp_path, plan, "ffmpeg", bound=2)
    assert result.returncode != 0
    assert apt_calls(log).count("apt-get update") == 2


def test_no_packages_is_a_usage_error(tmp_path: Path):
    result, log = run(tmp_path, "ok")
    assert result.returncode == 2
    assert "usage:" in result.stderr
    assert log == []
