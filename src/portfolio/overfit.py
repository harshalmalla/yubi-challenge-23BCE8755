"""Overfitting check: python -m portfolio.overfit (or make overfit)

The strategy's numbers (risk-off at 30% vol, off at 22%, the 50% tilt, the
base weights) were chosen while looking at seed 7 and the paths on seeds
8-27. Two checks that the result is not tuned to those paths:

1. Held-out paths: seeds 1000-1029 were never run while building. If the
   edge over buy-and-hold were fitted to seeds 8-27, it would shrink here.
2. Random base weights: replace every profile's base allocation with random
   weights, for the active strategy and the buy-and-hold baseline alike. If
   the edge came from a lucky choice of base weights it would vanish; if it
   comes from the overlay (risk-off, tilt, rebalancing) it stays.

Both runs must also keep zero breach-days after trading.
"""
import random
import statistics
import sys
from decimal import Decimal

from . import engine, report, strategy
from .clients import generate
from .market import simulate

HELD_OUT = range(1000, 1030)
ACCOUNTS, DAYS = 50, 504


def run_paths(seeds) -> list[report.PathRow]:
    rows = []
    for seed in seeds:
        path, clients = simulate(seed, DAYS), generate(seed, ACCOUNTS, DAYS)
        rows.append(report.path_row(seed, clients, path, engine.run(clients, path), engine.run(clients, path, active=False)))
    return rows


def random_base(rng: random.Random) -> dict[str, dict[str, Decimal]]:
    """Same funds per profile as BASE, random weights summing to about 1."""
    out = {}
    for profile, weights in strategy.BASE.items():
        draw = {s: rng.random() for s in weights}
        total = sum(draw.values())
        out[profile] = {s: Decimal(str(round(v / total, 4))) for s, v in draw.items()}
    return out


def main(draws: int = 10, seeds_per_draw: int = 3) -> int:
    rows = run_paths(HELD_OUT)
    print(report.robustness(rows, ACCOUNTS, DAYS).replace("more market paths", "held-out market paths"))
    ok = sum(r.active_breach_days for r in rows) == 0

    rng, real = random.Random(0), strategy.BASE
    print(f"\nRandom base weights: {draws} draws, each on its own {seeds_per_draw} held-out seeds")
    print("  draw   seeds        sharpe active   buy-and-hold   active wins")
    wins = total = 0
    try:
        for i in range(draws):
            strategy.BASE = random_base(rng)
            seeds = HELD_OUT[i * seeds_per_draw:(i + 1) * seeds_per_draw]
            rows = run_paths(seeds)
            won = sum(r.active["sharpe"] > r.hold["sharpe"] for r in rows)
            wins, total = wins + won, total + len(rows)
            ok = ok and sum(r.active_breach_days for r in rows) == 0
            active = statistics.fmean(r.active["sharpe"] for r in rows)
            hold = statistics.fmean(r.hold["sharpe"] for r in rows)
            print(f"  {i:>4}   {seeds[0]}-{seeds[-1]}   {active:>13.2f}   {hold:>12.2f}   {won} / {len(rows)}")
    finally:
        strategy.BASE = real
    print(f"  active has the higher sharpe on {wins} / {total} draw-paths")
    print(f"  breach-days after trading in every run: {'0' if ok else 'NOT 0'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
