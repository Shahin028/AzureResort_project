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

    # Optional Gemini LLM (supports GEMINI_API_KEY or LLM_API_KEY; falls back cleanly if blank)
    GEMINI_API_KEY: str = ""
    LLM_API_KEY: str = ""
    LLM_MODEL: str = "gemini-3.5-flash-lite"

    def resolved_gemini_api_key(self) -> str:
        return (self.GEMINI_API_KEY or self.LLM_API_KEY).strip()

    def resolved_gemini_model(self) -> str:
        model = (self.LLM_MODEL or "gemini-3.5-flash-lite").strip()
        if any(model.startswith(p) for p in ("gemini-2.5", "gemini-2.0", "gemini-1.5")):
            return "gemini-3.5-flash-lite"
        return model


settings = Settings()
