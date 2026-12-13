"""Configuration for the Dispatch, Concierge, and Key Guard Agents service."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    DATABASE_URL: str = (
        "postgresql+asyncpg://hotel_admin:hotel_local_dev_pw@postgres:5432/hotel_db"
    )
    MONGO_URI: str = "mongodb://mongodb:27017"
    MONGO_DB: str = "hotel_logs"
    KAFKA_BOOTSTRAP_SERVERS: str = "redpanda:9092"
    BFF_URL: str = "http://bff:8000"
    INTERNAL_SERVICE_KEY: str = "dev-internal-service-key"

    # Optional Gemini LLM; deterministic tool-calling fallback runs if blank
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "gemini-2.5-flash"


settings = Settings()
