from pydantic_settings import BaseSettings
from functools import lru_cache


class Settings(BaseSettings):
    helo_domain: str = "mail.yourvps.com"
    smtp_from: str = "verify@yourvps.com"

    redis_url: str = "redis://localhost:6379/0"
    database_url: str = "postgresql+asyncpg://user:password@localhost:5432/email_enrichment"

    smtp_concurrency: int = 20
    smtp_timeout: int = 8
    smtp_max_retries: int = 2
    smtp_rate_limit_delay: float = 0.5

    scraper_timeout: int = 10
    scraper_max_pages: int = 5
    search_delay: float = 2.0

    cache_ttl_domain_pattern: int = 86400
    cache_ttl_verified_email: int = 604800

    log_level: str = "INFO"

    class Config:
        env_file = ".env"


@lru_cache
def get_settings() -> Settings:
    return Settings()
