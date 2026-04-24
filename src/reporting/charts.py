"""Visualizaciones con Plotly.

Paleta consistente con Rappi. Todas las funciones retornan
`plotly.graph_objects.Figure` — la UI decide cómo mostrarlos.
"""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go

# Paleta Rappi + neutros
COLOR_RAPPI = "#FF4400"
COLOR_UBEREATS = "#06C167"
COLOR_DIDI = "#FF7A00"
PLATFORM_COLORS = {
    "rappi": COLOR_RAPPI,
    "ubereats": COLOR_UBEREATS,
    "didi": COLOR_DIDI,
}


def fig_price_index(df: pd.DataFrame) -> go.Figure:
    """Barras: índice de precio Rappi por estrato (100 = paridad)."""
    fig = px.bar(
        df, x="stratum", y="avg_price_index",
        title="Índice de precio Rappi vs competencia (100 = paridad)",
        labels={"avg_price_index": "Índice", "stratum": "Estrato"},
        color_discrete_sequence=[COLOR_RAPPI],
    )
    fig.add_hline(y=100, line_dash="dash", line_color="gray",
                  annotation_text="Paridad")
    fig.update_layout(template="simple_white", height=400)
    return fig


def fig_fees_comparison(df: pd.DataFrame) -> go.Figure:
    """Barras agrupadas: delivery fee promedio por estrato × plataforma."""
    fig = px.bar(
        df, x="stratum", y="avg_delivery_fee", color="platform",
        barmode="group",
        title="Delivery fee promedio por estrato y plataforma (MXN)",
        labels={"avg_delivery_fee": "Fee promedio (MXN)", "stratum": "Estrato"},
        color_discrete_map=PLATFORM_COLORS,
    )
    fig.update_layout(template="simple_white", height=420)
    return fig


def fig_eta_comparison(df: pd.DataFrame) -> go.Figure:
    """ETA mediano por estrato × plataforma."""
    fig = px.bar(
        df, x="stratum", y="median_eta", color="platform",
        barmode="group",
        title="Tiempo de entrega mediano por estrato (minutos)",
        labels={"median_eta": "ETA (min)", "stratum": "Estrato"},
        color_discrete_map=PLATFORM_COLORS,
    )
    fig.update_layout(template="simple_white", height=420)
    return fig


def fig_coverage_heatmap(df: pd.DataFrame) -> go.Figure:
    """Heatmap de cobertura % por estrato × plataforma."""
    pivot = df.pivot(index="stratum", columns="platform", values="coverage_pct").fillna(0)
    fig = px.imshow(
        pivot, text_auto=".0f", aspect="auto",
        color_continuous_scale="RdYlGn", zmin=0, zmax=100,
        title="Cobertura (%) por estrato y plataforma",
        labels={"color": "% direcciones cubiertas"},
    )
    fig.update_layout(template="simple_white", height=380)
    return fig


def fig_promo_intensity(df: pd.DataFrame) -> go.Figure:
    """% de productos con descuento por plataforma."""
    fig = px.bar(
        df, x="platform", y="pct_items_discounted",
        title="% de productos con descuento activo, por plataforma",
        labels={"pct_items_discounted": "% items con descuento",
                "platform": "Plataforma"},
        color="platform", color_discrete_map=PLATFORM_COLORS,
    )
    fig.update_layout(template="simple_white", height=380, showlegend=False)
    return fig


def fig_cheapest_platform_share(comp: pd.DataFrame) -> go.Figure:
    """Pie: en cuántas comparaciones ganó cada plataforma el mejor precio."""
    counts = comp["cheapest_platform"].value_counts().reset_index()
    counts.columns = ["platform", "wins"]
    fig = px.pie(
        counts, values="wins", names="platform",
        title="¿Quién tiene el mejor precio? (de N comparaciones)",
        color="platform", color_discrete_map=PLATFORM_COLORS, hole=0.45,
    )
    fig.update_layout(template="simple_white", height=400)
    return fig
