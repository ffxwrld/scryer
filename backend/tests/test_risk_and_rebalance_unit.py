from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from scryer.config import Settings
from scryer.schemas.market import AssetClass
from scryer.schemas.portfolio import PortfolioPositionDTO, PortfolioSummaryResponse
from scryer.schemas.risk import CustomShocksDTO, StressScenario
from scryer.services.fx_repo import FxRateRecord
from scryer.services.portfolio_engine import (
    MarketDataUnavailableError,
    PortfolioEngine,
    RebalanceValidationError,
    StressTestValidationError,
    compute_tax_aware_rebalance,
    run_stress_test,
)
from scryer.services.portfolio_repo import LatestPriceRecord, PortfolioRecord, PortfolioTxRecord
from scryer.services.risk_engine import (
    _finite_q2,
    _finite_q4,
    compute_portfolio_risk_analytics,
)


def _make_summary(
    *,
    base_currency: str = "PLN",
    positions: list[PortfolioPositionDTO],
) -> PortfolioSummaryResponse:
    total_val = sum((p.market_value_base for p in positions), start=Decimal("0.00"))
    total_cost = sum((p.cost_basis_base for p in positions), start=Decimal("0.00"))
    total_fees = sum((p.fees_base for p in positions), start=Decimal("0.00"))
    asset_pnl = sum((p.asset_pnl_base for p in positions), start=Decimal("0.00"))
    fx_impact = sum((p.fx_impact_base for p in positions), start=Decimal("0.00"))
    total_pnl = sum((p.total_pnl_base for p in positions), start=Decimal("0.00"))
    return PortfolioSummaryResponse(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        name="Test Portfolio",
        base_currency=base_currency,
        as_of=1797190245,
        total_value_base=total_val,
        total_cost_basis_base=total_cost,
        total_fees_base=total_fees,
        total_pnl_base=total_pnl,
        total_pnl_pct=Decimal("0.00"),
        asset_pnl_base=asset_pnl,
        fx_impact_base=fx_impact,
        max_drawdown_pct=None,
        annualized_volatility_pct=None,
        has_stale_prices=False,
        positions=positions,
    )


def _pos(
    *,
    symbol: str,
    asset_class: AssetClass = "equity",
    currency: str = "USD",
    market_value_base: str,
    weight_pct: str = "50.00",
) -> PortfolioPositionDTO:
    mv = Decimal(market_value_base)
    return PortfolioPositionDTO(
        symbol=symbol,
        asset_class=asset_class,
        currency=currency,
        quantity=Decimal("10.00000000"),
        avg_entry_price=Decimal("100.00000000"),
        current_price=Decimal("100.00000000"),
        avg_entry_fx_rate=Decimal("4.00000000"),
        current_fx_rate=Decimal("4.00000000"),
        market_value_base=mv,
        cost_basis_base=mv,
        weight_pct=Decimal(weight_pct),
        asset_pnl_base=Decimal("0.00"),
        fx_impact_base=Decimal("0.00"),
        fees_base=Decimal("0.00"),
        total_pnl_base=Decimal("0.00"),
        total_pnl_pct=Decimal("0.00"),
        price_is_stale=False,
    )


