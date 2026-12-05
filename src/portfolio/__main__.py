import argparse
import sys
import time
from pathlib import Path

from . import engine, html_report, report
from .audit import audit
from .clients import generate
from .inputs import load_clients, load_prices
from .market import simulate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="portfolio", description="Run the portfolio simulation.")
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--accounts", type=int, default=50)
    parser.add_argument("--days", type=int, default=504, help="trading days; 504 is two years")
    parser.add_argument("--prices", type=Path, help="CSV of daily prices instead of the simulator")
    parser.add_argument("--clients", type=Path, help="JSON list of clients instead of generated ones")
    parser.add_argument("--paths", type=int, default=20, help="extra seeded market paths to check; 0 to skip")
    parser.add_argument("--lag", type=int, choices=(0, 1), default=0, help="1: decide on yesterday's prices")
    parser.add_argument("--slippage-bps", type=int, default=0, help="buys fill this much above the price, sells below")
    parser.add_argument("--out", type=Path, default=Path("out"))
    args = parser.parse_args(argv)

    timings = {}
    t = time.perf_counter()
    try:
        path = load_prices(args.prices) if args.prices else simulate(args.seed, args.days)
        days = len(path.prices) - 1
        clients = load_clients(args.clients, days) if args.clients else generate(args.seed, args.accounts, days)
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    timings["market and clients"] = time.perf_counter() - t

    t = time.perf_counter()
    execution = dict(lag=args.lag, slippage_bps=args.slippage_bps)
    active = engine.run(clients, path, **execution)
    timings["active run"] = time.perf_counter() - t
    t = time.perf_counter()
    found = audit(clients, path.prices, {k: led.txns for k, led in active.ledgers.items()}, args.slippage_bps)
    agrees = found.breach_days == active.breach_days and found.nav == active.nav
    timings["independent audit"] = time.perf_counter() - t
    t = time.perf_counter()
    hold = engine.run(clients, path, active=False)
    timings["buy-and-hold run"] = time.perf_counter() - t

    stats = {
        "active": [report.account_stats(c, active, path) for c in clients],
        "hold": [report.account_stats(c, hold, path) for c in clients],
    }
    report.write_csvs(args.out, [(k, s) for k, rows in stats.items() for s in rows], active)

    source = f"prices {args.prices}" if args.prices else f"seed {args.seed}"
    header = f"Portfolio simulation: {source}, {len(clients)} accounts, {days} trading days"
    if args.lag or args.slippage_bps:
        header += f"; lag {args.lag} day, slippage {args.slippage_bps} bps"
    # with lag 1 a market breach is only seen the next day, so one day over a limit is expected
    allowed = args.lag
    ok = max(active.max_breach_streak.values()) <= allowed and not active.failed_withdrawals
    ok = ok and agrees and not found.violations
    unsuitable = sum("unsuitable" in v for v in found.violations)
    audited = f"{len(found.violations)} violations ({unsuitable} unsuitable buys), {'agrees' if agrees else 'DISAGREES'} with the engine"
    text = report.summary(header, clients, active, hold, stats, timings, len(clients) * len(path.prices), audited)
    rows = []
    if args.paths and not args.prices:
        t = time.perf_counter()
        for seed in range(args.seed + 1, args.seed + 1 + args.paths):
            p, cl = simulate(seed, days), generate(seed, args.accounts, days)
            a = engine.run(cl, p, **execution)
            rows.append(report.path_row(seed, cl, p, a, engine.run(cl, p, active=False)))
            ok = ok and max(a.max_breach_streak.values()) <= allowed
        paths = report.robustness(rows, args.accounts, days)
        paths += f"\n  {'time for all ' + str(args.paths) + ' paths':<36}{time.perf_counter() - t:.1f} s"
        # the multi-path result is the headline; one seed's detail follows it
        head, rest = text.split("\n", 1)
        text = f"{head}\n\n{paths}\n\nDetail for seed {args.seed}{rest}"
    (args.out / "summary.txt").write_text(text + "\n")
    files = [
        ("summary.txt", "the text summary printed above", 0),
        ("accounts.csv", "per-account metrics, active and buy-and-hold", 0),
        ("rejections.csv", "every rejected order with its reason", 0),
        ("ledger.csv", "every transaction of every account", 0),
    ]
    files = [(name, what, (args.out / name).stat().st_size) for name, what, _ in files]
    (args.out / "index.html").write_text(html_report.render(header, clients, active, hold, stats, rows, files))
    print(text)
    print(f"\nwrote {args.out}/index.html, summary.txt, accounts.csv, rejections.csv, ledger.csv")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
