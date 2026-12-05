from decimal import Decimal

from hypothesis import assume, given, settings
from hypothesis import strategies as st

from portfolio.clients import generate
from portfolio.compliance import OK, breaches, check
from portfolio.ledger import Ledger, Order, Side, trade_cash
from portfolio.market import ASSET_BY_SYMBOL
from portfolio.models import MAX_RISK, AssetClass, Mandate, units

D = Decimal
SYMBOLS = sorted(ASSET_BY_SYMBOL)
MANDATES = sorted({c.mandate for s in range(20) for c in generate(s, 50, 504)}, key=repr)

prices_st = st.fixed_dictionaries(
    {s: st.decimals(min_value=D("1"), max_value=D("1000"), places=4) for s in SYMBOLS}
)
holdings_st = st.dictionaries(
    st.sampled_from(SYMBOLS), st.decimals(min_value=D("0.0001"), max_value=D("5000"), places=4), max_size=8
)
cash_st = st.decimals(min_value=D("0"), max_value=D("5000000"), places=2)
order_st = st.builds(
    lambda s, side, q: Order("A", s, side, q),
    st.sampled_from(SYMBOLS),
    st.sampled_from(list(Side)),
    st.decimals(min_value=D("0.0001"), max_value=D("5000"), places=4),
)


def apply(cash, holdings, order, prices):
    delta, _ = trade_cash(order.side, order.units, prices[order.symbol], ASSET_BY_SYMBOL[order.symbol].cost_bps)
    after = dict(holdings)
    sign = 1 if order.side is Side.BUY else -1
    after[order.symbol] = after.get(order.symbol, D(0)) + sign * order.units
    return cash + delta, after


@settings(max_examples=3000)
@given(st.sampled_from(MANDATES), cash_st, holdings_st, prices_st, order_st)
def test_approved_orders_never_cause_a_breach(mandate, cash, holdings, prices, order):
    decision = check(mandate, cash, holdings, prices, order)
    if not decision.approved:
        assert decision.reason != OK
        return
    cash2, after = apply(cash, holdings, order, prices)
    assert cash2 >= 0
    assert all(q >= 0 for q in after.values())
    if order.side is Side.BUY:
        assert breaches(mandate, cash2, after, prices) == []
        assert order.symbol not in mandate.excluded


@settings(max_examples=1000)
@given(st.sampled_from(MANDATES), cash_st, holdings_st, prices_st, order_st)
def test_approved_orders_are_accepted_by_the_ledger(mandate, cash, holdings, prices, order):
    # gate and ledger must agree: anything the gate approves, the ledger can post
    if not check(mandate, cash, holdings, prices, order).approved:
        return
    led = Ledger("A", D("0.01"))
    led.cash, led.holdings = cash, dict(holdings)
    led.fill(1, order, prices[order.symbol], ASSET_BY_SYMBOL[order.symbol].cost_bps)


@settings(max_examples=1000)
@given(
    st.sampled_from(MANDATES),
    st.sampled_from(SYMBOLS),
    st.floats(min_value=0.001, max_value=1.0),
    prices_st,
)
def test_reasonable_buys_from_cash_are_approved(mandate, sym, frac, prices):
    # a gate that rejects everything also has zero breaches; this proves it doesn't
    assume(sym not in mandate.excluded)
    assume(ASSET_BY_SYMBOL[sym].risk <= MAX_RISK[mandate.profile])
    limit = min(mandate.max_weight, 1 - mandate.min_cash)
    if ASSET_BY_SYMBOL[sym].asset_class is AssetClass.EQUITY:
        limit = min(limit, mandate.max_equity)
    cash = D("1000000.00")
    target = (limit - D("0.01")) * D(str(frac))  # 1% headroom covers fees and rounding
    qty = units(cash * target / prices[sym])
    assume(qty > 0)
    decision = check(mandate, cash, {}, prices, Order("A", sym, Side.BUY, qty))
    assert decision.approved, decision.reason


