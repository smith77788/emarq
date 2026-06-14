from pydantic_settings import BaseSettings
from pydantic import ConfigDict
from typing import List


class Settings(BaseSettings):
    model_config = ConfigDict(env_file=".env", extra="ignore")

    BOT_TOKEN: str
    PAYMENT_PROVIDER_TOKEN: str = ""
    ADMIN_IDS: str = ""

    DATABASE_URL: str
    DATABASE_URL_SYNC: str = ""
    REDIS_URL: str = "redis://redis:6379/0"

    PRICE_1_MONTH: int = 29900
    PRICE_3_MONTHS: int = 69900
    PRICE_12_MONTHS: int = 199900
    CURRENCY: str = "RUB"

    LIBRIVOX_API_URL: str = "https://librivox.org/api/feed/audiobooks"
    ARCHIVE_API_URL: str = "https://archive.org/advancedsearch.php"
    GUTENBERG_API_URL: str = "https://gutendex.com/books"

    IMPORT_CONCURRENCY: int = 5
    RATE_LIMIT_REQUESTS: int = 20
    RATE_LIMIT_WINDOW: int = 60

    LOG_LEVEL: str = "INFO"

    FREE_ACCESS: bool = False  # если True — подписка не требуется

    @property
    def admin_ids_list(self) -> List[int]:
        if not self.ADMIN_IDS:
            return []
        return [int(x.strip()) for x in self.ADMIN_IDS.split(",") if x.strip()]


settings = Settings()
