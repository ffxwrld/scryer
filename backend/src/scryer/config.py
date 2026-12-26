from decimal import Decimal

from pydantic import Field, model_validator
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
    anomaly_poll_interval_seconds: float = Field(default=30.0, gt=0.0, le=3600.0)
    anomaly_zscore_threshold: Decimal = Field(
        default=Decimal("3.0"), gt=Decimal("0"), le=Decimal("20")
    )
    anomaly_baseline_window: int = Field(default=30, ge=2, le=500)
    anomaly_min_samples: int = Field(default=20, ge=2, le=500)
    anomaly_cooldown_seconds: int = Field(default=900, ge=1, le=86400)
    portfolio_drawdown_alert_pct: Decimal = Field(
        default=Decimal("10.0"), gt=Decimal("0"), le=Decimal("100")
    )
    portfolio_concentration_alert_pct: Decimal = Field(
        default=Decimal("40.0"), gt=Decimal("0"), le=Decimal("100")
    )
    discord_webhook_url: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    webhook_timeout_seconds: float = Field(default=5.0, gt=0.0, le=30.0)
    sec_user_agent: str = "ScryerMarketIntel ops@scryer.local"
    sec_rate_limit_per_second: int = Field(default=8, ge=1, le=10)
    sec_poll_interval_seconds: float = Field(default=1800.0, gt=0.0, le=86400.0)
    sec_max_filings_per_cik: int = Field(default=10, ge=1, le=100)
    sec_cluster_window_days: int = Field(default=14, ge=1, le=90)
    sec_cluster_min_insiders: int = Field(default=2, ge=1, le=50)
    sec_cluster_min_value_usd: Decimal = Field(default=Decimal("50000"), ge=Decimal("0"))
    sec_submissions_base_url: str = "https://data.sec.gov"
    sec_archives_base_url: str = "https://www.sec.gov"

    # Anti-spoofing proxy trust
    trust_proxy_headers: bool = False

    # LLM Research Brief (v3.A)
    llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    llm_api_key: str | None = None
    llm_model: str = "gemini-2.5-flash"
    llm_timeout_seconds: float = Field(default=30.0, gt=0.0, le=120.0)
    llm_max_output_tokens: int = Field(default=1400, ge=256, le=4096)
    llm_brief_cache_ttl_seconds: int = Field(default=43_200, ge=60, le=86_400)
    llm_single_flight_lock_seconds: int = Field(default=45, ge=5, le=180)
    llm_per_ip_requests_per_hour: int = Field(default=10, ge=1, le=500)
    llm_daily_max_requests: int = Field(default=200, ge=1, le=100_000)
    llm_daily_budget_usd: Decimal = Field(default=Decimal("5.00"), ge=Decimal("0"))
    llm_input_cost_per_1m_usd: Decimal = Field(default=Decimal("0.15"), ge=Decimal("0"))
    llm_output_cost_per_1m_usd: Decimal = Field(default=Decimal("0.60"), ge=Decimal("0"))
    llm_cb_failure_threshold: int = Field(default=3, ge=1, le=20)
    llm_cb_cooldown_seconds: int = Field(default=300, ge=10, le=3600)
    llm_fetch_sec_filings_meta: bool = True

    # Auth & JWT / RBAC (v3.B)
    jwt_secret_key: str = "scryer_dev_jwt_secret_change_me_min_32_chars_0000"
    jwt_access_token_ttl_minutes: int = Field(default=15, ge=1, le=60)
    jwt_refresh_token_ttl_days: int = Field(default=7, ge=1, le=30)
    auth_cookie_name: str = "scryer_refresh_token"
    auth_rate_limit_max_attempts: int = Field(default=10, ge=1, le=500)
    auth_rate_limit_window_seconds: int = Field(default=900, ge=10, le=86400)

    @model_validator(mode="after")
    def _validate_production_secrets(self) -> "Settings":
        if self.app_env.strip().lower() == "production":
            secret = self.jwt_secret_key.strip()
            if (
                len(secret) < 32
                or secret == "scryer_dev_jwt_secret_change_me_min_32_chars_0000"
                or "change_me" in secret.lower()
            ):
                raise ValueError(
                    "JWT_SECRET_KEY must be at least 32 characters and not a "
                    "placeholder in production"
                )
        return self

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    @property
    def cookie_secure(self) -> bool:
        return self.is_production

    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def tracked_crypto_symbol_list(self) -> list[str]:
        return [s.strip().upper() for s in self.tracked_crypto_symbols.split(",") if s.strip()]

    def tracked_equity_symbol_list(self) -> list[str]:
        return [s.strip().upper() for s in self.tracked_equity_symbols.split(",") if s.strip()]

    def tracked_fx_currency_list(self) -> list[str]:
        return [c.strip().upper() for c in self.tracked_fx_currencies.split(",") if c.strip()]
