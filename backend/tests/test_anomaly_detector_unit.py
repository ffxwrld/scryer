from __future__ import annotations

import asyncio
import json
import logging
import socket
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import httpx
import pytest

from scryer.schemas.anomaly import AnomalyEventDTO
from scryer.schemas.market import CandleDTO
from scryer.schemas.portfolio import PortfolioPositionDTO, PortfolioSummaryResponse
from scryer.services.anomaly_detector import (
    DetectedAnomaly,
    detect_candle_anomalies,
    detect_portfolio_anomalies,
)
from scryer.services.webhook_client import (
    SsrfValidationError,
    send_discord_alert,
    send_telegram_alert,
    validate_webhook_url,
)


def _make_candle(
    ts: int,
    *,
    close: str = "100.00",
    volume: str = "10.00",
    is_closed: bool = True,
) -> CandleDTO:
    px = Decimal(close)
    return CandleDTO(
        time=ts,
        open=px,
        high=px + Decimal("1.00"),
        low=px - Decimal("1.00"),
        close=px,
        volume=Decimal(volume),
        is_closed=is_closed,
    )


def _make_summary(
    *,
    as_of: int = 1797190245,
    max_drawdown_pct: str | None = "-5.00",
    positions: list[PortfolioPositionDTO] | None = None,
) -> PortfolioSummaryResponse:
    return PortfolioSummaryResponse(
        portfolio_id="00000000-0000-4000-8000-000000000001",
        name="Scryer Demo Portfolio (PLN)",
        base_currency="PLN",
        as_of=as_of,
        total_value_base=Decimal("100000.00"),
        total_cost_basis_base=Decimal("95000.00"),
        total_fees_base=Decimal("100.00"),
        total_pnl_base=Decimal("4900.00"),
        total_pnl_pct=Decimal("5.16"),
        asset_pnl_base=Decimal("4500.00"),
        fx_impact_base=Decimal("400.00"),
        max_drawdown_pct=Decimal(max_drawdown_pct) if max_drawdown_pct is not None else None,
        annualized_volatility_pct=Decimal("18.50"),
        has_stale_prices=False,
        positions=positions or [],
    )


def _make_position(symbol: str, weight_pct: str) -> PortfolioPositionDTO:
    return PortfolioPositionDTO(
        symbol=symbol,
        asset_class="equity",
        currency="USD",
        quantity=Decimal("10.00000000"),
        avg_entry_price=Decimal("100.00000000"),
        current_price=Decimal("105.00000000"),
        avg_entry_fx_rate=Decimal("4.00000000"),
        current_fx_rate=Decimal("4.05000000"),
        market_value_base=Decimal("42525.00"),
        cost_basis_base=Decimal("40000.00"),
        weight_pct=Decimal(weight_pct),
        asset_pnl_base=Decimal("2000.00"),
        fx_impact_base=Decimal("525.00"),
        fees_base=Decimal("0.00"),
        total_pnl_base=Decimal("2525.00"),
        total_pnl_pct=Decimal("6.31"),
        price_is_stale=False,
    )


