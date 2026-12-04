import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run_cli(*args):
    return subprocess.run([sys.executable, "-m", "portfolio", *args], capture_output=True, text=True)


def test_cli_writes_reports(tmp_path):
    out = run_cli("--days", "60", "--accounts", "5", "--out", str(tmp_path))
    assert out.returncode == 0, out.stderr
    assert "breach-days after trading      0" in out.stdout
    for name in ("index.html", "summary.txt", "accounts.csv", "rejections.csv", "ledger.csv"):
        assert (tmp_path / name).exists()
    page = (tmp_path / "index.html").read_text()
    assert page.startswith("<!DOCTYPE html>") and page.count("<svg") == 2
    assert "http" not in page  # self-contained: no external files


def test_cli_next_day_execution(tmp_path):
    out = run_cli("--days", "60", "--accounts", "5", "--paths", "2", "--lag", "1", "--slippage-bps", "10", "--out", str(tmp_path))
    assert out.returncode == 0, out.stderr
    assert "lag 1 day, slippage 10 bps" in out.stdout


def test_cli_runs_on_the_sample_files(tmp_path):
    out = run_cli(
        "--prices", str(ROOT / "data/prices.csv"),
        "--clients", str(ROOT / "data/clients.json"),
        "--out", str(tmp_path),
    )
    assert out.returncode == 0, out.stderr
    assert "5 accounts, 504 trading days" in out.stdout
    assert "RETIREE-01" in (tmp_path / "index.html").read_text()


def test_cli_reports_bad_input_without_a_traceback(tmp_path):
    bad = tmp_path / "clients.json"
    bad.write_text('[{"id": "X", "profile": "yolo", "initial_cash": "100"}]')
    out = run_cli("--days", "30", "--clients", str(bad), "--out", str(tmp_path))
    assert out.returncode == 2
    assert out.stderr.startswith("error:") and "profile" in out.stderr
