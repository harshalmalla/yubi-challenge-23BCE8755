from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from portfolio.clients import generate
from portfolio.market import ASSET_BY_SYMBOL
from portfolio.models import AssetClass


def max_investable(mandate) -> Decimal:
    """Largest total weight the mandate allows outside cash, filling greedily."""
    left_equity = mandate.max_equity
    total = Decimal(0)
    for sym, asset in ASSET_BY_SYMBOL.items():
        if sym in mandate.excluded:
            continue
        w = mandate.max_weight
        if asset.asset_class == AssetClass.EQUITY:
            w = min(w, left_equity)
            left_equity -= w
        total += w
    return total


def test_deterministic():
    assert generate(5, 50, 504) == generate(5, 50, 504)


def test_fifty_unique_ids():
    ids = [c.id for c in generate(5, 50, 504)]
    assert len(set(ids)) == 50


@settings(max_examples=50)
@given(seed=st.integers(0, 10_000))
def test_every_mandate_can_be_fully_invested(seed):
    # if this fails, no strategy could stay compliant, so the gate would reject everything
    for c in generate(seed, 50, 504):
        assert max_investable(c.mandate) >= 1 - c.mandate.min_cash, c


@settings(max_examples=50)
@given(seed=st.integers(0, 10_000))
def test_flows_inside_horizon_and_capital_positive(seed):
    for c in generate(seed, 50, 504):
        assert c.initial_cash > 0
        assert all(1 <= d <= 504 for d in c.flows)
