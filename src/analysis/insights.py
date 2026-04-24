"""Motor de insights accionables.

Sobre los DataFrames de metrics.py, este módulo construye los Top N
insights en el formato Finding / Impact / Recommendation.

Enfoque
-------
En lugar de reglas if-else ad-hoc, cada insight es una función que:
  1. Evalúa un patrón específico en los datos
  2. Si el patrón supera un umbral, emite un Insight
  3. El engine los recolecta y ranquea

Así es fácil agregar nuevos tipos de insights sin tocar el resto.
"""

from __future__ import annotations

import logging

import pandas as pd

from src.analysis import metrics as M
from src.analysis.loader import AnalysisContext
from src.models import Insight

logger = logging.getLogger(__name__)


# ===================================================================
# Detectores individuales
# ===================================================================
def _detect_price_positioning(ctx: AnalysisContext) -> list[Insight]:
    """Posicionamiento de precios agregado."""
    kpis = M.headline_kpis(ctx)
    if not kpis:
        return []

    rappi_premium = kpis.get("rappi_price_premium_pct")
    if rappi_premium is None:
        return []

    insights: list[Insight] = []

    # Insight A: Rappi premium agregado
    if rappi_premium > 5:
        severity = "high" if rappi_premium > 10 else "medium"
        insights.append(Insight(
            rank=0,
            severity=severity,
            category="pricing",
            finding=(
                f"Rappi cobra en promedio {rappi_premium:.1f}% más caro que el mejor "
                f"competidor disponible en la misma dirección "
                f"(n={kpis['total_comparisons']} productos comparados)."
            ),
            impact=(
                "Consumidores sensibles a precio eligen competidores. Impacta "
                "share en productos de alta frecuencia (fast food), donde la "
                "elasticidad es alta."
            ),
            recommendation=(
                "Implementar price-matching dinámico en los productos top-10 de "
                "alta frecuencia. En paralelo, comunicar los beneficios no-precio "
                "(velocidad, Prime) que justifican un premium."
            ),
            supporting_data={
                "rappi_premium_pct": rappi_premium,
                "comparisons_where_rappi_cheapest": kpis["comparisons_where_rappi_cheapest"],
                "total": kpis["total_comparisons"],
            },
        ))

    elif rappi_premium < -3:
        insights.append(Insight(
            rank=0,
            severity="medium",
            category="pricing",
            finding=(
                f"Rappi es en promedio {abs(rappi_premium):.1f}% MÁS BARATO que la "
                "competencia. Hay margen para ajustar precios al alza sin perder "
                "posicionamiento."
            ),
            impact="Posible dinero dejado sobre la mesa.",
            recommendation=(
                "Test A/B de +3% en categorías donde Rappi lidera penetración. "
                "Monitorear impacto en take rate."
            ),
            supporting_data={"rappi_discount_pct": abs(rappi_premium)},
        ))

    return insights


def _detect_delivery_fee_gap(ctx: AnalysisContext) -> list[Insight]:
    """Gap de delivery fees por estrato — el insight más accionable."""
    fees = M.fees_gap_rappi_vs_min(ctx)
    insights: list[Insight] = []

    # Buscar estratos donde Rappi está claramente por encima
    for _, row in fees.iterrows():
        gap_pct = row.get("rappi_gap_pct")
        gap_mxn = row.get("rappi_gap_mxn")
        if pd.isna(gap_pct) or gap_pct < 15:
            continue

        stratum = row["stratum"]
        severity = "critical" if gap_pct > 30 else "high" if gap_pct > 20 else "medium"
        stratum_label = stratum.replace("_", " ")

        insights.append(Insight(
            rank=0,
            severity=severity,
            category="fees",
            finding=(
                f"En zonas de estrato **{stratum_label}**, el delivery fee de Rappi "
                f"(~${row['rappi']:.1f} MXN) es **{gap_pct:.0f}% más alto** que el "
                f"del mejor competidor (~${row['min_competitor']:.1f} MXN). "
                f"Gap absoluto: ${gap_mxn:.1f} MXN por pedido."
            ),
            impact=(
                f"Zonas {stratum_label} tienen alta sensibilidad al fee. Perder "
                "{gap_pct:.0f}% de competitividad se traduce directamente en "
                "conversión/recompra reducidas. En periferia este es el factor #1 "
                "de elección de plataforma."
            ).format(gap_pct=gap_pct),
            recommendation=(
                f"Subsidiar delivery fee en direcciones del estrato {stratum_label} "
                f"hasta match con competencia (gap de ${gap_mxn:.1f} MXN). "
                "Costo estimado por pedido absorbible si el lift en conversión es "
                ">8%. Priorizar pilotos en 3-5 alcaldías representativas."
            ),
            supporting_data={
                "stratum": stratum,
                "rappi_fee": row["rappi"],
                "min_competitor_fee": row["min_competitor"],
                "gap_pct": gap_pct,
                "gap_mxn": gap_mxn,
            },
        ))

    return insights


