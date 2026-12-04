"""One self-contained HTML page: open out/index.html in any browser.

No server, no external files, no JavaScript framework. Charts are inline SVG
drawn here; the only script sorts the account table.
"""
import math
from html import escape

from .engine import Result
from .report import AccountStats, PathRow, daily_returns

W, H, PAD = 920, 260, 40


def growth_index(res: Result, days: int) -> list[float]:
    """Mean across accounts of each account's time-weighted growth of 1."""
    total = [0.0] * days
    for acc, led in res.ledgers.items():
        rets = dict(daily_returns(led.txns, res.nav[acc]))
        level = 1.0
        for d in range(days):
            level *= 1 + rets.get(d, 0.0)
            total[d] += level
    n = len(res.ledgers)
    return [t / n for t in total]


def _x(d: int, days: int) -> float:
    return PAD + d * (W - 2 * PAD) / max(days - 1, 1)


def _line(values: list[float], lo: float, hi: float, cls: str) -> str:
    span = hi - lo or 1.0
    pts = " ".join(
        f"{_x(d, len(values)):.1f},{H - PAD - (v - lo) / span * (H - 2 * PAD):.1f}" for d, v in enumerate(values)
    )
    return f'<polyline class="{cls}" points="{pts}"/>'


def _shading(flags: list[bool]) -> str:
    out, start = [], None
    for d, on in enumerate(flags + [False]):
        if on and start is None:
            start = d
        elif not on and start is not None:
            x0, x1 = _x(start, len(flags)), _x(d - 1, len(flags))
            out.append(f'<rect class="shade" x="{x0:.1f}" y="{PAD}" width="{max(x1 - x0, 1):.1f}" height="{H - 2 * PAD}"/>')
            start = None
    return "".join(out)


def nice_range(lo: float, hi: float, target: int = 5) -> tuple[float, float, float]:
    """Widen [lo, hi] to round gridlines: steps of 1, 2 or 5 x 10^k, about `target` of them."""
    raw = (hi - lo) / target or 1.0
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 5, 10) if m * mag >= raw)
    return math.floor(lo / step) * step, math.ceil(hi / step) * step, step


def _axes(lo: float, hi: float, step: float, fmt, days: int) -> str:
    out = []
    for i in range(round((hi - lo) / step) + 1):
        v = lo + i * step
        y = H - PAD - (v - lo) / (hi - lo) * (H - 2 * PAD)
        out.append(f'<line class="grid" x1="{PAD}" x2="{W - PAD}" y1="{y:.1f}" y2="{y:.1f}"/>')
        out.append(f'<text class="tick" x="{PAD - 6}" y="{y + 4:.1f}" text-anchor="end">{fmt(v)}</text>')
    for d in range(0, days, 126):
        out.append(f'<text class="tick" x="{_x(d, days):.1f}" y="{H - PAD + 18}" text-anchor="middle">day {d}</text>')
    return "".join(out)


def growth_chart(active: Result, hold: Result) -> str:
    days = len(active.risk_off_by_day)
    a, h = growth_index(active, days), growth_index(hold, days)
    lo, hi, step = nice_range(min(a + h), max(a + h))
    return (
        f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Mean growth of 1 rupee, active against buy-and-hold">'
        f"{_shading(active.risk_off_by_day)}{_axes(lo, hi, step, lambda v: f'{v:.{max(0, -math.floor(math.log10(step) + 1e-9))}f}', days)}"
        f'{_line(h, lo, hi, "hold")}{_line(a, lo, hi, "active")}</svg>'
    )


def breach_chart(active: Result, hold: Result, accounts: int) -> str:
    days = len(hold.breaches_by_day)
    _, hi, step = nice_range(0, max(max(hold.breaches_by_day), 4))
    a = [float(x) for x in active.breaches_by_day]
    h = [float(x) for x in hold.breaches_by_day]
    return (
        f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Accounts outside their mandate after trading, per day">'
        f"{_axes(0, hi, step, lambda v: f'{v:.0f}', days)}"
        f'{_line(h, 0, hi, "hold")}{_line(a, 0, hi, "active")}</svg>'
    )


def _size(n: int) -> str:
    return f"{n / 1_000_000:.1f} MB" if n >= 1_000_000 else f"{n / 1000:.0f} KB" if n >= 1000 else f"{n} B"


