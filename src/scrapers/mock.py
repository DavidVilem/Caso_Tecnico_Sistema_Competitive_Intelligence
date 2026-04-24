"""Scraper MOCK — genera datos sintéticos realistas para demos y tests.

POR QUÉ EXISTE
--------------
Las tres plataformas target (Rappi, UberEats, DiDi Food) tienen defensas
anti-scraping industriales: Cloudflare, DataDome, detección de headless,
fingerprinting de navegador, y requisitos de autenticación/geolocalización
del dispositivo. Hacer scraping real en producción exige proxies
residenciales rotantes (~USD 500/mes) y mantenimiento continuo de selectores.

Para evaluar este sistema end-to-end SIN esos recursos, el MockScraper:
  * Implementa la MISMA interfaz que los scrapers reales (BaseScraper)
  * Genera datos cuya distribución imita observaciones reales del mercado
    mexicano (rangos de precio, fees, ETAs realistas)
  * Inyecta dinámicas competitivas plausibles para que el análisis
    descubra insights no triviales:
      - UberEats tiene delivery fees menores en periferia
      - DiDi corre promos agresivas
      - Rappi es premium pero más rápido
      - Algunas direcciones no tienen cobertura universal

TRANSPARENCIA
-------------
Cada ScrapeResult generado aquí lleva `status = MOCK` (no `OK`) así que
el dashboard y los reportes pueden marcarlo explícitamente. NO se presenta
como dato real.
"""

from __future__ import annotations

import asyncio
import logging
import random
from typing import Any

from src.models import (
    Address,
    CheckoutEstimate,
    Platform,
    PriceQuote,
    Product,
    ScrapeStatus,
    ScrapeResult,
    Stratum,
    Vertical,
)
from src.scrapers.base import BaseScraper, NotAvailableError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------
# Parámetros del modelo de mercado
# ---------------------------------------------------------------------
# Multiplicadores de precio por plataforma (1.0 = precio base del producto).
# Rappi: ~8% premium. UberEats: precio base. DiDi: ~3% más barato.
PLATFORM_PRICE_MULTIPLIER = {
    Platform.RAPPI: 1.08,
    Platform.UBEREATS: 1.00,
    Platform.DIDI: 0.97,
}

# Delivery fee base en MXN por plataforma × estrato.
# Clave insight plantado: UberEats tiene fees claramente menores en
# working_class y periphery_growth → ventaja competitiva en periferia.
DELIVERY_FEE_BASE = {
    Platform.RAPPI: {
        Stratum.PREMIUM_CENTRAL: 18.0,
        Stratum.MIDDLE_CENTRAL: 22.0,
        Stratum.BUSINESS_DISTRICTS: 20.0,
        Stratum.WORKING_CLASS: 32.0,
        Stratum.PERIPHERY_GROWTH: 45.0,
    },
    Platform.UBEREATS: {
        Stratum.PREMIUM_CENTRAL: 19.0,
        Stratum.MIDDLE_CENTRAL: 21.0,
        Stratum.BUSINESS_DISTRICTS: 22.0,
        Stratum.WORKING_CLASS: 24.0,     # ← gap grande vs Rappi
        Stratum.PERIPHERY_GROWTH: 28.0,  # ← gap aún más grande
    },
    Platform.DIDI: {
        Stratum.PREMIUM_CENTRAL: 22.0,
        Stratum.MIDDLE_CENTRAL: 24.0,
        Stratum.BUSINESS_DISTRICTS: 24.0,
        Stratum.WORKING_CLASS: 28.0,
        Stratum.PERIPHERY_GROWTH: 40.0,
    },
}

# Service fee como fraction del subtotal
SERVICE_FEE_PCT = {
    Platform.RAPPI: 0.055,
    Platform.UBEREATS: 0.050,
    Platform.DIDI: 0.045,
}

