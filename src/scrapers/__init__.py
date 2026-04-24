"""Factory module: expone la API pública del paquete scrapers."""

from __future__ import annotations

import logging

from src.config import ScrapingMode, settings
from src.models import Platform
from src.scrapers.base import BaseScraper
from src.scrapers.didi import DidiFoodScraper
from src.scrapers.mock import MockScraper
from src.scrapers.rappi import RappiScraper
from src.scrapers.ubereats import UberEatsScraper

logger = logging.getLogger(__name__)

LIVE_IMPLEMENTATIONS: dict[Platform, type[BaseScraper]] = {
    Platform.RAPPI: RappiScraper,
    Platform.UBEREATS: UberEatsScraper,
    Platform.DIDI: DidiFoodScraper,
}


def get_scraper(
    platform: Platform,
    run_id: str | None = None,
    mode: ScrapingMode | None = None,
) -> BaseScraper:
    """Construye el scraper adecuado según el modo.

    En HYBRID, devuelve el scraper real; el orchestrator hace fallback
    a MOCK si falla. En MOCK puro, devuelve MockScraper siempre.
    """
    mode = mode or settings.mode

    if mode == ScrapingMode.MOCK:
        return MockScraper(platform=platform, seed=settings.mock_seed, run_id=run_id)

    impl = LIVE_IMPLEMENTATIONS.get(platform)
    if impl is None:
        raise ValueError(f"No hay scraper para plataforma {platform}")
    return impl(run_id=run_id)


__all__ = [
    "BaseScraper",
    "MockScraper",
    "RappiScraper",
    "UberEatsScraper",
    "DidiFoodScraper",
    "get_scraper",
]
