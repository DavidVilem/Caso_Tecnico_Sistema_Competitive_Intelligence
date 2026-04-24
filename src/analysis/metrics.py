"""Cálculo de métricas competitivas agregadas.

Todo lo que la UI y los reportes necesitan saber sobre:
  * Posicionamiento de precios (índice Rappi vs mediana competitiva)
  * Comparación de fees por plataforma y zona
  * Tiempos de entrega (ETA)
  * Cobertura geográfica

Cada función retorna un DataFrame limpio y listo para graficar.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from src.analysis.loader import AnalysisContext
from src.models import Platform

logger = logging.getLogger(__name__)


# -------------------------------------------------------------------
# Pivots básicos
# -------------------------------------------------------------------
def build_price_comparison(ctx: AnalysisContext) -> pd.DataFrame:
    """Matriz ancha: (address, product) × columnas por plataforma.

    Columnas extra:
        cheapest_platform  — qué plataforma tiene el mejor precio
        rappi_gap_pct      — % diferencia de Rappi vs el menor competidor
    """
    df = ctx.quotes[ctx.quotes["available"] == 1].copy()
    # Precio efectivo = discount_price si existe, sino unit_price
    df["effective_price"] = df["discount_price_mxn"].fillna(df["unit_price_mxn"])

    pivot = df.pivot_table(
        index=["address_id", "stratum", "product_id"],
        columns="platform",
        values="effective_price",
        aggfunc="first",
    ).reset_index()

    # Garantizar que las 3 plataformas están como columnas aunque estén vacías
    for p in ["rappi", "ubereats", "didi"]:
        if p not in pivot.columns:
            pivot[p] = np.nan

    # Columna "cheapest_platform" donde hay al menos 2 plataformas
    competitors = pivot[["rappi", "ubereats", "didi"]]
    pivot["cheapest_platform"] = competitors.idxmin(axis=1)
    pivot["cheapest_price"] = competitors.min(axis=1)

    # Gap de Rappi vs el mejor competidor (UberEats o DiDi)
    comp_min = pivot[["ubereats", "didi"]].min(axis=1)
    pivot["rappi_gap_pct"] = (pivot["rappi"] - comp_min) / comp_min * 100

    return pivot


# -------------------------------------------------------------------
# Índice de precio por estrato
# -------------------------------------------------------------------
def price_index_by_stratum(ctx: AnalysisContext) -> pd.DataFrame:
    """Índice de precio de Rappi por estrato.
    100 = paridad con mediana competitiva. >100 = Rappi más caro.
    """
    comp = build_price_comparison(ctx)
    comp = comp.dropna(subset=["rappi"])

    # Mediana de precios competidores (UberEats + DiDi)
    comp["median_competitors"] = comp[["ubereats", "didi"]].median(axis=1)
    comp = comp.dropna(subset=["median_competitors"])
    comp["price_index"] = comp["rappi"] / comp["median_competitors"] * 100

    grouped = comp.groupby("stratum").agg(
        avg_price_index=("price_index", "mean"),
        median_price_index=("price_index", "median"),
        n_observations=("price_index", "count"),
    ).round(2).reset_index()

    return grouped


# -------------------------------------------------------------------
# Fees
# -------------------------------------------------------------------
def fees_by_stratum(ctx: AnalysisContext) -> pd.DataFrame:
    """Fees promedio (delivery y service) por estrato × plataforma."""
    df = ctx.results.dropna(subset=["delivery_fee_mxn"]).drop_duplicates(
        subset=["result_id"]
    )
    grouped = df.groupby(["stratum", "platform"]).agg(
        avg_delivery_fee=("delivery_fee_mxn", "mean"),
        median_delivery_fee=("delivery_fee_mxn", "median"),
        avg_service_fee=("service_fee_mxn", "mean"),
        n=("result_id", "count"),
    ).round(2).reset_index()
    return grouped


def fees_gap_rappi_vs_min(ctx: AnalysisContext) -> pd.DataFrame:
    """Gap % de Rappi delivery fee vs el menor competidor, por estrato.

    Métrica clave para detectar dónde Rappi es menos competitivo
    en costos de envío.
    """
    fees = fees_by_stratum(ctx)
    pivot = fees.pivot(
        index="stratum", columns="platform", values="avg_delivery_fee"
    )
    # Defensivo: asegurar las 3 columnas
    for p in ["rappi", "ubereats", "didi"]:
        if p not in pivot.columns:
            pivot[p] = np.nan
    pivot["min_competitor"] = pivot[["ubereats", "didi"]].min(axis=1)
    pivot["rappi_gap_mxn"] = pivot["rappi"] - pivot["min_competitor"]
    pivot["rappi_gap_pct"] = (
        (pivot["rappi"] - pivot["min_competitor"]) / pivot["min_competitor"] * 100
    )
    return pivot.reset_index().round(2)


# -------------------------------------------------------------------
# ETA
# -------------------------------------------------------------------
def eta_by_stratum(ctx: AnalysisContext) -> pd.DataFrame:
    """ETA promedio (punto medio del rango mostrado) por estrato × plataforma."""
    df = ctx.results.dropna(subset=["eta_min_minutes"]).drop_duplicates(
        subset=["result_id"]
    )
    df = df.copy()
    df["eta_mid"] = (df["eta_min_minutes"] + df["eta_max_minutes"]) / 2
    grouped = df.groupby(["stratum", "platform"]).agg(
        avg_eta=("eta_mid", "mean"),
        median_eta=("eta_mid", "median"),
        n=("result_id", "count"),
    ).round(1).reset_index()
    return grouped


def rappi_eta_advantage(ctx: AnalysisContext) -> pd.DataFrame:
    """Cuántos minutos más rápido es Rappi vs el peor competidor."""
    eta = eta_by_stratum(ctx)
    pivot = eta.pivot(index="stratum", columns="platform", values="median_eta")
    for p in ["rappi", "ubereats", "didi"]:
        if p not in pivot.columns:
            pivot[p] = np.nan
    pivot["max_competitor_eta"] = pivot[["ubereats", "didi"]].max(axis=1)
    pivot["rappi_advantage_min"] = pivot["max_competitor_eta"] - pivot["rappi"]
    return pivot.reset_index().round(1)


# -------------------------------------------------------------------
# Cobertura
# -------------------------------------------------------------------
def coverage_by_stratum(ctx: AnalysisContext) -> pd.DataFrame:
    """% de direcciones por estrato donde cada plataforma entregó
    un resultado exitoso (status in OK/MOCK).
    """
    df = ctx.results.drop_duplicates(subset=["result_id"])
    df = df.copy()
    df["covered"] = df["status"].isin(["ok", "mock"]).astype(int)

    grouped = df.groupby(["stratum", "platform"]).agg(
        covered=("covered", "sum"),
        total=("covered", "count"),
    ).reset_index()
    grouped["coverage_pct"] = (grouped["covered"] / grouped["total"] * 100).round(1)
    return grouped


# -------------------------------------------------------------------
# Promociones
# -------------------------------------------------------------------
def promo_intensity_by_platform(ctx: AnalysisContext) -> pd.DataFrame:
    """Cuántas promociones en promedio por cada plataforma.

    Señal de la agresividad promocional. Incluye:
      * Cuántos descuentos se encontraron a nivel ítem (discount_pct > 0)
      * Cuántos banners promocionales (tabla promotions)
      * Promedio del % de descuento ofrecido
    """
    quotes = ctx.quotes.copy()
    quotes = quotes.dropna(subset=["platform"])

    item_disc = quotes.groupby("platform").agg(
        items_with_discount=("discount_pct", lambda s: s.notna().sum()),
        total_items=("product_id", "count"),
        avg_discount_pct=("discount_pct", "mean"),
        max_discount_pct=("discount_pct", "max"),
    ).reset_index()
    item_disc["pct_items_discounted"] = (
        item_disc["items_with_discount"] / item_disc["total_items"] * 100
    ).round(1)

    banners = ctx.promotions.groupby("platform").size().rename("n_banners").reset_index()
    merged = item_disc.merge(banners, on="platform", how="left").fillna(0)
    merged["avg_discount_pct"] = merged["avg_discount_pct"].round(1)
    return merged


# -------------------------------------------------------------------
# Resumen de alto nivel (para KPIs del dashboard)
# -------------------------------------------------------------------
def headline_kpis(ctx: AnalysisContext) -> dict:
    """KPIs para mostrar en el top del dashboard."""
    comp = build_price_comparison(ctx).dropna(subset=["rappi", "ubereats", "didi"])
    if len(comp) == 0:
        return {}

    rappi_premium_pct = (comp["rappi_gap_pct"].mean()).round(2)
    rappi_cheapest_count = (comp["cheapest_platform"] == "rappi").sum()
    uber_cheapest_count = (comp["cheapest_platform"] == "ubereats").sum()
    didi_cheapest_count = (comp["cheapest_platform"] == "didi").sum()

    fees = fees_gap_rappi_vs_min(ctx)
    fee_gap_periphery = fees[fees["stratum"] == "periphery_growth"]["rappi_gap_pct"]
    fee_gap_periphery_val = fee_gap_periphery.iloc[0] if len(fee_gap_periphery) else None

    eta_adv = rappi_eta_advantage(ctx)
    avg_eta_advantage = eta_adv["rappi_advantage_min"].mean().round(1)

    return {
        "rappi_price_premium_pct": rappi_premium_pct,
        "comparisons_where_rappi_cheapest": int(rappi_cheapest_count),
        "comparisons_where_uber_cheapest": int(uber_cheapest_count),
        "comparisons_where_didi_cheapest": int(didi_cheapest_count),
        "rappi_fee_gap_periphery_pct": float(fee_gap_periphery_val)
            if fee_gap_periphery_val is not None else None,
        "rappi_eta_advantage_min": float(avg_eta_advantage)
            if pd.notna(avg_eta_advantage) else None,
        "total_comparisons": len(comp),
    }
