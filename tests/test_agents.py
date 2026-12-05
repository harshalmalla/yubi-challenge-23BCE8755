from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from portfolio import compliance, rebalancer, strategy
from portfolio.clients import generate
from portfolio.ledger import Ledger, Side
from portfolio.market import ASSET_BY_SYMBOL, simulate
from portfolio.models import AssetClass

D = Decimal
MANDATES = sorted({c.mandate for s in range(20) for c in generate(s, 50, 504)}, key=repr)
FLAT = {s: D("100") for s in ASSET_BY_SYMBOL}


VOLS = st.one_of(
    st.none(),
    st.fixed_dictionaries({s: st.floats(0.0, 2.0) for s in ASSET_BY_SYMBOL}),
)


@settings(max_examples=300)
@given(st.sampled_from(MANDATES), st.booleans(), VOLS)
def test_targets_respect_mandate_with_margin(mandate, risk_off, vols):
    t = strategy.targets(mandate, risk_off, vols)
    assert not set(t) & mandate.excluded
    assert all(w <= mandate.max_weight - strategy.MARGIN for w in t.values())
    equity = sum(w for s, w in t.items() if ASSET_BY_SYMBOL[s].asset_class is AssetClass.EQUITY)
    assert equity <= mandate.max_equity - strategy.MARGIN
    investable = 1 - mandate.min_cash - strategy.CASH_BUFFER
    # fully invested (within rounding) - leaving money idle is not a free way to stay compliant
    assert investable - D("0.0001") <= sum(t.values()) <= investable


def test_tilt_keeps_class_totals_and_favours_the_calmer_fund():
    raw = strategy.BASE["aggressive"]
    vols = {s: 0.2 for s in ASSET_BY_SYMBOL} | {"SCAP": 0.4}
    t = strategy.tilt(raw, vols)
    by_class = lambda w, c: sum(v for s, v in w.items() if ASSET_BY_SYMBOL[s].asset_class is c)
    for c in AssetClass:
        assert abs(by_class(t, c) - by_class(raw, c)) < D("1e-12")
    assert t["SCAP"] < raw["SCAP"] and t["MCAP"] > raw["MCAP"]
    # equity 0.75; SCAP policy share 0.20/0.75, inverse-vol share 0.2; half each
    assert abs(t["SCAP"] - D("0.75") * (D("0.5") * D("0.20") / D("0.75") + D("0.5") * D("0.2"))) < D("1e-12")
    assert t["GSEC"] == raw["GSEC"]  # only fund in its class: untouched


def test_tilt_ignores_a_class_that_barely_moved():
    # found by Hypothesis: a vol of 5e-324 made 1/vol infinite
    raw = strategy.BASE["balanced"]
    vols = {s: 0.2 for s in ASSET_BY_SYMBOL} | {"SCAP": 5e-324}
    t = strategy.tilt(raw, vols)
    assert all(t[s] == raw[s] for s in ("LCAP", "MCAP", "SCAP"))


def test_risk_off_cuts_equity():
    m = next(m for m in MANDATES if m.profile == "aggressive")
    eq = lambda t: sum(w for s, w in t.items() if ASSET_BY_SYMBOL[s].asset_class is AssetClass.EQUITY)
    assert eq(strategy.targets(m, True)) < eq(strategy.targets(m, False))


def test_risk_off_signal_needs_enough_history():
    path = simulate(1, 10)
    assert strategy.is_risk_off(path.prices, False) is False


def test_risk_off_signal_fires_in_a_crash():
    calm = [{"LCAP": D("100")}] * 5
    swings = [{"LCAP": D("100") * (D("1.04") if i % 2 else D("0.96"))} for i in range(25)]
    assert strategy.is_risk_off(calm + swings, False)
    assert not strategy.is_risk_off(calm * 6, False)


def test_risk_off_has_hysteresis():
    # ~25% annualised vol: between the exit and entry thresholds
    px = [D("101.6") if i % 2 else D("100") for i in range(30)]
    middling = [{"LCAP": p} for p in px]
    vol = strategy.trailing_vols(middling, strategy.VOL_WINDOW)["LCAP"]
    assert strategy.RISK_ON_VOL < vol < strategy.RISK_OFF_VOL
    assert not strategy.is_risk_off(middling, was_risk_off=False)  # not high enough to enter
    assert strategy.is_risk_off(middling, was_risk_off=True)  # not low enough to leave


@settings(max_examples=200)
@given(st.sampled_from(MANDATES), st.decimals(min_value=D("100000"), max_value=D("50000000"), places=2))
def test_first_rebalance_from_cash_is_fully_approved(mandate, cash):
    led = Ledger("A", cash)
    target = strategy.targets(mandate, False)
    for order in rebalancer.plan("A", led.cash, led.holdings, FLAT, target):
        d = compliance.check(mandate, led.cash, led.holdings, FLAT, order)
        assert d.approved, d.reason
        led.fill(0, order, FLAT[order.symbol], ASSET_BY_SYMBOL[order.symbol].cost_bps)
    nav = led.value(FLAT)
    for s, w in target.items():
        assert abs(led.holdings.get(s, D(0)) * FLAT[s] / nav - w) < D("0.005")


def test_withdrawal_is_funded_by_sells():
    m = MANDATES[0]
    led = Ledger("A", D("1000000.00"))
    target = strategy.targets(m, False)
    for o in rebalancer.plan("A", led.cash, led.holdings, FLAT, target):
        led.fill(0, o, FLAT[o.symbol], ASSET_BY_SYMBOL[o.symbol].cost_bps)
    out = D("300000.00")
    orders = rebalancer.plan("A", led.cash, led.holdings, FLAT, target, withdrawal=out)
    assert orders and all(o.side is Side.SELL for o in orders)
    for o in orders:
        led.fill(1, o, FLAT[o.symbol], ASSET_BY_SYMBOL[o.symbol].cost_bps)
    led.withdraw(1, out)
    assert compliance.breaches(m, led.cash, led.holdings, FLAT) == []


def test_sells_come_before_buys():
    m = MANDATES[0]
    holdings = {"LIQ": D("9000")}  # all in one fund, way over cap
    orders = rebalancer.plan("A", D("10000.00"), holdings, FLAT, strategy.targets(m, False))
    sides = [o.side for o in orders]
    assert sides == sorted(sides, key=lambda s: s is Side.BUY)


def test_excluded_dust_is_sold_completely():
    m = next(m for m in MANDATES if "HY" in m.excluded)
    orders = rebalancer.plan("A", D("100000.00"), {"HY": D("0.5")}, FLAT, strategy.targets(m, False))
    assert any(o.symbol == "HY" and o.side is Side.SELL and o.units == D("0.5") for o in orders)


def test_no_rebalance_inside_band():
    t = {"GSEC": D("0.50"), "LCAP": D("0.45")}
    w = {"GSEC": D("0.51"), "LCAP": D("0.44")}
    assert not rebalancer.needs_rebalance(w, t, has_flow=False, in_breach=False)
    assert rebalancer.needs_rebalance(w, t, has_flow=True, in_breach=False)
    assert rebalancer.needs_rebalance({"GSEC": D("0.53")}, t, False, False)
