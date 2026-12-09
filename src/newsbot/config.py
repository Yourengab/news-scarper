"""Configuration loader for Newsbot."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field


class GlobalConfig(BaseModel):
    """Global pipeline parameters."""

    db_path: str = "history.db"
    user_agent: str = "newsbot/1.0 (+https://github.com/yourengab/scraping-bot)"
    default_delay_seconds: float = 3.0
    max_retries: int = 3
    timeout_seconds: float = 20.0
    dedup_window_days: int = 7
    min_content_chars: int = 300
    default_max_per_run: int = 4


class CategoryConfig(BaseModel):
    """Keyword configuration for a category."""

    keywords: list[str] = Field(default_factory=list)


class SourceConfig(BaseModel):
    """RSS source configuration."""

    name: str
    feed_url: str
    language: str = "EN"
    category: str = "tech"
    enabled: bool = True
    max_per_run: int | None = None
    delay_seconds: float | None = None


class NotificationConfig(BaseModel):
    """Notification credentials loaded from environment variables."""

    ntfy_url: str = ""
    ntfy_topic: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_to: str = ""


class OllamaConfig(BaseModel):
    """Local Ollama AI summarization configuration."""

    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen3:4b"
    timeout: float = 180.0
    num_ctx: int = Field(default=4096, gt=0)
    num_predict: int = Field(default=300, gt=0)


class AppConfig(BaseModel):
    """Root application configuration."""

    global_cfg: GlobalConfig = Field(default_factory=GlobalConfig, alias="global")
    categories: dict[str, CategoryConfig] = Field(default_factory=dict)
    sources: list[SourceConfig] = Field(default_factory=list)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)
    ollama: OllamaConfig = Field(default_factory=OllamaConfig)

    model_config = {"populate_by_name": True}


def load_config(
    config_path: str | Path = "config/config.yaml",
    env_path: str | Path = ".env",
) -> AppConfig:
    """Load YAML configuration and environment variables."""
    load_dotenv(dotenv_path=env_path, override=False)

    path = Path(config_path)
    if not path.exists():
        raise FileNotFoundError(f"Config file not found: {path}")

    with path.open("r", encoding="utf-8") as f:
        raw: dict[str, Any] = yaml.safe_load(f) or {}

    notifications = NotificationConfig(
        ntfy_url=os.getenv("NTFY_URL", ""),
        ntfy_topic=os.getenv("NTFY_TOPIC", ""),
        smtp_host=os.getenv("SMTP_HOST", ""),
        smtp_port=int(os.getenv("SMTP_PORT", "587") or "587"),
        smtp_user=os.getenv("SMTP_USER", ""),
        smtp_password=os.getenv("SMTP_PASSWORD", ""),
        smtp_from=os.getenv("SMTP_FROM", ""),
        smtp_to=os.getenv("SMTP_TO", ""),
    )

    ollama = OllamaConfig(
        base_url=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434"),
        model=os.getenv("OLLAMA_MODEL", "qwen3:4b"),
        timeout=float(os.getenv("OLLAMA_TIMEOUT", "180") or "180"),
        num_ctx=int(os.getenv("OLLAMA_NUM_CTX", "4096") or "4096"),
        num_predict=int(os.getenv("OLLAMA_NUM_PREDICT", "300") or "300"),
    )

    return AppConfig(**raw, notifications=notifications, ollama=ollama)