def test_detect_candle_anomalies_zero_lookahead_and_volume_spike_math() -> None:
    t0 = 1797163200
    baseline_vols = [Decimal("100") + Decimal(i % 5) for i in range(30)]
    candles = [
        _make_candle(t0 + i * 60, close="100.00", volume=str(vol), is_closed=True)
        for i, vol in enumerate(baseline_vols)
    ]
    # Add an unclosed live candle after candidate -> must be ignored
    candidate_ts = t0 + 30 * 60
    candles.append(_make_candle(candidate_ts, close="100.00", volume="500.00", is_closed=True))
    candles.append(
        _make_candle(candidate_ts + 60, close="150.00", volume="9999.00", is_closed=False)
    )

    # Pass unsorted order to verify sorting invariant
    reversed_candles = list(reversed(candles))
    anomalies = detect_candle_anomalies(
        "btcusdt",
        reversed_candles,
        z_threshold=Decimal("3.0"),
        window=30,
        min_samples=20,
    )

    assert len(anomalies) == 1
    ev = anomalies[0]
    assert isinstance(ev, DetectedAnomaly)
    assert ev.symbol == "BTCUSDT"
    assert ev.anomaly_type == "VOLUME_SPIKE"
    assert ev.detected_at == datetime.fromtimestamp(candidate_ts, tz=UTC)
    assert ev.detected_at.microsecond == 0

    # Exact baseline stats computed strictly from [t-30 ... t-1], excluding candidate t
    expected_mean = sum(baseline_vols, Decimal("0")) / Decimal(30)
    expected_var = sum(((v - expected_mean) ** 2 for v in baseline_vols), Decimal("0")) / Decimal(
        29
    )
    expected_std = expected_var.sqrt()
    expected_z = ((Decimal("500.00") - expected_mean) / expected_std).quantize(Decimal("0.0001"))

    assert ev.baseline_mean == expected_mean.quantize(Decimal("0.00000001"))
    assert ev.baseline_std == expected_std.quantize(Decimal("0.00000001"))
    assert ev.z_score == expected_z
    assert ev.metric_value == Decimal("500.00000000")
    assert ev.severity == "CRITICAL"
    assert ev.metadata == {"candle_time": candidate_ts, "window": 30}


def test_detect_candle_anomalies_zero_std_and_min_samples_guard() -> None:
    t0 = 1797163200
    # Fewer than min_samples -> empty list
    short_candles = [_make_candle(t0 + i * 60, volume="100") for i in range(19)]
    short_candles.append(_make_candle(t0 + 19 * 60, volume="9999"))
    assert detect_candle_anomalies("BTCUSDT", short_candles, min_samples=20) == []

    # Constant baseline (std == 0) -> empty list, no ZeroDivisionError
    flat_candles = [_make_candle(t0 + i * 60, close="100.00", volume="50.00") for i in range(25)]
    flat_candles.append(_make_candle(t0 + 25 * 60, close="200.00", volume="5000.00"))
    assert detect_candle_anomalies("BTCUSDT", flat_candles, min_samples=20) == []


def test_detect_candle_anomalies_two_sided_price_move_and_severity_tiers() -> None:
    t0 = 1797163200
    # Build 22 candles -> 21 returns with small alternating moves (+1%, -1%) so std > 0
    base_candles: list[CandleDTO] = []
    px = Decimal("100.00")
    for i in range(22):
        if i > 0:
            factor = Decimal("1.01") if i % 2 == 1 else Decimal("0.99")
            px = (px * factor).quantize(Decimal("0.0001"))
        base_candles.append(_make_candle(t0 + i * 60, close=str(px), volume="10.00"))

    # Sharp UP move -> MEDIUM (3 < z < 4), HIGH (4 <= z < 5), CRITICAL (z >= 5)
    # Baseline returns alternate ~ +0.01 and -0.01 -> mean ~ 0, std ~ 0.0102
    up_medium = base_candles + [
        _make_candle(t0 + 22 * 60, close=str(px * Decimal("1.035")), volume="10.00")
    ]
    res_up_med = detect_candle_anomalies("AAPL", up_medium, window=21, min_samples=20)
    assert len(res_up_med) == 1
    assert res_up_med[0].anomaly_type == "PRICE_MOVE"
    assert res_up_med[0].severity == "MEDIUM"
    assert res_up_med[0].metadata["direction"] == "UP"

    up_high = base_candles + [
        _make_candle(t0 + 22 * 60, close=str(px * Decimal("1.045")), volume="10.00")
    ]
    res_up_high = detect_candle_anomalies("AAPL", up_high, window=21, min_samples=20)
    assert len(res_up_high) == 1
    assert res_up_high[0].severity == "HIGH"
    assert res_up_high[0].metadata["direction"] == "UP"

    # Sharp DOWN move -> CRITICAL (|z| >= 5, negative z_score)
    down_crit = base_candles + [
        _make_candle(t0 + 22 * 60, close=str(px * Decimal("0.93")), volume="10.00")
    ]
    res_down_crit = detect_candle_anomalies("AAPL", down_crit, window=21, min_samples=20)
    assert len(res_down_crit) == 1
    ev_down = res_down_crit[0]
    assert ev_down.anomaly_type == "PRICE_MOVE"
    assert ev_down.severity == "CRITICAL"
    assert ev_down.z_score is not None
    assert ev_down.z_score < Decimal("-5.0")
    assert ev_down.metric_value < Decimal("0")
    assert ev_down.metadata["direction"] == "DOWN"


