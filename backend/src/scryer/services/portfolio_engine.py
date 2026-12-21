import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, Protocol
from uuid import UUID

from scryer.config import Settings
from scryer.domain.money import (
    InsufficientPositionError,
    fx_pair_for,
    normalize_fx_currency,
    q2,
    q8,
)
from scryer.schemas.market import AssetClass
from scryer.schemas.portfolio import PortfolioPositionDTO, PortfolioSummaryResponse
from scryer.schemas.risk import (
    CustomShocksDTO,
    RebalanceAllocationDTO,
    RebalanceResponse,
    StressScenario,
    StressTestPositionDTO,
    StressTestResponse,
)
from scryer.services.fx_repo import FxRepo
from scryer.services.portfolio_repo import PortfolioRecord, PortfolioRepo

_ZERO = Decimal("0")
_ZERO_2 = Decimal("0.00")
_PENNY = Decimal("0.01")
_ONE = Decimal("1")
_HUNDRED = Decimal("100")
_TRADING_DAYS_PER_YEAR = Decimal("252")
_ASSET_SHOCK_MIN = Decimal("-100.00")
_ASSET_SHOCK_MAX = Decimal("500.00")
_FX_SHOCK_MIN = Decimal("-99.99")
_FX_SHOCK_MAX = Decimal("500.00")
_SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,19}$")

_STRESS_PRESETS: dict[str, CustomShocksDTO] = {
    "gfc_2008": CustomShocksDTO(
        equity_shock_pct=Decimal("-50.00"),
        crypto_shock_pct=Decimal("-70.00"),
        fx_usd_pln_shock_pct=Decimal("25.00"),
    ),
    "covid_2020": CustomShocksDTO(
        equity_shock_pct=Decimal("-34.00"),
        crypto_shock_pct=Decimal("-50.00"),
        fx_usd_pln_shock_pct=Decimal("10.00"),
    ),
    "rate_shock_2022": CustomShocksDTO(
        equity_shock_pct=Decimal("-25.00"),
        crypto_shock_pct=Decimal("-65.00"),
        fx_usd_pln_shock_pct=Decimal("18.00"),
    ),
    "fx_shock_usd_pln": CustomShocksDTO(
        equity_shock_pct=Decimal("0.00"),
        crypto_shock_pct=Decimal("0.00"),
        fx_usd_pln_shock_pct=Decimal("-15.00"),
    ),
}


class PortfolioNotFoundError(Exception):
    """Raised when the requested portfolio does not exist."""


class FxRateUnavailableError(Exception):
    """Raised when a required FX pair has no available rate."""

    def __init__(self, pair: str) -> None:
        self.pair = pair
        super().__init__(f"FX rate unavailable for pair {pair}")


class MarketDataUnavailableError(Exception):
    """Raised when one or more held symbols have no market candle data."""

    def __init__(self, symbols: Sequence[str]) -> None:
        self.symbols = sorted(symbols)
        super().__init__(f"Market data unavailable for symbols: {', '.join(self.symbols)}")


class StressTestValidationError(Exception):
    """Raised when stress test scenario or custom shocks are invalid."""

    def __init__(self, meta: dict[str, Any] | None = None) -> None:
        self.error_code = "ERR_STRESS_INVALID_CUSTOM_SHOCKS"
        self.meta: dict[str, Any] = meta if meta is not None else {}
        super().__init__(self.error_code)


class RebalanceValidationError(Exception):
    """Raised when rebalance deposit or target weights are invalid."""

    def __init__(self, error_code: str, meta: dict[str, Any] | None = None) -> None:
        self.error_code = error_code
        self.meta: dict[str, Any] = meta if meta is not None else {}
        super().__init__(error_code)


class TransactionLike(Protocol):
    @property
    def id(self) -> object: ...

    @property
    def symbol(self) -> str: ...

    @property
    def side(self) -> str: ...

    @property
    def quantity(self) -> Decimal: ...

    @property
    def price(self) -> Decimal: ...

    @property
    def currency(self) -> str: ...

    @property
    def fx_rate_to_base(self) -> Decimal: ...

    @property
    def fee(self) -> Decimal: ...

    @property
    def executed_at(self) -> datetime: ...


@dataclass(frozen=True, slots=True)
class PriceSnapshot:
    price: Decimal
    time: datetime
    is_fallback: bool = False


@dataclass(frozen=True, slots=True)
class FxSnapshot:
    rate: Decimal
    time: datetime


@dataclass(frozen=True, slots=True)
class OpenPositionState:
    symbol: str
    asset_class: AssetClass
    currency: str
    quantity: Decimal
    quote_cost_raw: Decimal
    base_cost_raw: Decimal
    open_fees_raw: Decimal


