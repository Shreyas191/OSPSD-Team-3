"""The deploy's wrapper (scripts/smoke_signed_in.sh), with stand-in gcloud and uv commands."""

import os
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "smoke_signed_in.sh"
SESSION = "session-value-that-must-not-be-printed"


def run(tmp_path: Path, gcloud: str) -> subprocess.CompletedProcess[str]:
    """Run the wrapper with ``gcloud`` as the body of a stand-in gcloud command."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gcloud").write_text(f"#!/usr/bin/env bash\n{gcloud}\n")
    # The check itself: show whether the session reached it, never its value.
    (bin_dir / "uv").write_text('#!/usr/bin/env bash\necho "check ran; session set: ${SMOKE_SESSION:+yes}"\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    return subprocess.run(  # noqa: S603 (our own script, fixed arguments)
        ["bash", str(SCRIPT), "test", "ospsd-team3", "--api", "https://api.test"],  # noqa: S607
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def test_no_secret_version_yet_warns_and_lets_the_deploy_go_on(tmp_path: Path) -> None:
    """Before a session is stored, gcloud says NOT_FOUND: a warning, exit 0."""
    done = run(tmp_path, 'echo "ERROR: NOT_FOUND: Secret [x] not found or has no versions." >&2; exit 1')

    assert done.returncode == 0
    assert "skipped the signed-in smoke check" in done.stdout


def test_any_other_gcloud_error_fails_the_deploy(tmp_path: Path) -> None:
    """A lost permission mustn't read as 'no session': the check would stop running unseen."""
    done = run(tmp_path, 'echo "ERROR: PERMISSION_DENIED: Permission denied on secret." >&2; exit 1')

    assert done.returncode == 1
    assert "PERMISSION_DENIED" in done.stderr
    assert "check ran" not in done.stdout


@pytest.mark.parametrize("value", [SESSION])
def test_the_session_reaches_the_check_only_through_its_environment(tmp_path: Path, value: str) -> None:
    """With a stored session the check runs, and the value appears in no output."""
    done = run(tmp_path, f'printf "%s" "{value}"')

    assert done.returncode == 0
    assert "check ran; session set: yes" in done.stdout
    assert value not in done.stdout + done.stderr
