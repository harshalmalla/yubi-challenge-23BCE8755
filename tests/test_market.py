import math
import statistics

from portfolio.market import PARAMS, simulate


def log_returns(path, symbol):
    px = [float(day[symbol]) for day in path.prices]
    return [math.log(b / a) for a, b in zip(px, px[1:], strict=False)]


def test_same_seed_same_path():
    assert simulate(3, 300) == simulate(3, 300)


def test_different_seed_different_path():
    assert simulate(3, 300).prices[-1] != simulate(4, 300).prices[-1]


def test_shape_and_positive_prices():
    path = simulate(1, 504)
    assert len(path.prices) == 505
    assert all(p > 0 for day in path.prices for p in day.values())
    assert set(path.prices[0]) == set(PARAMS)


def test_equities_move_together_bonds_are_calmer():
    path = simulate(11, 5000)
    lcap, mcap, gsec = (log_returns(path, s) for s in ("LCAP", "MCAP", "GSEC"))
    assert statistics.correlation(lcap, mcap) > 0.6
    assert statistics.stdev(gsec) < statistics.stdev(lcap) / 2


def test_long_run_risk_premium_ordering():
    def avg(symbol):
        return statistics.mean(math.log(float(simulate(s, 504).prices[-1][symbol]) / 100) / 2 for s in range(100))

    lcap, gsec, liq = avg("LCAP"), avg("GSEC"), avg("LIQ")
    assert lcap > gsec > liq - 0.01
    assert 0.06 < lcap < 0.14


def test_stress_regime_happens_and_hurts_equity():
    path = simulate(11, 5000)
    rets = log_returns(path, "LCAP")
    calm = [r for r, s in zip(rets, path.stressed[1:], strict=False) if not s]
    stress = [r for r, s in zip(rets, path.stressed[1:], strict=False) if s]
    assert stress, "no stress days in 20 years of simulation"
    assert statistics.mean(stress) < statistics.mean(calm)
    assert statistics.stdev(stress) > statistics.stdev(calm)
