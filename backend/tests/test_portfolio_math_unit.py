from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, cast

import pytest

from scryer.domain.money import (
    CurrencyMismatchError,
    FxRate,
    InsufficientPositionError,
    Money,
    fx_pair_for,
    normalize_fx_currency,
    q2,
)
from scryer.schemas.market import AssetClass
from scryer.services.portfolio_engine import (
    FxSnapshot,
    PriceSnapshot,
    aggregate_positions,
    build_daily_equity_curve,
    compute_risk_metrics,
    evaluate_positions_summary,
)


@dataclass(frozen=True, slots=True)
class _FakeTx:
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


def test_money_rejects_float_bool_and_non_decimal() -> None:
    for invalid_amount in (1.23, 0.1, True, False, 100, "100.00", None):
        with pytest.raises(TypeError):
            Money(cast(Any, invalid_amount), "USD")

    m = Money(Decimal("10.00"), "USD")
    for invalid_factor in (1.5, True, 2, "2"):
        with pytest.raises(TypeError):
            m.multiply(cast(Any, invalid_factor))


def test_money_rejects_non_finite_and_invalid_currency() -> None:
    for non_finite in (Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")):
        with pytest.raises(ValueError):
            Money(non_finite, "PLN")

    for bad_currency in ("", "   ", "PL", "USDTT", "U1D"):
        with pytest.raises(ValueError):
            Money(Decimal("1.00"), bad_currency)

    normalized = Money(Decimal("10.00"), " usd ")
    assert normalized.currency == "USD"


def test_money_currency_mismatch_errors() -> None:
    usd = Money(Decimal("100.00"), "USD")
    pln = Money(Decimal("400.00"), "PLN")

    with pytest.raises(CurrencyMismatchError):
        _ = usd + pln
    with pytest.raises(CurrencyMismatchError):
        _ = usd - pln
    with pytest.raises(CurrencyMismatchError):
        _ = usd < pln
    with pytest.raises(CurrencyMismatchError):
        _ = usd <= pln
    with pytest.raises(CurrencyMismatchError):
        _ = usd > pln
    with pytest.raises(CurrencyMismatchError):
        _ = usd >= pln


def test_money_round_half_even_boundaries() -> None:
    assert Money(Decimal("2.5"), "PLN").quantize(Decimal("1")) == Money(Decimal("2"), "PLN")
    assert Money(Decimal("3.5"), "PLN").quantize(Decimal("1")) == Money(Decimal("4"), "PLN")
    assert Money(Decimal("10.005"), "PLN").quantize() == Money(Decimal("10.00"), "PLN")
    assert Money(Decimal("10.015"), "PLN").quantize() == Money(Decimal("10.02"), "PLN")
    assert Money(Decimal("-10.005"), "PLN").quantize() == Money(Decimal("-10.00"), "PLN")
    assert Money(Decimal("-10.015"), "PLN").quantize() == Money(Decimal("-10.02"), "PLN")
    assert q2(Decimal("10.005")) == Decimal("10.00")
    assert q2(Decimal("10.015")) == Decimal("10.02")


def test_fx_rate_validation_and_conversion() -> None:
    now_utc = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)
    fx = FxRate(
        base_currency="USD",
        quote_currency="PLN",
        rate=Decimal("4.0412"),
        timestamp_utc=now_utc,
        source="nbp",
    )

    converted = fx.convert(Money(Decimal("100.00"), "USD"))
    assert converted == Money(Decimal("404.120000"), "PLN")

    with pytest.raises(CurrencyMismatchError):
        fx.convert(Money(Decimal("100.00"), "EUR"))

    with pytest.raises(TypeError):
        FxRate("USD", "PLN", cast(Any, 4.0412), now_utc, "nbp")

    with pytest.raises(ValueError):
        FxRate("USD", "PLN", Decimal("0"), now_utc, "nbp")

    with pytest.raises(ValueError):
        FxRate("USD", "PLN", Decimal("4.04"), datetime(2026, 12, 19, 12, 0, 0), "nbp")

    warsaw_tz = timezone(timedelta(hours=1))
    with pytest.raises(ValueError):
        FxRate(
            "USD",
            "PLN",
            Decimal("4.04"),
            datetime(2026, 12, 19, 12, 0, 0, tzinfo=warsaw_tz),
            "nbp",
        )

    assert normalize_fx_currency("USDT") == "USD"
    assert normalize_fx_currency("usd") == "USD"
    assert fx_pair_for("PLN", "PLN") is None
    assert fx_pair_for("USDT", "PLN") == "USD/PLN"
    assert fx_pair_for("USD", "PLN") == "USD/PLN"
    assert fx_pair_for("EUR", "PLN") == "EUR/PLN"


