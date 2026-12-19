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
    enable_market_workers: bool = True

    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    def tracked_crypto_symbol_list(self) -> list[str]:
        return [s.strip().upper() for s in self.tracked_crypto_symbols.split(",") if s.strip()]