@dataclass(slots=True)
class _MutablePositionState:
    asset_class: AssetClass
    currency: str
    quantity: Decimal = _ZERO
    quote_cost_raw: Decimal = _ZERO
    base_cost_raw: Decimal = _ZERO
    open_fees_raw: Decimal = _ZERO


@dataclass(frozen=True, slots=True)
class _EvaluatedPosition:
    symbol: str
    asset_class: AssetClass
    currency: str
    quantity: Decimal
    avg_entry_price: Decimal
    current_price: Decimal
    avg_entry_fx_rate: Decimal
    current_fx_rate: Decimal
    market_value_base: Decimal
    cost_basis_base: Decimal
    asset_pnl_base: Decimal
    fx_impact_base: Decimal
    fees_base: Decimal
    total_pnl_base: Decimal
    total_pnl_pct: Decimal
    price_is_stale: bool


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _hours_to_timedelta(hours: float | Decimal) -> timedelta:
    seconds_dec = Decimal(str(hours)) * Decimal("3600")
    millis = int((seconds_dec * Decimal("1000")).to_integral_value())
    return timedelta(milliseconds=millis)


def _seconds_to_timedelta(seconds: float | Decimal) -> timedelta:
    millis = int((Decimal(str(seconds)) * Decimal("1000")).to_integral_value())
    return timedelta(milliseconds=millis)


def aggregate_positions(
    transactions: Sequence[TransactionLike],
    asset_classes: Mapping[str, AssetClass] | None = None,
) -> dict[str, OpenPositionState]:
    ordered = sorted(
        transactions,
        key=lambda tx: (_ensure_utc(tx.executed_at), str(tx.id)),
    )

    state: dict[str, _MutablePositionState] = {}
    for tx in ordered:
        symbol = tx.symbol.strip().upper()
        tx_side = tx.side.strip().upper()
        tx_asset_class: AssetClass = (
            asset_classes[symbol]
            if asset_classes and symbol in asset_classes
            else getattr(tx, "asset_class", "equity")
        )
        tx_currency = tx.currency.strip().upper()

        if symbol not in state:
            state[symbol] = _MutablePositionState(
                asset_class=tx_asset_class,
                currency=tx_currency,
            )

        entry = state[symbol]
        qty = entry.quantity
        quote_cost = entry.quote_cost_raw
        base_cost = entry.base_cost_raw
        open_fees = entry.open_fees_raw

        if tx_side == "BUY":
            entry.quantity = qty + tx.quantity
            entry.quote_cost_raw = quote_cost + (tx.quantity * tx.price)
            entry.base_cost_raw = base_cost + (tx.quantity * tx.price * tx.fx_rate_to_base)
            entry.open_fees_raw = open_fees + tx.fee
        elif tx_side == "SELL":
            if tx.quantity > qty:
                raise InsufficientPositionError(
                    symbol=symbol,
                    requested=tx.quantity,
                    available=qty,
                )
            remaining_qty = qty - tx.quantity
            if remaining_qty == _ZERO:
                entry.quantity = _ZERO
                entry.quote_cost_raw = _ZERO
                entry.base_cost_raw = _ZERO
                entry.open_fees_raw = _ZERO
            else:
                remaining_ratio = remaining_qty / qty
                entry.quantity = remaining_qty
                entry.quote_cost_raw = quote_cost * remaining_ratio
                entry.base_cost_raw = base_cost * remaining_ratio
                entry.open_fees_raw = open_fees * remaining_ratio
        else:
            raise ValueError(f"Unsupported transaction side: {tx.side}")

    open_positions: dict[str, OpenPositionState] = {}
    for symbol, entry in state.items():
        if entry.quantity > _ZERO:
            open_positions[symbol] = OpenPositionState(
                symbol=symbol,
                asset_class=entry.asset_class,
                currency=entry.currency,
                quantity=entry.quantity,
                quote_cost_raw=entry.quote_cost_raw,
                base_cost_raw=entry.base_cost_raw,
                open_fees_raw=entry.open_fees_raw,
            )
    return open_positions


def compute_risk_metrics(
    points: Sequence[tuple[Decimal, Decimal] | Decimal],
) -> tuple[Decimal | None, Decimal | None]:
    if len(points) < 2:
        return (None, None)

    norm_points: list[tuple[Decimal, Decimal]] = [
        (pt, _ZERO) if isinstance(pt, Decimal) else pt for pt in points
    ]

    returns: list[Decimal] = []
    for idx in range(1, len(norm_points)):
        prev_val, _ = norm_points[idx - 1]
        curr_val, net_flow = norm_points[idx]
        if prev_val > _ZERO:
            returns.append((curr_val - prev_val - net_flow) / prev_val)

    if not returns:
        return (None, None)

    wealth = _ONE
    wealth_series: list[Decimal] = [wealth]
    for ret in returns:
        wealth = max(_ZERO, wealth * (_ONE + ret))
        wealth_series.append(wealth)

    peak = wealth_series[0]
    min_dd = _ZERO
    for w in wealth_series:
        if w > peak:
            peak = w
        if peak > _ZERO:
            dd = (w - peak) / peak
            if dd < min_dd:
                min_dd = dd

    max_drawdown_pct = q2(min_dd * _HUNDRED)

    if len(returns) < 2:
        return (max_drawdown_pct, None)

    count = Decimal(len(returns))
    mean = sum(returns, start=_ZERO) / count
    variance = sum(((r - mean) ** 2 for r in returns), start=_ZERO) / Decimal(len(returns) - 1)
    daily_std = variance.sqrt()
    annualized_volatility_pct = q2(daily_std * _TRADING_DAYS_PER_YEAR.sqrt() * _HUNDRED)
    return (max_drawdown_pct, annualized_volatility_pct)


