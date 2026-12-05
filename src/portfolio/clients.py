"""Generates client accounts: risk profile, mandate limits and cash flows."""
import math
import random
from decimal import Decimal

from .models import Client, Mandate, money

PROFILES: dict[str, tuple[Decimal, Decimal, Decimal, set[str]]] = {
    # profile: (max single asset, max equity, min cash, always excluded)
    # conservative clients cannot buy HY or SCAP either: that is suitability (models.MAX_RISK)
    "conservative": (Decimal("0.35"), Decimal("0.30"), Decimal("0.05"), set()),
    "balanced": (Decimal("0.30"), Decimal("0.60"), Decimal("0.03"), set()),
    "aggressive": (Decimal("0.30"), Decimal("0.85"), Decimal("0.02"), set()),
}
PROFILE_MIX = ("conservative",) * 3 + ("balanced",) * 4 + ("aggressive",) * 3
SIP_EVERY = 21  # roughly monthly in trading days


def generate(seed: int, n: int, days: int) -> list[Client]:
    rng = random.Random(seed * 7919 + 1)  # separate stream from the market
    return [_client(rng, i, days) for i in range(n)]


def _client(rng: random.Random, i: int, days: int) -> Client:
    profile = rng.choice(PROFILE_MIX)
    max_w, max_eq, min_cash, excluded = PROFILES[profile]
    excluded = set(excluded)
    if rng.random() < 0.2:
        excluded.add("GOLD")  # no commodities
    if rng.random() < 0.3:
        excluded.add("HY")  # investment grade only

    # log-uniform between 5 lakh and 5 crore
    capital = money(math.exp(rng.uniform(math.log(5e5), math.log(5e7))))

    flows: dict[int, Decimal] = {}
    if rng.random() < 0.6:
        sip = money(capital * Decimal(str(round(rng.uniform(0.005, 0.02), 4))))
        for day in range(SIP_EVERY, days + 1, SIP_EVERY):
            flows[day] = sip
    if rng.random() < 0.3:
        day = rng.randint(1, days)
        cut = Decimal(str(round(rng.uniform(0.10, 0.40), 4)))
        flows[day] = flows.get(day, Decimal(0)) - money(capital * cut)

    mandate = Mandate(profile, max_w, max_eq, min_cash, frozenset(excluded))
    return Client(f"C{i + 1:03d}", mandate, capital, flows)