def test_detect_portfolio_anomalies_drawdown_and_weight_drift() -> None:
    as_of_ts = 1797190245
    # Below thresholds -> none
    calm = _make_summary(
        as_of=as_of_ts,
        max_drawdown_pct="-9.99",
        positions=[_make_position("SPY", "39.99"), _make_position("AAPL", "30.00")],
    )
    assert detect_portfolio_anomalies(calm) == []
    assert detect_portfolio_anomalies(_make_summary(max_drawdown_pct=None)) == []

    # MEDIUM drawdown (10.0 <= 12.5 < 15.0) + HIGH concentration (62.0 >= 60)
    summary_med = _make_summary(
        as_of=as_of_ts,
        max_drawdown_pct="-12.50",
        positions=[_make_position(" spy ", "62.00"), _make_position("AAPL", "38.00")],
    )
    events = detect_portfolio_anomalies(summary_med)
    assert len(events) == 2

    dd = next(e for e in events if e.anomaly_type == "PORTFOLIO_DRAWDOWN")
    assert dd.symbol == "PORTFOLIO"
    assert dd.severity == "MEDIUM"
    assert dd.z_score is None
    assert dd.baseline_mean is None
    assert dd.baseline_std is None
    assert dd.metric_value == Decimal("12.50000000")
    assert dd.detected_at == datetime.fromtimestamp(as_of_ts, tz=UTC).replace(microsecond=0)
    assert dd.metadata["raw_max_drawdown_pct"] == "-12.50"

    wd = next(e for e in events if e.anomaly_type == "WEIGHT_DRIFT")
    assert wd.symbol == "SPY"
    assert wd.severity == "HIGH"
    assert wd.z_score is None
    assert wd.metric_value == Decimal("62.00000000")
    assert wd.detected_at == datetime.fromtimestamp(as_of_ts, tz=UTC).replace(microsecond=0)

    # HIGH drawdown (>= 15) and CRITICAL drawdown (>= 20) + CRITICAL weight drift (>= 75)
    high_dd = detect_portfolio_anomalies(_make_summary(max_drawdown_pct="-15.00"))
    assert high_dd[0].severity == "HIGH"
    crit_all = detect_portfolio_anomalies(
        _make_summary(
            max_drawdown_pct="-22.00",
            positions=[_make_position("BTCUSDT", "75.00")],
        )
    )
    assert {e.severity for e in crit_all} == {"CRITICAL"}


def _sample_event_dto() -> AnomalyEventDTO:
    return AnomalyEventDTO(
        id="11111111-1111-4111-8111-111111111111",
        detected_at=1797190245,
        symbol="BTCUSDT",
        anomaly_type="VOLUME_SPIKE",
        severity="HIGH",
        z_score=Decimal("4.2500"),
        metric_value=Decimal("500.00000000"),
        baseline_mean=Decimal("100.00000000"),
        baseline_std=Decimal("94.11764706"),
        metadata={"candle_time": 1797190200, "window": 30},
        delivery_status="PENDING",
    )


