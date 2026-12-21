import asyncio
import math
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_EVEN, Decimal
from uuid import UUID

import numpy as np
import structlog
from redis.asyncio import Redis

from scryer.config import Settings
from scryer.domain.money import fx_pair_for, q2
from scryer.schemas.risk import CorrelationMatrixDTO, PortfolioRiskResponse
from scryer.services.fx_repo import FxRepo
from scryer.services.portfolio_engine import (
    MarketDataUnavailableError,
    PortfolioEngine,
    PortfolioNotFoundError,
    TransactionLike,
    _ensure_utc,
    _latest_on_or_before,
    aggregate_positions,
    build_daily_equity_curve_dated,
    compute_risk_metrics,
)
from scryer.services.portfolio_repo import PortfolioRepo

logger = structlog.get_logger(__name__)

_ZERO = Decimal("0")
_ZERO_2 = Decimal("0.00")
_ZERO_4 = Decimal("0.0000")
_ONE = Decimal("1")
_HUNDRED = Decimal("100")
_QUANT_4 = Decimal("0.0001")
_STD_EPS = 1e-12
_TRADING_DAYS_PER_YEAR = 252.0


def _norm_zero_2(value: Decimal) -> Decimal:
    return _ZERO_2 if value == _ZERO_2 else value


def _norm_zero_4(value: Decimal) -> Decimal:
    return _ZERO_4 if value == _ZERO_4 else value


def _finite_q2(val: float) -> Decimal | None:
    if not math.isfinite(val):
        return None
    quantized = q2(Decimal(str(val)))
    return _norm_zero_2(quantized)


def _finite_q2_product(base_amount: Decimal, frac: float) -> Decimal | None:
    if not math.isfinite(frac):
        return None
    quantized = q2(base_amount * Decimal(str(frac)))
    return _norm_zero_2(quantized)


def _finite_q4(val: float) -> Decimal | None:
    if not math.isfinite(val):
        return None
    clamped = max(-1.0, min(1.0, val))
    quantized = Decimal(str(clamped)).quantize(_QUANT_4, rounding=ROUND_HALF_EVEN)
    return _norm_zero_4(quantized)


def _build_symbol_daily_returns(
    *,
    symbols: Sequence[str],
    symbol_currencies: Mapping[str, str],
    daily_closes: Mapping[str, Mapping[date, Decimal]],
    fx_history: Mapping[str, Mapping[date, Decimal]],
    base_currency: str,
    min_date: date,
    max_date: date,
    max_staleness_days: int = 7,
) -> dict[str, dict[date, float]]:
    if not symbols or max_date < min_date:
        return {sym: {} for sym in symbols}

    all_dates_set: set[date] = set()
    for closes_map in daily_closes.values():
        for d in closes_map:
            if min_date <= d <= max_date:
                all_dates_set.add(d)
    candidate_dates = sorted(all_dates_set)

    returns_by_symbol: dict[str, dict[date, float]] = {}
    for sym in symbols:
        ccy = symbol_currencies.get(sym, base_currency)
        pair = fx_pair_for(ccy, base_currency)
        sym_closes = daily_closes.get(sym)
        fx_series: Mapping[date, Decimal] | None = (
            fx_history.get(pair) if pair is not None else None
        )

        values: list[tuple[date, Decimal]] = []
        for d in candidate_dates:
            close_px = _latest_on_or_before(sym_closes, d, max_staleness_days)
            if close_px is None or close_px <= _ZERO:
                continue
            if pair is None:
                fx_rate = _ONE
            else:
                maybe_fx = _latest_on_or_before(fx_series, d, max_staleness_days)
                if maybe_fx is None or maybe_fx <= _ZERO:
                    continue
                fx_rate = maybe_fx
            values.append((d, close_px * fx_rate))

        sym_rets: dict[date, float] = {}
        for idx in range(1, len(values)):
            prev_val = values[idx - 1][1]
            curr_date, curr_val = values[idx]
            if prev_val > _ZERO:
                ret = float((curr_val - prev_val) / prev_val)
                if math.isfinite(ret):
                    sym_rets[curr_date] = ret
        returns_by_symbol[sym] = sym_rets

    return returns_by_symbol


