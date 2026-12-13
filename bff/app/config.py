"""Centralized configuration for the SHA VILLA Resort BFF."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    ENVIRONMENT: str = "production"
    CORS_ORIGINS: str = (
        "http://localhost:8081,http://localhost:8082,http://127.0.0.1:8081,http://127.0.0.1:8082"
    )

    # PostgreSQL (Supabase or local Postgres)
    DATABASE_URL: str = (
        "postgresql+asyncpg://hotel_admin:hotel_local_dev_pw@postgres:5432/hotel_db"
    )

    # MongoDB
    MONGO_URI: str = "mongodb://mongodb:27017"
    MONGO_DB: str = "hotel_logs"

    # Redis
    REDIS_URL: str = "redis://redis:6379/0"
    REDIS_CACHE_TTL_SECONDS: int = 30

    # Streaming / CDC
    KAFKA_BOOTSTRAP_SERVERS: str = "redpanda:9092"
    CDC_MODE: str = "debezium"

    # Security & Digital Room Key
    JWT_SECRET: str = "replace_with_32_plus_char_local_jwt_secret"
    JWT_ALGORITHM: str = "HS256"
    DIGITAL_KEY_TTL_HOURS: int = 24
    ID_ENCRYPTION_KEY: str = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
    ENCRYPTED_IDS_DIR: str = "/app/encrypted_ids"
    INTERNAL_SERVICE_KEY: str = "replace_with_internal_service_key"
    ENABLE_DEV_TOKEN_ENDPOINT: bool = False
    EXPOSE_DEV_OTP: bool = False

    # Optional SMTP for real OTP verification emails
    SMTP_HOST: str = ""
    SMTP_PORT: int = 587
    SMTP_USER: str = ""
    SMTP_PASS: str = ""
    SMTP_FROM: str = "no-reply@shavilla.resort"

    # Alert thresholds (mirrored as Prometheus gauges for Alertmanager rules)
    SERVICE_UNASSIGNED_ALERT_MINUTES: int = 15
    ORDER_UNACCEPTED_ALERT_MINUTES: int = 10
    POOL_OCCUPANCY_ALERT_PCT: int = 90

    # Downstream services
    BFF_PORT: int = 8000
    AGENTS_URL: str = "http://agents:8001"
    PMS_MOCK_URL: str = "http://pms-mock:8002"
    PMS_OFFLINE_SIMULATE: bool = False

    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]


settings = Settings()