def render(
    title: str,
    clients,
    active: Result,
    hold: Result,
    stats: dict[str, list[AccountStats]],
    rows: list[PathRow],
    files: list[tuple[str, str, int]],
) -> str:
    n = len(clients)
    hold_by_id = {s.account: s for s in stats["hold"]}
    stat = lambda label, value, note="": (
        f'<div class="stat"><div class="label">{label}</div><div class="value">{value}</div>'
        f'<div class="note">{note}</div></div>'
    )
    breach_hold = sum(hold.breach_days.values())
    replay_ok = sum(1 for led in active.ledgers.values() if led.replay() == (led.cash, led.holdings))

    table_rows = []
    for s in stats["active"]:
        h = hold_by_id[s.account]
        cells = [
            (escape(s.account), escape(s.account)),
            (escape(s.profile), escape(s.profile)),
            (f"{float(s.final_nav):.0f}", f"{s.final_nav:,.0f}"),
            (f"{s.ann_return:.6f}", f"{s.ann_return:.1%}"),
            (f"{s.ann_vol:.6f}", f"{s.ann_vol:.1%}"),
            (f"{s.sharpe:.6f}", f"{s.sharpe:.2f}"),
            (f"{s.max_drawdown:.6f}", f"{s.max_drawdown:.1%}"),
            (f"{s.turnover:.6f}", f"{s.turnover:.0%}"),
            (f"{float(s.fees):.2f}", f"{s.fees:,.0f}"),
            (str(s.orders), str(s.orders)),
            (str(s.breach_days), str(s.breach_days)),
            (str(h.breach_days), str(h.breach_days)),
        ]
        table_rows.append("<tr>" + "".join(f'<td data-v="{k}">{v}</td>' for k, v in cells) + "</tr>")

    rejected = (
        f"{len(active.rejections)} orders rejected; every one is in rejections.csv with its reason."
        if active.rejections
        else "No order was rejected."
    )

    robust = ""
    if rows:
        mean = lambda side, k: sum(getattr(r, side)[k] for r in rows) / len(rows)
        line = lambda name, k, f: f"<tr><td>{name}</td><td>{f(mean('active', k))}</td><td>{f(mean('hold', k))}</td></tr>"
        pct, num = (lambda v: f"{v:.1%}"), (lambda v: f"{v:.2f}")
        robust = f"""
<section>
  <h2>Across {len(rows)} more market paths</h2>
  <p class="lede">Seeds {rows[0].seed} to {rows[-1].seed}, each with its own market and clients.</p>
  <table class="compact">
    <thead><tr><th></th><th>Active</th><th>Buy-and-hold</th></tr></thead>
    <tbody>
      {line("Annual return", "return", pct)}
      {line("Sharpe vs liquid fund", "sharpe", num)}
      {line("Max drawdown", "drawdown", pct)}
      {line("Turnover per year", "turnover", pct)}
      <tr><td>Breach-days after trading</td><td>{sum(r.active_breach_days for r in rows)}</td><td>{sum(r.hold_breach_days for r in rows):,}</td></tr>
      <tr><td>Paths with the higher Sharpe</td><td>{sum(r.active['sharpe'] > r.hold['sharpe'] for r in rows)} / {len(rows)}</td><td></td></tr>
    </tbody>
  </table>
</section>"""

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>
  :root {{
    --bg: #f7f7f5; --surface: #ffffff; --line: rgba(28, 28, 26, 0.08);
    --text: #1c1c1a; --text-2: #55554f; --muted: #8a8a83;
    --accent: #1d5c8c; --shade: rgba(29, 92, 140, 0.07); --neutral: #a9a9a2;
    --mono: ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: var(--bg); color: var(--text);
    font: 15px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", system-ui, sans-serif; }}
  main {{ max-width: 1040px; margin: 0 auto; padding: 48px 32px 64px; }}
  h1 {{ font-size: 24px; font-weight: 500; margin: 0 0 4px; }}
  h2 {{ font-size: 17px; font-weight: 500; margin: 0 0 4px; }}
  .sub, .lede {{ color: var(--text-2); margin: 0 0 16px; }}
  section {{ background: var(--surface); border: 1px solid var(--line); border-radius: 12px;
    padding: 24px; margin-top: 24px; }}
  .stats {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin-top: 24px; }}
  .stat {{ background: var(--surface); border: 1px solid var(--line); border-radius: 12px; padding: 16px 20px; }}
  .label {{ color: var(--text-2); font-size: 13px; }}
  .value {{ font: 500 28px/1.2 var(--mono); font-variant-numeric: tabular-nums; margin-top: 4px; }}
  .note {{ color: var(--muted); font-size: 13px; margin-top: 4px; }}
  .stat.key .value {{ color: var(--accent); }}
  svg {{ width: 100%; min-width: 640px; height: auto; display: block; }}
  .chart {{ overflow-x: auto; }}
  .grid {{ stroke: var(--line); }}
  .tick {{ fill: var(--muted); font: 11px var(--mono); }}
  .shade {{ fill: var(--shade); }}
  polyline {{ fill: none; stroke-width: 1.75; stroke-linejoin: round; }}
  .active {{ stroke: var(--accent); }}
  .hold {{ stroke: var(--neutral); }}
  .legend span {{ white-space: nowrap; }}
  .legend {{ display: flex; flex-wrap: wrap; gap: 8px 20px; color: var(--text-2); font-size: 13px; margin-top: 8px; }}
  .key-line {{ display: inline-block; width: 16px; height: 2px; vertical-align: middle; margin-right: 6px; }}
  .key-box {{ display: inline-block; width: 12px; height: 12px; vertical-align: -1px; margin-right: 6px;
    background: var(--shade); border: 1px solid rgba(29, 92, 140, 0.2); }}
  table {{ width: 100%; border-collapse: collapse; font-size: 13px; }}
  th, td {{ padding: 8px 10px; border-bottom: 1px solid var(--line); text-align: right; white-space: nowrap; }}
  th:first-child, td:first-child, th:nth-child(2), td:nth-child(2) {{ text-align: left; }}
  td {{ font-family: var(--mono); font-variant-numeric: tabular-nums; }}
  th {{ color: var(--text-2); font-weight: 500; cursor: pointer; user-select: none; }}
  th:hover {{ color: var(--text); }}
  th[aria-sort] {{ color: var(--accent); }}
  td:nth-child(2) {{ font-family: inherit; }}
  .files td {{ font-family: inherit; text-align: left; white-space: normal; }}
  .files td:first-child {{ font-family: var(--mono); width: 180px; }}
  .files td:last-child {{ font-family: var(--mono); text-align: right; color: var(--muted); white-space: nowrap; }}
  a {{ color: var(--accent); text-decoration: none; }}
  a:hover {{ text-decoration: underline; }}
  .compact {{ max-width: 560px; }}
  .compact th {{ cursor: default; }}
  .compact td:first-child {{ font-family: inherit; }}
  .compact th:nth-child(2), .compact td:nth-child(2) {{ text-align: right; font-family: var(--mono); }}
  .scroll {{ overflow-x: auto; }}
  footer {{ color: var(--muted); font-size: 13px; margin-top: 32px; }}
  @media (max-width: 720px) {{ .stats {{ grid-template-columns: repeat(2, 1fr); }} main {{ padding: 24px 16px; }} }}
</style>
</head>
<body>
<main>
  <h1>Portfolio simulation</h1>
  <p class="sub">{escape(title.split(": ", 1)[-1])}</p>

  <div class="stats">
    {stat("Breach-days after trading", sum(active.breach_days.values()), f"buy-and-hold: {breach_hold:,}")}
    {stat("Orders approved", f"{active.approved_orders:,}", f"{len(active.rejections)} rejected by the gate")}
    {stat("Ledgers that replay", f"{replay_ok} / {n}", "replay matches live state")}
    {stat("Failed withdrawals", len(active.failed_withdrawals), "every withdrawal paid in full")}
  </div>

  <section>
    <h2>Growth of 1 rupee, mean across accounts</h2>
    <p class="lede">Time-weighted, so deposits and withdrawals do not count as performance.</p>
    <div class="chart">{growth_chart(active, hold)}</div>
    <div class="legend">
      <span><span class="key-line" style="background: var(--accent)"></span>Active</span>
      <span><span class="key-line" style="background: var(--neutral)"></span>Buy-and-hold</span>
      <span><span class="key-box"></span>Risk-off: equity and high-yield halved</span>
    </div>
  </section>

  <section>
    <h2>Accounts outside their mandate after trading</h2>
    <p class="lede">Buy-and-hold lets equity drift past its cap. The active system stays at zero on every day.</p>
    <div class="chart">{breach_chart(active, hold, n)}</div>
    <div class="legend">
      <span><span class="key-line" style="background: var(--accent)"></span>Active</span>
      <span><span class="key-line" style="background: var(--neutral)"></span>Buy-and-hold</span>
    </div>
  </section>
{robust}
  <section>
    <h2>Accounts</h2>
    <p class="lede">{rejected} Click a column to sort.</p>
    <div class="scroll">
    <table id="accounts">
      <thead><tr>
        <th>Account</th><th>Profile</th><th>Final value</th><th>Return</th><th>Volatility</th>
        <th>Sharpe</th><th>Max drawdown</th><th>Turnover</th><th>Fees</th><th>Orders</th>
        <th>Breach-days</th><th>Buy-and-hold breach-days</th>
      </tr></thead>
      <tbody>{"".join(table_rows)}</tbody>
    </table>
    </div>
  </section>

  <section>
    <h2>Files</h2>
    <p class="lede">Written next to this page by the same run.</p>
    <table class="files">
      <tbody>{"".join(
        f'<tr><td><a href="{escape(name)}">{escape(name)}</a></td><td>{escape(what)}</td><td>{_size(size)}</td></tr>'
        for name, what, size in files
      )}</tbody>
    </table>
  </section>

  <footer>Generated by python -m portfolio</footer>
</main>
<script>
  const table = document.getElementById("accounts");
  table.querySelectorAll("th").forEach((th, col) => th.addEventListener("click", () => {{
    const asc = th.getAttribute("aria-sort") !== "ascending";
    table.querySelectorAll("th").forEach(h => h.removeAttribute("aria-sort"));
    th.setAttribute("aria-sort", asc ? "ascending" : "descending");
    const rows = [...table.tBodies[0].rows];
    const key = r => {{ const v = r.cells[col].dataset.v; return isNaN(v) ? v : Number(v); }};
    rows.sort((a, b) => (key(a) > key(b) ? 1 : key(a) < key(b) ? -1 : 0) * (asc ? 1 : -1));
    table.tBodies[0].append(...rows);
  }}));
</script>
</body>
</html>
"""