@given(st.sampled_from(MANDATES), cash_st, holdings_st, prices_st)
def test_selling_what_you_hold_is_always_allowed(mandate, cash, holdings, prices):
    # even excluded or over-limit positions must be sellable, or a passive breach could never be cured
    for sym, qty in holdings.items():
        assert check(mandate, cash, holdings, prices, Order("A", sym, Side.SELL, qty)).approved


@given(st.sampled_from(MANDATES), cash_st, holdings_st, prices_st, st.sampled_from(SYMBOLS))
def test_short_selling_always_rejected(mandate, cash, holdings, prices, sym):
    qty = holdings.get(sym, D(0)) + D("0.0001")
    decision = check(mandate, cash, holdings, prices, Order("A", sym, Side.SELL, qty))
    assert not decision.approved and decision.reason.startswith("short_sell")


BALANCED = Mandate("balanced", D("0.30"), D("0.60"), D("0.03"), frozenset({"HY"}))
FLAT = {s: D("100") for s in SYMBOLS}


def test_reasons_are_readable():
    cash = D("100000.00")
    assert check(BALANCED, cash, {}, FLAT, Order("A", "HY", Side.BUY, D("1"))).reason == "excluded HY"
    r = check(BALANCED, cash, {}, FLAT, Order("A", "LCAP", Side.BUY, D("400"))).reason
    assert r.startswith("max_weight LCAP 40.") and r.endswith("> 30.00%")
    r = check(BALANCED, cash, {}, FLAT, Order("A", "ZZZ", Side.BUY, D("1"))).reason
    assert r == "unknown_symbol ZZZ"


def test_equity_cap_counts_all_equity_together():
    holdings = {"LCAP": D("280"), "MCAP": D("270")}  # 55% equity at NAV 100k, each under 30%
    cash = D("45000.00")
    r = check(BALANCED, cash, holdings, FLAT, Order("A", "SCAP", Side.BUY, D("100"))).reason
    assert r.startswith("max_equity")


def test_buy_that_eats_cash_buffer_rejected():
    holdings = {"GSEC": D("250"), "CORP": D("250"), "LCAP": D("250")}
    cash = D("25000.00")  # 25% cash, buffer is 3%
    r = check(BALANCED, cash, holdings, FLAT, Order("A", "GOLD", Side.BUY, D("230"))).reason
    assert r.startswith("min_cash")


def test_fee_can_push_another_position_over_its_cap():
    # CORP sits at exactly 30%; any buy pays a fee, NAV drops a little, CORP goes over
    holdings = {"CORP": D("300")}
    cash = D("70000.00")
    r = check(BALANCED, cash, holdings, FLAT, Order("A", "GSEC", Side.BUY, D("10"))).reason
    assert r.startswith("max_weight CORP")


def test_empty_account_has_no_breaches():
    assert breaches(BALANCED, D("0"), {}, FLAT) == []


def test_sell_fee_cannot_push_another_position_over_its_cap():
    # CORP at exactly 30%; selling GSEC pays a fee, NAV drops, CORP would go over
    holdings = {"CORP": D("300"), "GSEC": D("10")}
    cash = D("69000.00")
    r = check(BALANCED, cash, holdings, FLAT, Order("A", "GSEC", Side.SELL, D("10"))).reason
    assert r.startswith("max_weight CORP")


def test_breached_account_can_still_sell():
    # CORP already over its cap: a sell that leaves that same breach is approved
    holdings = {"CORP": D("310"), "GSEC": D("10")}
    cash = D("68000.00")
    assert check(BALANCED, cash, holdings, FLAT, Order("A", "GSEC", Side.SELL, D("10"))).approved
    assert check(BALANCED, cash, holdings, FLAT, Order("A", "CORP", Side.SELL, D("20"))).approved


def test_buy_pays_the_fill_price_not_the_quote():
    # 10% above the quote, 950 units no longer fit in 100,000 of cash
    order = Order("A", "GSEC", Side.BUY, D("950"))
    roomy = Mandate("balanced", D("1"), D("1"), D("0"), frozenset())
    assert check(roomy, D("100000.00"), {}, FLAT, order).approved
    r = check(roomy, D("100000.00"), {}, FLAT, order, FLAT["GSEC"] * D("1.1")).reason
    assert r.startswith("insufficient_cash")