def test_fx_attribution_equity_up_usd_down() -> None:
    as_of = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)
    txs = [
        _FakeTx(
            id="1",
            symbol="SPY",
            side="BUY",
            quantity=Decimal("10"),
            price=Decimal("500.00"),
            currency="USD",
            fx_rate_to_base=Decimal("4.20"),
            fee=Decimal("19.00"),
            executed_at=as_of - timedelta(days=30),
            asset_class="equity",
        )
    ]
    summary = evaluate_positions_summary(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        name="Demo",
        base_currency="PLN",
        transactions=txs,
        latest_prices={"SPY": PriceSnapshot(price=Decimal("550.00"), time=as_of)},
        latest_fx_rates={"USD/PLN": FxSnapshot(rate=Decimal("4.00"), time=as_of)},
        asset_classes={"SPY": "equity"},
        as_of=as_of,
    )

    assert len(summary.positions) == 1
    pos = summary.positions[0]
    assert pos.market_value_base == Decimal("22000.00")
    assert pos.cost_basis_base == Decimal("21000.00")
    assert pos.fees_base == Decimal("19.00")
    assert pos.asset_pnl_base == Decimal("2100.00")
    assert pos.fx_impact_base == Decimal("-1100.00")
    assert pos.total_pnl_base == Decimal("981.00")
    assert pos.total_pnl_pct == Decimal("4.67")
    assert pos.asset_pnl_base + pos.fx_impact_base - pos.fees_base == pos.total_pnl_base
    assert pos.market_value_base - pos.cost_basis_base - pos.fees_base == pos.total_pnl_base


def test_fx_attribution_equity_down_usd_up() -> None:
    as_of = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)
    txs = [
        _FakeTx(
            id="1",
            symbol="AAPL",
            side="BUY",
            quantity=Decimal("20"),
            price=Decimal("200.00"),
            currency="USD",
            fx_rate_to_base=Decimal("3.90"),
            fee=Decimal("15.00"),
            executed_at=as_of - timedelta(days=30),
            asset_class="equity",
        )
    ]
    summary = evaluate_positions_summary(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        name="Demo",
        base_currency="PLN",
        transactions=txs,
        latest_prices={"AAPL": PriceSnapshot(price=Decimal("180.00"), time=as_of)},
        latest_fx_rates={"USD/PLN": FxSnapshot(rate=Decimal("4.20"), time=as_of)},
        asset_classes={"AAPL": "equity"},
        as_of=as_of,
    )

    pos = summary.positions[0]
    assert pos.market_value_base == Decimal("15120.00")
    assert pos.cost_basis_base == Decimal("15600.00")
    assert pos.fees_base == Decimal("15.00")
    assert pos.asset_pnl_base == Decimal("-1560.00")
    assert pos.fx_impact_base == Decimal("1080.00")
    assert pos.total_pnl_base == Decimal("-495.00")
    assert pos.asset_pnl_base + pos.fx_impact_base - pos.fees_base == pos.total_pnl_base
    assert pos.market_value_base - pos.cost_basis_base - pos.fees_base == pos.total_pnl_base


def test_fx_attribution_zero_residual_under_half_cent_rounding() -> None:
    as_of = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)
    txs = [
        _FakeTx(
            id="1",
            symbol="MSFT",
            side="BUY",
            quantity=Decimal("3"),
            price=Decimal("100.005"),
            currency="USD",
            fx_rate_to_base=Decimal("4.005"),
            fee=Decimal("1.005"),
            executed_at=as_of - timedelta(days=5),
            asset_class="equity",
        )
    ]
    summary = evaluate_positions_summary(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        name="Demo",
        base_currency="PLN",
        transactions=txs,
        latest_prices={"MSFT": PriceSnapshot(price=Decimal("101.005"), time=as_of)},
        latest_fx_rates={"USD/PLN": FxSnapshot(rate=Decimal("4.015"), time=as_of)},
        asset_classes={"MSFT": "equity"},
        as_of=as_of,
    )

    pos = summary.positions[0]
    assert pos.asset_pnl_base + pos.fx_impact_base - pos.fees_base == pos.total_pnl_base
    assert pos.market_value_base - pos.cost_basis_base - pos.fees_base == pos.total_pnl_base
    assert summary.asset_pnl_base + summary.fx_impact_base - summary.total_fees_base == (
        summary.total_pnl_base
    )
    assert summary.total_value_base - summary.total_cost_basis_base - summary.total_fees_base == (
        summary.total_pnl_base
    )