def _compute_correlation_matrix(
    *,
    symbols: Sequence[str],
    returns_by_symbol: Mapping[str, Mapping[date, float]],
) -> CorrelationMatrixDTO:
    ordered_symbols = sorted(set(symbols))
    if not ordered_symbols:
        return CorrelationMatrixDTO(symbols=[], matrix=[])

    n = len(ordered_symbols)
    matrix: list[list[Decimal | None]] = [[None for _ in range(n)] for _ in range(n)]

    for i, sym_i in enumerate(ordered_symbols):
        rets_i = returns_by_symbol.get(sym_i, {})
        if len(rets_i) >= 2:
            arr_i = np.asarray(list(rets_i.values()), dtype=np.float64)
            std_i = float(np.std(arr_i, ddof=1))
            if math.isfinite(std_i) and std_i > _STD_EPS:
                matrix[i][i] = Decimal("1.0000")

        for j in range(i + 1, n):
            sym_j = ordered_symbols[j]
            rets_j = returns_by_symbol.get(sym_j, {})
            common_dates = sorted(set(rets_i.keys()) & set(rets_j.keys()))
            if len(common_dates) < 2:
                continue

            vec_i = np.asarray([rets_i[d] for d in common_dates], dtype=np.float64)
            vec_j = np.asarray([rets_j[d] for d in common_dates], dtype=np.float64)
            std_a = float(np.std(vec_i, ddof=1))
            std_b = float(np.std(vec_j, ddof=1))
            if not (
                math.isfinite(std_a)
                and math.isfinite(std_b)
                and std_a > _STD_EPS
                and std_b > _STD_EPS
            ):
                continue

            cov_ab = float(np.cov(vec_i, vec_j, ddof=1)[0, 1])
            if not math.isfinite(cov_ab):
                continue
            corr_val = _finite_q4(cov_ab / (std_a * std_b))
            matrix[i][j] = corr_val
            matrix[j][i] = corr_val

    return CorrelationMatrixDTO(symbols=ordered_symbols, matrix=matrix)


