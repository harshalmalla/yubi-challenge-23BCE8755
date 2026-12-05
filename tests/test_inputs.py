import json
from decimal import Decimal

import pytest

from portfolio.compliance import check
from portfolio.inputs import load_clients, load_prices
from portfolio.ledger import Order, Side
from portfolio.market import ASSET_BY_SYMBOL

SYMS = list(ASSET_BY_SYMBOL)
GOOD = {"id": "A", "profile": "balanced", "initial_cash": "1000000.00"}


def write_prices(tmp_path, rows, header=None):
    p = tmp_path / "prices.csv"
    lines = [",".join(header or ["day", *SYMS])] + [",".join(map(str, r)) for r in rows]
    p.write_text("\n".join(lines) + "\n")
    return p


def write_clients(tmp_path, clients):
    p = tmp_path / "clients.json"
    p.write_text(json.dumps(clients))
    return p


def test_prices_load(tmp_path):
    path = load_prices(write_prices(tmp_path, [[0, *[100] * 8], [1, *[101.5] * 8]]))
    assert path.prices[1]["GOLD"] == Decimal("101.5000")


@pytest.mark.parametrize(
    "rows, header, message",
    [
        ([[0, *[100] * 8]], None, "two days"),
        ([[0, *[100] * 7], [1, *[100] * 7]], ["day", *SYMS[:-1]], "columns"),
        ([[0, *[100] * 8], [2, *[100] * 8]], None, "expected day 1"),
        ([[0, *[100] * 8], [1, *[0] * 8]], None, "positive"),
        ([[0, *[100] * 8], [1, "abc", *[100] * 7]], None, "not a number"),
        ([[0, *[100] * 8], [1, "nan", *[100] * 7]], None, "finite"),
    ],
)
def test_bad_prices_are_rejected(tmp_path, rows, header, message):
    with pytest.raises(ValueError, match=message):
        load_prices(write_prices(tmp_path, rows, header))


def test_clients_load_with_profile_defaults_and_overrides(tmp_path):
    c = load_clients(write_clients(tmp_path, [GOOD | {"max_weight": "0.25", "flows": {"5": "-1000"}}]), days=10)[0]
    assert c.mandate.max_weight == Decimal("0.25")
    assert c.mandate.max_equity == Decimal("0.60")  # balanced default
    assert c.flows == {5: Decimal("-1000.00")}


def test_a_conservative_client_cannot_buy_high_risk_funds(tmp_path):
    # the mandate may leave HY and SCAP allowed; suitability still refuses them
    c = load_clients(write_clients(tmp_path, [GOOD | {"profile": "conservative", "excluded": ["GOLD"]}]), days=10)[0]
    assert c.mandate.excluded == {"GOLD"}
    prices = {s: Decimal("100") for s in ASSET_BY_SYMBOL}
    for s in ("HY", "SCAP"):
        d = check(c.mandate, Decimal("100000"), {}, prices, Order(c.id, s, Side.BUY, Decimal("1")))
        assert d.reason.startswith("unsuitable"), d.reason
    assert check(c.mandate, Decimal("100000"), {}, prices, Order(c.id, "LCAP", Side.BUY, Decimal("1"))).approved


@pytest.mark.parametrize(
    "change, message",
    [
        ({"profile": "yolo"}, "profile"),
        ({"initial_cash": "-5"}, "positive"),
        ({"initial_cash": True}, "expected a number"),
        ({"excluded": ["BTC"]}, "unknown symbols"),
        ({"flows": {"11": "100"}}, "between 1 and 10"),
        ({"flows": {"0": "100"}}, "between 1 and 10"),
        ({"flows": {"3": "0"}}, "zero"),
        ({"max_weight": "1.5"}, "fraction"),
        ({"max_equity": "0"}, "fraction"),
        ({"leverage": 3}, "unknown fields"),
    ],
)
def test_bad_clients_are_rejected(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        load_clients(write_clients(tmp_path, [GOOD | change]), days=10)


def test_duplicate_ids_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="unique"):
        load_clients(write_clients(tmp_path, [GOOD, GOOD]), days=10)