def _latest_on_or_before(
    series: Mapping[date, Decimal] | None,
    target_date: date,
    max_staleness_days: int,
) -> Decimal | None:
    if not series:
        return None
    best_date: date | None = None
    for d in series:
        if d <= target_date and (best_date is None or d > best_date):
            best_date = d
    if best_date is None:
        return None
    if (target_date - best_date).days > max_staleness_days:
        return None
    return series[best_date]


def _norm_zero_2(value: Decimal) -> Decimal:
    return _ZERO_2 if value == _ZERO_2 else value


def build_daily_equity_curve(
    *,
    transactions: Sequence[TransactionLike],
    daily_closes: Mapping[str, Mapping[date, Decimal]],
    fx_history: Mapping[str, Mapping[date, Decimal]],
    base_currency: str,
    as_of: datetime,
    max_staleness_days: int = 7,
) -> list[tuple[Decimal, Decimal]]:
    dated = build_daily_equity_curve_dated(
        transactions=transactions,
        daily_closes=daily_closes,
        fx_history=fx_history,
        base_currency=base_currency,
        as_of=as_of,
        max_staleness_days=max_staleness_days,
    )
    return [(val, flow) for _, val, flow in dated]


def build_daily_equity_curve_dated(
    *,
    transactions: Sequence[TransactionLike],
    daily_closes: Mapping[str, Mapping[date, Decimal]],
    fx_history: Mapping[str, Mapping[date, Decimal]],
    base_currency: str,
    as_of: datetime,
    max_staleness_days: int = 7,
) -> list[tuple[date, Decimal, Decimal]]:
    if not transactions:
        return []

    ordered = sorted(
        transactions,
        key=lambda tx: (_ensure_utc(tx.executed_at), str(tx.id)),
    )
    as_of_utc = _ensure_utc(as_of)
    as_of_date = as_of_utc.date()
    min_tx_date = _ensure_utc(ordered[0].executed_at).date()
    if as_of_date < min_tx_date:
        return []

    candidate_dates_set: set[date] = {as_of_date}
    for sym_closes in daily_closes.values():
        for d in sym_closes:
            if min_tx_date <= d <= as_of_date:
                candidate_dates_set.add(d)
    candidate_dates = sorted(candidate_dates_set)

    curve: list[tuple[date, Decimal, Decimal]] = []
    prev_included_date: date | None = None

    for d_i in candidate_dates:
        held_qty: dict[str, Decimal] = {}
        held_currency: dict[str, str] = {}
        for tx in ordered:
            tx_date = _ensure_utc(tx.executed_at).date()
            if tx_date > d_i:
                break
            sym = tx.symbol.strip().upper()
            held_currency[sym] = tx.currency.strip().upper()
            curr = held_qty.get(sym, _ZERO)
            if tx.side.strip().upper() == "BUY":
                held_qty[sym] = curr + tx.quantity
            else:
                held_qty[sym] = curr - tx.quantity

        active_symbols = [sym for sym, qty in held_qty.items() if qty > _ZERO]
        if not active_symbols:
            continue

        day_value = _ZERO
        missing_or_stale = False
        for sym in active_symbols:
            close_price = _latest_on_or_before(daily_closes.get(sym), d_i, max_staleness_days)
            if close_price is None:
                missing_or_stale = True
                break

            pair = fx_pair_for(held_currency[sym], base_currency)
            if pair is None:
                fx_rate = _ONE
            else:
                maybe_fx = _latest_on_or_before(fx_history.get(pair), d_i, max_staleness_days)
                if maybe_fx is None:
                    missing_or_stale = True
                    break
                fx_rate = maybe_fx

            day_value += held_qty[sym] * close_price * fx_rate

        if missing_or_stale:
            continue

        net_flow = _ZERO
        if prev_included_date is not None:
            for tx in ordered:
                tx_date = _ensure_utc(tx.executed_at).date()
                if prev_included_date < tx_date <= d_i:
                    gross_base = tx.quantity * tx.price * tx.fx_rate_to_base
                    if tx.side.strip().upper() == "BUY":
                        net_flow += gross_base + tx.fee
                    else:
                        net_flow -= gross_base - tx.fee

        curve.append((d_i, day_value, net_flow))
        prev_included_date = d_i

    return curve


