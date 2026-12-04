from decimal import Decimal

from portfolio import report
from portfolio.ledger import Txn

D = Decimal


def flow(day, amount):
    kind = "deposit" if D(amount) > 0 else "withdraw"
    return Txn(day, kind, None, D(0), D(0), D(amount), D(0))


def test_cash_flows_are_not_counted_as_returns():
    # 100 grows 10%, then 50 is added, then 30 is taken out, value flat otherwise
    txns = [flow(0, "100"), flow(2, "50"), flow(3, "-30")]
    nav = [D("100"), D("110"), D("160"), D("130")]
    rets = [r for _, r in report.daily_returns(txns, nav)]
    assert [round(r, 12) for r in rets] == [0.0, 0.1, 0.0, 0.0]


def test_a_day_starting_from_zero_is_skipped():
    txns = [flow(0, "100"), flow(2, "50")]
    nav = [D("100"), D("0"), D("50")]  # everything withdrawn, then fresh money
    assert [d for d, _ in report.daily_returns(txns, nav)] == [0, 1]


def test_max_drawdown_is_peak_to_trough():
    assert abs(report._max_drawdown([0.1, -0.5, 0.2]) - 0.5) < 1e-12
    assert report._max_drawdown([0.01, 0.02]) == 0.0
