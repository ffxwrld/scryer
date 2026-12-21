from decimal import Decimal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "scryer-backend"
    app_env: str = "development"
    log_level: str = "INFO"
    database_url: str = "postgresql+asyncpg://scryer:scryer_dev_change_me@localhost:5432/scryer"
    redis_url: str = "redis://localhost:6379/0"
    cors_origins: str = (
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8080,http://127.0.0.1:8080"
    )
    health_check_timeout_seconds: float = Field(default=2.0, gt=0.0, le=10.0)
    binance_ws_url: str = "wss://stream.binance.com:9443/stream"
    binance_rest_url: str = "https://api.binance.com"
    tracked_crypto_symbols: str = "BTCUSDT,ETHUSDT"
    backfill_limit: int = Field(default=500, ge=1, le=1000)
    ws_heartbeat_seconds: float = Field(default=15.0, gt=0.0, le=120.0)
    feed_stale_threshold_seconds: float = Field(default=15.0, gt=0.0, le=300.0)
    equity_stale_threshold_hours: float = Field(default=96.0, gt=0.0, le=336.0)
    fx_stale_threshold_hours: float = Field(default=96.0, gt=0.0, le=336.0)
    daily_backfill_limit: int = Field(default=200, ge=1, le=1000)
    tracked_equity_symbols: str = "SPY,AAPL,MSFT,NVDA"
    tracked_fx_currencies: str = "USD,EUR"
    nbp_api_url: str = "https://api.nbp.pl/api/exchangerates"
    yahoo_chart_url: str = "https://query1.finance.yahoo.com/v8/finance/chart"
    yahoo_user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
    stooq_csv_url: str = "https://stooq.com/q/d/l/"
    equity_poll_interval_seconds: float = Field(default=60.0, gt=0.0, le=3600.0)
    fx_poll_interval_seconds: float = Field(default=900.0, gt=0.0, le=86400.0)
    enable_market_workers: bool = True
    risk_free_rate_annual: Decimal = Field(
        default=Decimal("0.05"), ge=Decimal("0"), le=Decimal("1")
    )
    risk_cache_ttl_seconds: int = Field(default=60, ge=1, le=3600)
    csv_max_upload_bytes: int = Field(default=2_097_152, ge=1024, le=10_485_760)
    monte_carlo_simulations: int = Field(default=10_000, ge=100, le=100_000)

    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def tracked_crypto_symbol_list(self) -> list[str]:
        return [s.strip().upper() for s in self.tracked_crypto_symbols.split(",") if s.strip()]

    def tracked_equity_symbol_list(self) -> list[str]:
        return [s.strip().upper() for s in self.tracked_equity_symbols.split(",") if s.strip()]

    def tracked_fx_currency_list(self) -> list[str]:
        return [c.strip().upper() for c in self.tracked_fx_currencies.split(",") if c.strip()]
