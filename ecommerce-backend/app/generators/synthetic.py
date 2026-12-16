"""Seeded random decisions that make simulated shopping behaviour look realistic.

This module has no database or API dependencies; it only turns a `random.Random` into
business-shaped choices (who buys, what, how many, how they pay, whether it fails ...).
"""

from __future__ import annotations

import random
import uuid
from collections.abc import Sequence
from decimal import Decimal
from typing import Protocol, TypeVar

from app.generators.catalog import CATEGORY_POPULARITY
from app.generators.people import CITIES, COUNTRY, EMAIL_DOMAINS, FIRST_NAMES, LAST_NAMES
from app.models.enums import PaymentMethod


class _ProductLike(Protocol):
    category: str
    price: Decimal


P = TypeVar("P", bound=_ProductLike)

PAYMENT_METHOD_WEIGHTS: dict[PaymentMethod, float] = {
    PaymentMethod.UPI: 45,
    PaymentMethod.CREDIT_CARD: 18,
    PaymentMethod.DEBIT_CARD: 17,
    PaymentMethod.NET_BANKING: 10,
    PaymentMethod.WALLET: 10,
}

PAYMENT_FAILURE_RATES: dict[PaymentMethod, float] = {
    PaymentMethod.UPI: 0.10,
    PaymentMethod.CREDIT_CARD: 0.15,
    PaymentMethod.DEBIT_CARD: 0.14,
    PaymentMethod.NET_BANKING: 0.12,
    PaymentMethod.WALLET: 0.07,
}

FAILURE_REASONS: dict[PaymentMethod, list[str]] = {
    PaymentMethod.UPI: ["upi_pin_incorrect", "bank_server_unavailable", "transaction_timeout", "daily_limit_exceeded"],
    PaymentMethod.CREDIT_CARD: ["card_declined", "insufficient_credit_limit", "authentication_failed", "issuer_unavailable"],
    PaymentMethod.DEBIT_CARD: ["insufficient_funds", "card_declined", "authentication_failed", "card_expired"],
    PaymentMethod.NET_BANKING: ["session_expired", "bank_server_unavailable", "insufficient_funds"],
    PaymentMethod.WALLET: ["insufficient_wallet_balance", "wallet_kyc_pending"],
}

RETRY_FAILURE_RATE = 0.05


class SyntheticDataGenerator:
    """All randomness flows through `self.rng` so a seed reproduces the same decisions."""

    def __init__(self, rng: random.Random) -> None:
        self.rng = rng

    # ---- customers -------------------------------------------------------------------
    def customer_profile(self) -> dict[str, str]:
        first = self.rng.choice(FIRST_NAMES)
        last = self.rng.choice(LAST_NAMES)
        city = self.rng.choices([c for c, _ in CITIES], weights=[w for _, w in CITIES])[0]
        # A random (non-seeded) suffix keeps emails unique even when the same seed is replayed.
        email = f"{first}.{last}.{uuid.uuid4().hex[:8]}@{self.rng.choice(EMAIL_DOMAINS)}".lower()
        phone = f"+91{self.rng.choice('6789')}{self.rng.randint(0, 999_999_999):09d}"
        return {"first_name": first, "last_name": last, "email": email, "phone": phone, "city": city, "country": COUNTRY}

    def is_new_customer(self, new_customer_ratio: float) -> bool:
        return self.rng.random() < new_customer_ratio

    def pick_existing_customer_index(self, eligible: int) -> int:
        """60% of repeat orders come from the longest-standing 20% of customers (loyal core)."""
        if self.rng.random() < 0.6:
            return self.rng.randrange(max(1, eligible // 5))
        return self.rng.randrange(eligible)

    def registration_lead_minutes(self) -> int:
        """How long before their first order a new customer signed up (10 min .. 180 days)."""
        return int(self.rng.triangular(10, 60 * 24 * 180, 60 * 24 * 3))

    # ---- basket ----------------------------------------------------------------------
    def line_count(self) -> int:
        return self.rng.choices([1, 2, 3, 4, 5], weights=[38, 28, 18, 10, 6])[0]

    def pick_products(self, products: Sequence[P], k: int) -> list[P]:
        """Weighted sample without replacement, biased towards popular categories."""
        candidates = list(products)
        weights = [CATEGORY_POPULARITY.get(p.category, 1.0) for p in candidates]
        chosen: list[P] = []
        for _ in range(min(k, len(candidates))):
            idx = self.rng.choices(range(len(candidates)), weights=weights)[0]
            chosen.append(candidates.pop(idx))
            weights.pop(idx)
        return chosen

    def quantity_for(self, price: Decimal) -> int:
        if price < 1000:
            return self.rng.choices([1, 2, 3, 4, 5], weights=[50, 25, 12, 8, 5])[0]
        if price < 10000:
            return self.rng.choices([1, 2, 3], weights=[82, 14, 4])[0]
        return self.rng.choices([1, 2], weights=[96, 4])[0]

    def discount_percent(self) -> int | None:
        if self.rng.random() < 0.25:
            return self.rng.choices([5, 10, 15, 20], weights=[40, 30, 20, 10])[0]
        return None

    def restock_quantity(self) -> int:
        return self.rng.randint(100, 400)

    # ---- payment & fulfilment --------------------------------------------------------
    def abandons_checkout(self) -> bool:
        return self.rng.random() < 0.03

    def payment_method(self) -> PaymentMethod:
        methods = list(PAYMENT_METHOD_WEIGHTS)
        return self.rng.choices(methods, weights=[PAYMENT_METHOD_WEIGHTS[m] for m in methods])[0]

    def payment_fails(self, method: PaymentMethod) -> bool:
        return self.rng.random() < PAYMENT_FAILURE_RATES[method]

    def failure_reason(self, method: PaymentMethod) -> str:
        return self.rng.choice(FAILURE_REASONS[method])

    def retries_payment(self) -> bool:
        return self.rng.random() < 0.55

    def retry_method(self, previous: PaymentMethod) -> PaymentMethod:
        # Half the time the customer switches to another method after a failure.
        return previous if self.rng.random() < 0.5 else self.payment_method()

    def retry_fails(self) -> bool:
        return self.rng.random() < RETRY_FAILURE_RATE

    def customer_cancels(self) -> bool:
        return self.rng.random() < 0.05

    def seconds(self, low: float, high: float) -> float:
        return self.rng.uniform(low, high)