def test_partial_sell_and_insufficient_position_error() -> None:
    t0 = datetime(2026, 10, 1, 12, 0, 0, tzinfo=UTC)
    txs = [
        _FakeTx(
            id="1",
            symbol="SPY",
            side="BUY",
            quantity=Decimal("10"),
            price=Decimal("100.00"),
            currency="USD",
            fx_rate_to_base=Decimal("4.00"),
            fee=Decimal("20.00"),
            executed_at=t0,
        ),
        _FakeTx(
            id="2",
            symbol="SPY",
            side="BUY",
            quantity=Decimal("10"),
            price=Decimal("120.00"),
            currency="USD",
            fx_rate_to_base=Decimal("4.20"),
            fee=Decimal("20.00"),
            executed_at=t0 + timedelta(days=1),
        ),
        _FakeTx(
            id="3",
            symbol="SPY",
            side="SELL",
            quantity=Decimal("5"),
            price=Decimal("130.00"),
            currency="USD",
            fx_rate_to_base=Decimal("4.10"),
            fee=Decimal("10.00"),
            executed_at=t0 + timedelta(days=2),
        ),
    ]

    open_pos = aggregate_positions(txs, asset_classes={"SPY": "equity"})
    spy = open_pos["SPY"]
    assert spy.quantity == Decimal("15")
    assert spy.quote_cost_raw == Decimal("1650.00")
    assert spy.base_cost_raw == Decimal("6780.00")
    assert spy.open_fees_raw == Decimal("30.00")

    oversell_txs = [
        *txs,
        _FakeTx(
            id="4",
            symbol="SPY",
            side="SELL",
            quantity=Decimal("16"),
            price=Decimal("130.00"),
            currency="USD",
            fx_rate_to_base=Decimal("4.10"),
            fee=Decimal("10.00"),
            executed_at=t0 + timedelta(days=3),
        ),
    ]
    with pytest.raises(InsufficientPositionError) as exc_info:
        aggregate_positions(oversell_txs, asset_classes={"SPY": "equity"})
    assert exc_info.value.symbol == "SPY"
    assert exc_info.value.requested == Decimal("16")
    assert exc_info.value.available == Decimal("15")

    full_sell_txs = [
        *txs,
        _FakeTx(
            id="4",
            symbol="SPY",
            side="SELL",
            quantity=Decimal("15"),
            price=Decimal("130.00"),
            currency="USD",
            fx_rate_to_base=Decimal("4.10"),
            fee=Decimal("10.00"),
            executed_at=t0 + timedelta(days=3),
        ),
    ]
    assert aggregate_positions(full_sell_txs) == {}


def test_fractional_crypto_usdt_to_usd_mapping_and_empty_transactions() -> None:
    as_of = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)

    empty_summary = evaluate_positions_summary(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        name="Empty",
        base_currency="PLN",
        transactions=[],
        latest_prices={},
        latest_fx_rates={},
        as_of=as_of,
    )
    assert empty_summary.total_value_base == Decimal("0.00")
    assert empty_summary.total_cost_basis_base == Decimal("0.00")
    assert empty_summary.total_pnl_base == Decimal("0.00")
    assert empty_summary.positions == []
    assert empty_summary.has_stale_prices is False
    assert empty_summary.max_drawdown_pct is None
    assert empty_summary.annualized_volatility_pct is None

    txs = [
        _FakeTx(
            id="1",
            symbol="BTCUSDT",
            side="BUY",
            quantity=Decimal("0.02500000"),
            price=Decimal("68500.00"),
            currency="USDT",
            fx_rate_to_base=Decimal("4.0450"),
            fee=Decimal("12.00"),
            executed_at=as_of - timedelta(days=10),
            asset_class="crypto",
        ),
        _FakeTx(
            id="2",
            symbol="ETHUSDT",
            side="BUY",
            quantity=Decimal("0.45000000"),
            price=Decimal("2650.00"),
            currency="USDT",
            fx_rate_to_base=Decimal("4.1350"),
            fee=Decimal("10.00"),
            executed_at=as_of - timedelta(days=5),
            asset_class="crypto",
        ),
    ]
    summary = evaluate_positions_summary(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        name="Crypto",
        base_currency="PLN",
        transactions=txs,
        latest_prices={
            "BTCUSDT": PriceSnapshot(price=Decimal("95000.00"), time=as_of),
            "ETHUSDT": PriceSnapshot(price=Decimal("3300.00"), time=as_of),
        },
        latest_fx_rates={"USD/PLN": FxSnapshot(rate=Decimal("4.0412"), time=as_of)},
        asset_classes={"BTCUSDT": "crypto", "ETHUSDT": "crypto"},
        as_of=as_of,
    )

    assert [p.symbol for p in summary.positions] == ["BTCUSDT", "ETHUSDT"]
    assert summary.positions[0].currency == "USDT"
    assert summary.positions[0].quantity == Decimal("0.02500000")
    assert summary.positions[0].current_fx_rate == Decimal("4.04120000")
    assert summary.positions[1].quantity == Decimal("0.45000000")
    weight_sum = sum(p.weight_pct for p in summary.positions)
    assert abs(weight_sum - Decimal("100.00")) <= Decimal("0.02")
    assert summary.asset_pnl_base + summary.fx_impact_base - summary.total_fees_base == (
        summary.total_pnl_base
    )


