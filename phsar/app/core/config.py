from pydantic_settings import BaseSettings, SettingsConfigDict


# No per-setting comments here: each setting's purpose, and the reason for its
# default, live in phsar/.env.example alone.
class Settings(BaseSettings):
    DB_USER: str
    DB_PASSWORD: str
    DB_HOST: str = "localhost"
    DB_PORT: int = 5432
    DB_NAME: str

    ADMIN_USERNAME: str
    ADMIN_PASSWORD: str

    GUEST_USERNAME: str | None = None
    GUEST_PASSWORD: str | None = None

    # Auth + search tokens
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 10
    SEARCH_SECRET_KEY: str
    CURRENT_SEARCH_API_VERSION: str = "v1.1.0"
    MAX_ITEMS: int = 5
    MAX_TOKEN_LENGTH: int = 1400

    # MyAnimeList official API v2
    MY_ANIME_LIST_CLIENT_ID: str
    MAL_BASE_URL: str = "https://api.myanimelist.net/v2"
    MAL_MIN_REQUEST_INTERVAL_S: float = 1.0

    # App
    DEBUG: bool = False
    CORS_ORIGINS: list[str] = ["http://localhost:5173"]
    APP_VERSION: str = "dev"

    # Backups
    BACKUP_DIR: str = "./backups"
    BACKUP_RESTORE_TIMEOUT_SECONDS: int = 600

    # Content pipeline jobs
    JOBS_CRON_TOKEN: str = ""
    JOBS_PER_USER_LIMIT: int = 4
    JOBS_DAILY_LIMIT: int = 50
    JOBS_SWEEP_MAX_PER_RUN: int = 500
    JOBS_SWEEP_ABORT_AFTER_CONSECUTIVE_FAILURES: int = 10
    JOBS_DEDUPE_HOURS: int = 24

    RELATION_BACKFILL_ON_STARTUP: bool = True

    model_config = SettingsConfigDict(env_file=".env")

settings = Settings()
