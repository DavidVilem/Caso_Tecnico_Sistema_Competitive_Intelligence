"""Modelos de datos tipados (Pydantic).

Estos son los **contratos** entre las capas del sistema:
  * Scraper → Storage: cada scraper devuelve `ScrapeResult`
  * Storage → Analysis: consultas devuelven listas de estos modelos
  * Analysis → Reporting: los insights se construyen sobre estos

Validación en los bordes del sistema (Postel's law): aceptamos variaciones
en el input y normalizamos a una forma canónica. El resto del código ya
puede asumir invariantes.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


# -------------------------------------------------------------------
# Enums
# -------------------------------------------------------------------
class Platform(str, Enum):
    RAPPI = "rappi"
    UBEREATS = "ubereats"
    DIDI = "didi"


class Vertical(str, Enum):
    FAST_FOOD = "fast_food"
    RETAIL = "retail"
    PHARMACY = "pharmacy"


class Stratum(str, Enum):
    PREMIUM_CENTRAL = "premium_central"
    MIDDLE_CENTRAL = "middle_central"
    BUSINESS_DISTRICTS = "business_districts"
    WORKING_CLASS = "working_class"
    PERIPHERY_GROWTH = "periphery_growth"


class ScrapeStatus(str, Enum):
    OK = "ok"
    NOT_AVAILABLE = "not_available"   # la plataforma no sirve ese punto
    BLOCKED = "blocked"                # anti-bot detectó al scraper
    TIMEOUT = "timeout"
    ERROR = "error"
    MOCK = "mock"                      # dato sintético (no es bloqueo)


# -------------------------------------------------------------------
# Entidades base
# -------------------------------------------------------------------
class Address(BaseModel):
    """Dirección de entrega con metadata de estrato socioeconómico."""
    model_config = ConfigDict(frozen=True)

    id: str
    stratum: Stratum
    alcaldia: str
    colonia: str
    street: str
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    reference: str | None = None


class Product(BaseModel):
    """Producto estandarizado del catálogo de referencia."""
    model_config = ConfigDict(frozen=True)

    id: str
    category: Vertical
    brand: str
    name: str
    description: str
    search_terms: list[str]
    expected_price_mxn_range: tuple[float, float]


# -------------------------------------------------------------------
# Output del scraping
# -------------------------------------------------------------------
class PriceQuote(BaseModel):
    """Una cotización individual: precio de un producto en una plataforma
    en una dirección específica.
    """
    product_id: str
    product_name_on_platform: str | None = None   # como aparece en la app
    unit_price_mxn: float | None = None            # base, antes de descuentos
    discount_price_mxn: float | None = None        # precio con descuentos
    discount_pct: float | None = None
    currency: str = "MXN"
    available: bool = True

    @field_validator("discount_pct", mode="before")
    @classmethod
    def _coerce_discount(cls, v):
        # Algunas plataformas devuelven -0.15 (fraccional negativo)
        # o 15.0 (porcentaje positivo). Normalizamos a [0, 100].
        if v is None:
            return None
        v = float(v)
        if v < 0:
            v = abs(v)
        if v < 1:
            v = v * 100   # 0.15 → 15.0
        return min(max(v, 0), 100)


class CheckoutEstimate(BaseModel):
    """Estructura de fees al momento del checkout."""
    delivery_fee_mxn: float | None = None
    service_fee_mxn: float | None = None
    small_order_fee_mxn: float | None = None
    total_fees_mxn: float | None = None   # calculado si los anteriores están
    eta_min_minutes: int | None = None
    eta_max_minutes: int | None = None
    promo_code_applied: str | None = None


class ScrapeResult(BaseModel):
    """Resultado completo de un scrape: una plataforma × una dirección
    × un bundle de productos.

    Esta es la unidad atómica de datos; se persiste en SQLite y es la
    entrada de toda la analítica downstream.
    """
    # Identificación
    run_id: str                                    # batch id (UUID)
    scraped_at: datetime
    platform: Platform
    address_id: str
    vertical: Vertical

    # Status del scrape (crítico para análisis de cobertura)
    status: ScrapeStatus
    error_message: str | None = None

    # Datos recolectados
    store_id: str | None = None
    store_name: str | None = None
    quotes: list[PriceQuote] = Field(default_factory=list)
    checkout: CheckoutEstimate | None = None
    promotions: list[str] = Field(default_factory=list)

    # Evidencia
    screenshot_path: str | None = None
    html_snapshot_path: str | None = None

    # Metadata observacional
    user_agent: str | None = None
    proxy_used: bool = False
    retries: int = 0
    duration_ms: int | None = None


# -------------------------------------------------------------------
# Modelos derivados (para análisis)
# -------------------------------------------------------------------
class PriceComparison(BaseModel):
    """Filas del análisis comparativo: un producto × una dirección,
    mostrando precio en cada plataforma lado-a-lado.
    """
    address_id: str
    stratum: Stratum
    product_id: str
    rappi_price: float | None = None
    ubereats_price: float | None = None
    didi_price: float | None = None
    rappi_delta_vs_min_pct: float | None = None    # % sobre el menor competidor
    cheapest_platform: Platform | None = None


class ZoneCompetitiveSummary(BaseModel):
    """Resumen competitivo por estrato/zona.

    Una fila por estrato, combinando las 3 plataformas.
    """
    stratum: Stratum
    n_addresses: int
    n_quotes: int
    avg_price_index_rappi: float                   # 100 = paridad con mediana competitiva
    avg_delivery_fee_rappi_mxn: float | None
    avg_delivery_fee_ubereats_mxn: float | None
    avg_delivery_fee_didi_mxn: float | None
    median_eta_rappi_min: float | None
    median_eta_ubereats_min: float | None
    median_eta_didi_min: float | None
    coverage_rappi_pct: float
    coverage_ubereats_pct: float
    coverage_didi_pct: float


class Insight(BaseModel):
    """Hallazgo estructurado para el reporte ejecutivo."""
    rank: int
    severity: Literal["critical", "high", "medium", "low"]
    category: Literal["pricing", "fees", "eta", "promotions", "coverage"]
    finding: str            # Qué se descubrió
    impact: str             # Por qué importa
    recommendation: str     # Qué debería hacer Rappi
    supporting_data: dict = Field(default_factory=dict)


# -------------------------------------------------------------------
# Envelope para runs
# -------------------------------------------------------------------
class RunManifest(BaseModel):
    """Metadata de una ejecución de scraping completa."""
    run_id: str
    started_at: datetime
    finished_at: datetime | None = None
    mode: Literal["LIVE", "MOCK", "HYBRID"]
    addresses_scraped: int = 0
    platforms_scraped: list[Platform] = Field(default_factory=list)
    total_results: int = 0
    successes: int = 0
    failures: int = 0
    blocked: int = 0
    notes: str | None = None
