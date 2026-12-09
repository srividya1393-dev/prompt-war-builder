"""Application configuration loaded exclusively from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR.parent / "frontend"


class Settings(BaseSettings):
    """Runtime settings with safe defaults and zero hardcoded secrets."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    port: int = Field(default=8080, alias="PORT")
    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    environment: str = Field(default="development", alias="ENVIRONMENT")

    # Google AI / ADK
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="gemini-2.0-flash", alias="GEMINI_MODEL")

    # Google Maps
    google_maps_api_key: str = Field(default="", alias="GOOGLE_MAPS_API_KEY")

    # Google Firestore
    google_cloud_project: str = Field(default="", alias="GOOGLE_CLOUD_PROJECT")
    use_firestore: bool = Field(default=False, alias="USE_FIRESTORE")
    firestore_collection_prefix: str = Field(
        default="disaster_relief_", alias="FIRESTORE_COLLECTION_PREFIX"
    )

    # Weather caching (10 minutes = 600 seconds)
    weather_cache_ttl_seconds: int = Field(default=600, ge=60, le=3600)

    # Logistics limits
    max_delivery_distance_km: float = Field(
        default=1500.0, gt=0.0, le=5000.0, alias="MAX_DELIVERY_DISTANCE_KM"
    )

    # Security / CORS
    allowed_origins: str = Field(
        default="http://localhost:8080,http://127.0.0.1:8080",
        alias="ALLOWED_ORIGINS",
    )

    @property
    def cors_origins(self) -> List[str]:
        origins = [o.strip() for o in self.allowed_origins.split(",") if o.strip()]
        return origins or ["http://localhost:8080"]

    @property
    def has_gemini_key(self) -> bool:
        key = self.gemini_api_key.strip()
        return bool(key) and not key.startswith("your-")

    @property
    def has_google_maps_key(self) -> bool:
        key = self.google_maps_api_key.strip()
        return bool(key) and not key.startswith("your-")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