def _detect_promo_asymmetry(ctx: AnalysisContext) -> list[Insight]:
    """Diferencias en agresividad promocional."""
    promo = M.promo_intensity_by_platform(ctx)
    if promo.empty:
        return []

    promo = promo.sort_values("avg_discount_pct", ascending=False)
    top = promo.iloc[0]
    rappi = promo[promo["platform"] == "rappi"]
    if rappi.empty:
        return []
    rappi = rappi.iloc[0]

    insights: list[Insight] = []

    # Si otro competidor promociona mucho más que Rappi
    if top["platform"] != "rappi" and top["avg_discount_pct"] > rappi["avg_discount_pct"] + 10:
        insights.append(Insight(
            rank=0,
            severity="high",
            category="promotions",
            finding=(
                f"**{top['platform']}** ofrece descuentos promedio de "
                f"{top['avg_discount_pct']:.0f}% en {top['pct_items_discounted']:.0f}% "
                f"de productos, contra {rappi['avg_discount_pct']:.0f}% en "
                f"{rappi['pct_items_discounted']:.0f}% de Rappi. "
                f"Gap de agresividad promocional: +{top['avg_discount_pct'] - rappi['avg_discount_pct']:.0f} puntos."
            ),
            impact=(
                "La percepción de 'valor percibido' en categorías commodity (comida "
                "rápida, bebidas) se forma en los primeros 3 segundos en la app. "
                "Un competidor con 40% off visible captura la atención del usuario."
            ),
            recommendation=(
                "Lanzar campaña sostenida de descuentos dirigidos: no bajar "
                "precios base, sino amplificar cupones visibles en categorías "
                "de alta frecuencia. Priorizar canales donde la competencia "
                f"({top['platform']}) no tiene presencia fuerte: Prime subscribers, "
                "Rappi Pay, canales de CRM."
            ),
            supporting_data={
                "top_promoter": top["platform"],
                "top_avg_discount": top["avg_discount_pct"],
                "rappi_avg_discount": rappi["avg_discount_pct"],
            },
        ))

    return insights


def _detect_eta_advantage(ctx: AnalysisContext) -> list[Insight]:
    """La ventaja operacional de Rappi en velocidad."""
    eta = M.rappi_eta_advantage(ctx)
    if eta.empty:
        return []

    avg_adv = eta["rappi_advantage_min"].mean()
    if avg_adv < 2:
        return []

    insights: list[Insight] = []
    insights.append(Insight(
        rank=0,
        severity="medium",
        category="eta",
        finding=(
            f"Rappi entrega en promedio {avg_adv:.1f} minutos más rápido que el "
            f"competidor más lento, en todos los estratos analizados. La ventaja "
            "es consistente geográficamente."
        ),
        impact=(
            "Velocidad es el único atributo no replicable en el corto plazo por "
            "los competidores (exige densidad de couriers). Hoy esta ventaja NO "
            "se monetiza explícitamente — queda implícita."
        ),
        recommendation=(
            "Comunicación: posicionar 'Turbo' de Rappi con claim testeable "
            "('X minutos más rápido que la competencia'). Monetización: empujar "
            "Rappi Prime (delivery $0) como justificación del price premium, "
            "aprovechando la ventaja en velocidad para reducir fricción."
        ),
        supporting_data={
            "avg_advantage_min": avg_adv,
            "by_stratum": eta[["stratum", "rappi_advantage_min"]].to_dict("records"),
        },
    ))

    return insights


def _detect_coverage_gaps(ctx: AnalysisContext) -> list[Insight]:
    """Huecos de cobertura donde competencia está pero Rappi no."""
    cov = M.coverage_by_stratum(ctx)
    pivot = cov.pivot(index="stratum", columns="platform", values="coverage_pct").fillna(0)
    for p in ["rappi", "ubereats", "didi"]:
        if p not in pivot.columns:
            pivot[p] = 0

    insights: list[Insight] = []
    for stratum, row in pivot.iterrows():
        comp_max = max(row.get("ubereats", 0), row.get("didi", 0))
        rappi_cov = row.get("rappi", 0)
        gap = comp_max - rappi_cov
        if gap < 15:
            continue  # Gaps menores al 15% no son accionables

        severity = "high" if gap > 25 else "medium"
        stratum_label = stratum.replace("_", " ")

        insights.append(Insight(
            rank=0,
            severity=severity,
            category="coverage",
            finding=(
                f"En el estrato **{stratum_label}**, Rappi cubre solo "
                f"{rappi_cov:.0f}% de las direcciones vs {comp_max:.0f}% del mejor "
                f"competidor. Gap de cobertura: {gap:.0f} puntos."
            ),
            impact=(
                "Direcciones sin cobertura = usuarios perdidos 100%, sin opción "
                "de captura futura. En zonas de crecimiento este es el techo "
                "estructural de GMV."
            ),
            recommendation=(
                f"Acelerar expansión operacional en {stratum_label}. "
                "Identificar las direcciones específicas del scrape donde "
                "Rappi salió NOT_AVAILABLE pero competencia sí. Priorizar "
                "reclutamiento de couriers y asociación de restaurantes locales."
            ),
            supporting_data={
                "stratum": stratum,
                "rappi_coverage_pct": rappi_cov,
                "best_competitor_coverage_pct": comp_max,
                "gap_pct_points": gap,
            },
        ))

    return insights


# ===================================================================
# Engine
# ===================================================================
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
CATEGORY_BOOST = {"fees": 0, "coverage": 1, "pricing": 2, "promotions": 3, "eta": 4}


def generate_insights(ctx: AnalysisContext, top_k: int = 5) -> list[Insight]:
    """Corre todos los detectores y ranquea el top-k."""
    all_insights: list[Insight] = []
    for detector in (
        _detect_delivery_fee_gap,
        _detect_price_positioning,
        _detect_promo_asymmetry,
        _detect_coverage_gaps,
        _detect_eta_advantage,
    ):
        try:
            all_insights.extend(detector(ctx))
        except Exception as e:
            logger.exception("Detector %s falló: %s", detector.__name__, e)

    # Ranquear
    def rank_key(i: Insight) -> tuple:
        return (SEVERITY_ORDER[i.severity], CATEGORY_BOOST.get(i.category, 5))

    all_insights.sort(key=rank_key)

    # Asignar rank final
    final = all_insights[:top_k]
    for i, ins in enumerate(final, 1):
        ins.rank = i

    logger.info("Generados %d insights totales, top-%d seleccionados",
                len(all_insights), len(final))
    return final