def evaluate_positions_summary(
    *,
    portfolio_id: str,
    name: str,
    base_currency: str,
    transactions: Sequence[TransactionLike],
    latest_prices: Mapping[str, PriceSnapshot],
    latest_fx_rates: Mapping[str, FxSnapshot],
    asset_classes: Mapping[str, AssetClass] | None = None,
    daily_closes: Mapping[str, Mapping[date, Decimal]] | None = None,
    fx_history: Mapping[str, Mapping[date, Decimal]] | None = None,
    as_of: datetime | None = None,
    feed_stale_threshold_seconds: float | Decimal = Decimal("15"),
    equity_stale_threshold_hours: float | Decimal = Decimal("96"),
    max_staleness_days: int = 7,
) -> PortfolioSummaryResponse:
    now_utc = _ensure_utc(as_of) if as_of is not None else datetime.now(UTC)
    open_positions = aggregate_positions(transactions, asset_classes=asset_classes)

    if not open_positions:
        return PortfolioSummaryResponse(
            portfolio_id=portfolio_id,
            name=name,
            base_currency=base_currency,
            as_of=int(now_utc.timestamp()),
            total_value_base=_ZERO_2,
            total_cost_basis_base=_ZERO_2,
            total_fees_base=_ZERO_2,
            total_pnl_base=_ZERO_2,
            total_pnl_pct=_ZERO_2,
            asset_pnl_base=_ZERO_2,
            fx_impact_base=_ZERO_2,
            max_drawdown_pct=None,
            annualized_volatility_pct=None,
            has_stale_prices=False,
            positions=[],
        )

    for pos in open_positions.values():
        pair = fx_pair_for(pos.currency, base_currency)
        if pair is not None and pair not in latest_fx_rates:
            raise FxRateUnavailableError(pair)

    missing_symbols = [sym for sym in open_positions if sym not in latest_prices]
    if missing_symbols:
        raise MarketDataUnavailableError(missing_symbols)

    equity_stale_delta = _hours_to_timedelta(equity_stale_threshold_hours)
    crypto_stale_delta = _seconds_to_timedelta(feed_stale_threshold_seconds)

    raw_positions: list[_EvaluatedPosition] = []
    total_value_base = _ZERO_2

    for sym, pos in open_positions.items():
        price_snap = latest_prices[sym]
        p0 = pos.quote_cost_raw / pos.quantity
        fx0 = pos.base_cost_raw / pos.quote_cost_raw
        p1 = price_snap.price

        pair = fx_pair_for(pos.currency, base_currency)
        fx1 = _ONE if pair is None else latest_fx_rates[pair].rate

        market_value_raw = pos.quantity * p1 * fx1
        cost_basis_raw = pos.base_cost_raw
        asset_pnl_raw = pos.quantity * (p1 - p0) * fx0

        market_value_base = q2(market_value_raw)
        cost_basis_base = q2(cost_basis_raw)
        fees_base = q2(pos.open_fees_raw)
        total_pnl_base = market_value_base - cost_basis_base - fees_base
        asset_pnl_base = q2(asset_pnl_raw)
        fx_impact_base = total_pnl_base + fees_base - asset_pnl_base
        total_pnl_pct = (
            q2((total_pnl_base / cost_basis_base) * _HUNDRED)
            if cost_basis_base > _ZERO
            else _ZERO_2
        )

        stale_delta = equity_stale_delta if pos.asset_class == "equity" else crypto_stale_delta
        price_is_stale = price_snap.is_fallback or (
            (now_utc - _ensure_utc(price_snap.time)) > stale_delta
        )

        total_value_base += market_value_base
        raw_positions.append(
            _EvaluatedPosition(
                symbol=sym,
                asset_class=pos.asset_class,
                currency=pos.currency,
                quantity=q8(pos.quantity),
                avg_entry_price=q8(p0),
                current_price=q8(p1),
                avg_entry_fx_rate=q8(fx0),
                current_fx_rate=q8(fx1),
                market_value_base=market_value_base,
                cost_basis_base=cost_basis_base,
                asset_pnl_base=asset_pnl_base,
                fx_impact_base=fx_impact_base,
                fees_base=fees_base,
                total_pnl_base=total_pnl_base,
                total_pnl_pct=total_pnl_pct,
                price_is_stale=price_is_stale,
            )
        )

    positions: list[PortfolioPositionDTO] = []
    for item in raw_positions:
        mv = item.market_value_base
        weight_pct = q2((mv / total_value_base) * _HUNDRED) if total_value_base > _ZERO else _ZERO_2
        positions.append(
            PortfolioPositionDTO(
                symbol=item.symbol,
                asset_class=item.asset_class,
                currency=item.currency,
                quantity=item.quantity,
                avg_entry_price=item.avg_entry_price,
                current_price=item.current_price,
                avg_entry_fx_rate=item.avg_entry_fx_rate,
                current_fx_rate=item.current_fx_rate,
                market_value_base=mv,
                cost_basis_base=item.cost_basis_base,
                weight_pct=weight_pct,
                asset_pnl_base=item.asset_pnl_base,
                fx_impact_base=item.fx_impact_base,
                fees_base=item.fees_base,
                total_pnl_base=item.total_pnl_base,
                total_pnl_pct=item.total_pnl_pct,
                price_is_stale=item.price_is_stale,
            )
        )

    positions.sort(key=lambda p: (-p.market_value_base, p.symbol))

    total_cost_basis_base = sum((p.cost_basis_base for p in positions), start=_ZERO_2)
    total_fees_base = sum((p.fees_base for p in positions), start=_ZERO_2)
    total_asset_pnl_base = sum((p.asset_pnl_base for p in positions), start=_ZERO_2)
    total_fx_impact_base = sum((p.fx_impact_base for p in positions), start=_ZERO_2)
    total_pnl_base = sum((p.total_pnl_base for p in positions), start=_ZERO_2)
    total_pnl_pct = (
        q2((total_pnl_base / total_cost_basis_base) * _HUNDRED)
        if total_cost_basis_base > _ZERO
        else _ZERO_2
    )
    has_stale_prices = any(p.price_is_stale for p in positions)

    max_drawdown_pct: Decimal | None = None
    annualized_volatility_pct: Decimal | None = None
    if daily_closes is not None and fx_history is not None:
        curve = build_daily_equity_curve(
            transactions=transactions,
            daily_closes=daily_closes,
            fx_history=fx_history,
            base_currency=base_currency,
            as_of=now_utc,
            max_staleness_days=max_staleness_days,
        )
        max_drawdown_pct, annualized_volatility_pct = compute_risk_metrics(curve)

    return PortfolioSummaryResponse(
        portfolio_id=portfolio_id,
        name=name,
        base_currency=base_currency,
        as_of=int(now_utc.timestamp()),
        total_value_base=q2(total_value_base),
        total_cost_basis_base=q2(total_cost_basis_base),
        total_fees_base=q2(total_fees_base),
        total_pnl_base=q2(total_pnl_base),
        total_pnl_pct=total_pnl_pct,
        asset_pnl_base=q2(total_asset_pnl_base),
        fx_impact_base=q2(total_fx_impact_base),
        max_drawdown_pct=max_drawdown_pct,
        annualized_volatility_pct=annualized_volatility_pct,
        has_stale_prices=has_stale_prices,
        positions=positions,
    )


