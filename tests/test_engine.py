"""System-level invariants over whole simulations, including hostile input."""
from dataclasses import replace
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from portfolio import engine, rebalancer
from portfolio.clients import generate
from portfolio.ledger import Order, Side
from portfolio.market import MarketPath, simulate

D = Decimal


def check_invariants(res, clients):
    for c in clients:
        led = res.ledgers[c.id]
        assert res.breach_days[c.id] == 0, c.id
        assert led.replay() == (led.cash, led.holdings)
        assert led.cash >= 0 and all(q > 0 for q in led.holdings.values())
        bought = {t.symbol for t in led.txns if t.kind == "buy"}
        assert not bought & c.mandate.excluded
    assert res.failed_withdrawals == []


@settings(max_examples=8, deadline=None)
@given(st.integers(0, 100_000))
def test_any_market_any_clients_zero_breaches(seed):
    clients = generate(seed, 12, 250)
    res = engine.run(clients, simulate(seed, 250))
    check_invariants(res, clients)
    assert res.approved_orders > 0


def test_full_size_run_default_seed():
    clients = generate(7, 50, 504)
    res = engine.run(clients, simulate(7, 504))
    check_invariants(res, clients)
    assert len(res.nav["C001"]) == 505


def test_no_lookahead():
    # changing prices after day 100 must not change anything done up to day 100
    path = simulate(3, 200)
    future = [{s: p * 2 for s, p in day.items()} for day in path.prices[101:]]
    altered = MarketPath(path.prices[:101] + future, path.stressed)
    clients = generate(3, 10, 200)
    a, b = engine.run(clients, path), engine.run(clients, altered)
    early = lambda r, cid: [t for t in r.ledgers[cid].txns if t.day <= 100]
    for c in clients:
        assert early(a, c.id) == early(b, c.id)


def test_withdraw_everything():
    c = generate(1, 1, 50)[0]
    c = replace(c, flows={30: -(c.initial_cash * 3)})  # asks for far more than it has
    res = engine.run([c], simulate(1, 50))
    assert res.nav[c.id][-1] == 0
    assert len(res.failed_withdrawals) == 1  # the shortfall is reported, not hidden


def test_hostile_orders_are_all_blocked(monkeypatch):
    # a broken or malicious rebalancer: every plan also carries bad orders
    honest = rebalancer.plan

    def hostile(account, cash, holdings, prices, target, withdrawal=Decimal(0), min_trade=rebalancer.MIN_TRADE):
        bad = [
            Order(account, "SCAP", Side.BUY, D("100000")),  # far over any cap
            Order(account, "HY", Side.BUY, D("1")),  # excluded for many clients
            Order(account, "GOLD", Side.SELL, holdings.get("GOLD", D(0)) + 1),  # short
            Order(account, "XYZ", Side.BUY, D("1")),  # not a real asset
        ]
        return bad + honest(account, cash, holdings, prices, target, withdrawal, min_trade)

    monkeypatch.setattr(rebalancer, "plan", hostile)
    clients = generate(5, 20, 120)
    res = engine.run(clients, simulate(5, 120))
    check_invariants(res, clients)
    reasons = {r.reason.split()[0] for r in res.rejections}
    assert {"max_weight", "short_sell", "unknown_symbol"} <= reasons
    assert len(res.rejections) >= 3 * 20  # at least 3 per rebalance, 20 accounts, day 0 alone


def test_buy_and_hold_only_trades_on_day_0_and_to_pay_withdrawals():
    clients = generate(4, 15, 300)
    assert any(f < 0 for c in clients for f in c.flows.values())
    res = engine.run(clients, simulate(4, 300), active=False)
    assert res.failed_withdrawals == []
    for c in clients:
        out_days = {d for d, f in c.flows.items() if f < 0}
        trade_days = {t.day for t in res.ledgers[c.id].txns if t.kind in ("buy", "sell")}
        assert trade_days <= {0} | out_days
        assert out_days <= trade_days


def test_next_day_execution_with_slippage():
    # decide on yesterday's prices, trade at today's plus 10 bps
    clients = generate(7, 20, 300)
    path = simulate(7, 300)
    res = engine.run(clients, path, lag=1, slippage_bps=10)
    for c in clients:
        led = res.ledgers[c.id]
        assert led.replay() == (led.cash, led.holdings)
        assert led.cash >= 0 and all(q > 0 for q in led.holdings.values())
        assert not {t.symbol for t in led.txns if t.kind == "buy"} & c.mandate.excluded
        for t in led.txns:
            if t.kind in ("buy", "sell"):
                mid = path.prices[t.day][t.symbol]
                assert t.price == mid * (D("1.001") if t.kind == "buy" else D("0.999"))
        # stale decisions can leave a market breach overnight, never longer here
        assert res.max_breach_streak[c.id] <= 1
