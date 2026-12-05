"""Turns simulation results into per-account numbers, CSV files and a summary.

Returns are time-weighted: each day's deposit or withdrawal is taken out of
that day's change in value, so a client adding money does not look like
performance. Turnover leaves out day 0, when the cash is first invested.
"""
import csv
import math
import statistics
from collections import defaultdict
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path

from .engine import Result
from .market import MarketPath
from .models import Client

TRADING_DAYS = 252


@dataclass(frozen=True)
class AccountStats:
    account: str
    profile: str
    final_nav: Decimal
    ann_return: float
    ann_vol: float
    sharpe: float
    max_drawdown: float
    turnover: float  # one-way, per year, as a fraction of average NAV
    fees: Decimal
    orders: int
    rejections: int
    breach_days: int
    market_breach_days: int


def account_stats(c: Client, res: Result, path: MarketPath) -> AccountStats:
    led, nav = res.ledgers[c.id], res.nav[c.id]
    rets = daily_returns(led.txns, nav)
    rf = [0.0] + [float(b["LIQ"] / a["LIQ"]) - 1 for a, b in zip(path.prices, path.prices[1:], strict=False)]
    excess = [r - rf[d] for d, r in rets]
    r_only = [r for _, r in rets]

    traded = sum((t.units * t.price for t in led.txns if t.kind in ("buy", "sell") and t.day > 0), Decimal(0))
    avg_nav = sum(nav, Decimal(0)) / len(nav)
    years = max(len(nav) - 1, 1) / TRADING_DAYS
    trades = [t for t in led.txns if t.kind in ("buy", "sell")]

    return AccountStats(
        account=c.id,
        profile=c.mandate.profile,
        final_nav=nav[-1],
        ann_return=_annualise(r_only),
        ann_vol=_stdev(r_only) * math.sqrt(TRADING_DAYS),
        sharpe=_sharpe(excess),
        max_drawdown=_max_drawdown(r_only),
        turnover=float(traded / 2 / avg_nav) / years if avg_nav > 0 else 0.0,
        fees=sum((t.fee for t in trades), Decimal(0)),
        orders=len(trades),
        rejections=sum(1 for r in res.rejections if r.account == c.id),
        breach_days=res.breach_days[c.id],
        market_breach_days=res.market_breach_days[c.id],
    )


def daily_returns(txns, nav: list[Decimal]) -> list[tuple[int, float]]:
    """(day, return) pairs; a day that starts with nothing invested is skipped."""
    flows = defaultdict[int, Decimal](Decimal)
    for t in txns:
        if t.kind in ("deposit", "withdraw") and t.day > 0:
            flows[t.day] += t.cash_delta
    prev = txns[0].cash_delta  # the day-0 deposit
    out = []
    for day, value in enumerate(nav):
        if prev > 0:
            out.append((day, float((value - flows[day]) / prev) - 1))
        prev = value
    return out


def _annualise(rets: list[float]) -> float:
    if not rets:
        return 0.0
    growth = math.prod(1 + r for r in rets)
    return growth ** (TRADING_DAYS / len(rets)) - 1


def _stdev(xs: list[float]) -> float:
    return statistics.stdev(xs) if len(xs) > 1 else 0.0


def _sharpe(excess: list[float]) -> float:
    sd = _stdev(excess)
    return statistics.fmean(excess) / sd * math.sqrt(TRADING_DAYS) if sd > 0 else 0.0


def _max_drawdown(rets: list[float]) -> float:
    level, peak, worst = 1.0, 1.0, 0.0
    for r in rets:
        level *= 1 + r
        peak = max(peak, level)
        worst = max(worst, 1 - level / peak)
    return worst