class PortfolioEngine:
    def __init__(
        self,
        portfolio_repo: PortfolioRepo,
        fx_repo: FxRepo,
        settings: Settings,
    ) -> None:
        self._portfolio_repo = portfolio_repo
        self._fx_repo = fx_repo
        self._settings = settings

    async def evaluate_demo_portfolio(
        self,
        as_of: datetime | None = None,
    ) -> PortfolioSummaryResponse:
        portfolio = await self._portfolio_repo.get_demo_portfolio()
        if portfolio is None:
            raise PortfolioNotFoundError("Demo portfolio not found")

        return await self.evaluate_portfolio(portfolio, as_of=as_of)

    async def evaluate_portfolio_by_id(
        self,
        portfolio_id: UUID,
        as_of: datetime | None = None,
    ) -> PortfolioSummaryResponse:
        portfolio = await self._portfolio_repo.get_portfolio_by_id(portfolio_id)
        if portfolio is None:
            raise PortfolioNotFoundError(f"Portfolio {portfolio_id} not found")

        return await self.evaluate_portfolio(portfolio, as_of=as_of)

    async def evaluate_portfolio(
        self,
        portfolio: PortfolioRecord,
        *,
        as_of: datetime | None = None,
    ) -> PortfolioSummaryResponse:
        now_utc = _ensure_utc(as_of) if as_of is not None else datetime.now(UTC)
        transactions = await self._portfolio_repo.get_transactions(portfolio.id)
        asset_classes = {tx.symbol.strip().upper(): tx.asset_class for tx in transactions}
        open_positions = aggregate_positions(transactions, asset_classes=asset_classes)

        if not open_positions:
            return evaluate_positions_summary(
                portfolio_id=str(portfolio.id),
                name=portfolio.name,
                base_currency=portfolio.base_currency,
                transactions=transactions,
                latest_prices={},
                latest_fx_rates={},
                asset_classes=asset_classes,
                as_of=now_utc,
                feed_stale_threshold_seconds=self._settings.feed_stale_threshold_seconds,
                equity_stale_threshold_hours=self._settings.equity_stale_threshold_hours,
            )

        needed_pairs = sorted(
            {
                pair
                for pos in open_positions.values()
                if (pair := fx_pair_for(pos.currency, portfolio.base_currency)) is not None
            }
        )
        fx_records = await self._fx_repo.get_latest_fx_rates(needed_pairs)
        latest_fx_map: dict[str, FxSnapshot] = {
            rec.pair: FxSnapshot(rate=rec.rate, time=rec.time) for rec in fx_records
        }
        for pair in needed_pairs:
            if pair not in latest_fx_map:
                raise FxRateUnavailableError(pair)

        open_symbols = sorted(open_positions.keys())
        latest_price_records = await self._portfolio_repo.get_latest_prices(open_symbols)
        latest_price_map: dict[str, PriceSnapshot] = {
            sym: PriceSnapshot(price=rec.price, time=rec.time)
            for sym, rec in latest_price_records.items()
        }
        missing_symbols = [sym for sym in open_symbols if sym not in latest_price_map]
        if missing_symbols:
            if portfolio.is_demo:
                raise MarketDataUnavailableError(missing_symbols)
            ordered_txs = sorted(
                transactions,
                key=lambda tx: (_ensure_utc(tx.executed_at), str(tx.id)),
            )
            latest_tx_by_sym: dict[str, TransactionLike] = {}
            for tx in ordered_txs:
                latest_tx_by_sym[tx.symbol.strip().upper()] = tx
            for sym in missing_symbols:
                last_tx = latest_tx_by_sym[sym]
                latest_price_map[sym] = PriceSnapshot(
                    price=last_tx.price,
                    time=_ensure_utc(last_tx.executed_at),
                    is_fallback=True,
                )

        all_tx_symbols = sorted({tx.symbol.strip().upper() for tx in transactions})
        all_tx_pairs = sorted(
            {
                pair
                for tx in transactions
                if (pair := fx_pair_for(tx.currency, portfolio.base_currency)) is not None
            }
        )
        min_tx_date = min(_ensure_utc(tx.executed_at).date() for tx in transactions)
        end_date = now_utc.date()

        daily_closes = await self._portfolio_repo.get_daily_closes(
            all_tx_symbols,
            min_tx_date,
            end_date,
        )
        fx_history = await self._fx_repo.get_fx_history(
            all_tx_pairs,
            min_tx_date,
            end_date,
        )

        # Ensure latest snapshot prices/FX are also represented for today's valuation date
        for sym, snap in latest_price_map.items():
            snap_date = _ensure_utc(snap.time).date()
            if snap_date <= end_date:
                daily_closes.setdefault(sym, {}).setdefault(snap_date, snap.price)
        for pair, fx_snap in latest_fx_map.items():
            snap_date = _ensure_utc(fx_snap.time).date()
            if snap_date <= end_date:
                fx_history.setdefault(pair, {}).setdefault(snap_date, fx_snap.rate)

        return evaluate_positions_summary(
            portfolio_id=str(portfolio.id),
            name=portfolio.name,
            base_currency=portfolio.base_currency,
            transactions=transactions,
            latest_prices=latest_price_map,
            latest_fx_rates=latest_fx_map,
            asset_classes=asset_classes,
            daily_closes=daily_closes,
            fx_history=fx_history,
            as_of=now_utc,
            feed_stale_threshold_seconds=self._settings.feed_stale_threshold_seconds,
            equity_stale_threshold_hours=self._settings.equity_stale_threshold_hours,
        )