@pytest.mark.parametrize(
    ("scenario", "expected_eq", "expected_cr", "expected_fx"),
    [
        ("gfc_2008", Decimal("-50.00"), Decimal("-70.00"), Decimal("25.00")),
        ("covid_2020", Decimal("-34.00"), Decimal("-50.00"), Decimal("10.00")),
        ("rate_shock_2022", Decimal("-25.00"), Decimal("-65.00"), Decimal("18.00")),
        ("fx_shock_usd_pln", Decimal("0.00"), Decimal("0.00"), Decimal("-15.00")),
    ],
)
def test_stress_test_presets_and_zero_remainder_decomposition(
    scenario: StressScenario,
    expected_eq: Decimal,
    expected_cr: Decimal,
    expected_fx: Decimal,
) -> None:
    summary = _make_summary(
        positions=[
            _pos(symbol="SPY", asset_class="equity", currency="USD", market_value_base="1000.33"),
            _pos(
                symbol="BTCUSDT",
                asset_class="crypto",
                currency="USDT",
                market_value_base="777.77",
            ),
            _pos(symbol="CDR", asset_class="equity", currency="PLN", market_value_base="555.55"),
        ]
    )
    res = run_stress_test(summary=summary, scenario=scenario, custom_shocks=None)

    assert res.applied_shocks.equity_shock_pct == expected_eq
    assert res.applied_shocks.crypto_shock_pct == expected_cr
    assert res.applied_shocks.fx_usd_pln_shock_pct == expected_fx

    assert res.asset_shock_impact_base + res.fx_shock_impact_base == res.total_impact_base
    assert res.stressed_total_value_base - res.current_total_value_base == res.total_impact_base

    by_sym = {p.symbol: p for p in res.positions}
    assert by_sym["SPY"].applied_asset_shock_pct == expected_eq
    assert by_sym["SPY"].applied_fx_shock_pct == expected_fx
    assert by_sym["BTCUSDT"].applied_asset_shock_pct == expected_cr
    # USDT normalizes to USD so FX shock applies
    assert by_sym["BTCUSDT"].applied_fx_shock_pct == expected_fx
    # PLN-denominated equity has 0.00% USD/PLN FX shock
    assert by_sym["CDR"].applied_asset_shock_pct == expected_eq
    assert by_sym["CDR"].applied_fx_shock_pct == Decimal("0.00")
    assert by_sym["CDR"].fx_shock_impact_base == Decimal("0.00")

    for pos in res.positions:
        assert pos.asset_shock_impact_base + pos.fx_shock_impact_base == pos.total_impact_base
        assert pos.stressed_value_base - pos.current_value_base == pos.total_impact_base


def test_stress_test_custom_zero_value_and_validation() -> None:
    empty_summary = _make_summary(positions=[])
    res_empty = run_stress_test(
        summary=empty_summary,
        scenario="custom",
        custom_shocks=CustomShocksDTO(
            equity_shock_pct=Decimal("-20.00"),
            crypto_shock_pct=Decimal("-40.00"),
            fx_usd_pln_shock_pct=Decimal("10.00"),
        ),
    )
    assert res_empty.current_total_value_base == Decimal("0.00")
    assert res_empty.total_impact_base == Decimal("0.00")
    assert res_empty.total_impact_pct == Decimal("0.00")

    zero_pos_summary = _make_summary(
        positions=[
            _pos(symbol="SPY", asset_class="equity", currency="USD", market_value_base="0.00")
        ]
    )
    res_zero = run_stress_test(summary=zero_pos_summary, scenario="gfc_2008")
    assert res_zero.positions[0].total_impact_pct == Decimal("0.00")
    assert res_zero.total_impact_pct == Decimal("0.00")

    # base_currency == USD -> no USD/PLN FX shock applied
    usd_summary = _make_summary(
        base_currency="USD",
        positions=[
            _pos(symbol="SPY", asset_class="equity", currency="USD", market_value_base="1000.00")
        ],
    )
    res_usd = run_stress_test(summary=usd_summary, scenario="fx_shock_usd_pln")
    assert res_usd.positions[0].applied_fx_shock_pct == Decimal("0.00")
    assert res_usd.fx_shock_impact_base == Decimal("0.00")

    # Validation failures
    with pytest.raises(StressTestValidationError):
        run_stress_test(summary=empty_summary, scenario="custom", custom_shocks=None)

    with pytest.raises(StressTestValidationError):
        run_stress_test(
            summary=empty_summary,
            scenario="gfc_2008",
            custom_shocks=CustomShocksDTO(
                equity_shock_pct=Decimal("-10.00"),
                crypto_shock_pct=Decimal("-10.00"),
                fx_usd_pln_shock_pct=Decimal("0.00"),
            ),
        )

    for bad_eq, bad_cr, bad_fx in [
        (Decimal("-100.01"), Decimal("0"), Decimal("0")),
        (Decimal("500.01"), Decimal("0"), Decimal("0")),
        (Decimal("0"), Decimal("-101"), Decimal("0")),
        (Decimal("0"), Decimal("0"), Decimal("-100.00")),
        (Decimal("0"), Decimal("0"), Decimal("500.01")),
    ]:
        with pytest.raises(StressTestValidationError):
            run_stress_test(
                summary=empty_summary,
                scenario="custom",
                custom_shocks=CustomShocksDTO(
                    equity_shock_pct=bad_eq,
                    crypto_shock_pct=bad_cr,
                    fx_usd_pln_shock_pct=bad_fx,
                ),
            )

    with pytest.raises(ValidationError):
        CustomShocksDTO(
            equity_shock_pct=Decimal("NaN"),
            crypto_shock_pct=Decimal("0"),
            fx_usd_pln_shock_pct=Decimal("0"),
        )


