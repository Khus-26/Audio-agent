from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import List
import dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict


CANONICAL_SLOTS: List[str] = [
    "09:00-11:00",
    "11:30-13:30",
    "14:00-16:00",
    "16:30-18:30",
]

SLOT_DESCRIPTIONS = {
    "09:00-11:00": "Morning (09:00 AM - 11:00 AM)",
    "11:30-13:30": "Late Morning (11:30 AM - 01:30 PM)",
    "14:00-16:00": "Afternoon (02:00 PM - 04:00 PM)",
    "16:30-18:30": "Evening (04:30 PM - 06:30 PM)",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    postgres_dsn: str = "postgresql://repair_admin:repair_pass_2026@localhost:5432/repair_scheduler"
    pg_pool_min_size: int = 1
    pg_pool_max_size: int = 10
    pg_connect_timeout_seconds: int = 3
    use_postgres_checkpointer: bool = False

    mongo_uri: str = "mongodb://repair_mongo:repair_mongo_2026@localhost:27017/?authSource=admin"
    mongo_db: str = "repair_voice_logs"

    llm_provider: str = "auto"
    llm_fast_model: str = "gpt-4o-mini"
    llm_reasoning_model: str = "gpt-4o-mini"
    groq_api_key: str = ""
    groq_reasoning_model: str = "openai/gpt-oss-120b"
    groq_fast_model: str = "openai/gpt-oss-20b"
    openai_api_key: str = ""
    google_api_key: str = ""
    ollama_base_url: str = ""
    ollama_model: str = "llama3.1:8b"

    langchain_tracing_v2: str = "true"
    langsmith_endpoint: str = "https://api.smith.langchain.com"
    langsmith_api_key: str = ""
    langsmith_project: str = "repair-voice-ai-agent"

    llm_timeout_seconds: float = 15.0
    llm_max_retries: int = 2
    max_cost_per_call_usd: float = 0.05
    max_call_retries: int = 1
    circuit_breaker_threshold: int = 2
    circuit_breaker_cooldown_seconds: float = 30.0

    # Security & API governance (Blueprint Section 5)
    api_auth_key: str = ""
    cors_origins: str = "http://localhost:8000,http://127.0.0.1:8000"
    rate_limit_enabled: bool = True
    rate_limit_per_minute: int = 120
    max_reply_chars: int = 2000
    max_ws_message_bytes: int = 16384
    session_ttl_seconds: int = 3600

    # Telephony & Webhook Security
    telephony_provider: str = "simulator"
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    twilio_verify_signature: bool = False

    # Outbound Platform Webhooks (Integration Design Section 3)
    outbound_webhook_url: str = ""
    outbound_webhook_secret: str = ""
    outbound_webhook_timeout_seconds: float = 5.0
    outbound_webhook_max_retries: int = 3

    # Observability
    log_level: str = "INFO"
    log_json: bool = True


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if env_path.exists():
        dotenv.load_dotenv(dotenv_path=env_path, override=False)
    else:
        dotenv.load_dotenv(override=False)
    return Settings()