def _resolve_applied_shocks(
    scenario: StressScenario,
    custom_shocks: CustomShocksDTO | None,
) -> CustomShocksDTO:
    if scenario == "custom":
        if custom_shocks is None:
            raise StressTestValidationError({"reason": "custom_shocks_required"})
        eq = custom_shocks.equity_shock_pct
        cr = custom_shocks.crypto_shock_pct
        fx = custom_shocks.fx_usd_pln_shock_pct
        if not (eq.is_finite() and cr.is_finite() and fx.is_finite()):
            raise StressTestValidationError({"reason": "non_finite_shock"})
        if not (_ASSET_SHOCK_MIN <= eq <= _ASSET_SHOCK_MAX):
            raise StressTestValidationError({"field": "equity_shock_pct"})
        if not (_ASSET_SHOCK_MIN <= cr <= _ASSET_SHOCK_MAX):
            raise StressTestValidationError({"field": "crypto_shock_pct"})
        if not (_FX_SHOCK_MIN <= fx <= _FX_SHOCK_MAX):
            raise StressTestValidationError({"field": "fx_usd_pln_shock_pct"})
        return CustomShocksDTO(
            equity_shock_pct=_norm_zero_2(q2(eq)),
            crypto_shock_pct=_norm_zero_2(q2(cr)),
            fx_usd_pln_shock_pct=_norm_zero_2(q2(fx)),
        )

    if custom_shocks is not None:
        raise StressTestValidationError({"reason": "custom_shocks_not_allowed"})

    preset = _STRESS_PRESETS.get(scenario)
    if preset is None:
        raise StressTestValidationError({"scenario": scenario})
    return preset


