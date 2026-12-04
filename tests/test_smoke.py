import subprocess
import sys


def test_cli_runs():
    out = subprocess.run(
        [sys.executable, "-m", "portfolio", "--days", "5"],
        capture_output=True, text=True, check=True,
    )
    assert "days=5" in out.stdout