def compute_portfolio_risk_analytics(
    *,
    portfolio_id: str,
    base_currency: str,
    transactions: Sequence[TransactionLike],
    open_symbols: Sequence[str],
    symbol_currencies: Mapping[str, str],
    daily_closes: Mapping[str, Mapping[date, Decimal]],
    fx_history: Mapping[str, Mapping[date, Decimal]],
    current_total_value_base: Decimal,
    as_of: datetime,
    risk_free_rate_annual: Decimal = Decimal("0.05"),
    monte_carlo_simulations: int = 10_000,
    seed: int | None = None,
    max_staleness_days: int = 7,
    benchmark_symbol: str = "SPY",
) -> PortfolioRiskResponse:
    now_utc = _ensure_utc(as_of)
    rf_annual_pct = _norm_zero_2(q2(risk_free_rate_annual * _HUNDRED))
    sorted_open_symbols = sorted(set(open_symbols))

    if not transactions or not sorted_open_symbols:
        return PortfolioRiskResponse(
            portfolio_id=portfolio_id,
            base_currency=base_currency,
            benchmark_symbol=benchmark_symbol,
            as_of=int(now_utc.timestamp()),
            observation_days=0,
            risk_free_rate_annual_pct=rf_annual_pct,
            monte_carlo_simulations=monte_carlo_simulations,
            monte_carlo_seed=seed,
            correlation_matrix=CorrelationMatrixDTO(symbols=[], matrix=[]),
            cache_hit=False,
        )

    dated_curve = build_daily_equity_curve_dated(
        transactions=transactions,
        daily_closes=daily_closes,
        fx_history=fx_history,
        base_currency=base_currency,
        as_of=now_utc,
        max_staleness_days=max_staleness_days,
    )

    return_dates: list[tuple[date, date]] = []
    return_floats: list[float] = []
    for idx in range(1, len(dated_curve)):
        prev_date, prev_val, _ = dated_curve[idx - 1]
        curr_date, curr_val, net_flow = dated_curve[idx]
        if prev_val > _ZERO:
            ret_dec = (curr_val - prev_val - net_flow) / prev_val
            ret_f = float(ret_dec)
            if math.isfinite(ret_f):
                return_dates.append((prev_date, curr_date))
                return_floats.append(ret_f)

    observation_days = len(return_floats)
    max_drawdown_pct, annualized_volatility_pct = compute_risk_metrics(
        [(val, flow) for _, val, flow in dated_curve]
    )
    if max_drawdown_pct is not None:
        max_drawdown_pct = _norm_zero_2(max_drawdown_pct)
    if annualized_volatility_pct is not None:
        annualized_volatility_pct = _norm_zero_2(annualized_volatility_pct)

    sharpe_ratio: Decimal | None = None
    sortino_ratio: Decimal | None = None
    beta_vs_benchmark: Decimal | None = None
    historical_var_95_pct: Decimal | None = None
    historical_var_95_base: Decimal | None = None
    historical_var_99_pct: Decimal | None = None
    historical_var_99_base: Decimal | None = None
    monte_carlo_var_95_pct: Decimal | None = None
    monte_carlo_var_95_base: Decimal | None = None
    monte_carlo_var_99_pct: Decimal | None = None
    monte_carlo_var_99_base: Decimal | None = None

    if observation_days >= 2:
        r = np.asarray(return_floats, dtype=np.float64)
        mu = float(np.mean(r))
        std_r = float(np.std(r, ddof=1))
        rf_daily = float(risk_free_rate_annual) / _TRADING_DAYS_PER_YEAR

        if math.isfinite(mu) and math.isfinite(std_r) and std_r > _STD_EPS:
            sharpe = ((mu - rf_daily) / std_r) * math.sqrt(_TRADING_DAYS_PER_YEAR)
            sharpe_ratio = _finite_q2(sharpe)

        downside = np.minimum(0.0, r - rf_daily)
        downside_dev = float(np.sqrt(np.mean(downside**2)))
        if (
            math.isfinite(mu)
            and math.isfinite(std_r)
            and std_r > _STD_EPS
            and math.isfinite(downside_dev)
            and downside_dev > _STD_EPS
        ):
            sortino = ((mu - rf_daily) / downside_dev) * math.sqrt(_TRADING_DAYS_PER_YEAR)
            sortino_ratio = _finite_q2(sortino)

        bench_closes = daily_closes.get(benchmark_symbol)
        bench_pair = fx_pair_for("USD", base_currency)
        bench_fx = fx_history.get(bench_pair) if bench_pair is not None else None
        aligned_port: list[float] = []
        aligned_bench: list[float] = []

        for idx, (d_prev, d_curr) in enumerate(return_dates):
            px_prev = _latest_on_or_before(bench_closes, d_prev, max_staleness_days)
            px_curr = _latest_on_or_before(bench_closes, d_curr, max_staleness_days)
            if px_prev is None or px_curr is None or px_prev <= _ZERO or px_curr <= _ZERO:
                continue
            if bench_pair is None:
                fx_prev = _ONE
                fx_curr = _ONE
            else:
                maybe_fx_prev = _latest_on_or_before(bench_fx, d_prev, max_staleness_days)
                maybe_fx_curr = _latest_on_or_before(bench_fx, d_curr, max_staleness_days)
                if (
                    maybe_fx_prev is None
                    or maybe_fx_curr is None
                    or maybe_fx_prev <= _ZERO
                    or maybe_fx_curr <= _ZERO
                ):
                    continue
                fx_prev = maybe_fx_prev
                fx_curr = maybe_fx_curr

            bench_prev = px_prev * fx_prev
            bench_curr = px_curr * fx_curr
            if bench_prev > _ZERO:
                bench_ret = float((bench_curr - bench_prev) / bench_prev)
                if math.isfinite(bench_ret):
                    aligned_port.append(return_floats[idx])
                    aligned_bench.append(bench_ret)

        if len(aligned_port) >= 2:
            r_p = np.asarray(aligned_port, dtype=np.float64)
            r_b = np.asarray(aligned_bench, dtype=np.float64)
            var_b = float(np.var(r_b, ddof=1))
            if math.isfinite(var_b) and var_b > _STD_EPS:
                cov_pb = float(np.cov(r_p, r_b, ddof=1)[0, 1])
                if math.isfinite(cov_pb):
                    beta_vs_benchmark = _finite_q2(cov_pb / var_b)

        if current_total_value_base > _ZERO:
            var_95_frac = max(0.0, -float(np.percentile(r, 5)))
            var_99_frac = max(0.0, -float(np.percentile(r, 1)))
            historical_var_95_pct = _finite_q2(var_95_frac * 100.0)
            historical_var_95_base = _finite_q2_product(current_total_value_base, var_95_frac)
            historical_var_99_pct = _finite_q2(var_99_frac * 100.0)
            historical_var_99_base = _finite_q2_product(current_total_value_base, var_99_frac)

            if math.isfinite(mu) and math.isfinite(std_r) and std_r > _STD_EPS:
                rng = np.random.default_rng(seed)
                sim = rng.normal(loc=mu, scale=std_r, size=monte_carlo_simulations)
                mc_95_frac = max(0.0, -float(np.percentile(sim, 5)))
                mc_99_frac = max(0.0, -float(np.percentile(sim, 1)))
                monte_carlo_var_95_pct = _finite_q2(mc_95_frac * 100.0)
                monte_carlo_var_95_base = _finite_q2_product(current_total_value_base, mc_95_frac)
                monte_carlo_var_99_pct = _finite_q2(mc_99_frac * 100.0)
                monte_carlo_var_99_base = _finite_q2_product(current_total_value_base, mc_99_frac)

    min_tx_date = min(_ensure_utc(tx.executed_at).date() for tx in transactions)
    symbol_returns = _build_symbol_daily_returns(
        symbols=sorted_open_symbols,
        symbol_currencies=symbol_currencies,
        daily_closes=daily_closes,
        fx_history=fx_history,
        base_currency=base_currency,
        min_date=min_tx_date,
        max_date=now_utc.date(),
        max_staleness_days=max_staleness_days,
    )
    correlation_matrix = _compute_correlation_matrix(
        symbols=sorted_open_symbols,
        returns_by_symbol=symbol_returns,
    )

    return PortfolioRiskResponse(
        portfolio_id=portfolio_id,
        base_currency=base_currency,
        benchmark_symbol=benchmark_symbol,
        as_of=int(now_utc.timestamp()),
        observation_days=observation_days,
        risk_free_rate_annual_pct=rf_annual_pct,
        sharpe_ratio=sharpe_ratio,
        sortino_ratio=sortino_ratio,
        beta_vs_benchmark=beta_vs_benchmark,
        max_drawdown_pct=max_drawdown_pct,
        annualized_volatility_pct=annualized_volatility_pct,
        historical_var_95_pct=historical_var_95_pct,
        historical_var_95_base=historical_var_95_base,
        historical_var_99_pct=historical_var_99_pct,
        historical_var_99_base=historical_var_99_base,
        monte_carlo_var_95_pct=monte_carlo_var_95_pct,
        monte_carlo_var_95_base=monte_carlo_var_95_base,
        monte_carlo_var_99_pct=monte_carlo_var_99_pct,
        monte_carlo_var_99_base=monte_carlo_var_99_base,
        monte_carlo_simulations=monte_carlo_simulations,
        monte_carlo_seed=seed,
        correlation_matrix=correlation_matrix,
        cache_hit=False,
    )