def run_stress_test(
    *,
    summary: PortfolioSummaryResponse,
    scenario: StressScenario,
    custom_shocks: CustomShocksDTO | None = None,
) -> StressTestResponse:
    applied = _resolve_applied_shocks(scenario, custom_shocks)
    base_ccy = summary.base_currency.strip().upper()

    stressed_positions: list[StressTestPositionDTO] = []
    for pos in summary.positions:
        v0 = _norm_zero_2(q2(pos.market_value_base))
        if pos.asset_class == "equity":
            applied_asset_shock = applied.equity_shock_pct
        elif pos.asset_class == "crypto":
            applied_asset_shock = applied.crypto_shock_pct
        else:
            applied_asset_shock = _ZERO_2

        s_asset = applied_asset_shock / _HUNDRED

        is_usd_exposed = normalize_fx_currency(pos.currency) == "USD" and base_ccy != "USD"
        applied_fx_shock = applied.fx_usd_pln_shock_pct if is_usd_exposed else _ZERO_2
        s_fx = applied_fx_shock / _HUNDRED

        v_stressed = _norm_zero_2(q2(v0 * (_ONE + s_asset) * (_ONE + s_fx)))
        total_impact_base = _norm_zero_2(v_stressed - v0)
        if applied_fx_shock == _ZERO_2:
            asset_shock_impact_base = total_impact_base
            fx_shock_impact_base = _ZERO_2
        elif applied_asset_shock == _ZERO_2:
            asset_shock_impact_base = _ZERO_2
            fx_shock_impact_base = total_impact_base
        else:
            asset_shock_impact_base = _norm_zero_2(q2(v0 * s_asset))
            fx_shock_impact_base = _norm_zero_2(total_impact_base - asset_shock_impact_base)
        total_impact_pct = (
            _norm_zero_2(q2((total_impact_base / v0) * _HUNDRED)) if v0 > _ZERO_2 else _ZERO_2
        )

        stressed_positions.append(
            StressTestPositionDTO(
                symbol=pos.symbol,
                asset_class=pos.asset_class,
                currency=pos.currency,
                applied_asset_shock_pct=applied_asset_shock,
                applied_fx_shock_pct=applied_fx_shock,
                current_value_base=v0,
                stressed_value_base=v_stressed,
                asset_shock_impact_base=asset_shock_impact_base,
                fx_shock_impact_base=fx_shock_impact_base,
                total_impact_base=total_impact_base,
                total_impact_pct=total_impact_pct,
            )
        )

    current_total = _norm_zero_2(
        sum((p.current_value_base for p in stressed_positions), start=_ZERO_2)
    )
    stressed_total = _norm_zero_2(
        sum((p.stressed_value_base for p in stressed_positions), start=_ZERO_2)
    )
    asset_total = _norm_zero_2(
        sum((p.asset_shock_impact_base for p in stressed_positions), start=_ZERO_2)
    )
    fx_total = _norm_zero_2(
        sum((p.fx_shock_impact_base for p in stressed_positions), start=_ZERO_2)
    )
    impact_total = _norm_zero_2(
        sum((p.total_impact_base for p in stressed_positions), start=_ZERO_2)
    )
    impact_total_pct = (
        _norm_zero_2(q2((impact_total / current_total) * _HUNDRED))
        if current_total > _ZERO_2
        else _ZERO_2
    )

    return StressTestResponse(
        portfolio_id=summary.portfolio_id,
        base_currency=summary.base_currency,
        scenario=scenario,
        applied_shocks=applied,
        current_total_value_base=current_total,
        stressed_total_value_base=stressed_total,
        asset_shock_impact_base=asset_total,
        fx_shock_impact_base=fx_total,
        total_impact_base=impact_total,
        total_impact_pct=impact_total_pct,
        positions=stressed_positions,
    )


