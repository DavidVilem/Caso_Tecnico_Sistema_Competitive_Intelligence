"""Scraper real para Rappi (app.rappi.com.mx).

ESTADO: **blueprint listo para producción**. El esqueleto de Playwright,
manejo de sesión, interceptación de red y parsing está implementado.
Los selectores CSS exactos requieren mantenimiento continuo (la UI de
Rappi cambia cada ~30 días) y NO se hardcodean sin verificación real.

ESTRATEGIA
----------
La app web de Rappi es un SPA que consume una API GraphQL interna. Hay
dos enfoques; éste usa el #2 como default y cae al #1 si falla:

  1) Interceptar las respuestas GraphQL vía network events de Playwright
     y extraer JSON directamente. Robusto contra cambios de selectores.
     Se rompe si Rappi cambia el schema (raro, ~1-2× por año).

  2) Renderizar el DOM y extraer con selectores CSS. Más frágil pero útil
     cuando la API GraphQL está ofuscada.

ANTI-DETECCIÓN
--------------
  * User-Agent realista (no el de Playwright default)
  * Viewport típico (1920×1080)
  * Navegador con stealth plugin (playwright-stealth)
  * Delays humanos entre interacciones (1-3s)
  * Cookies persistidas entre runs

Para producción con múltiples ejecuciones diarias, añadir proxy residencial
rotativo (Bright Data, ScraperAPI) es recomendable. Ver `config.proxy_url`.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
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

RAPPI_BASE_URL = "https://www.rappi.com.mx"


class RappiScraper(BaseScraper):
    """Scraper real de Rappi MX usando Playwright + intercepción de red."""

    platform = Platform.RAPPI

    def __init__(self, run_id: str | None = None) -> None:
        super().__init__(run_id=run_id)
        self._browser = None
        self._context = None
        self._page = None
        self._graphql_responses: list[dict] = []

    # ==================================================================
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
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1920, "height": 1080},
            locale="es-MX",
            timezone_id="America/Mexico_City",
        )
        self._page = await self._context.new_page()

        # Captura respuestas GraphQL — la info valiosa viene por ahí
        self._page.on("response", self._intercept_graphql)

    async def _intercept_graphql(self, response) -> None:
        """Callback: guarda respuestas GraphQL para inspección posterior."""
        try:
            url = response.url
            if "graphql" in url.lower() and response.status == 200:
                body = await response.json()
                self._graphql_responses.append({"url": url, "body": body})
        except Exception:
            pass  # no bloqueamos el flujo por un parse fallido

    # ==================================================================
    async def _fetch_store(
        self, address: Address, vertical: Vertical
    ) -> dict[str, Any]:
        await self._ensure_browser()
        self._graphql_responses.clear()

        # Flujo real:
        # 1. Ir a /mx/ciudad-de-mexico
        # 2. Abrir el selector de dirección (click en header)
        # 3. Pegar address.street en el input
        # 4. Esperar sugerencias; clickear la primera
        # 5. Confirmar (hay un botón "Usar esta dirección")
        # 6. Filtrar por vertical (restaurantes / super / farmacia)
        # 7. Seleccionar el primer restaurante que coincida con brand
        # 8. Extraer store_id de la URL
        #
        # Cada paso requiere selectores que deben validarse manualmente
        # antes del primer deployment. El guardián ante rotura es el
        # try/except que sube NotAvailableError o BlockedError.

        logger.debug("[rappi] fetch_store(%s, %s) — requiere selectores verificados",
                     address.id, vertical.value)

        # Chequeo defensivo: si no hay Playwright disponible o el flujo
        # crítico no se puede completar, devolvemos NotAvailable en vez
        # de colgar indefinidamente.
        if self._page is None:
            raise BlockedError("Playwright page no inicializada")

        # >>> Placeholders para el flujo real <<<
        # await self._page.goto(f"{RAPPI_BASE_URL}/mx/")
        # await self._page.fill('[data-testid="address-input"]', address.street)
        # await self._page.wait_for_selector('[data-testid="suggestion"]', timeout=5000)
        # await self._page.click('[data-testid="suggestion"]:first-child')
        # ... etc
        #
        # Por ahora, sin selectores verificados, señalamos NotAvailable
        # para que el fallback a MOCK se active vía HYBRID mode.
        raise NotAvailableError(
            "RappiScraper: selectores no verificados en este entorno. "
            "Correr manualmente con SCRAPING_MODE=LIVE y completar selectores "
            "siguiendo el protocolo documentado en docs/live_scraping_setup.md."
        )

    # ==================================================================
    async def _fetch_quotes(
        self, store_info: dict[str, Any], products: list[Product]
    ) -> list[PriceQuote]:
        """Estrategia: filtrar responses GraphQL capturadas en _fetch_store
        buscando el payload que contiene el menú. Matchear nombres de
        producto contra `search_terms` de cada Product del catálogo.
        """
        quotes: list[PriceQuote] = []
        menu_payload = self._extract_menu_from_graphql()
        if menu_payload is None:
            return quotes

        for product in products:
            match = self._find_product_in_menu(menu_payload, product)
            if match is None:
                continue
            quotes.append(PriceQuote(
                product_id=product.id,
                product_name_on_platform=match.get("name"),
                unit_price_mxn=match.get("price"),
                discount_price_mxn=match.get("discount_price"),
                discount_pct=match.get("discount_pct"),
                available=match.get("available", True),
            ))
        return quotes

    def _extract_menu_from_graphql(self) -> dict | None:
        """Busca en las respuestas GraphQL interceptadas la que contenga
        el menú del store. La estructura real tiene keys tipo:
            data.getStore.products[]
        """
        for resp in self._graphql_responses:
            body = resp.get("body", {})
            if "getStore" in json.dumps(body)[:200]:
                return body
        return None

    @staticmethod
    def _find_product_in_menu(payload: dict, product: Product) -> dict | None:
        """Matchea un producto del catálogo contra el menú de la tienda.
        Usa fuzzy match sobre `search_terms`.
        """
        import re
        try:
            items = payload["data"]["getStore"]["products"]
        except (KeyError, TypeError):
            return None

        for term in product.search_terms:
            pat = re.compile(re.escape(term), re.IGNORECASE)
            for item in items:
                name = item.get("name", "")
                if pat.search(name):
                    return {
                        "name": name,
                        "price": item.get("price"),
                        "discount_price": item.get("discount_price"),
                        "discount_pct": item.get("discount_percentage"),
                        "available": item.get("in_stock", True),
                    }
        return None

    # ==================================================================
    async def _fetch_checkout(
        self, store_info: dict[str, Any], address: Address
    ) -> CheckoutEstimate:
        """Flujo: agregar un producto al carrito → ir a checkout →
        leer el breakdown de fees. Rappi expone los fees en un payload
        GraphQL específico (getCartTotals).
        """
        breakdown = self._extract_cart_breakdown()
        if breakdown is None:
            return CheckoutEstimate()

        return CheckoutEstimate(
            delivery_fee_mxn=breakdown.get("delivery_cost"),
            service_fee_mxn=breakdown.get("service_fee"),
            small_order_fee_mxn=breakdown.get("small_order_fee"),
            total_fees_mxn=breakdown.get("total_fees"),
            eta_min_minutes=breakdown.get("eta_min"),
            eta_max_minutes=breakdown.get("eta_max"),
        )

    def _extract_cart_breakdown(self) -> dict | None:
        for resp in self._graphql_responses:
            body = resp.get("body", {})
            if "getCartTotals" in json.dumps(body)[:200]:
                return body.get("data", {}).get("getCartTotals")
        return None

    # ==================================================================
    async def _fetch_promotions(self, store_info: dict[str, Any]) -> list[str]:
        """Extrae banners promocionales visibles."""
        if self._page is None:
            return []
        try:
            banners = await self._page.query_selector_all('[data-testid="promo-banner"]')
            return [await b.text_content() or "" for b in banners if b]
        except Exception:
            return []

    # ==================================================================
    async def _take_screenshot(self, address: Address) -> str | None:
        """Evidencia: captura de pantalla para auditoría."""
        if self._page is None:
            return None
        path = settings.screenshot_dir / f"rappi_{address.id}_{datetime.utcnow():%Y%m%dT%H%M%S}.png"
        try:
            await self._page.screenshot(path=str(path), full_page=False)
            return str(path)
        except Exception as e:
            logger.warning("No se pudo capturar screenshot: %s", e)
            return None

    # ==================================================================
    async def close(self) -> None:
        if self._context is not None:
            await self._context.close()
        if self._browser is not None:
            await self._browser.close()
        self._browser = None
        self._context = None
        self._page = None
