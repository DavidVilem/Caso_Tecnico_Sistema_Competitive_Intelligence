"""Dashboard Streamlit para el Competitive Intelligence System.

Uso:
    streamlit run ui/dashboard.py
    (o: python cli.py dashboard)
"""

from __future__ import annotations

import sys
from pathlib import Path

# Añadir la raíz del proyecto al sys.path
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd
import streamlit as st

from src.analysis import metrics as M
from src.analysis.insights import generate_insights
from src.analysis.loader import load_context
from src.config import settings
from src.reporting import charts as C
from src.reporting.report import render_html, render_markdown
from src.storage.db import Database

st.set_page_config(
    page_title="Rappi Competitive Intel",
    page_icon="🛵",
    layout="wide",
    initial_sidebar_state="expanded",
)

# -------------------------------------------------------------------
# Sidebar
# -------------------------------------------------------------------
with st.sidebar:
    st.markdown("### 🛵 Rappi CI System")
    st.caption("Sistema de Inteligencia Competitiva")
    st.divider()
    st.markdown(f"**Modo actual:** `{settings.mode.value}`")
    st.markdown(f"**Base de datos:** `{settings.db_path.name}`")

    db = Database()
    runs = db.list_runs(limit=20)
    run_options = [r["run_id"] for r in runs]

    if not run_options:
        st.error("❌ No hay runs aún")
        st.caption("Ejecuta: `python cli.py scrape`")
        st.stop()

    run_labels = {
        r["run_id"]:
        f"{r['run_id'][:8]} ({r['mode']}, {(r['started_at'] or '')[:16]})"
        for r in runs
    }
    selected_run = st.selectbox(
        "Seleccionar run",
        run_options,
        format_func=lambda r: run_labels[r],
    )

    st.divider()
    st.caption("⚠️ Los datos marcados como `MOCK` son sintéticos (ver README).")


# -------------------------------------------------------------------
# Carga de contexto (cacheada por run)
# -------------------------------------------------------------------
@st.cache_data(show_spinner="Cargando datos...")
def get_context(run_id: str):
    return load_context(run_id=run_id)


ctx = get_context(selected_run)

# -------------------------------------------------------------------
# Header + KPIs
# -------------------------------------------------------------------
st.title("🛵 Competitive Intelligence — Rappi México")
st.caption(f"Run `{ctx.run_id[:8]}` — {len(ctx.results)} resultados, "
           f"{ctx.quotes['product_id'].notna().sum()} cotizaciones")

# Aviso prominente si es data MOCK
mock_pct = (ctx.results["status"] == "mock").mean() * 100
if mock_pct > 0:
    st.warning(
        f"⚠️ **{mock_pct:.0f}% de los datos son sintéticos (MOCK)** — "
        "generados por `MockScraper` para permitir evaluación del sistema "
        "sin infraestructura de scraping en producción. Ver README."
    )

kpis = M.headline_kpis(ctx)
if kpis:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Premium de precio Rappi",
              f"{kpis.get('rappi_price_premium_pct', 0):+.1f}%",
              help="vs mejor competidor disponible")
    c2.metric("Ventaja ETA Rappi",
              f"{kpis.get('rappi_eta_advantage_min', 0):+.1f} min",
              help="Rappi más rápido que peor competidor")
    c3.metric("Comparaciones donde Rappi es más barato",
              f"{kpis.get('comparisons_where_rappi_cheapest', 0)} / "
              f"{kpis.get('total_comparisons', 0)}")
    c4.metric("Gap fee Rappi vs min en periferia",
              f"{kpis.get('rappi_fee_gap_periphery_pct', 0):+.1f}%"
              if kpis.get('rappi_fee_gap_periphery_pct') is not None else "N/D")

st.divider()

# -------------------------------------------------------------------
# Tabs principales
# -------------------------------------------------------------------
tab1, tab2, tab3, tab4, tab5 = st.tabs([
    "🎯 Insights", "💰 Precios", "🚚 Fees & ETA",
    "🗺️ Cobertura", "📥 Raw data"
])

