"""Carga de datos para la capa de análisis.

La capa de análisis lee SIEMPRE desde SQLite, nunca scrapea directo.
Esto la desacopla del runtime de scraping y hace los análisis
reproducibles (los mismos datos → el mismo reporte).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

import pandas as pd

from src.orchestrator.runner import load_addresses
from src.storage.db import Database

logger = logging.getLogger(__name__)


@dataclass
class AnalysisContext:
    """Datos enriquecidos listos para análisis.

    Se construye una vez y se pasa a todos los módulos de análisis.
    Evita que cada detector recargue la base.
    """
    run_id: str
    results: pd.DataFrame           # scrape_results LEFT JOIN price_quotes
    promotions: pd.DataFrame
    addresses: pd.DataFrame         # con columna `stratum` para agrupar

    @property
    def quotes(self) -> pd.DataFrame:
        """Subset con quotes no nulas (una fila por (scrape_result, product))."""
        mask = self.results["product_id"].notna()
        return self.results[mask].copy()


def load_context(run_id: str | None = None) -> AnalysisContext:
    """Carga el contexto completo desde SQLite, opcionalmente filtrado por run.

    Si no se pasa run_id, toma el último run disponible.
    """
    db = Database()
    if run_id is None:
        run_id = db.get_latest_run_id()
        if run_id is None:
            raise RuntimeError(
                "No hay runs en la base de datos. Ejecuta 'python cli.py scrape' primero."
            )

    results = db.get_results_df(run_id=run_id)
    promos = db.get_promotions(run_id=run_id)

    addrs = pd.DataFrame([a.model_dump() for a in load_addresses()])

    # Normalización de tipos para que los análisis no fallen
    for col in ["unit_price_mxn", "discount_price_mxn", "discount_pct",
                "delivery_fee_mxn", "service_fee_mxn", "total_fees_mxn",
                "eta_min_minutes", "eta_max_minutes"]:
        if col in results.columns:
            results[col] = pd.to_numeric(results[col], errors="coerce")

    # Adjuntar estrato de la dirección a cada resultado (para agrupar por estrato)
    results = results.merge(
        addrs[["id", "stratum", "alcaldia", "colonia"]],
        left_on="address_id", right_on="id", how="left",
    )

    logger.info(
        "Contexto cargado: run=%s — %d resultados, %d cotizaciones, %d promos",
        run_id[:8], len(results), results["product_id"].notna().sum(), len(promos),
    )
    return AnalysisContext(
        run_id=run_id, results=results, promotions=promos, addresses=addrs,
    )