def test_separate_stale_thresholds_equity_96h_vs_crypto_15s() -> None:
    as_of = datetime(2026, 12, 19, 12, 0, 0, tzinfo=UTC)
    txs = [
        _FakeTx(
            id="1",
            symbol="SPY",
            side="BUY",
            quantity=Decimal("1"),
            price=Decimal("500"),
            currency="USD",
            fx_rate_to_base=Decimal("4.00"),
            fee=Decimal("0"),
            executed_at=as_of - timedelta(days=10),
            asset_class="equity",
        ),
        _FakeTx(
            id="2",
            symbol="BTCUSDT",
            side="BUY",
            quantity=Decimal("1"),
            price=Decimal("90000"),
            currency="USDT",
            fx_rate_to_base=Decimal("4.00"),
            fee=Decimal("0"),
            executed_at=as_of - timedelta(days=10),
            asset_class="crypto",
        ),
    ]

    # Equity 72h (fresh) + Crypto 10s (fresh)
    fresh = evaluate_positions_summary(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        name="Demo",
        base_currency="PLN",
        transactions=txs,
        latest_prices={
            "SPY": PriceSnapshot(price=Decimal("500"), time=as_of - timedelta(hours=72)),
            "BTCUSDT": PriceSnapshot(price=Decimal("90000"), time=as_of - timedelta(seconds=10)),
        },
        latest_fx_rates={"USD/PLN": FxSnapshot(rate=Decimal("4.00"), time=as_of)},
        asset_classes={"SPY": "equity", "BTCUSDT": "crypto"},
        as_of=as_of,
    )
    by_sym_fresh = {p.symbol: p for p in fresh.positions}
    assert by_sym_fresh["SPY"].price_is_stale is False
    assert by_sym_fresh["BTCUSDT"].price_is_stale is False
    assert fresh.has_stale_prices is False

    # Equity 97h (stale) + Crypto 16s (stale)
    stale = evaluate_positions_summary(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        name="Demo",
        base_currency="PLN",
        transactions=txs,
        latest_prices={
            "SPY": PriceSnapshot(price=Decimal("500"), time=as_of - timedelta(hours=97)),
            "BTCUSDT": PriceSnapshot(price=Decimal("90000"), time=as_of - timedelta(seconds=16)),
        },
        latest_fx_rates={"USD/PLN": FxSnapshot(rate=Decimal("4.00"), time=as_of)},
        asset_classes={"SPY": "equity", "BTCUSDT": "crypto"},
        as_of=as_of,
    )
    by_sym_stale = {p.symbol: p for p in stale.positions}
    assert by_sym_stale["SPY"].price_is_stale is True
    assert by_sym_stale["BTCUSDT"].price_is_stale is True
    assert stale.has_stale_prices is True


