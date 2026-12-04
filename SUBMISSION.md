Submission Header: Problem 5 – Autonomous Portfolio Management System
Candidate Name: Harshal Malla
Institution & Roll Identifier: VIT-AP University | 23BCE8755
GitHub Repository Link: https://github.com/harshalmalla/yubi-challenge-23BCE8755
Target Commit Hash: in the submission form (a file cannot hold its own commit's hash)

## 1. Problem Definition

Manage 50 accounts for 504 trading days, each with a mandate: per-asset cap, equity cap, minimum cash, excluded assets. Earn good risk-adjusted returns through crashes and cash flows, with no account ever left outside its mandate.

## 2. Solution Approach with use case

1. A client arrives with a profile (conservative, balanced or aggressive) and limits.
2. On day 0, invest to targets 1% under every cap.
3. Each day, trade only if a weight drifted more than 2%, money moved, or the market pushed the account over a limit.
4. When large-cap volatility spikes, halve equity and high-yield in favour of bonds and the liquid fund.
5. An independent compliance gate checks every order before the ledger posts it.

Trade-offs: rules over mean-variance, because expected returns are too noisy to optimise. The cap margin costs tracking error but absorbs fees and drift. The drift band trades responsiveness for turnover.

## 3. User Interface Design

A CLI: summary on screen, CSVs in `out/`, optional prices CSV and clients JSON.

## 4. System Architecture & Technical Approach

The market has 3 factors (equity, rates, credit) and a 2-state Markov regime; stress means 2.5x volatility and negative drift.

Four roles, each a pure function:
- **Strategy**: profile weights. Then an inverse-volatility split inside each asset class (blended 50/50 with policy, 60-day window). Then a risk-off overlay: 20-day volatility, on above 30%, off below 22%. Then water-filling into the mandate.
- **Rebalancer**: sells before buys; units rounded down; fees reserved.
- **Compliance gate**: simulates each order and approves it only if the resulting state is breach-free. Sells need only "not short", so a breached account can always sell back into line.
- **Ledger**: append-only and atomic: the new state is computed before it is applied. `replay()` must equal the live state.

Money is `Decimal` (paise, banker's rounding); floats only in simulation and volatility. Runtime is standard library only.

## 5. Invariants, Concurrency & Edge Conditions

Guaranteed and tested: zero breach-days after trading; no negative cash or short positions; no excluded buys; `replay() == state` for every account. No lookahead: doubling all prices after day 100 leaves earlier trades identical.

Adversarial and edge cases tested: a hostile rebalancer injecting bad orders; withdrawing three times the account value (the shortfall is reported); a fee pushing a position over its cap; dust holdings of excluded assets; near-zero volatility; malformed input files.

There are 74 tests, including Hypothesis properties. Hand mutations confirmed the tests fail when the gate, sell ordering, margin, hysteresis or return maths break. Accounts are independent within a day.

## 6. Empirical Benchmarks & Performance Metrics

Environment: Docker `python:3.12.8-slim`, Apple M5, one process. Simulated markets (seeds 8–27), 50 accounts, 504 days, fees 1–25 bps.

| 20 paths, 505,000 account-days | active | buy-and-hold |
|---|---|---|
| annual return | 11.3% | 10.4% |
| Sharpe vs liquid fund | 0.34 | 0.17 |
| max drawdown | 11.7% | 14.9% |
| turnover per year | 70% | 1.7% |
| breach-days after trading | **0** | 60,629 |

Active wins on Sharpe in 14/20 paths and on drawdown in 15/20. Returns are time-weighted.

Latency per account-day: p50 19 µs, p90 25 µs, p99 73 µs. Throughput is about 46,000 account-days/s, flat from 50 to 500 accounts. Cold `make run` from a fresh clone: 68 s.

## 7. Trade-Off Analysis & Scalability Limits

- Decimal over float: exact money, at an affordable speed cost.
- Risk-off raises turnover from 19% to 70% for smaller drawdowns. Hysteresis cut it by 20% at equal Sharpe.
- The ledger is in memory: replayable, but not durable.

At 10x (500 accounts) a run takes 5.3 s on one core; the bottleneck is single-process Decimal maths. Fixes: shard accounts across workers and broadcast the daily signal. Persist the ledger append-only (Postgres keyed by account and sequence, or Kafka partitioned by account). Make the gate a service that every order path must call.

## 8. AI Assistance Audit Log

Claude Code (Claude Opus 5.5) drafted code and tests; I reviewed every change.

Flaws caught:
1. **Calibration**: the first simulator gave large-cap equity about +1% a year; the stress drift erased the premium. A premium-ordering test caught it.
2. **Overflow**: the inverse-vol tilt guarded only `vol <= 0`. Hypothesis produced a volatility of 5e-324, `1/vol` became infinite, and Decimal raised. Fixed with a volatility floor and a regression test.
3. **Misleading headline**: annual returns of 50–75% came from one extreme bull path, not a bug. The report now checks 20 more paths.