def test_tax_aware_rebalance_penny_exact_split_and_drift() -> None:
    # 100.00 / 3 equal-deficit split -> must sum to exact 100.00 (no sales, 0 tax events)
    empty_summary = _make_summary(positions=[])
    res_third = compute_tax_aware_rebalance(
        summary=empty_summary,
        new_deposit_base=Decimal("100.00"),
        target_weights={
            "AAA": Decimal("33.33"),
            "BBB": Decimal("33.33"),
            "CCC": Decimal("33.34"),
        },
    )
    assert res_third.tax_events_count == 0
    assert res_third.allocated_total_base == Decimal("100.00")
    assert sum((a.buy_amount_base for a in res_third.allocations), start=Decimal("0.00")) == (
        Decimal("100.00")
    )
    assert all(a.buy_amount_base >= Decimal("0.00") for a in res_third.allocations)

    # Exact 1/3 equal weights with 100.00 deposit where sum == 100 using repeating fractions
    res_100_3 = compute_tax_aware_rebalance(
        summary=empty_summary,
        new_deposit_base=Decimal("100.00"),
        target_weights={
            "AAA": Decimal("25.00"),
            "BBB": Decimal("25.00"),
            "CCC": Decimal("25.00"),
            "DDD": Decimal("25.00"),
        },
    )
    assert sum((a.buy_amount_base for a in res_100_3.allocations), start=Decimal("0.00")) == (
        Decimal("100.00")
    )

    # Overweight asset receives 0.00 (zero sales), underweight assets absorb entire deposit
    skewed_summary = _make_summary(
        positions=[
            _pos(symbol="SPY", market_value_base="9000.00", weight_pct="90.00"),
            _pos(symbol="NVDA", market_value_base="1000.00", weight_pct="10.00"),
        ]
    )
    res_skewed = compute_tax_aware_rebalance(
        summary=skewed_summary,
        new_deposit_base=Decimal("1000.00"),
        target_weights={
            "SPY": Decimal("50.00"),
            "NVDA": Decimal("25.00"),
            "QQQ": Decimal("25.00"),
        },
    )
    assert res_skewed.tax_events_count == 0
    assert res_skewed.allocated_total_base == Decimal("1000.00")
    by_sym = {a.symbol: a for a in res_skewed.allocations}
    assert by_sym["SPY"].buy_amount_base == Decimal("0.00")
    assert by_sym["NVDA"].buy_amount_base > Decimal("0.00")
    assert by_sym["QQQ"].buy_amount_base > Decimal("0.00")
    assert sum((a.buy_amount_base for a in res_skewed.allocations), start=Decimal("0.00")) == (
        Decimal("1000.00")
    )
    # Drift convention: current_weight_pct - target_weight_pct
    assert by_sym["SPY"].drift_before_pct == Decimal("40.00")
    assert by_sym["SPY"].drift_after_pct < by_sym["SPY"].drift_before_pct
    assert by_sym["QQQ"].drift_before_pct == Decimal("-25.00")
    assert by_sym["QQQ"].drift_after_pct > by_sym["QQQ"].drift_before_pct

    # Sub-penny remainder adjustment test: 100.01 across 3 deficits
    equal_summary = _make_summary(
        positions=[
            _pos(symbol="A", market_value_base="100.00"),
            _pos(symbol="B", market_value_base="100.00"),
            _pos(symbol="C", market_value_base="100.00"),
        ]
    )
    res_penny = compute_tax_aware_rebalance(
        summary=equal_summary,
        new_deposit_base=Decimal("0.01"),
        target_weights={"A": Decimal("33.33"), "B": Decimal("33.33"), "C": Decimal("33.34")},
    )
    assert sum((a.buy_amount_base for a in res_penny.allocations), start=Decimal("0.00")) == (
        Decimal("0.01")
    )