def test_risk_metrics_drawdown_volatility_and_cashflow_twr() -> None:
    dd, vol = compute_risk_metrics([Decimal("100"), Decimal("120"), Decimal("90"), Decimal("110")])
    assert dd == Decimal("-25.00")
    assert vol is not None and vol > Decimal("0.00")

    # < 2 returns -> annualized_volatility_pct must be None
    assert compute_risk_metrics([Decimal("100")]) == (None, None)
    dd_single, vol_single = compute_risk_metrics([Decimal("100"), Decimal("120")])
    assert dd_single == Decimal("0.00")
    assert vol_single is None

    # Flat curve -> 0.00% drawdown and 0.00% volatility
    assert compute_risk_metrics([Decimal("100"), Decimal("100"), Decimal("100")]) == (
        Decimal("0.00"),
        Decimal("0.00"),
    )

    # Cashflow-adjusted TWR: depositing 100 on day 2 must not inflate return/drawdown
    dd_cf, vol_cf = compute_risk_metrics(
        [
            (Decimal("100"), Decimal("0")),
            (Decimal("200"), Decimal("100")),
            (Decimal("200"), Decimal("0")),
        ]
    )
    assert dd_cf == Decimal("0.00")
    assert vol_cf == Decimal("0.00")


def test_daily_equity_curve_forward_fill_and_staleness_limit() -> None:
    d0 = date(2026, 12, 4)  # Friday
    txs = [
        _FakeTx(
            id="1",
            symbol="SPY",
            side="BUY",
            quantity=Decimal("10"),
            price=Decimal("500"),
            currency="USD",
            fx_rate_to_base=Decimal("4.00"),
            fee=Decimal("0"),
            executed_at=datetime(2026, 12, 4, 15, 0, tzinfo=UTC),
            asset_class="equity",
        ),
        _FakeTx(
            id="2",
            symbol="BTCUSDT",
            side="BUY",
            quantity=Decimal("1"),
            price=Decimal("90000"),
            currency="USDT",
            fx_rate_to_base=Decimal("4.00"),
            fee=Decimal("0"),
            # Future tx relative to Dec 5-6 must not leak into earlier days
            executed_at=datetime(2026, 12, 10, 12, 0, tzinfo=UTC),
            asset_class="crypto",
        ),
    ]

    daily_closes = {
        "SPY": {
            d0: Decimal("500"),
            date(2026, 12, 7): Decimal("510"),  # Monday (3 days after Friday, <= 7d)
            date(2026, 12, 16): Decimal("520"),  # 9 days after Dec 7 (> 7d for BTCUSDT)
        },
        "BTCUSDT": {
            date(2026, 12, 5): Decimal("90000"),  # Saturday (before BTC tx)
            date(2026, 12, 10): Decimal("90000"),
        },
    }
    fx_history = {
        "USD/PLN": {
            d0: Decimal("4.00"),  # Forward-filled on Dec 5, 7, 10 (within 7d)
            date(2026, 12, 10): Decimal("4.05"),
            # Missing on Dec 16 -> within 6d of Dec 10, OK for FX,
            # but BTCUSDT on Dec 16 is 6 days after Dec 10 (OK), wait let's test > 7d gap:
        }
    }

    curve = build_daily_equity_curve(
        transactions=txs,
        daily_closes=daily_closes,
        fx_history=fx_history,
        base_currency="PLN",
        as_of=datetime(2026, 12, 20, 12, 0, tzinfo=UTC),
        max_staleness_days=7,
    )
    # Included dates:
    # - Dec 4: SPY 10 * 500 * 4.00 = 20000 (flow 0)
    # - Dec 5: SPY forward-filled from Dec 4 (1d <= 7d) -> 20000; BTCUSDT not held yet!
    # - Dec 7: SPY 10 * 510 * 4.00 = 20400 (FX forward-filled from Dec 4, 3d <= 7d)
    # - Dec 10: SPY forward-filled (3d) + BTC held -> 10*510*4.05 + 1*90000*4.05 = 385155
    # - Dec 16: BTC held, latest close Dec 10 (6d <= 7d) -> included
    # - Dec 20 (as_of): BTC latest close Dec 10 (10d > 7d) -> excluded!
    assert len(curve) == 5
    assert curve[0] == (Decimal("20000"), Decimal("0"))
    assert curve[1] == (Decimal("20000"), Decimal("0"))  # Dec 5: no look-ahead for Dec 10 BTC tx
    assert curve[2] == (Decimal("20400"), Decimal("0"))  # Dec 7: FX forward-filled within 7d
    assert curve[3] == (Decimal("385155.00"), Decimal("360000"))  # Dec 10: BTC cashflow recorded