class RiskEngine:
    def __init__(
        self,
        portfolio_repo: PortfolioRepo,
        fx_repo: FxRepo,
        portfolio_engine: PortfolioEngine,
        redis_client: Redis,
        settings: Settings,
    ) -> None:
        self._portfolio_repo = portfolio_repo
        self._fx_repo = fx_repo
        self._portfolio_engine = portfolio_engine
        self._redis = redis_client
        self._settings = settings

    @staticmethod
    def cache_key(portfolio_id: object, seed: int | None) -> str:
        seed_part = str(seed) if seed is not None else "none"
        return f"scryer:risk:{portfolio_id}:seed={seed_part}"

    async def compute_risk(
        self,
        portfolio_id: object,
        *,
        seed: int | None = None,
        as_of: datetime | None = None,
    ) -> PortfolioRiskResponse:
        parsed_id = portfolio_id if isinstance(portfolio_id, UUID) else UUID(str(portfolio_id))
        cache_key = self.cache_key(parsed_id, seed)

        try:
            cached_raw = await self._redis.get(cache_key)
        except Exception as exc:
            logger.warning("risk_cache_read_failed", key=cache_key, error=str(exc))
            cached_raw = None

        if cached_raw is not None:
            try:
                cached_model = PortfolioRiskResponse.model_validate_json(cached_raw)
                return cached_model.model_copy(update={"cache_hit": True})
            except Exception as exc:
                logger.warning("risk_cache_corrupt", key=cache_key, error=str(exc))

        portfolio = await self._portfolio_repo.get_portfolio_by_id(parsed_id)
        if portfolio is None:
            raise PortfolioNotFoundError(f"Portfolio {parsed_id} not found")

        now_utc = _ensure_utc(as_of) if as_of is not None else datetime.now(UTC)
        summary = await self._portfolio_engine.evaluate_portfolio(portfolio, as_of=now_utc)
        transactions = await self._portfolio_repo.get_transactions(parsed_id)
        asset_classes = {tx.symbol.strip().upper(): tx.asset_class for tx in transactions}
        open_positions = aggregate_positions(transactions, asset_classes=asset_classes)

        if not transactions or not open_positions:
            result = compute_portfolio_risk_analytics(
                portfolio_id=str(parsed_id),
                base_currency=portfolio.base_currency,
                transactions=transactions,
                open_symbols=[],
                symbol_currencies={},
                daily_closes={},
                fx_history={},
                current_total_value_base=summary.total_value_base,
                as_of=now_utc,
                risk_free_rate_annual=self._settings.risk_free_rate_annual,
                monte_carlo_simulations=self._settings.monte_carlo_simulations,
                seed=seed,
            )
        else:
            open_symbols = sorted(open_positions.keys())
            symbol_currencies = {sym: pos.currency for sym, pos in open_positions.items()}
            all_tx_symbols = sorted({tx.symbol.strip().upper() for tx in transactions})
            query_symbols = sorted(set(all_tx_symbols) | {"SPY"})

            all_pairs_set: set[str] = set()
            for tx in transactions:
                pair = fx_pair_for(tx.currency, portfolio.base_currency)
                if pair is not None:
                    all_pairs_set.add(pair)
            spy_pair = fx_pair_for("USD", portfolio.base_currency)
            if spy_pair is not None:
                all_pairs_set.add(spy_pair)
            all_pairs = sorted(all_pairs_set)

            min_tx_date = min(_ensure_utc(tx.executed_at).date() for tx in transactions)
            end_date = now_utc.date()

            daily_closes = await self._portfolio_repo.get_daily_closes(
                query_symbols,
                min_tx_date,
                end_date,
            )
            fx_history = await self._fx_repo.get_fx_history(
                all_pairs,
                min_tx_date,
                end_date,
            )

            latest_price_records = await self._portfolio_repo.get_latest_prices(
                sorted(set(open_symbols) | {"SPY"})
            )
            for sym, rec in latest_price_records.items():
                snap_date = _ensure_utc(rec.time).date()
                if snap_date <= end_date:
                    daily_closes.setdefault(sym, {}).setdefault(snap_date, rec.price)

            missing_open = [sym for sym in open_symbols if sym not in latest_price_records]
            if missing_open:
                if portfolio.is_demo:
                    raise MarketDataUnavailableError(missing_open)
                ordered_txs = sorted(
                    transactions,
                    key=lambda tx: (_ensure_utc(tx.executed_at), str(tx.id)),
                )
                latest_tx_by_sym = {tx.symbol.strip().upper(): tx for tx in ordered_txs}
                for sym in missing_open:
                    last_tx = latest_tx_by_sym[sym]
                    tx_date = _ensure_utc(last_tx.executed_at).date()
                    if tx_date <= end_date:
                        daily_closes.setdefault(sym, {}).setdefault(tx_date, last_tx.price)

            latest_fx_records = await self._fx_repo.get_latest_fx_rates(all_pairs)
            for fx_rec in latest_fx_records:
                fx_date = _ensure_utc(fx_rec.time).date()
                if fx_date <= end_date:
                    fx_history.setdefault(fx_rec.pair, {}).setdefault(fx_date, fx_rec.rate)

            result = await asyncio.to_thread(
                compute_portfolio_risk_analytics,
                portfolio_id=str(parsed_id),
                base_currency=portfolio.base_currency,
                transactions=transactions,
                open_symbols=open_symbols,
                symbol_currencies=symbol_currencies,
                daily_closes=daily_closes,
                fx_history=fx_history,
                current_total_value_base=summary.total_value_base,
                as_of=now_utc,
                risk_free_rate_annual=self._settings.risk_free_rate_annual,
                monte_carlo_simulations=self._settings.monte_carlo_simulations,
                seed=seed,
            )

        try:
            await self._redis.set(
                cache_key,
                result.model_dump_json(),
                ex=self._settings.risk_cache_ttl_seconds,
            )
        except Exception as exc:
            logger.warning("risk_cache_write_failed", key=cache_key, error=str(exc))

        return result