def test_tax_aware_rebalance_validation_errors() -> None:
    summary = _make_summary(positions=[_pos(symbol="SPY", market_value_base="1000.00")])

    # Invalid deposits (<= 0, sub-cent, NaN)
    bad_deposits = (
        Decimal("0"),
        Decimal("-50.00"),
        Decimal("0.001"),
        Decimal("0.004"),
        Decimal("NaN"),
    )
    for bad_dep in bad_deposits:
        with pytest.raises(RebalanceValidationError) as exc_info:
            compute_tax_aware_rebalance(
                summary=summary,
                new_deposit_base=bad_dep,
                target_weights={"SPY": Decimal("100.00")},
            )
        assert exc_info.value.error_code == "ERR_REBALANCE_INVALID_DEPOSIT"

    # Invalid weights: empty, sum != 100, negative, bad symbol, case-insensitive duplicate
    bad_weight_cases: list[dict[str, Decimal]] = [
        {},
        {"SPY": Decimal("99.99")},
        {"SPY": Decimal("100.01")},
        {"SPY": Decimal("-10.00"), "AAPL": Decimal("110.00")},
        {"": Decimal("100.00")},
        {"BAD SYMBOL!": Decimal("100.00")},
        {"SPY": Decimal("50.00"), "spy": Decimal("50.00")},
        {"SPY": Decimal("NaN")},
    ]
    for bad_weights in bad_weight_cases:
        with pytest.raises(RebalanceValidationError) as exc_info:
            compute_tax_aware_rebalance(
                summary=summary,
                new_deposit_base=Decimal("1000.00"),
                target_weights=bad_weights,
            )
        assert exc_info.value.error_code == "ERR_REBALANCE_INVALID_WEIGHTS"


@dataclass
class _StubPortfolioRepo:
    portfolio: PortfolioRecord
    transactions: list[PortfolioTxRecord]
    latest_prices: dict[str, LatestPriceRecord]

    async def get_demo_portfolio(self) -> PortfolioRecord | None:
        return self.portfolio if self.portfolio.is_demo else None

    async def get_portfolio_by_id(self, portfolio_id: UUID) -> PortfolioRecord | None:
        return self.portfolio if self.portfolio.id == portfolio_id else None

    async def get_transactions(self, portfolio_id: UUID) -> list[PortfolioTxRecord]:
        _ = portfolio_id
        return self.transactions

    async def get_latest_prices(self, symbols: list[str]) -> dict[str, LatestPriceRecord]:
        return {sym: self.latest_prices[sym] for sym in symbols if sym in self.latest_prices}

    async def get_daily_closes(
        self,
        symbols: list[str],
        start_date: object,
        end_date: object,
    ) -> dict[str, dict[object, Decimal]]:
        _ = (start_date, end_date)
        return {sym: {} for sym in symbols}


@dataclass
class _StubFxRepo:
    as_of: datetime

    async def get_latest_fx_rates(self, pairs: list[str]) -> list[FxRateRecord]:
        return [
            FxRateRecord(
                pair=p,
                base_currency=p.split("/")[0],
                quote_currency=p.split("/")[1],
                rate=Decimal("4.0000"),
                time=self.as_of,
                source="nbp",
            )
            for p in pairs
        ]

    async def get_fx_history(
        self,
        pairs: list[str],
        start_date: object,
        end_date: object,
    ) -> dict[str, dict[object, Decimal]]:
        _ = (start_date, end_date)
        return {p: {} for p in pairs}


