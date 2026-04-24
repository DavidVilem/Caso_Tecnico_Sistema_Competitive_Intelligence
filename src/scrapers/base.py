"""Contrato base para todos los scrapers de plataformas.

Patrón: **Adapter**. Cada competidor (Rappi, UberEats, DiDi) tiene su
propia implementación interna muy distinta — algunos usan GraphQL, otros
HTML renderizado, otros APIs móviles reverse-engineered. La BaseScraper
define la interfaz común; el orchestrator trabaja contra la abstracción.

Esto es crítico porque nos permite:
  1. Agregar un competidor nuevo sin tocar el orchestrator ni el analysis
  2. Swappear una implementación (ej: cambiar de Playwright a API) sin
     que nada downstream se entere
  3. Hacer mock de toda una plataforma implementando la misma interfaz
     (ver scrapers/mock.py)

Todas las implementaciones son ASYNC para soportar concurrencia.
"""

from __future__ import annotations

import logging
import time
import uuid
from abc import ABC, abstractmethod
from datetime import datetime
from typing import Any

from src.models import (
    Address,
    CheckoutEstimate,
    Platform,
    PriceQuote,
    Product,
    ScrapeResult,
    ScrapeStatus,
    Vertical,
)

logger = logging.getLogger(__name__)


class ScraperError(Exception):
    """Error genérico del scraping. Subclases para distinguir causas."""


class BlockedError(ScraperError):
    """Captcha, rate limit de la plataforma, o IP flagged."""


class NotAvailableError(ScraperError):
    """La plataforma no ofrece servicio en esa dirección."""


class BaseScraper(ABC):
    """Contrato que toda implementación de scraper debe cumplir.

    El método público es `scrape()`. Las subclases implementan los
    métodos privados `_fetch_store()`, `_fetch_quotes()`, `_fetch_checkout()`.
    Esto permite que el flujo de alto nivel (logging, timing, error
    handling) viva acá una sola vez.
    """

    platform: Platform  # subclases lo setean

    def __init__(self, run_id: str | None = None) -> None:
        self.run_id = run_id or str(uuid.uuid4())

    # ==================================================================
    # API pública
    # ==================================================================
    async def scrape(
        self,
        address: Address,
        products: list[Product],
        vertical: Vertical = Vertical.FAST_FOOD,
    ) -> ScrapeResult:
        """Punto de entrada único. Coordina el flujo completo para una
        (plataforma, dirección, lista de productos).

        Cualquier excepción se captura y se traduce a un ScrapeResult
        con `status != OK`. El caller NO debe preocuparse por manejar
        excepciones — solo inspeccionar el status.
        """
        start_ts = time.perf_counter()
        result = ScrapeResult(
            run_id=self.run_id,
            scraped_at=datetime.utcnow(),
            platform=self.platform,
            address_id=address.id,
            vertical=vertical,
            status=ScrapeStatus.OK,
        )

        try:
            # 1. Descubrir la tienda relevante para esta dirección+vertical
            store_info = await self._fetch_store(address, vertical)
            result.store_id = store_info.get("store_id")
            result.store_name = store_info.get("store_name")

            # 2. Obtener cotizaciones de los productos de referencia
            result.quotes = await self._fetch_quotes(store_info, products)

            # 3. Simular el checkout para obtener fees + ETA
            result.checkout = await self._fetch_checkout(store_info, address)

            # 4. Capturar promociones visibles
            result.promotions = await self._fetch_promotions(store_info)

            result.status = ScrapeStatus.OK

        except NotAvailableError as e:
            result.status = ScrapeStatus.NOT_AVAILABLE
            result.error_message = str(e)
            logger.info("[%s] %s: NO DISPONIBLE (%s)",
                        self.platform.value, address.id, e)

        except BlockedError as e:
            result.status = ScrapeStatus.BLOCKED
            result.error_message = str(e)
            logger.warning("[%s] %s: BLOQUEADO (%s)",
                           self.platform.value, address.id, e)

        except TimeoutError as e:
            result.status = ScrapeStatus.TIMEOUT
            result.error_message = str(e) or "timeout"
            logger.warning("[%s] %s: TIMEOUT",
                           self.platform.value, address.id)

        except Exception as e:
            result.status = ScrapeStatus.ERROR
            result.error_message = f"{type(e).__name__}: {e}"
            logger.exception("[%s] %s: ERROR inesperado",
                             self.platform.value, address.id)

        finally:
            result.duration_ms = int((time.perf_counter() - start_ts) * 1000)

        return result

    # ==================================================================
    # Métodos que cada subclase implementa
    # ==================================================================
    @abstractmethod
    async def _fetch_store(
        self, address: Address, vertical: Vertical
    ) -> dict[str, Any]:
        """Encuentra la tienda relevante para la dirección.

        Returns:
            dict con al menos `store_id`, `store_name`. Puede incluir
            cualquier otra info que las funciones downstream necesiten
            (es un objeto opaco que fluye entre los _fetch_).

        Raises:
            NotAvailableError: si la plataforma no cubre la dirección.
            BlockedError: si fuimos bloqueados.
        """

    @abstractmethod
    async def _fetch_quotes(
        self, store_info: dict[str, Any], products: list[Product]
    ) -> list[PriceQuote]:
        """Obtiene precios de los productos de referencia en la tienda."""

    @abstractmethod
    async def _fetch_checkout(
        self, store_info: dict[str, Any], address: Address
    ) -> CheckoutEstimate:
        """Simula el checkout para extraer fees y ETA."""

    @abstractmethod
    async def _fetch_promotions(self, store_info: dict[str, Any]) -> list[str]:
        """Descripciones textuales de promos activas."""

    # ==================================================================
    # Helpers comunes
    # ==================================================================
    async def close(self) -> None:
        """Override si la subclase mantiene recursos (browser, session, etc)."""

    def __repr__(self) -> str:
        return f"{self.__class__.__name__}(platform={self.platform.value}, run={self.run_id[:8]})"