# ETA base (minutos) por plataforma × estrato. Rappi tiene advantage
# consistente (~4-6 min más rápido) — palanca para comunicación estratégica.
ETA_BASE = {
    Platform.RAPPI: {
        Stratum.PREMIUM_CENTRAL: 25,
        Stratum.MIDDLE_CENTRAL: 28,
        Stratum.BUSINESS_DISTRICTS: 27,
        Stratum.WORKING_CLASS: 32,
        Stratum.PERIPHERY_GROWTH: 40,
    },
    Platform.UBEREATS: {
        Stratum.PREMIUM_CENTRAL: 30,
        Stratum.MIDDLE_CENTRAL: 33,
        Stratum.BUSINESS_DISTRICTS: 32,
        Stratum.WORKING_CLASS: 37,
        Stratum.PERIPHERY_GROWTH: 45,
    },
    Platform.DIDI: {
        Stratum.PREMIUM_CENTRAL: 32,
        Stratum.MIDDLE_CENTRAL: 34,
        Stratum.BUSINESS_DISTRICTS: 33,
        Stratum.WORKING_CLASS: 38,
        Stratum.PERIPHERY_GROWTH: 50,
    },
}

# Probabilidad de cobertura por plataforma × estrato
COVERAGE_PROB = {
    Platform.RAPPI: {
        Stratum.PREMIUM_CENTRAL: 1.00,
        Stratum.MIDDLE_CENTRAL: 1.00,
        Stratum.BUSINESS_DISTRICTS: 1.00,
        Stratum.WORKING_CLASS: 0.95,
        Stratum.PERIPHERY_GROWTH: 0.70,   # Rappi cubre menos en periferia
    },
    Platform.UBEREATS: {
        Stratum.PREMIUM_CENTRAL: 1.00,
        Stratum.MIDDLE_CENTRAL: 1.00,
        Stratum.BUSINESS_DISTRICTS: 1.00,
        Stratum.WORKING_CLASS: 0.90,
        Stratum.PERIPHERY_GROWTH: 0.80,
    },
    Platform.DIDI: {
        Stratum.PREMIUM_CENTRAL: 0.95,
        Stratum.MIDDLE_CENTRAL: 0.95,
        Stratum.BUSINESS_DISTRICTS: 0.95,
        Stratum.WORKING_CLASS: 0.90,
        Stratum.PERIPHERY_GROWTH: 0.60,
    },
}

# Probabilidad de descuento promocional y rangos
PROMO_CONFIG = {
    Platform.RAPPI: {"prob": 0.35, "range": (10, 25), "codes": ["RAPPI10", "PRIME20", "FINDE15"]},
    Platform.UBEREATS: {"prob": 0.30, "range": (15, 30), "codes": ["UBER15", "EATS25", "NUEVO30"]},
    Platform.DIDI: {"prob": 0.55, "range": (20, 40), "codes": ["DIDI40", "SAVE30", "BIENVENIDA50"]},
}

# Mensajes promocionales típicos (cadenas que aparecerían en la UI)
PROMO_MESSAGES = {
    Platform.RAPPI: [
        "Envío $0 con Rappi Prime",
        "Combos seleccionados con 15% off",
        "Rappi Pay: $20 de regalo en tu primera orden",
    ],
    Platform.UBEREATS: [
        "Uber One: Envío gratis en pedidos mayores a $199",
        "2x1 en tacos seleccionados",
        "Descuento del 25% en McDonald's",
    ],
    Platform.DIDI: [
        "40% OFF hasta $80 con código DIDI40",
        "Envío $0 toda la semana",
        "50% OFF en tu primer pedido",
        "Combos 30% más baratos",
    ],
}