@pytest.mark.asyncio
async def test_webhook_ssrf_validation_and_async_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    def _forbid_sync_dns(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("Synchronous socket.getaddrinfo must never be called inside async def")

    monkeypatch.setattr(socket, "getaddrinfo", _forbid_sync_dns)
    loop = asyncio.get_running_loop()

    # Non-HTTPS, IP literals, unallowed hosts, credentials, non-443 ports, wrong paths
    bad_discord_urls = [
        "http://discord.com/api/webhooks/1/2",
        "https://127.0.0.1/api/webhooks/1/2",
        "https://169.254.169.254/latest/meta-data",
        "https://evil.example.com/api/webhooks/1/2",
        "https://user:pass@discord.com/api/webhooks/1/2",
        "https://discord.com:8443/api/webhooks/1/2",
        "https://discord.com/not-a-webhook",
    ]
    for url in bad_discord_urls:
        with pytest.raises(SsrfValidationError):
            await validate_webhook_url(url, provider="discord")

    # Hostnames resolving to private / loopback / link-local / mapped IPv6 / empty must fail
    for bad_ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "::1", "::ffff:127.0.0.1"):
        calls = 0

        async def _fake_bad_getaddrinfo(
            host: Any,
            port: Any,
            *_args: Any,
            _ip: str = bad_ip,
            **_kwargs: Any,
        ) -> list[tuple[Any, ...]]:
            nonlocal calls
            calls += 1
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (_ip, int(port or 443)))]

        monkeypatch.setattr(loop, "getaddrinfo", _fake_bad_getaddrinfo)
        with pytest.raises(SsrfValidationError):
            await validate_webhook_url(
                "https://discord.com/api/webhooks/123/secret", provider="discord"
            )
        assert calls == 1

    async def _fake_empty_getaddrinfo(*_args: Any, **_kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(loop, "getaddrinfo", _fake_empty_getaddrinfo)
    with pytest.raises(SsrfValidationError):
        await validate_webhook_url(
            "https://discord.com/api/webhooks/123/secret", provider="discord"
        )

    # Valid public DNS resolution succeeds for Discord and Telegram
    async def _fake_public_getaddrinfo(
        host: Any,
        port: Any,
        *_args: Any,
        **_kwargs: Any,
    ) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.232", int(port or 443)))]

    monkeypatch.setattr(loop, "getaddrinfo", _fake_public_getaddrinfo)
    validated_discord = await validate_webhook_url(
        "https://discord.com/api/webhooks/123/token",
        provider="discord",
    )
    assert validated_discord == "https://discord.com/api/webhooks/123/token"

    validated_tg = await validate_webhook_url(
        "https://api.telegram.org/bot123456:ABCdef/sendMessage",
        provider="telegram",
    )
    assert validated_tg == "https://api.telegram.org/bot123456:ABCdef/sendMessage"

    # Backslashes and dot-segment / percent-encoded path traversal must be rejected
    traversal_discord_urls = [
        "https://discord.com/api/webhooks/../evil",
        "https://discord.com/api/webhooks/123/../../evil",
        "https://discord.com/api/webhooks/%2e%2e/evil",
        "https://discord.com/api/webhooks/123\\evil",
        "https://discord.com/api/webhooks/%2e/evil",
    ]
    for url in traversal_discord_urls:
        with pytest.raises(SsrfValidationError):
            await validate_webhook_url(url, provider="discord")

    traversal_telegram_urls = [
        "https://api.telegram.org/bot123:abc/../../evil",
        "https://api.telegram.org/bot123:abc/%2e%2e/evil",
        "https://api.telegram.org/bot123:abc\\evil",
    ]
    for url in traversal_telegram_urls:
        with pytest.raises(SsrfValidationError):
            await validate_webhook_url(url, provider="telegram")

    # Bot token with URL delimiters, traversal, injection, control chars, or whitespace -> FAILED
    event = _sample_event_dto()
    http_called = False

    def _mock_tg_ok(_req: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_tg_ok)) as client:
        for bad_token in (
            "",
            "   ",
            "123/evil",
            "123\\evil",
            "123@evil",
            "123?x=1",
            "123#frag",
            "123%2e",
            "123;evil",
            "123&evil",
            "123..456",
            "123\x00456",
            "123\x1f456",
            "123\x7f456",
            "123\n456",
            "123 456",
        ):
            status = await send_telegram_alert(client, bad_token, "999", event)
            assert status == "FAILED"
    assert http_called is False


