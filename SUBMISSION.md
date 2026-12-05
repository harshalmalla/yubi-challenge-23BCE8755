Submission Header: Problem 5 – Autonomous Portfolio Management System
Candidate Name: Harshal Malla
Institution & Roll Identifier: VIT-AP University | 23BCE8755
GitHub Repository Link: https://github.com/harshalmalla/yubi-challenge-23BCE8755
Target Commit Hash: in the submission form

## 1. Problem Definition

Manage 50 accounts for 504 trading days, each with a mandate: per-asset cap, equity cap, minimum cash, excluded assets. Earn risk-adjusted returns through crashes and cash flows, never leaving an account outside its mandate.

## 2. Solution Approach with use case

1. A client arrives with a profile (conservative, balanced or aggressive) and limits.
2. On day 0, invest to targets 1% under every cap.
3. Each day, trade only on a 2% weight drift, a cash flow, or a limit breach.
4. When large-cap volatility spikes, halve equity and high-yield into bonds and the liquid fund.
5. An independent compliance gate checks every order before the ledger posts it.

Trade-offs: rules over mean-variance (expected returns too noisy to optimise); the cap margin absorbs fees and drift at some tracking error.

## 3. User Interface Design

A CLI, plus `out/index.html`: a self-contained page with charts and a sortable account table. Optional inputs: prices CSV, clients JSON.

## 4. System Architecture & Technical Approach

Market: 3 factors (equity, rates, credit), 2-state regime; stress means 2.5x volatility and negative drift.

Four roles, each a pure function:
- **Strategy**: profile weights, inverse-vol split per class, risk-off overlay (20-day vol: on >30%, off <22%), water-filling into mandate.
- **Rebalancer**: sells before buys; units rounded down; fees reserved.
- **Compliance gate**: simulates each order at its fill price. A buy must leave the account breach-free; a sell must not go short or add a breach. Cash due to today's withdrawal is reserved.
- **Ledger**: append-only and atomic; `replay()` must equal live state.

Money is `Decimal` (paise, banker's rounding); floats only in simulation and volatility. Runtime is standard library only.

## 5. Invariants, Concurrency & Edge Conditions

Guaranteed and tested: zero breach-days after trading; no negative cash or short positions; no excluded buys; `replay() == state` for every account. No lookahead: doubling all prices after day 100 leaves earlier trades identical.

`make adversary`: an opposing agent injects eight kinds of rule-breaking orders into every day's trades, while markets gap 25% and clients withdraw twice their balance. An independent auditor, sharing no code with the gate, rebuilds every ledger and re-checks every limit: 0 violations. With the gate removed it reports 5,267. Also tested: fee-driven breaches, near-zero volatility, malformed inputs.

85 tests, including Hypothesis properties. Hand mutations confirmed they fail when the gate, sell ordering, margin, hysteresis or return maths break.

## 6. Empirical Benchmarks & Performance Metrics

Environment: Docker `python:3.12.8-slim`, Apple M5, one process. Simulated markets (seeds 8–27), 50 accounts, 504 days, fees 1–25 bps.

| 20 paths, 505,000 account-days | active | buy-and-hold |
|---|---|---|
| annual return | 11.3% | 10.4% |
| Sharpe vs liquid fund | 0.34 | 0.17 |
| max drawdown | 11.7% | 14.9% |
| turnover per year | 70% | 1.7% |
| breach-days after trading | **0** | 60,629 |

Active beats buy-and-hold on Sharpe in 14/20 paths and drawdown in 15/20 (time-weighted returns).

Deciding on yesterday's prices and filling 10 bps worse (`--lag 1 --slippage-bps 10`): Sharpe 0.32, still 14/20 paths. Stale decisions leave 1,495 one-day breaches in 505,000 account-days.

Latency per account-day: p50 19 µs, p99 73 µs. About 46,000 account-days/s, flat from 50 to 500 accounts. Cold `make run` from a fresh clone: 68 s.

## 7. Trade-Off Analysis & Scalability Limits

- Risk-off raises turnover from 19% to 70% for smaller drawdowns. Hysteresis cut it by 20% at equal Sharpe.
- The ledger is in memory: replayable, but not durable.

At 10x (500 accounts) a run takes 5.3 s on one core; the bottleneck is single-process Decimal maths. Fixes: shard accounts across workers, broadcast the daily signal, persist the ledger append-only (Postgres or Kafka, keyed by account), and run the gate as a mandatory service.

## 8. AI Assistance Audit Log

I designed the architecture and constraints (Decimal money, independent compliance gate, no lookahead) and reviewed every change; Claude Code (Claude Opus 5.5) assisted with implementation and wrote the tests.

Flaws caught:
1. **Pending withdrawal**: the AI's gate ignored cash promised to that day's withdrawal. The adversary bought with it; the account ended with no cash. The gate now reserves it.
2. **Overflow**: the inverse-vol tilt guarded only `vol <= 0`. Hypothesis produced vol = 5e-324; `1/vol` became infinite and Decimal raised. Fixed with a floor.
3. **Fee breach**: the AI assumed a buy can only breach the bought asset's cap. With CORP at exactly 30%, buying GSEC pays a ₹0.50 fee, NAV falls, and CORP becomes 30.00015%. The gate rejected it; the AI's test expected approval. Test fixed; hence the 1% cap margin.
