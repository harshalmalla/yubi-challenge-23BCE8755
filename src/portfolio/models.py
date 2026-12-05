from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal
from enum import Enum

PAISE = Decimal("0.01")
UNIT = Decimal("0.0001")  # fund units, same precision Indian mutual funds use


def money(x) -> Decimal:
    return Decimal(x).quantize(PAISE, rounding=ROUND_HALF_EVEN)


def units(x) -> Decimal:
    return Decimal(x).quantize(UNIT, rounding=ROUND_HALF_EVEN)


class AssetClass(str, Enum):
    CASH_LIKE = "cash_like"
    GOVT = "govt"
    CREDIT = "credit"
    EQUITY = "equity"
    GOLD = "gold"


@dataclass(frozen=True)
class Asset:
    symbol: str
    asset_class: AssetClass
    cost_bps: int  # charged on each buy or sell
    risk: int  # 1 (low) to 5 (very high), like a fund riskometer


# suitability: the riskiest grade each profile may buy, whatever its mandate says
MAX_RISK = {"conservative": 4, "balanced": 5, "aggressive": 5}


@dataclass(frozen=True)
class Mandate:
    profile: str
    max_weight: Decimal  # cap on any single asset
    max_equity: Decimal  # cap on all equity combined
    min_cash: Decimal  # uninvested cash kept for withdrawals
    excluded: frozenset[str]


@dataclass(frozen=True)
class Client:
    id: str
    mandate: Mandate
    initial_cash: Decimal
    flows: dict[int, Decimal]  # day -> deposit (+) or withdrawal (-)