# ---------------------------------------------------------------------
# Scraper mock
# ---------------------------------------------------------------------
class MockScraper(BaseScraper):
    """Implementación sintética de BaseScraper.

    Determinista dado un seed: dos ejecuciones con el mismo seed producen
    datos idénticos. Esto es esencial para reproducibilidad de reportes
    en demos.
    """

    def __init__(
        self,
        platform: Platform,
        seed: int = 42,
        run_id: str | None = None,
        simulate_latency: bool = True,
    ) -> None:
        super().__init__(run_id=run_id)
        self.platform = platform
        self._rng = random.Random(seed + hash(platform.value) % 10_000)
        self._simulate_latency = simulate_latency

    # --------------------------------------------------------------
    async def _fetch_store(
        self, address: Address, vertical: Vertical
    ) -> dict[str, Any]:
        if self._simulate_latency:
            await asyncio.sleep(self._rng.uniform(0.05, 0.15))

        coverage = COVERAGE_PROB[self.platform][address.stratum]
        if self._rng.random() > coverage:
            raise NotAvailableError(
                f"{self.platform.value} no cubre {address.colonia} ({address.stratum.value})"
            )

        # Generamos un "store_id" estable pero ficticio
        store_key = f"{self.platform.value}-{address.alcaldia}".replace(" ", "_").lower()
        store_name = {
            Vertical.FAST_FOOD: "McDonald's",
            Vertical.RETAIL: "OXXO",
            Vertical.PHARMACY: "Farmacias del Ahorro",
        }[vertical]

        return {
            "store_id": f"{store_key}-{vertical.value}",
            "store_name": f"{store_name} {address.colonia}",
            "stratum": address.stratum,
            "address_id": address.id,
            "vertical": vertical,
        }

    # --------------------------------------------------------------
    async def _fetch_quotes(
        self, store_info: dict[str, Any], products: list[Product]
    ) -> list[PriceQuote]:
        if self._simulate_latency:
            await asyncio.sleep(self._rng.uniform(0.1, 0.25))

        quotes: list[PriceQuote] = []
        multiplier = PLATFORM_PRICE_MULTIPLIER[self.platform]
        promo_cfg = PROMO_CONFIG[self.platform]

        for p in products:
            # Solo mostramos productos de la categoría correcta
            if p.category != store_info["vertical"]:
                continue

            # Precio base = media del rango + ruido gaussiano chico
            lo, hi = p.expected_price_mxn_range
            mid = (lo + hi) / 2
            base = mid * multiplier + self._rng.gauss(0, mid * 0.03)
            base = max(lo * 0.95, min(hi * 1.10, base))  # clamp

            # 92% de los productos disponibles; algunos out of stock
            available = self._rng.random() < 0.92

            # ¿Descuento en este producto?
            discount_pct = None
            discount_price = None
            if available and self._rng.random() < promo_cfg["prob"]:
                discount_pct = self._rng.uniform(*promo_cfg["range"])
                discount_price = round(base * (1 - discount_pct / 100), 2)
                discount_pct = round(discount_pct, 1)

            quotes.append(PriceQuote(
                product_id=p.id,
                product_name_on_platform=p.name,
                unit_price_mxn=round(base, 2),
                discount_price_mxn=discount_price,
                discount_pct=discount_pct,
                available=available,
            ))

        return quotes

    # --------------------------------------------------------------
    async def _fetch_checkout(
        self, store_info: dict[str, Any], address: Address
    ) -> CheckoutEstimate:
        if self._simulate_latency:
            await asyncio.sleep(self._rng.uniform(0.05, 0.12))

        stratum = store_info["stratum"]
        del_base = DELIVERY_FEE_BASE[self.platform][stratum]
        # ±15% de ruido por dirección individual
        delivery = del_base * self._rng.uniform(0.85, 1.15)

        # Service fee se calcula sobre un subtotal aproximado (~$200)
        approx_subtotal = 200
        service = approx_subtotal * SERVICE_FEE_PCT[self.platform]

        eta_base = ETA_BASE[self.platform][stratum]
        eta_min = eta_base + self._rng.randint(-3, 3)
        eta_max = eta_min + self._rng.randint(8, 15)

        # Probabilidad de un código promo aplicado a nivel checkout
        promo_code = None
        promo_cfg = PROMO_CONFIG[self.platform]
        if self._rng.random() < promo_cfg["prob"] * 0.6:
            promo_code = self._rng.choice(promo_cfg["codes"])

        total = round(delivery + service, 2)

        return CheckoutEstimate(
            delivery_fee_mxn=round(delivery, 2),
            service_fee_mxn=round(service, 2),
            small_order_fee_mxn=None,
            total_fees_mxn=total,
            eta_min_minutes=max(15, eta_min),
            eta_max_minutes=max(25, eta_max),
            promo_code_applied=promo_code,
        )

    # --------------------------------------------------------------
    async def _fetch_promotions(self, store_info: dict[str, Any]) -> list[str]:
        if self._simulate_latency:
            await asyncio.sleep(self._rng.uniform(0.02, 0.08))

        pool = PROMO_MESSAGES[self.platform]
        n = self._rng.randint(0, min(3, len(pool)))
        return self._rng.sample(pool, n)

    # --------------------------------------------------------------
    async def scrape(self, address, products, vertical=Vertical.FAST_FOOD):
        """Override para marcar el status como MOCK (no OK) — transparencia."""
        result = await super().scrape(address, products, vertical)
        # Si scrapeó sin error, re-etiquetamos a MOCK. Errores reales de
        # este mock (ej: NotAvailableError simulado) se preservan.
        if result.status == ScrapeStatus.OK:
            result.status = ScrapeStatus.MOCK
        return result
