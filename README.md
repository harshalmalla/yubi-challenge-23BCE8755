# Autonomous portfolio management

Yubi engineering challenge, problem 5. Agents manage 50 client accounts
for two simulated years (504 trading days). They invest, rebalance, handle
deposits and withdrawals, and never leave an account outside its mandate.

## Run it

```
make run
```

This builds the image, runs the test suite, then runs the simulation. It
takes 68 s from a fresh clone with no Docker cache, including the build.
Reports are written to `./out`. The command exits non-zero if a test fails or
an account ends any day in breach.

Without make:

```
docker build -t yubi-portfolio .
docker run --rm -v "$PWD/out:/app/out" yubi-portfolio
```

Other targets: `make test` (tests only), `make lint` (ruff and mypy, as CI
runs them on every push), `make bench` (latency and scaling),
`make adversary` (attack the gate, then audit), `make overfit` (held-out
paths, random base weights), `make local` (no Docker; needs
Python 3.12+ and nothing else).

## Inputs

By default, prices come from a seeded market simulator and clients from a
seeded generator (`--seed`, `--accounts`, `--days`). Your own data can be used
instead:

```
docker run --rm -v "$PWD/out:/app/out" yubi-portfolio \
  python -m portfolio --prices data/prices.csv --clients data/clients.json
```

- `--prices`: a CSV with header `day,LIQ,GSEC,CORP,HY,LCAP,MCAP,SCAP,GOLD`.
  There is one row per trading day, starting at day 0.
- `--clients`: a JSON list. Each entry has `id`, `profile`
  (`conservative` | `balanced` | `aggressive`) and `initial_cash`. It may also have
  `excluded` symbols, `flows` (`{"day": "amount"}`, negative means a
  withdrawal), and `max_weight`, `max_equity` or `min_cash` to override the
  profile's limits.

Execution can be made harsher: `--lag 1` decides on yesterday's prices and
trades at today's, and `--slippage-bps 10` fills buys 10 bps above the price
and sells 10 bps below. With lag 1 a market breach is seen a day late, so the
run allows an account to be over a limit for one day, never two.

Both files are validated before anything runs. A bad file stops the run with
`error: <file> <where>: <what>` and exit code 2. Samples are in `data/`.

## How a day runs

```
prices up to today ──> strategy signals (once per day, shared)
                         - risk-off: 20-day large-cap vol, with hysteresis
                         - 60-day vols for the inverse-vol tilt

for each account:
  deposit, if any
  strategy.targets()    profile weights -> tilt -> risk-off -> fit inside mandate
  rebalancer.plan()     orders, sells before buys, units rounded down
  compliance.check()    every order: suitability, then the state it would create
     approved -> ledger.fill()        append-only, atomic, replayable
     rejected -> logged with a reason
  pay withdrawal; count any breach left; record NAV
```

The strategy and rebalancer propose orders, and nothing they propose is
trusted. The compliance gate checks every order on its own. The ledger
refuses anything that would leave cash or a position negative. A test
replaces the rebalancer with a hostile one, and the system stays at zero
breaches.

## Suitability

Every fund has a risk grade from 1 (LIQ) to 5 (HY, SCAP), like a fund
riskometer, and every profile has a highest grade it may buy: 4 for
conservative, 5 for the others. The gate checks this on every buy before the
mandate. It is kept apart from the mandate on purpose: a client's own
mandate can allow a fund (a JSON client can leave HY off its exclusions),
but a conservative client still may not buy it. The auditor re-checks every
buy against the same table, and the adversary tries an unsuitable buy every
day.

## Adversary and auditor

`make adversary` puts an opposing agent between the rebalancer and the gate.
Every account-day it forces a trade and slips in orders built to break a
rule: too big, excluded, unsuitable for the profile, short, unknown asset,
bad units, a few units over a cap, over the equity cap, draining the cash
floor. The market gaps down 25% twice and some clients withdraw twice their
balance.

`audit.py` then checks the result with its own code, sharing none with the
gate or the ledger. It rebuilds each account from its transactions, re-prices
every fee, checks every fill price against the market, and re-checks every
limit at every close. It must find nothing and agree with the engine on every
NAV and breach-day. Every normal run is audited too (`summary.txt`).

A control run swaps the gate for one that only stops what the ledger would
refuse. The auditor must then report violations, which shows it is not
passing everything.

