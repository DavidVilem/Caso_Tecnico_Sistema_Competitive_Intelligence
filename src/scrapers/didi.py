"""Scraper para DiDi Food (didiglobal / food.didiglobal.com).

ESTADO: blueprint. DiDi Food es menos hostil que UberEats pero su API web
oficial tiene cobertura limitada en MX. Muchos pedidos van por app móvil.

ESTRATEGIA
----------
Dos caminos:

  1) **Web** (food.didiglobal.com): limitado pero existe. GraphQL accesible
     con headers correctos (`X-ANONYMOUS-TOKEN`). Menos fricción anti-bot.

  2) **Reverse-engineered mobile API**: los endpoints de la app iOS/Android
     aceptan requests con el token de sesión adecuado. Requiere interceptar
     tráfico inicial con mitmproxy o Charles Proxy, NO es viable headless.
     Documentación en docs/didi_mobile_reverse.md (TODO).

Este blueprint usa el camino Web.
"""

from __future__ import annotations

import logging
from typing import Any

from src.config import settings
from src.models import (
    Address,
    CheckoutEstimate,
    Platform,
    PriceQuote,
    Product,
    Vertical,
)
from src.scrapers.base import BaseScraper, NotAvailableError

logger = logging.getLogger(__name__)

DIDI_BASE = "https://food.didiglobal.com"


class DidiFoodScraper(BaseScraper):
    platform = Platform.DIDI

    def __init__(self, run_id: str | None = None) -> None:
        super().__init__(run_id=run_id)
        self._client = None

    async def _ensure_client(self) -> None:
        if self._client is not None:
            return
        import httpx
        self._client = httpx.AsyncClient(
            base_url=DIDI_BASE,
            timeout=settings.scraping_timeout_sec,
            headers={
                "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36",
                "Accept-Language": "es-MX,es;q=0.9",
                "X-Client": "food-web",
            },
            proxy=settings.proxy_url,
        )

    # ==================================================================
    async def _fetch_store(
        self, address: Address, vertical: Vertical
    ) -> dict[str, Any]:
        await self._ensure_client()
        logger.debug("[didi] fetch_store(%s, %s)", address.id, vertical.value)
        # Flujo real (HTTP):
        # POST /api/v1/stores/nearby
        #   body: {lat, lng, category}
        # Respuesta lista de stores → elegir por brand_id
        raise NotAvailableError(
            "DidiFoodScraper: endpoints requieren validación manual. "
            "Algunos endpoints de DiDi Food web están deprecados en MX."
        )

    async def _fetch_quotes(
        self, store_info: dict[str, Any], products: list[Product]
    ) -> list[PriceQuote]:
        return []

    async def _fetch_checkout(
        self, store_info: dict[str, Any], address: Address
    ) -> CheckoutEstimate:
        return CheckoutEstimate()

    async def _fetch_promotions(self, store_info: dict[str, Any]) -> list[str]:
        return []

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
        self._client = None