@pytest.mark.asyncio
async def test_portfolio_engine_missing_candle_fallback_non_demo_vs_demo() -> None:
    as_of = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    pid = uuid4()
    txs = [
        PortfolioTxRecord(
            id=uuid4(),
            portfolio_id=pid,
            symbol="NEWCO",
            asset_class="equity",
            side="BUY",
            quantity=Decimal("2"),
            price=Decimal("100.00"),
            currency="USD",
            fx_rate_to_base=Decimal("4.00"),
            fee=Decimal("0"),
            executed_at=as_of - timedelta(days=5),
        ),
        PortfolioTxRecord(
            id=uuid4(),
            portfolio_id=pid,
            symbol="NEWCO",
            asset_class="equity",
            side="BUY",
            quantity=Decimal("3"),
            price=Decimal("125.00"),
            currency="USD",
            fx_rate_to_base=Decimal("4.00"),
            fee=Decimal("0"),
            executed_at=as_of - timedelta(hours=1),
        ),
    ]
    settings = Settings(enable_market_workers=False)

    # Non-demo portfolio falls back to latest transaction price and marks stale
    imported_portfolio = PortfolioRecord(
        id=pid,
        name="Imported XTB",
        base_currency="PLN",
        is_demo=False,
        created_at=as_of,
        source_broker="xtb",
    )
    engine_non_demo = PortfolioEngine(
        portfolio_repo=cast(Any, _StubPortfolioRepo(imported_portfolio, txs, {})),
        fx_repo=cast(Any, _StubFxRepo(as_of)),
        settings=settings,
    )
    summary = await engine_non_demo.evaluate_portfolio(imported_portfolio, as_of=as_of)
    assert summary.has_stale_prices is True
    assert len(summary.positions) == 1
    assert summary.positions[0].symbol == "NEWCO"
    assert summary.positions[0].current_price == Decimal("125.00000000")
    assert summary.positions[0].price_is_stale is True

    # Demo portfolio MUST still raise MarketDataUnavailableError (503)
    demo_portfolio = PortfolioRecord(
        id=pid,
        name="Demo",
        base_currency="PLN",
        is_demo=True,
        created_at=as_of,
        source_broker="demo",
    )
    engine_demo = PortfolioEngine(
        portfolio_repo=cast(Any, _StubPortfolioRepo(demo_portfolio, txs, {})),
        fx_repo=cast(Any, _StubFxRepo(as_of)),
        settings=settings,
    )
    with pytest.raises(MarketDataUnavailableError) as exc_info:
        await engine_demo.evaluate_portfolio(demo_portfolio, as_of=as_of)
    assert exc_info.value.symbols == ["NEWCO"]


@dataclass(frozen=True, slots=True)
class _FakeRiskTx:
    id: str
    symbol: str
    side: str
    quantity: Decimal
    price: Decimal
    currency: str
    fx_rate_to_base: Decimal
    fee: Decimal
    executed_at: datetime
    asset_class: AssetClass = "equity"