The harness found two gaps, both fixed and tested in `tests/test_audit.py`:
the gate let a buy spend cash promised to that day's withdrawal, and a sliver
over a cap smaller than the ₹1,000 minimum trade was never sold.

## Overfitting check

The strategy's numbers were chosen while looking at seed 7 and seeds 8-27.
`make overfit` runs two checks against that:

- seeds 1000-1029, never run while building, through the same comparison
  with buy-and-hold;
- ten draws of random base weights (same funds per profile), each on three
  held-out seeds, for the active strategy and buy-and-hold alike. If the edge
  came from the chosen base weights it would vanish here.

The held-out paths found a bug the development seeds never hit: a large
withdrawal left equity at 59.99% of what remained, and bond sells went out
before equity sells. Each bond sell's fee tipped equity over 60%, so the gate
refused it and the withdrawal fell short. Equity sells now go first.

## Layout

| file | role |
|---|---|
| `src/portfolio/models.py` | money and units as `Decimal`, mandate and client types |
| `src/portfolio/market.py` | 3-factor, 2-regime price simulator |
| `src/portfolio/clients.py` | client and mandate generator |
| `src/portfolio/inputs.py` | CSV/JSON loaders with validation |
| `src/portfolio/strategy.py` | target weights |
| `src/portfolio/rebalancer.py` | targets to orders |
| `src/portfolio/compliance.py` | pre-trade gate and breach check |
| `src/portfolio/ledger.py` | append-only ledger per account |
| `src/portfolio/engine.py` | daily loop; also the buy-and-hold baseline |
| `src/portfolio/audit.py` | independent auditor of a finished run |
| `src/portfolio/adversary.py` | attack harness and control run |
| `src/portfolio/overfit.py` | held-out paths and random base weights |
| `src/portfolio/report.py` | returns, risk, turnover, CSV output |
| `src/portfolio/html_report.py` | the HTML report |
| `src/portfolio/bench.py` | latency and scaling benchmark |

## Invariants and where they are tested

| invariant | test |
|---|---|
| no account is over a limit after trading, on any seed | `test_engine.py::test_any_market_any_clients_zero_breaches` |
| an approved order never creates a breach | `test_compliance.py::test_approved_orders_never_cause_a_breach` |
| a sell's fee cannot push another position over its cap | `test_compliance.py::test_sell_fee_cannot_push_another_position_over_its_cap` |
| next-day execution with slippage keeps every ledger invariant | `test_engine.py::test_next_day_execution_with_slippage` |
| bad orders are rejected with a reason | `test_engine.py::test_hostile_orders_are_all_blocked` |
| cash and holdings never go negative; a failed post changes nothing | `test_ledger.py` |
| replaying the ledger gives the live state | `test_ledger.py`, checked again for every account after every run |
| decisions use no future prices | `test_engine.py::test_no_lookahead` |
| excluded assets are never bought | `test_engine.py::check_invariants` |
| withdrawals that cannot be paid are reported, not hidden | `test_engine.py::test_withdraw_everything` |
| an opposing agent cannot get a bad order past the gate | `test_audit.py::test_adversary_cannot_break_the_gate` |
| the auditor catches forged transactions and a missing gate | `test_audit.py` |
| no buy is riskier than the client's profile allows | `test_inputs.py::test_a_conservative_client_cannot_buy_high_risk_funds`, `test_audit.py::test_auditor_catches_an_unsuitable_buy` |
| no order spends cash due to today's withdrawal | `test_audit.py::test_gate_will_not_spend_cash_promised_to_a_withdrawal` |
| a withdrawal is paid even when it leaves equity at its cap | `test_audit.py::test_equity_is_sold_first_when_a_withdrawal_leaves_equity_at_its_cap` |

The suite has 87 tests. Many are Hypothesis property tests, set up so the
same examples run every time.

## Output

- `index.html`: one self-contained page (inline SVG, no server, no external
  files). Open it in any browser: growth of 1 rupee against buy-and-hold with
  risk-off periods shaded, accounts outside their mandate per day, the
  20-path table, and a sortable account table
- `summary.txt`: first the 20-path comparison with buy-and-hold, then the
  detail for one seed: integrity counts, returns by profile, runtime
- `accounts.csv`: per-account metrics for both strategies
- `rejections.csv`: every rejected order and its reason
- `ledger.csv`: every transaction, for audit