def write_csvs(out: Path, rows: list[tuple[str, AccountStats]], active: Result) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "accounts.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["strategy", *AccountStats.__dataclass_fields__])
        for name, s in rows:
            w.writerow([name, *(_cell(v) for v in asdict(s).values())])
    with open(out / "rejections.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["day", "account", "symbol", "side", "units", "reason"])
        for r in active.rejections:
            w.writerow([r.day, r.account, r.symbol, r.side, r.units, r.reason])
    with open(out / "ledger.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["account", "day", "kind", "symbol", "units", "price", "cash_delta", "fee"])
        for acc, led in active.ledgers.items():
            for t in led.txns:
                w.writerow([acc, t.day, t.kind, t.symbol or "", t.units, t.price, t.cash_delta, t.fee])


def _cell(v):
    return f"{v:.6f}" if isinstance(v, float) else v


def summary(
    header: str,
    clients: list[Client],
    active: Result,
    hold: Result,
    stats: dict[str, list[AccountStats]],
    timings: dict[str, float],
    account_days: int,
    audited: str = "not run",
) -> str:
    replay_ok = sum(1 for led in active.ledgers.values() if led.replay() == (led.cash, led.holdings))
    rejected = defaultdict[str, int](int)
    for r in active.rejections:
        rejected[r.reason.split()[0]] += 1

    lines = [
        header,
        "",
        "Integrity (active strategy)",
        f"  breach-days after trading      {sum(active.breach_days.values())}",
        f"  breach-days before trading     {sum(active.market_breach_days.values())}  (market moves, before the day's trades)",
        f"  longest breach, in days        {max(active.max_breach_streak.values(), default=0)}",
        f"  orders approved / rejected     {active.approved_orders} / {len(active.rejections)}",
        *(f"    rejected: {k:<20} {n}" for k, n in sorted(rejected.items())),
        f"  failed withdrawals             {len(active.failed_withdrawals)}",
        f"  ledgers that replay to state   {replay_ok} / {len(clients)}",
        f"  independent audit              {audited}",
        f"  risk-off days                  {active.risk_off_days}",
        "",
        "Results, mean across accounts            active   buy-and-hold",
    ]
    profiles = sorted({c.mandate.profile for c in clients})
    for p in profiles:
        a = [s for s in stats["active"] if s.profile == p]
        h = [s for s in stats["hold"] if s.profile == p]
        lines.append(f"  {p} ({len(a)})")
        lines += _compare(a, h)
    lines.append(f"  all ({len(clients)})")
    lines += _compare(stats["active"], stats["hold"])
    lines += [
        f"    breach-days after trading       {sum(active.breach_days.values()):>8}   {sum(hold.breach_days.values()):>8}",
        f"    failed withdrawals              {len(active.failed_withdrawals):>8}   {len(hold.failed_withdrawals):>8}",
        "",
        "Runtime",
        *(f"  {k:<30} {v:.2f} s" for k, v in timings.items()),
        f"  per account-day (active)       {timings['active run'] / account_days * 1e6:.0f} us",
    ]
    return "\n".join(lines)


def _compare(a: list[AccountStats], h: list[AccountStats]) -> list[str]:
    mean = lambda xs, f: statistics.fmean(f(s) for s in xs) if xs else 0.0
    rows = [
        ("annual return", lambda s: s.ann_return, "pct"),
        ("annual volatility", lambda s: s.ann_vol, "pct"),
        ("sharpe vs liquid fund", lambda s: s.sharpe, "num"),
        ("max drawdown", lambda s: s.max_drawdown, "pct"),
        ("turnover per year", lambda s: s.turnover, "pct"),
        ("fees, rupees", lambda s: float(s.fees), "int"),
    ]
    fmt = {"pct": "{:>8.2%}", "num": "{:>8.2f}", "int": "{:>8,.0f}"}
    return [
        f"    {name:<31} {fmt[k].format(mean(a, f))}   {fmt[k].format(mean(h, f))}"
        for name, f, k in rows
    ]


@dataclass(frozen=True)
class PathRow:
    seed: int
    active: dict[str, float]  # metric -> mean across accounts
    hold: dict[str, float]
    active_breach_days: int
    hold_breach_days: int


def path_row(seed: int, clients: list[Client], path: MarketPath, active: Result, hold: Result) -> PathRow:
    def means(res: Result) -> dict[str, float]:
        stats = [account_stats(c, res, path) for c in clients]
        return {
            "return": statistics.fmean(s.ann_return for s in stats),
            "sharpe": statistics.fmean(s.sharpe for s in stats),
            "drawdown": statistics.fmean(s.max_drawdown for s in stats),
            "turnover": statistics.fmean(s.turnover for s in stats),
        }

    return PathRow(seed, means(active), means(hold), sum(active.breach_days.values()), sum(hold.breach_days.values()))


def robustness(rows: list[PathRow], accounts: int, days: int) -> str:
    n = len(rows)
    mean = lambda side, k: statistics.fmean(getattr(r, side)[k] for r in rows)
    wins = lambda better: sum(1 for r in rows if better(r))
    return "\n".join([
        f"Across {n} market paths (seeds {rows[0].seed}-{rows[-1].seed}), mean of account means",
        "                                          active   buy-and-hold",
        f"    annual return                   {mean('active', 'return'):>8.2%}   {mean('hold', 'return'):>8.2%}",
        f"    sharpe vs liquid fund           {mean('active', 'sharpe'):>8.2f}   {mean('hold', 'sharpe'):>8.2f}",
        f"    max drawdown                    {mean('active', 'drawdown'):>8.2%}   {mean('hold', 'drawdown'):>8.2%}",
        f"    turnover per year               {mean('active', 'turnover'):>8.2%}   {mean('hold', 'turnover'):>8.2%}",
        f"    breach-days after trading       {sum(r.active_breach_days for r in rows):>8}   {sum(r.hold_breach_days for r in rows):>8}",
        f"  {'active has the higher sharpe on':<36}{wins(lambda r: r.active['sharpe'] > r.hold['sharpe'])} / {n} paths",
        f"  {'active has the smaller drawdown on':<36}{wins(lambda r: r.active['drawdown'] < r.hold['drawdown'])} / {n} paths",
        f"  {'account-days checked':<36}{n * accounts * (days + 1):,}",
    ])