def test_risk_engine_analytics_sharpe_sortino_beta_corr_and_deterministic_mc_var() -> None:
    d0 = date(2026, 12, 1)
    days = [d0 + timedelta(days=i) for i in range(10)]

    # SPY in USD; POSA moves with SPY (+), POSC also moves with SPY (+), POSB moves opposite (-),
    # and FLAT has zero variance.
    spy_prices = [
        Decimal("500"),
        Decimal("510"),
        Decimal("495"),
        Decimal("515"),
        Decimal("505"),
        Decimal("525"),
        Decimal("518"),
        Decimal("530"),
        Decimal("522"),
        Decimal("540"),
    ]
    pos_a_prices = [
        Decimal("100"),
        Decimal("103"),
        Decimal("98"),
        Decimal("104"),
        Decimal("101"),
        Decimal("108"),
        Decimal("106"),
        Decimal("110"),
        Decimal("107"),
        Decimal("113"),
    ]
    pos_b_prices = [
        Decimal("100"),
        Decimal("98"),
        Decimal("102"),
        Decimal("97"),
        Decimal("100"),
        Decimal("95"),
        Decimal("97"),
        Decimal("93"),
        Decimal("96"),
        Decimal("91"),
    ]
    flat_prices = [Decimal("50")] * 10

    daily_closes: dict[str, dict[date, Decimal]] = {
        "SPY": dict(zip(days, spy_prices, strict=True)),
        "POSA": dict(zip(days, pos_a_prices, strict=True)),
        "POSB": dict(zip(days, pos_b_prices, strict=True)),
        "FLAT": dict(zip(days, flat_prices, strict=True)),
        # Future SPY price beyond as_of must not be used
        "FUTURE_UNUSED": {d0 + timedelta(days=20): Decimal("999")},
    }
    fx_history = {
        "USD/PLN": {
            d: Decimal("4.0000") + Decimal(idx % 3) * Decimal("0.0100")
            for idx, d in enumerate(days)
        }
    }

    txs = [
        _FakeRiskTx(
            id="1",
            symbol="POSA",
            side="BUY",
            quantity=Decimal("10"),
            price=Decimal("100"),
            currency="USD",
            fx_rate_to_base=Decimal("4.00"),
            fee=Decimal("0"),
            executed_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        ),
        _FakeRiskTx(
            id="2",
            symbol="POSB",
            side="BUY",
            quantity=Decimal("5"),
            price=Decimal("100"),
            currency="USD",
            fx_rate_to_base=Decimal("4.00"),
            fee=Decimal("0"),
            executed_at=datetime(2026, 12, 1, 10, 5, tzinfo=UTC),
        ),
        _FakeRiskTx(
            id="3",
            symbol="FLAT",
            side="BUY",
            quantity=Decimal("10"),
            price=Decimal("50"),
            currency="PLN",
            fx_rate_to_base=Decimal("1.00"),
            fee=Decimal("0"),
            executed_at=datetime(2026, 12, 1, 10, 10, tzinfo=UTC),
        ),
    ]

    as_of = datetime(2026, 12, 10, 18, 0, tzinfo=UTC)
    res_1 = compute_portfolio_risk_analytics(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        base_currency="PLN",
        transactions=txs,
        open_symbols=["POSA", "POSB", "FLAT"],
        symbol_currencies={"POSA": "USD", "POSB": "USD", "FLAT": "PLN"},
        daily_closes=daily_closes,
        fx_history=fx_history,
        current_total_value_base=Decimal("7000.00"),
        as_of=as_of,
        risk_free_rate_annual=Decimal("0.05"),
        monte_carlo_simulations=5000,
        seed=42,
    )
    res_2 = compute_portfolio_risk_analytics(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        base_currency="PLN",
        transactions=txs,
        open_symbols=["POSA", "POSB", "FLAT"],
        symbol_currencies={"POSA": "USD", "POSB": "USD", "FLAT": "PLN"},
        daily_closes=daily_closes,
        fx_history=fx_history,
        current_total_value_base=Decimal("7000.00"),
        as_of=as_of,
        risk_free_rate_annual=Decimal("0.05"),
        monte_carlo_simulations=5000,
        seed=42,
    )

    assert res_1.observation_days == 9
    assert res_1.sharpe_ratio is not None
    assert res_1.sortino_ratio is not None
    assert res_1.beta_vs_benchmark is not None
    assert res_1.max_drawdown_pct is not None and res_1.max_drawdown_pct <= Decimal("0.00")
    assert res_1.annualized_volatility_pct is not None
    assert res_1.annualized_volatility_pct > Decimal("0.00")

    # Deterministic MC VaR: same seed yields bit-for-bit identical Decimal strings, and 99% >= 95%
    assert res_1.monte_carlo_var_95_pct is not None
    assert res_1.monte_carlo_var_99_pct is not None
    assert res_1.monte_carlo_var_99_pct >= res_1.monte_carlo_var_95_pct
    assert res_1.monte_carlo_var_99_base is not None
    assert res_1.monte_carlo_var_95_base is not None
    assert res_1.monte_carlo_var_99_base >= res_1.monte_carlo_var_95_base
    assert format(res_1.monte_carlo_var_95_pct, "f") == format(
        cast(Decimal, res_2.monte_carlo_var_95_pct), "f"
    )
    assert format(res_1.monte_carlo_var_95_base, "f") == format(
        cast(Decimal, res_2.monte_carlo_var_95_base), "f"
    )
    assert format(res_1.monte_carlo_var_99_pct, "f") == format(
        cast(Decimal, res_2.monte_carlo_var_99_pct), "f"
    )
    assert format(res_1.monte_carlo_var_99_base, "f") == format(
        cast(Decimal, res_2.monte_carlo_var_99_base), "f"
    )

    # Correlation matrix: sorted symbols ["FLAT", "POSA", "POSB"]
    corr = res_1.correlation_matrix
    assert corr.symbols == ["FLAT", "POSA", "POSB"]
    # FLAT has zero variance -> entire row & diagonal must be None
    assert corr.matrix[0] == [None, None, None]
    assert corr.matrix[1][0] is None
    assert corr.matrix[2][0] is None
    # POSA and POSB diagonals are 1.0000, cross-correlation is negative
    assert corr.matrix[1][1] == Decimal("1.0000")
    assert corr.matrix[2][2] == Decimal("1.0000")
    assert corr.matrix[1][2] is not None and corr.matrix[1][2] < Decimal("0.0000")
    assert corr.matrix[1][2] == corr.matrix[2][1]


