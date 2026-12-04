"""Reads prices and clients from files. Everything is checked here, at the
boundary, so the rest of the system can trust its inputs."""
import csv
import json
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .clients import PROFILES
from .market import ASSET_BY_SYMBOL, PRICE_STEP, MarketPath
from .models import Client, Mandate, money

CLIENT_KEYS = {"id", "profile", "initial_cash", "excluded", "flows", "max_weight", "max_equity", "min_cash"}


def load_prices(path: Path) -> MarketPath:
    """CSV with header day,<one column per symbol>; row i is day i, from 0."""
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    if len(rows) < 2:
        raise ValueError(f"{path}: need at least two days of prices")
    want = {"day", *ASSET_BY_SYMBOL}
    if set(rows[0]) != want:
        raise ValueError(f"{path}: columns must be {sorted(want)}, got {sorted(rows[0])}")
    prices = []
    for i, row in enumerate(rows):
        where = f"{path} line {i + 2}"
        if row["day"].strip() != str(i):
            raise ValueError(f"{where}: expected day {i}, got {row['day']!r}")
        day = {s: _decimal(row[s], f"{where} {s}").quantize(PRICE_STEP) for s in ASSET_BY_SYMBOL}
        if any(p <= 0 for p in day.values()):
            raise ValueError(f"{where}: prices must be positive")
        prices.append(day)
    return MarketPath(prices, [False] * len(prices))


def load_clients(path: Path, days: int) -> list[Client]:
    """JSON list of clients. Mandate limits default to the profile's."""
    with open(path) as f:
        raw = json.load(f, parse_float=Decimal)
    if not isinstance(raw, list) or not raw:
        raise ValueError(f"{path}: expected a non-empty list of clients")
    clients, seen = [], set()
    for i, c in enumerate(raw):
        where = f"{path} client {i}"
        if not isinstance(c, dict):
            raise ValueError(f"{where}: expected an object")
        if unknown := set(c) - CLIENT_KEYS:
            raise ValueError(f"{where}: unknown fields {sorted(unknown)}")
        cid = c.get("id")
        if not isinstance(cid, str) or not cid or cid in seen:
            raise ValueError(f"{where}: id must be a unique non-empty string")
        seen.add(cid)
        if c.get("profile") not in PROFILES:
            raise ValueError(f"{where}: profile must be one of {sorted(PROFILES)}")
        max_w, max_eq, min_cash, always_excluded = PROFILES[c["profile"]]

        excluded = set(c.get("excluded", []))
        if bad := excluded - set(ASSET_BY_SYMBOL):
            raise ValueError(f"{where}: unknown symbols in excluded: {sorted(bad)}")
        mandate = Mandate(
            c["profile"],
            _fraction(c.get("max_weight", max_w), f"{where} max_weight"),
            _fraction(c.get("max_equity", max_eq), f"{where} max_equity"),
            _fraction(c.get("min_cash", min_cash), f"{where} min_cash", allow_zero=True),
            frozenset(excluded | always_excluded),
        )

        cash = money(_decimal(c.get("initial_cash"), f"{where} initial_cash"))
        if cash <= 0:
            raise ValueError(f"{where}: initial_cash must be positive")
        flows = {}
        for day, amount in c.get("flows", {}).items():
            if not day.isdigit() or not 1 <= int(day) <= days:
                raise ValueError(f"{where}: flow day {day!r} must be between 1 and {days}")
            flows[int(day)] = money(_decimal(amount, f"{where} flow on day {day}"))
            if flows[int(day)] == 0:
                raise ValueError(f"{where}: flow on day {day} is zero")
        clients.append(Client(cid, mandate, cash, flows))
    return clients


def _decimal(x, where: str) -> Decimal:
    if isinstance(x, bool) or not isinstance(x, (str, int, Decimal)):
        raise ValueError(f"{where}: expected a number, got {x!r}")
    try:
        d = Decimal(str(x).strip())
    except InvalidOperation:
        raise ValueError(f"{where}: not a number: {x!r}") from None
    if not d.is_finite():
        raise ValueError(f"{where}: not a finite number: {x!r}")
    return d


def _fraction(x, where: str, allow_zero: bool = False) -> Decimal:
    d = _decimal(x, where)
    if not (0 <= d <= 1) or (d == 0 and not allow_zero):
        raise ValueError(f"{where}: must be a fraction between 0 and 1, got {d}")
    return d
