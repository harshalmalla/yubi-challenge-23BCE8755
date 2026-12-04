"""Latency and scaling benchmark: python -m portfolio.bench

Times every account-day step of the engine (strategy, rebalancer, gate and
ledger together) and the whole run at growing account counts.
"""
import statistics
import time

from . import engine
from .clients import generate
from .market import simulate


def step_latencies(accounts: int, days: int, seed: int = 7) -> list[float]:
    samples = []
    real_step = engine._step

    def timed(*args):
        t = time.perf_counter_ns()
        real_step(*args)
        samples.append((time.perf_counter_ns() - t) / 1000)

    engine._step = timed
    try:
        engine.run(generate(seed, accounts, days), simulate(seed, days))
    finally:
        engine._step = real_step
    return samples


def main() -> None:
    lat = sorted(step_latencies(50, 504))
    pct = lambda p: lat[min(len(lat) - 1, int(p / 100 * len(lat)))]
    print(f"account-day step, 50 accounts x 505 days ({len(lat):,} samples)")
    print(f"  p50 {pct(50):.0f} us   p90 {pct(90):.0f} us   p99 {pct(99):.0f} us   max {lat[-1]:.0f} us")
    print(f"  mean {statistics.fmean(lat):.0f} us")
    print("\nwhole run, 504 days")
    for n in (50, 200, 500):
        clients, path = generate(7, n, 504), simulate(7, 504)
        t = time.perf_counter()
        engine.run(clients, path)
        s = time.perf_counter() - t
        print(f"  {n:>4} accounts  {s:6.2f} s  {n * 505 / s:>9,.0f} account-days/s")


if __name__ == "__main__":
    main()
