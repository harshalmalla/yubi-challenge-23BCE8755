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

Other targets: `make test` (tests only), `make bench` (latency and scaling),
`make local` (no Docker; needs Python 3.12+ and nothing else).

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
  compliance.check()    every order, against the state it would create
     approved -> ledger.fill()        append-only, atomic, replayable
     rejected -> logged with a reason
  pay withdrawal; count any breach left; record NAV
```

The strategy and rebalancer propose orders, and nothing they propose is
trusted. The compliance gate checks every order on its own. The ledger
refuses anything that would leave cash or a position negative. A test
replaces the rebalancer with a hostile one, and the system stays at zero
breaches.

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

The suite has 79 tests. Many are Hypothesis property tests, set up so the
same examples run every time.

## Output

- `index.html`: one self-contained page (inline SVG, no server, no external
  files). Open it in any browser: growth of 1 rupee against buy-and-hold with
  risk-off periods shaded, accounts outside their mandate per day, the
  20-path table, and a sortable account table
- `summary.txt`: integrity counts, returns against buy-and-hold by profile,
  runtime, and a check across 20 more seeded market paths
- `accounts.csv`: per-account metrics for both strategies
- `rejections.csv`: every rejected order and its reason
- `ledger.csv`: every transaction, for audit
