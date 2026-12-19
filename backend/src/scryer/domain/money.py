from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_EVEN, Decimal

_QUANT_2 = Decimal("0.01")
_QUANT_8 = Decimal("0.00000001")
_ZERO = Decimal("0")


class CurrencyMismatchError(Exception):
    """Raised when arithmetic, comparison, or FX conversion mixes currencies."""


class InsufficientPositionError(ValueError):
    """Raised when a SELL transaction exceeds the currently held quantity."""

    def __init__(self, symbol: str, requested: Decimal, available: Decimal) -> None:
        self.symbol = symbol
        self.requested = requested
        self.available = available
        super().__init__(
            f"Insufficient position for {symbol}: requested {requested}, available {available}"
        )


def _validate_decimal(value: object, *, name: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, Decimal):
        raise TypeError(f"{name} must be a Decimal, got {type(value).__name__}")
    if not value.is_finite():
        raise ValueError(f"{name} must be finite")
    return value


def _normalize_currency(currency: object, *, name: str = "currency") -> str:
    if not isinstance(currency, str):
        raise TypeError(f"{name} must be a str")
    normalized = currency.strip().upper()
    if not normalized:
        raise ValueError(f"{name} must not be empty")
    if not (3 <= len(normalized) <= 4) or not normalized.isascii() or not normalized.isalpha():
        raise ValueError(f"{name} must be a 3-4 letter ISO/ticker currency code")
    return normalized


def q2(value: Decimal) -> Decimal:
    _validate_decimal(value, name="value")
    return value.quantize(_QUANT_2, rounding=ROUND_HALF_EVEN)


def q8(value: Decimal) -> Decimal:
    _validate_decimal(value, name="value")
    return value.quantize(_QUANT_8, rounding=ROUND_HALF_EVEN)


def normalize_fx_currency(currency: str) -> str:
    normalized = _normalize_currency(currency)
    if normalized == "USDT":
        return "USD"
    return normalized


def fx_pair_for(currency: str, base_currency: str = "PLN") -> str | None:
    norm_currency = _normalize_currency(currency)
    norm_base = _normalize_currency(base_currency, name="base_currency")
    if norm_currency == norm_base:
        return None
    effective_currency = normalize_fx_currency(norm_currency)
    if effective_currency == norm_base:
        return None
    return f"{effective_currency}/{norm_base}"


@dataclass(frozen=True, slots=True)
class Money:
    amount: Decimal
    currency: str

    def __post_init__(self) -> None:
        _validate_decimal(self.amount, name="amount")
        normalized_currency = _normalize_currency(self.currency)
        object.__setattr__(self, "currency", normalized_currency)

    def _require_same_currency(self, other: object) -> "Money":
        if not isinstance(other, Money):
            raise TypeError(f"Expected Money, got {type(other).__name__}")
        if self.currency != other.currency:
            raise CurrencyMismatchError(f"Currency mismatch: {self.currency} vs {other.currency}")
        return other

    def __add__(self, other: object) -> "Money":
        if not isinstance(other, Money):
            return NotImplemented
        other_money = self._require_same_currency(other)
        return Money(self.amount + other_money.amount, self.currency)

    def __sub__(self, other: object) -> "Money":
        if not isinstance(other, Money):
            return NotImplemented
        other_money = self._require_same_currency(other)
        return Money(self.amount - other_money.amount, self.currency)

    def __neg__(self) -> "Money":
        return Money(-self.amount, self.currency)

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        other_money = self._require_same_currency(other)
        return self.amount < other_money.amount

    def __le__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        other_money = self._require_same_currency(other)
        return self.amount <= other_money.amount

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        other_money = self._require_same_currency(other)
        return self.amount > other_money.amount

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        other_money = self._require_same_currency(other)
        return self.amount >= other_money.amount

    def multiply(self, factor: Decimal) -> "Money":
        validated_factor = _validate_decimal(factor, name="factor")
        return Money(self.amount * validated_factor, self.currency)

    def quantize(self, places: Decimal = _QUANT_2) -> "Money":
        validated_places = _validate_decimal(places, name="places")
        return Money(
            self.amount.quantize(validated_places, rounding=ROUND_HALF_EVEN),
            self.currency,
        )


@dataclass(frozen=True, slots=True)
class FxRate:
    base_currency: str
    quote_currency: str
    rate: Decimal
    timestamp_utc: datetime
    source: str

    def __post_init__(self) -> None:
        base = _normalize_currency(self.base_currency, name="base_currency")
        quote = _normalize_currency(self.quote_currency, name="quote_currency")
        rate_val = _validate_decimal(self.rate, name="rate")
        if rate_val <= _ZERO:
            raise ValueError("rate must be strictly positive")
        if (
            not isinstance(self.timestamp_utc, datetime)
            or self.timestamp_utc.tzinfo is None
            or self.timestamp_utc.utcoffset() != timedelta(0)
        ):
            raise ValueError("timestamp_utc must be timezone-aware UTC")
        if not isinstance(self.source, str) or not self.source.strip():
            raise ValueError("source must not be empty")
        object.__setattr__(self, "base_currency", base)
        object.__setattr__(self, "quote_currency", quote)
        object.__setattr__(self, "source", self.source.strip())

    def convert(self, money: Money) -> Money:
        if not isinstance(money, Money):
            raise TypeError(f"Expected Money, got {type(money).__name__}")
        if money.currency != self.base_currency:
            raise CurrencyMismatchError(
                f"FX base currency {self.base_currency} does not match money {money.currency}"
            )
        return Money(money.amount * self.rate, self.quote_currency)
