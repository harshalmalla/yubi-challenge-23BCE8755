from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from portfolio.ledger import Ledger, LedgerError, Order, Side

D = Decimal
PRICES = {"GSEC": D("101.2345"), "LCAP": D("250.5000")}


def buy(sym, qty):
    return Order("A", sym, Side.BUY, D(qty))


def sell(sym, qty):
    return Order("A", sym, Side.SELL, D(qty))


def test_buy_moves_cash_and_units():
    led = Ledger("A", D("100000.00"))
    txn = led.fill(1, buy("GSEC", "10.0000"), PRICES["GSEC"], 5)
    # 10 * 101.2345 = 1012.345 -> 1012.34 (half-even rounds to the even digit)
    # fee 1012.34 * 5bps = 0.506 -> 0.51
    assert txn.fee == D("0.51")
    assert led.cash == D("100000.00") - D("1012.34") - D("0.51")
    assert led.holdings == {"GSEC": D("10.0000")}


def test_selling_everything_removes_position():
    led = Ledger("A", D("10000.00"))
    led.fill(1, buy("GSEC", "5"), PRICES["GSEC"], 5)
    led.fill(2, sell("GSEC", "5"), PRICES["GSEC"], 5)
    assert led.holdings == {}


def test_overdraft_rejected_and_state_unchanged():
    led = Ledger("A", D("100.00"))
    with pytest.raises(LedgerError):
        led.fill(1, buy("LCAP", "1"), PRICES["LCAP"], 5)
    assert led.cash == D("100.00") and led.holdings == {} and len(led.txns) == 1


def test_short_sale_rejected_and_state_unchanged():
    led = Ledger("A", D("10000.00"))
    led.fill(1, buy("GSEC", "2"), PRICES["GSEC"], 5)
    before = (led.cash, dict(led.holdings), len(led.txns))
    with pytest.raises(LedgerError):
        led.fill(2, sell("GSEC", "2.0001"), PRICES["GSEC"], 5)
    assert (led.cash, led.holdings, len(led.txns)) == before


@pytest.mark.parametrize("qty", ["0", "-1", "0.00001"])
def test_bad_units_rejected(qty):
    with pytest.raises(LedgerError):
        Ledger("A", D("1000.00")).fill(1, buy("GSEC", qty), PRICES["GSEC"], 5)


def test_withdraw_more_than_cash_rejected():
    led = Ledger("A", D("50.00"))
    with pytest.raises(LedgerError):
        led.withdraw(3, D("50.01"))


steps = st.lists(
    st.tuples(
        st.sampled_from(["deposit", "buy", "sell"]),
        st.sampled_from(sorted(PRICES)),
        st.decimals(min_value=D("0.0001"), max_value=D("500"), places=4),
    ),
    max_size=60,
)


@given(steps)
def test_replay_matches_running_state(ops):
    led = Ledger("A", D("50000.00"))
    for day, (kind, sym, qty) in enumerate(ops, start=1):
        try:
            if kind == "deposit":
                led.deposit(day, qty * 10)
            else:
                led.fill(day, Order("A", sym, Side(kind), qty), PRICES[sym], 10)
        except LedgerError:
            pass  # invalid steps are skipped; the point is state never drifts
    assert led.replay() == (led.cash, led.holdings)
    assert led.cash >= 0 and all(q > 0 for q in led.holdings.values())


@given(
    sym=st.sampled_from(sorted(PRICES)),
    qty=st.decimals(min_value=D("0.0001"), max_value=D("300"), places=4),
    bps=st.integers(0, 50),
)
def test_trading_at_market_only_costs_the_fee(sym, qty, bps):
    # value before and after a buy+sell round trip differ only by fees (and paisa rounding)
    led = Ledger("A", D("100000.00"))
    v0 = led.value(PRICES)
    t1 = led.fill(1, buy(sym, qty), PRICES[sym], bps)
    t2 = led.fill(2, sell(sym, qty), PRICES[sym], bps)
    assert abs(led.value(PRICES) - (v0 - t1.fee - t2.fee)) <= D("0.01")
