"""The independent auditor, the adversary harness, and the gate gaps they found."""
from dataclasses import replace
from decimal import Decimal

from portfolio import adversary, engine, rebalancer
from portfolio.audit import audit
from portfolio.clients import generate
from portfolio.compliance import check
from portfolio.ledger import Order, Side
from portfolio.market import ASSET_BY_SYMBOL, simulate
from portfolio.models import Mandate

D = Decimal


def run_and_audit(lag=0, bps=0):
    clients, path = generate(3, 10, 150), simulate(3, 150)
    res = engine.run(clients, path, lag=lag, slippage_bps=bps)
    txns = {k: list(v.txns) for k, v in res.ledgers.items()}
    return clients, path, res, txns


def test_auditor_agrees_with_the_engine():
    for lag, bps in ((0, 0), (1, 10)):
        clients, path, res, txns = run_and_audit(lag, bps)
        found = audit(clients, path.prices, txns, bps)
        assert found.violations == []
        assert found.breach_days == res.breach_days
        assert found.max_streak == res.max_breach_streak
        assert found.nav == res.nav


def test_auditor_catches_forged_transactions():
    clients, path, _, txns = run_and_audit()
    c = clients[0]
    buy = next(i for i, t in enumerate(txns[c.id]) if t.kind == "buy")
    t = txns[c.id][buy]
    forgeries = {
        "off the market price": replace(t, price=t.price * D("1.01")),
        "expected": replace(t, fee=t.fee + D("0.01")),
        "excluded": replace(t, symbol=sorted(c.mandate.excluded)[0]) if c.mandate.excluded else None,
        "short position": replace(t, kind="sell", units=t.units * 1000, cash_delta=-t.cash_delta),
    }
    for expect, forged in forgeries.items():
        if forged is None:
            continue
        found = audit(clients, path.prices, {**txns, c.id: txns[c.id][:buy] + [forged] + txns[c.id][buy + 1:]})
        assert any(expect in v for v in found.violations), (expect, found.violations[:3])


def test_adversary_cannot_break_the_gate():
    for lag, bps in ((0, 0), (1, 25)):
        res, found, tried, blocked = adversary.attack_run(5, 8, 120, lag, bps)
        assert found.violations == []
        assert found.breach_days == res.breach_days and found.nav == res.nav
        assert max(found.max_streak.values()) <= lag
        assert blocked["excluded buy"] == tried["excluded buy"] > 0
        assert blocked["oversize buy"] == tried["oversize buy"] > 0
        assert blocked["unsuitable buy"] == tried["unsuitable buy"] > 0


def test_without_the_gate_the_auditor_sees_the_damage():
    _, found, *_ = adversary.attack_run(5, 8, 120, gate=adversary.integrity_only_gate)
    assert any("excluded" in v for v in found.violations)
    assert sum(found.breach_days.values()) > 0


ROOMY = Mandate("balanced", D("0.30"), D("0.60"), D("0.03"), frozenset())
FLAT = {s: D("100") for s in ASSET_BY_SYMBOL}


def test_gate_will_not_spend_cash_promised_to_a_withdrawal():
    # found by the adversary: after selling everything to pay a withdrawal,
    # a buy looked affordable because the gate did not know the cash was spoken for
    order = Order("A", "LIQ", Side.BUY, D("100"))
    assert check(ROOMY, D("100000.00"), {}, FLAT, order).approved
    assert check(ROOMY, D("100000.00"), {}, FLAT, order, reserved=D("95000")).reason.startswith("insufficient_cash")


def test_a_sliver_over_a_cap_is_sold_on_a_breach_day():
    # found by the adversary: a tiny account 30.2% in GSEC, over by less than MIN_TRADE
    holdings, cash = {"GSEC": D("30.2"), "CORP": D("20")}, D("4980.00")
    target = {"GSEC": D("0.29"), "CORP": D("0.20")}
    assert rebalancer.plan("A", cash, holdings, FLAT, target) == []
    sells = rebalancer.plan("A", cash, holdings, FLAT, target, min_trade=D(0))
    assert any(o.symbol == "GSEC" and o.side is Side.SELL for o in sells)


def test_equity_is_sold_first_when_a_withdrawal_leaves_equity_at_its_cap():
    # found on held-out seed 1004: C005 withdrew 31% of its value on day 67,
    # leaving equity at 59.99% of what remained. Sells went out alphabetically,
    # so the GSEC and HY sells came first; each one's fee tipped equity over 60%
    # and the gate refused them, and the withdrawal fell 914,513.70 short.
    path, clients = simulate(1004, 504), generate(1004, 50, 504)
    c005 = [c for c in clients if c.id == "C005"]
    res = engine.run(c005, path)
    assert res.failed_withdrawals == []
    assert res.breach_days["C005"] == 0
    assert not [r for r in res.rejections if r.day == 67]


def test_sells_put_equity_first():
    holdings = {"CORP": D("40"), "GSEC": D("40"), "LCAP": D("40")}
    target = {"CORP": D("0.1"), "GSEC": D("0.1"), "LCAP": D("0.1")}
    orders = rebalancer.plan("A", D("0"), holdings, FLAT, target)
    assert [o.symbol for o in orders] == ["LCAP", "CORP", "GSEC"]


def test_auditor_catches_an_unsuitable_buy():
    clients, path, _, txns = run_and_audit()
    c = next(c for c in clients if c.mandate.profile == "conservative")
    i = next(i for i, t in enumerate(txns[c.id]) if t.kind == "buy" and t.symbol == "LCAP")
    forged = replace(txns[c.id][i], symbol="SCAP", price=path.prices[txns[c.id][i].day]["SCAP"])
    found = audit(clients, path.prices, {**txns, c.id: txns[c.id][:i] + [forged] + txns[c.id][i + 1:]})
    assert any("unsuitable buy" in v for v in found.violations)
