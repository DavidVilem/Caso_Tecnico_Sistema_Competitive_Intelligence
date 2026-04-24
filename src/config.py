"""Configuración central del sistema.

Fuente única de verdad para settings. Ningún otro módulo lee os.environ
directamente — todos importan `settings` desde aquí.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parent.parent
load_dotenv(ROOT_DIR / ".env")


class ScrapingMode(str, Enum):
    LIVE = "LIVE"
    MOCK = "MOCK"
    HYBRID = "HYBRID"


@dataclass(frozen=True)
class Settings:
    """Configuración inmutable cargada una vez en import-time."""

    # --- Modo ---
    mode: ScrapingMode = field(
        default_factory=lambda: ScrapingMode(os.getenv("SCRAPING_MODE", "MOCK").upper())
    )

    # --- Paths ---
    data_dir: Path = field(
        default_factory=lambda: ROOT_DIR / os.getenv("DATA_DIR", "data")
    )
    db_path: Path = field(
        default_factory=lambda: ROOT_DIR / os.getenv("DB_PATH", "data/competitive_intel.db")
    )
    log_dir: Path = field(
        default_factory=lambda: ROOT_DIR / os.getenv("LOG_DIR", "logs")
    )
    screenshot_dir: Path = field(
        default_factory=lambda: ROOT_DIR / os.getenv("SCREENSHOT_DIR", "screenshots")
    )
    config_dir: Path = field(default_factory=lambda: ROOT_DIR / "config")

    # --- Scraping behavior ---
    rate_limit_rps: float = field(
        default_factory=lambda: float(os.getenv("RATE_LIMIT_PER_DOMAIN", "1.0"))
    )
    scraping_timeout_sec: int = field(
        default_factory=lambda: int(os.getenv("SCRAPING_TIMEOUT_SEC", "30"))
    )
    max_retries: int = field(
        default_factory=lambda: int(os.getenv("MAX_RETRIES", "3"))
    )
    headless: bool = field(
        default_factory=lambda: os.getenv("HEADLESS_BROWSER", "true").lower() == "true"
    )

    # --- Proxy opcional ---
    proxy_url: str | None = field(
        default_factory=lambda: os.getenv("PROXY_URL") or None
    )

    # --- Mock data ---
    mock_seed: int = field(default_factory=lambda: int(os.getenv("MOCK_SEED", "42")))

    # --- Logging ---
    log_level: str = field(default_factory=lambda: os.getenv("LOG_LEVEL", "INFO").upper())
    log_format: str = field(default_factory=lambda: os.getenv("LOG_FORMAT", "console"))

    # --- Constantes de dominio ---
    platforms: tuple[str, ...] = ("rappi", "ubereats", "didi")
    mx_currency: str = "MXN"

    def ensure_dirs(self) -> None:
        """Crea directorios necesarios si no existen."""
        for d in (self.data_dir, self.log_dir, self.screenshot_dir,
                  self.data_dir / "raw", self.data_dir / "processed"):
            d.mkdir(parents=True, exist_ok=True)


def _setup_logging(level: str, fmt: str) -> None:
    if fmt == "json":
        # Usamos structlog si está disponible, sino fallback a logging clásico
        try:
            import structlog
            structlog.configure(
                processors=[
                    structlog.processors.TimeStamper(fmt="iso"),
                    structlog.processors.add_log_level,
                    structlog.processors.JSONRenderer(),
                ],
                wrapper_class=structlog.make_filtering_bound_logger(
                    getattr(logging, level)
                ),
            )
            return
        except ImportError:
            pass
    logging.basicConfig(
        level=level,
        format="%(asctime)s | %(levelname)-7s | %(name)-30s | %(message)s",
        datefmt="%H:%M:%S",
    )


settings = Settings()
settings.ensure_dirs()
_setup_logging(settings.log_level, settings.log_format)
