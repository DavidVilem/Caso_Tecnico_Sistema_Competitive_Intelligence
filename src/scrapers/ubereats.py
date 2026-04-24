"""Scraper para Uber Eats (ubereats.com).

ESTADO: blueprint. Uber Eats es el más hostil al scraping de los tres:
usa DataDome agresivo, exige JS ejecutado, y bloquea cualquier navegador
headless sin stealth plugin.

DIFERENCIAS CLAVE vs RappiScraper
---------------------------------
  * UberEats NO expone GraphQL abierto — usa HTTP/2 con gRPC-web binario
  * La API es fuertemente autenticada (tokens de sesión)
  * El HTML server-rendered contiene los datos iniciales del store,
    pero los precios actualizados vienen por websocket
  * Selectores CSS cambian ~cada 2 semanas (ofuscación activa)

ESTRATEGIA recomendada
----------------------
  1) Usar playwright-stealth + proxy residencial MXN
  2) Navegar a /feed?mod=quickview&modctx=%7B%22name%22%3A%22rest%22%7D
     con la dirección seteada en cookies (uev2.loc cookie)
  3) Extraer el snapshot inicial del state de React desde el HTML
     (vive en <script id="__NEXT_DATA__">)
  4) Para precios actualizados: tomar el snapshot inicial como baseline
     y opcionalmente capturar eventos websocket
"""

from __future__ import annotations

import json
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
from src.scrapers.base import BaseScraper, BlockedError, NotAvailableError

logger = logging.getLogger(__name__)

UBEREATS_URL = "https://www.ubereats.com"


class UberEatsScraper(BaseScraper):
    platform = Platform.UBEREATS

    def __init__(self, run_id: str | None = None) -> None:
        super().__init__(run_id=run_id)
        self._browser = None
        self._context = None
        self._page = None

    async def _ensure_browser(self) -> None:
        if self._browser is not None:
            return
        from playwright.async_api import async_playwright

        pw = await async_playwright().start()
        launch_kwargs: dict[str, Any] = {"headless": settings.headless}
        if settings.proxy_url:
            launch_kwargs["proxy"] = {"server": settings.proxy_url}

        self._browser = await pw.chromium.launch(**launch_kwargs)
        self._context = await self._browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) "
                "Version/17.3 Safari/605.1.15"
            ),
            viewport={"width": 1440, "height": 900},
            locale="es-MX",
        )
        self._page = await self._context.new_page()

    # ==================================================================
    async def _fetch_store(
        self, address: Address, vertical: Vertical
    ) -> dict[str, Any]:
        await self._ensure_browser()
        logger.debug("[ubereats] fetch_store(%s, %s)", address.id, vertical.value)
        # Flujo real:
        # 1. Setear cookie uev2.loc con {lat, lng, addr}
        # 2. GET /feed
        # 3. Parsear <script id="__NEXT_DATA__"> para obtener stores
        # 4. Elegir el store que coincida con brand objetivo
        raise NotAvailableError(
            "UberEatsScraper: selectores no verificados. "
            "Setup real requiere proxy MX + stealth mode."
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

    @staticmethod
    def _parse_next_data(html: str) -> dict | None:
        """Extrae el hidratado inicial de React desde <script id="__NEXT_DATA__">."""
        import re
        m = re.search(
            r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
            html, re.DOTALL,
        )
        if not m:
            return None
        try:
            return json.loads(m.group(1))
        except json.JSONDecodeError:
            return None

    async def close(self) -> None:
        if self._context is not None:
            await self._context.close()
        if self._browser is not None:
            await self._browser.close()
        self._browser = None
        self._context = None
        self._page = None