def compute_tax_aware_rebalance(
    *,
    summary: PortfolioSummaryResponse,
    new_deposit_base: Decimal,
    target_weights: Mapping[str, Decimal],
) -> RebalanceResponse:
    if not new_deposit_base.is_finite():
        raise RebalanceValidationError(
            "ERR_REBALANCE_INVALID_DEPOSIT",
            {"reason": "non_finite"},
        )
    deposit = q2(new_deposit_base)
    if deposit < _PENNY:
        raise RebalanceValidationError(
            "ERR_REBALANCE_INVALID_DEPOSIT",
            {"new_deposit_base": format(new_deposit_base, "f")},
        )

    if not target_weights:
        raise RebalanceValidationError(
            "ERR_REBALANCE_INVALID_WEIGHTS",
            {"reason": "empty_target_weights"},
        )

    normalized_weights: dict[str, Decimal] = {}
    for raw_sym, raw_w in target_weights.items():
        sym = raw_sym.strip().upper()
        if not sym or not _SYMBOL_RE.fullmatch(sym):
            raise RebalanceValidationError(
                "ERR_REBALANCE_INVALID_WEIGHTS",
                {"symbol": raw_sym},
            )
        if sym in normalized_weights:
            raise RebalanceValidationError(
                "ERR_REBALANCE_INVALID_WEIGHTS",
                {"duplicate_symbol": sym},
            )
        if not raw_w.is_finite() or raw_w < _ZERO:
            raise RebalanceValidationError(
                "ERR_REBALANCE_INVALID_WEIGHTS",
                {"symbol": sym},
            )
        normalized_weights[sym] = raw_w

    weight_sum = sum(normalized_weights.values(), start=_ZERO)
    if weight_sum != _HUNDRED:
        raise RebalanceValidationError(
            "ERR_REBALANCE_INVALID_WEIGHTS",
            {"sum": format(weight_sum, "f")},
        )

    held_values: dict[str, Decimal] = {
        pos.symbol.strip().upper(): _norm_zero_2(q2(pos.market_value_base))
        for pos in summary.positions
    }
    all_symbols = sorted(set(held_values.keys()) | set(normalized_weights.keys()))

    v_curr = _norm_zero_2(sum(held_values.values(), start=_ZERO_2))
    v_post = _norm_zero_2(v_curr + deposit)

    deficits: dict[str, Decimal] = {}
    for sym in all_symbols:
        w_s = normalized_weights.get(sym, _ZERO)
        target_val = v_post * (w_s / _HUNDRED)
        curr_val = held_values.get(sym, _ZERO_2)
        deficits[sym] = max(_ZERO, target_val - curr_val)

    total_deficit = sum(deficits.values(), start=_ZERO)

    raw_buys: dict[str, Decimal] = {}
    buys: dict[str, Decimal] = {}
    for sym in all_symbols:
        if total_deficit > _ZERO:
            raw_val = deposit * (deficits[sym] / total_deficit)
        else:
            raw_val = deposit * (normalized_weights.get(sym, _ZERO) / _HUNDRED)
        raw_buys[sym] = raw_val
        buys[sym] = _norm_zero_2(q2(raw_val))

    remainder = deposit - sum(buys.values(), start=_ZERO_2)
    while remainder > _ZERO_2:
        eligible = [sym for sym in all_symbols if raw_buys[sym] > _ZERO]
        if not eligible:
            break
        best = min(
            eligible,
            key=lambda sym: (-(raw_buys[sym] - buys[sym]), -deficits[sym], sym),
        )
        buys[best] = buys[best] + _PENNY
        remainder -= _PENNY

    while remainder < _ZERO_2:
        eligible = [sym for sym in all_symbols if buys[sym] >= _PENNY]
        if not eligible:
            break
        best = min(
            eligible,
            key=lambda sym: (raw_buys[sym] - buys[sym], sym),
        )
        buys[best] = buys[best] - _PENNY
        remainder += _PENNY

    allocations: list[RebalanceAllocationDTO] = []
    for sym in all_symbols:
        curr_val = held_values.get(sym, _ZERO_2)
        w_target = _norm_zero_2(q2(normalized_weights.get(sym, _ZERO)))
        curr_weight = (
            _norm_zero_2(q2((curr_val / v_curr) * _HUNDRED)) if v_curr > _ZERO_2 else _ZERO_2
        )
        buy_amt = _norm_zero_2(buys[sym])
        post_val = _norm_zero_2(q2(curr_val + buy_amt))
        post_weight = (
            _norm_zero_2(q2((post_val / v_post) * _HUNDRED)) if v_post > _ZERO_2 else _ZERO_2
        )
        drift_before = _norm_zero_2(q2(curr_weight - w_target))
        drift_after = _norm_zero_2(q2(post_weight - w_target))

        allocations.append(
            RebalanceAllocationDTO(
                symbol=sym,
                current_value_base=curr_val,
                current_weight_pct=curr_weight,
                target_weight_pct=w_target,
                buy_amount_base=buy_amt,
                post_value_base=post_val,
                post_weight_pct=post_weight,
                drift_before_pct=drift_before,
                drift_after_pct=drift_after,
            )
        )

    allocated_total = _norm_zero_2(sum((a.buy_amount_base for a in allocations), start=_ZERO_2))

    return RebalanceResponse(
        portfolio_id=summary.portfolio_id,
        base_currency=summary.base_currency,
        current_total_value_base=v_curr,
        new_deposit_base=deposit,
        post_total_value_base=v_post,
        allocated_total_base=allocated_total,
        tax_events_count=0,
        allocations=allocations,
    )