@pytest.mark.asyncio
async def test_webhook_client_delivery_statuses_and_redirect_blocking(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loop = asyncio.get_running_loop()

    async def _fake_public_getaddrinfo(
        host: Any,
        port: Any,
        *_args: Any,
        **_kwargs: Any,
    ) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.232", int(port or 443)))]

    monkeypatch.setattr(loop, "getaddrinfo", _fake_public_getaddrinfo)
    event = _sample_event_dto()

    # 1. Valid 2xx Discord & Telegram -> SENT
    captured_requests: list[tuple[str, dict[str, Any]]] = []

    def _ok_handler(request: httpx.Request) -> httpx.Response:
        captured_requests.append((str(request.url), json.loads(request.content.decode("utf-8"))))
        return httpx.Response(204 if "discord" in str(request.url) else 200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_ok_handler)) as client:
        discord_status = await send_discord_alert(
            client,
            "https://discord.com/api/webhooks/111/secret-token",
            event,
        )
        tg_status = await send_telegram_alert(
            client,
            "123456:valid-token",
            "-10012345",
            event,
        )

    assert discord_status == "SENT"
    assert tg_status == "SENT"
    assert len(captured_requests) == 2

    # 2. 3xx redirect must NOT be followed and must return FAILED
    redirect_calls = 0

    def _redirect_handler(_request: httpx.Request) -> httpx.Response:
        nonlocal redirect_calls
        redirect_calls += 1
        return httpx.Response(
            302,
            headers={"Location": "http://169.254.169.254/latest/meta-data"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_redirect_handler)) as client:
        redir_status = await send_discord_alert(
            client,
            "https://discord.com/api/webhooks/111/secret-token",
            event,
        )
    assert redir_status == "FAILED"
    assert redirect_calls == 1

    # 3. 4xx/5xx -> FAILED
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _req: httpx.Response(500))
    ) as client:
        err_status = await send_telegram_alert(client, "123456:valid-token", "-10012345", event)
    assert err_status == "FAILED"

    # 4. SSRF URL passed directly to send_discord_alert -> FAILED without issuing HTTP call
    http_called = False

    def _never_called(_req: httpx.Request) -> httpx.Response:
        nonlocal http_called
        http_called = True
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_never_called)) as client:
        ssrf_status = await send_discord_alert(
            client,
            "https://127.0.0.1/api/webhooks/1/2",
            event,
        )
    assert ssrf_status == "FAILED"
    assert http_called is False


@pytest.mark.asyncio
async def test_webhook_client_redacts_secrets_from_httpx_info_logs(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    loop = asyncio.get_running_loop()

    async def _fake_public_getaddrinfo(
        host: Any,
        port: Any,
        *_args: Any,
        **_kwargs: Any,
    ) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("162.159.135.232", int(port or 443)))]

    monkeypatch.setattr(loop, "getaddrinfo", _fake_public_getaddrinfo)
    event = _sample_event_dto()
    discord_secret = "987654321/super-secret-discord-token"
    tg_token = "123456789:MY_SECRET_TG_TOKEN"
    tg_chat_id = "-10099887766"

    with caplog.at_level(logging.INFO, logger="httpx"):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _req: httpx.Response(200, json={"ok": True}))
        ) as client:
            d_status = await send_discord_alert(
                client,
                f"https://discord.com/api/webhooks/{discord_secret}",
                event,
            )
            t_status = await send_telegram_alert(
                client,
                tg_token,
                tg_chat_id,
                event,
            )

    assert d_status == "SENT"
    assert t_status == "SENT"
    assert "/api/webhooks/[REDACTED]" in caplog.text
    assert "/bot[REDACTED]" in caplog.text
    assert "super-secret-discord-token" not in caplog.text
    assert "987654321" not in caplog.text
    assert tg_token not in caplog.text
    assert tg_chat_id not in caplog.text
