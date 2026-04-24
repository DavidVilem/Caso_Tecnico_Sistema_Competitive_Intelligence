"""Runner principal del scraping.

Coordina:
  * N direcciones × M plataformas × K productos
  * Rate limiting por plataforma
  * Retry con backoff
  * Fallback HYBRID: intenta LIVE, cae a MOCK en caso de bloqueo
  * Persistencia en SQLite
  * Manifest del run

Diseño async: cada (plataforma × dirección) es una tarea independiente.
Se ejecutan con `asyncio.gather` respetando el rate limit.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import datetime
from pathlib import Path

import yaml

from src.config import ScrapingMode, settings
from src.models import (
    Address,
    Platform,
    Product,
    RunManifest,
    ScrapeResult,
    ScrapeStatus,
    Stratum,
    Vertical,
)
from src.orchestrator.rate_limiter import RateLimiter
from src.scrapers import MockScraper, get_scraper
from src.storage.db import Database

logger = logging.getLogger(__name__)


# -------------------------------------------------------------------
# Loaders de config
# -------------------------------------------------------------------
def load_addresses(path: Path | None = None) -> list[Address]:
    """Carga addresses.json y valida con Pydantic."""
    path = path or settings.config_dir / "addresses.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return [Address(**a) for a in data["addresses"]]


def load_products(path: Path | None = None) -> list[Product]:
    """Carga products.yaml y valida con Pydantic."""
    path = path or settings.config_dir / "products.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return [Product(**p) for p in data["products"]]


# -------------------------------------------------------------------
# Runner
# -------------------------------------------------------------------
class ScrapingRunner:
    """Orquesta una ejecución completa de scraping."""

    def __init__(
        self,
        mode: ScrapingMode | None = None,
        platforms: list[Platform] | None = None,
        db: Database | None = None,
    ) -> None:
        self.mode = mode or settings.mode
        self.platforms = platforms or [Platform.RAPPI, Platform.UBEREATS, Platform.DIDI]
        self.db = db or Database()
        self.rate_limiter = RateLimiter(default_rps=settings.rate_limit_rps)
        self.run_id = str(uuid.uuid4())

    # ------------------------------------------------------------------
    async def run(
        self,
        addresses: list[Address] | None = None,
        products: list[Product] | None = None,
        verticals: list[Vertical] | None = None,
    ) -> RunManifest:
        addresses = addresses or load_addresses()
        products = products or load_products()
        verticals = verticals or [Vertical.FAST_FOOD]

        manifest = RunManifest(
            run_id=self.run_id,
            started_at=datetime.utcnow(),
            mode=self.mode.value,
            addresses_scraped=len(addresses),
            platforms_scraped=self.platforms,
        )
        self.db.save_run(manifest)

        logger.info(
            "Iniciando run %s — %d direcciones × %d plataformas × %d verticales | modo=%s",
            self.run_id[:8], len(addresses), len(self.platforms), len(verticals), self.mode.value,
        )

        # Construir todas las tareas
        tasks = []
        for address in addresses:
            for platform in self.platforms:
                for vertical in verticals:
                    tasks.append(self._scrape_one(address, platform, vertical, products))

        # Ejecutar con concurrency controlada
        results: list[ScrapeResult] = []
        for coro in asyncio.as_completed(tasks):
            try:
                r = await coro
                results.append(r)
            except Exception as e:
                logger.exception("Tarea falló fuera del scrape handler: %s", e)

        # Persistir resultados
        for r in results:
            self.db.save_result(r)

        # Actualizar manifest con totales
        manifest.finished_at = datetime.utcnow()
        manifest.total_results = len(results)
        manifest.successes = sum(
            1 for r in results if r.status in (ScrapeStatus.OK, ScrapeStatus.MOCK)
        )
        manifest.failures = sum(
            1 for r in results if r.status in (ScrapeStatus.ERROR, ScrapeStatus.TIMEOUT)
        )
        manifest.blocked = sum(1 for r in results if r.status == ScrapeStatus.BLOCKED)
        self.db.save_run(manifest)

        logger.info(
            "Run %s completo: %d resultados | éxitos=%d fallos=%d bloqueos=%d",
            self.run_id[:8], manifest.total_results, manifest.successes,
            manifest.failures, manifest.blocked,
        )
        return manifest

    # ------------------------------------------------------------------
    async def _scrape_one(
        self,
        address: Address,
        platform: Platform,
        vertical: Vertical,
        products: list[Product],
    ) -> ScrapeResult:
        """Scrape una (address, platform, vertical). Maneja fallback HYBRID."""
        await self.rate_limiter.acquire(platform.value)

        scraper = get_scraper(platform, run_id=self.run_id, mode=self.mode)
        result = await scraper.scrape(address, products, vertical)
        await scraper.close()

        # Fallback HYBRID: si el scraper real falló por bloqueo/error,
        # regeneramos con mock. Marca claramente como MOCK en el status.
        if (
            self.mode == ScrapingMode.HYBRID
            and result.status in (ScrapeStatus.BLOCKED, ScrapeStatus.ERROR, ScrapeStatus.TIMEOUT)
        ):
            logger.info(
                "[HYBRID] Fallback a MOCK para %s × %s (%s)",
                platform.value, address.id, result.status.value,
            )
            fallback = MockScraper(platform=platform, seed=settings.mock_seed, run_id=self.run_id)
            mock_result = await fallback.scrape(address, products, vertical)
            mock_result.error_message = (
                f"Fallback from {result.status.value}: {result.error_message}"
            )
            return mock_result

        return result


# -------------------------------------------------------------------
# Función de conveniencia para CLI
# -------------------------------------------------------------------
async def run_scraping(
    mode: ScrapingMode | None = None,
    addresses_subset: list[str] | None = None,
    verticals: list[Vertical] | None = None,
) -> RunManifest:
    """Wrapper para invocar desde el CLI o tests.

    Args:
        mode: override del modo en settings
        addresses_subset: lista de IDs a scrapear (None = todas)
        verticals: lista de verticales (None = fast_food)
    """
    addresses = load_addresses()
    if addresses_subset:
        addresses = [a for a in addresses if a.id in addresses_subset]
        if not addresses:
            raise ValueError(f"Ninguna dirección matchea: {addresses_subset}")

    runner = ScrapingRunner(mode=mode)
    return await runner.run(addresses=addresses, verticals=verticals)