def test_risk_engine_zero_variance_no_lookahead_and_empty_guards() -> None:
    d0 = date(2026, 12, 1)
    days = [d0 + timedelta(days=i) for i in range(5)]
    txs = [
        _FakeRiskTx(
            id="1",
            symbol="FLAT",
            side="BUY",
            quantity=Decimal("10"),
            price=Decimal("100"),
            currency="PLN",
            fx_rate_to_base=Decimal("1.00"),
            fee=Decimal("0"),
            executed_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        )
    ]
    # Zero-variance returns -> Sharpe, Sortino, Beta, MC VaR, Correlation all None
    res_flat = compute_portfolio_risk_analytics(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        base_currency="PLN",
        transactions=txs,
        open_symbols=["FLAT"],
        symbol_currencies={"FLAT": "PLN"},
        daily_closes={
            "FLAT": {d: Decimal("100") for d in days},
            "SPY": {d: Decimal("500") for d in days},
        },
        fx_history={"USD/PLN": {d: Decimal("4.00") for d in days}},
        current_total_value_base=Decimal("1000.00"),
        as_of=datetime(2026, 12, 5, 18, 0, tzinfo=UTC),
        seed=42,
    )
    assert res_flat.sharpe_ratio is None
    assert res_flat.sortino_ratio is None
    assert res_flat.beta_vs_benchmark is None
    assert res_flat.monte_carlo_var_95_pct is None
    assert res_flat.monte_carlo_var_99_pct is None
    assert res_flat.correlation_matrix.matrix == [[None]]
    assert res_flat.max_drawdown_pct == Decimal("0.00")
    assert res_flat.annualized_volatility_pct == Decimal("0.00")
    assert not str(res_flat.max_drawdown_pct).startswith("-")

    # Strictly positive returns exceeding rf -> zero downside deviation -> sortino_ratio is None
    up_txs = [
        _FakeRiskTx(
            id="1",
            symbol="UP",
            side="BUY",
            quantity=Decimal("10"),
            price=Decimal("100"),
            currency="PLN",
            fx_rate_to_base=Decimal("1.00"),
            fee=Decimal("0"),
            executed_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
        )
    ]
    res_up = compute_portfolio_risk_analytics(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        base_currency="PLN",
        transactions=up_txs,
        open_symbols=["UP"],
        symbol_currencies={"UP": "PLN"},
        daily_closes={
            "UP": {
                days[0]: Decimal("100"),
                days[1]: Decimal("101"),
                days[2]: Decimal("103"),
                days[3]: Decimal("106"),
                days[4]: Decimal("110"),
            }
        },
        fx_history={},
        current_total_value_base=Decimal("1100.00"),
        as_of=datetime(2026, 12, 5, 18, 0, tzinfo=UTC),
        seed=42,
    )
    assert res_up.sharpe_ratio is not None and res_up.sharpe_ratio > Decimal("0.00")
    assert res_up.sortino_ratio is None

    # No look-ahead bias for Beta: SPY price only exists AFTER as_of -> beta must be None
    res_no_spy = compute_portfolio_risk_analytics(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        base_currency="PLN",
        transactions=up_txs,
        open_symbols=["UP"],
        symbol_currencies={"UP": "PLN"},
        daily_closes={
            "UP": {
                days[0]: Decimal("100"),
                days[1]: Decimal("102"),
                days[2]: Decimal("101"),
                days[3]: Decimal("104"),
            },
            "SPY": {
                date(2026, 12, 10): Decimal("500"),
                date(2026, 12, 11): Decimal("510"),
            },
        },
        fx_history={"USD/PLN": {d: Decimal("4.00") for d in days}},
        current_total_value_base=Decimal("1040.00"),
        as_of=datetime(2026, 12, 4, 18, 0, tzinfo=UTC),
        seed=42,
    )
    assert res_no_spy.beta_vs_benchmark is None

    # Empty transactions -> clean empty response
    res_empty = compute_portfolio_risk_analytics(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        base_currency="PLN",
        transactions=[],
        open_symbols=[],
        symbol_currencies={},
        daily_closes={},
        fx_history={},
        current_total_value_base=Decimal("0.00"),
        as_of=datetime(2026, 12, 4, 18, 0, tzinfo=UTC),
    )
    assert res_empty.observation_days == 0
    assert res_empty.correlation_matrix.symbols == []
    assert res_empty.correlation_matrix.matrix == []

    # Non-finite and negative-zero guards
    assert _finite_q2(float("nan")) is None
    assert _finite_q2(float("inf")) is None
    assert _finite_q2(float("-inf")) is None
    neg_zero = _finite_q2(-0.0001)
    assert neg_zero == Decimal("0.00") and not str(neg_zero).startswith("-")
    assert _finite_q4(float("nan")) is None
    assert _finite_q4(1.05) == Decimal("1.0000")
    assert _finite_q4(-1.05) == Decimal("-1.0000")

    # Positive correlation check between two co-moving assets
    pos_c_prices = [
        p * Decimal("2")
        for p in [
            Decimal("100"),
            Decimal("103"),
            Decimal("98"),
            Decimal("104"),
            Decimal("101"),
        ]
    ]
    pos_a_short = [
        Decimal("100"),
        Decimal("103"),
        Decimal("98"),
        Decimal("104"),
        Decimal("101"),
    ]
    res_pos_corr = compute_portfolio_risk_analytics(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        base_currency="PLN",
        transactions=[
            _FakeRiskTx(
                id="1",
                symbol="A",
                side="BUY",
                quantity=Decimal("1"),
                price=Decimal("100"),
                currency="PLN",
                fx_rate_to_base=Decimal("1.00"),
                fee=Decimal("0"),
                executed_at=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
            ),
            _FakeRiskTx(
                id="2",
                symbol="C",
                side="BUY",
                quantity=Decimal("1"),
                price=Decimal("200"),
                currency="PLN",
                fx_rate_to_base=Decimal("1.00"),
                fee=Decimal("0"),
                executed_at=datetime(2026, 12, 1, 10, 5, tzinfo=UTC),
            ),
        ],
        open_symbols=["A", "C"],
        symbol_currencies={"A": "PLN", "C": "PLN"},
        daily_closes={
            "A": dict(zip(days, pos_a_short, strict=True)),
            "C": dict(zip(days, pos_c_prices, strict=True)),
        },
        fx_history={},
        current_total_value_base=Decimal("303.00"),
        as_of=datetime(2026, 12, 5, 18, 0, tzinfo=UTC),
        seed=42,
    )
    assert res_pos_corr.correlation_matrix.matrix == [
        [Decimal("1.0000"), Decimal("1.0000")],
        [Decimal("1.0000"), Decimal("1.0000")],
    ]