# --- Tab 1: Insights ---
with tab1:
    st.subheader("Top 5 hallazgos accionables")
    insights = generate_insights(ctx, top_k=5)
    if not insights:
        st.info("No se detectaron insights accionables con los umbrales actuales.")
    else:
        for ins in insights:
            sev_color = {"critical": "🔴", "high": "🟠", "medium": "🟡", "low": "🔵"}
            with st.expander(f"{sev_color[ins.severity]} #{ins.rank} · "
                             f"{ins.category.upper()} · {ins.severity}",
                             expanded=(ins.rank <= 2)):
                st.markdown(f"**Finding:** {ins.finding}")
                st.markdown(f"**Impacto:** {ins.impact}")
                st.markdown(f"**Recomendación:** {ins.recommendation}")
                with st.popover("Ver datos de soporte"):
                    st.json(ins.supporting_data)

    st.divider()
    st.subheader("Descargar reporte ejecutivo")
    colA, colB = st.columns(2)
    with colA:
        md_content = render_markdown(ctx)
        st.download_button(
            "📝 Descargar Markdown", data=md_content,
            file_name=f"report_{ctx.run_id[:8]}.md", mime="text/markdown",
        )
    with colB:
        html_content = render_html(ctx)
        st.download_button(
            "🌐 Descargar HTML", data=html_content,
            file_name=f"report_{ctx.run_id[:8]}.html", mime="text/html",
        )


# --- Tab 2: Precios ---
with tab2:
    st.subheader("Posicionamiento de precios")

    pi = M.price_index_by_stratum(ctx)
    if not pi.empty:
        st.plotly_chart(C.fig_price_index(pi), use_container_width=True)
        with st.expander("Datos"):
            st.dataframe(pi, use_container_width=True)

    st.divider()
    st.subheader("¿Quién tiene el mejor precio?")
    comp = M.build_price_comparison(ctx).dropna(subset=["cheapest_platform"])
    if not comp.empty:
        c1, c2 = st.columns([1, 1])
        with c1:
            st.plotly_chart(C.fig_cheapest_platform_share(comp),
                            use_container_width=True)
        with c2:
            st.markdown("**Comparación por producto**")
            display = comp[["address_id", "stratum", "product_id",
                            "rappi", "ubereats", "didi",
                            "cheapest_platform", "rappi_gap_pct"]].round(2)
            st.dataframe(display, use_container_width=True, height=400)


# --- Tab 3: Fees & ETA ---
with tab3:
    st.subheader("Delivery fees por estrato")
    fees = M.fees_by_stratum(ctx)
    if not fees.empty:
        st.plotly_chart(C.fig_fees_comparison(fees), use_container_width=True)

    st.markdown("**Gap Rappi vs mejor competidor**")
    gap = M.fees_gap_rappi_vs_min(ctx)
    st.dataframe(gap, use_container_width=True)

    st.divider()
    st.subheader("Tiempos de entrega")
    eta = M.eta_by_stratum(ctx)
    if not eta.empty:
        st.plotly_chart(C.fig_eta_comparison(eta), use_container_width=True)

    adv = M.rappi_eta_advantage(ctx)
    st.markdown("**Ventaja Rappi en minutos**")
    st.dataframe(adv, use_container_width=True)


# --- Tab 4: Cobertura ---
with tab4:
    st.subheader("Cobertura geográfica por estrato")
    cov = M.coverage_by_stratum(ctx)
    if not cov.empty:
        st.plotly_chart(C.fig_coverage_heatmap(cov), use_container_width=True)

    st.divider()
    st.subheader("Intensidad promocional")
    promo = M.promo_intensity_by_platform(ctx)
    if not promo.empty:
        st.plotly_chart(C.fig_promo_intensity(promo), use_container_width=True)
        with st.expander("Detalles de promos"):
            st.dataframe(promo, use_container_width=True)


# --- Tab 5: Raw data ---
with tab5:
    st.subheader("Datos raw de scraping")
    status_filter = st.multiselect(
        "Filtrar por status",
        options=ctx.results["status"].unique().tolist(),
        default=ctx.results["status"].unique().tolist(),
    )
    filtered = ctx.results[ctx.results["status"].isin(status_filter)]
    st.caption(f"Mostrando {len(filtered)} de {len(ctx.results)} filas")
    st.dataframe(filtered, use_container_width=True, height=500)

    st.download_button(
        "📥 Descargar CSV completo",
        data=ctx.results.to_csv(index=False).encode("utf-8"),
        file_name=f"scrape_results_{ctx.run_id[:8]}.csv",
        mime="text/csv",
    )
