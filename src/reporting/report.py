"""Renderizado del reporte ejecutivo a Markdown y HTML.

No usa Jinja2 (las llaves del CSS chocan). Usa string.Template con
placeholders `$variable`.
"""

from __future__ import annotations

from datetime import datetime
from string import Template

import pandas as pd

from src.analysis import metrics as M
from src.analysis.insights import generate_insights
from src.analysis.loader import AnalysisContext
from src.models import Insight


SEVERITY_EMOJI = {
    "critical": "🔴",
    "high": "🟠",
    "medium": "🟡",
    "low": "🔵",
}


# ===================================================================
# Markdown
# ===================================================================
def render_markdown(ctx: AnalysisContext) -> str:
    """Reporte ejecutivo en Markdown."""
    kpis = M.headline_kpis(ctx)
    insights = generate_insights(ctx, top_k=5)

    lines: list[str] = []
    lines.append("# Informe de Inteligencia Competitiva — Rappi México\n")
    lines.append(f"**Run ID:** `{ctx.run_id[:8]}`  ")
    lines.append(f"**Generado:** {datetime.now():%Y-%m-%d %H:%M}\n")

    # --- KPIs ---
    lines.append("## KPIs principales\n")
    if kpis:
        premium = kpis.get("rappi_price_premium_pct", 0)
        eta_adv = kpis.get("rappi_eta_advantage_min", 0)
        lines.append(f"- **Premium de precio Rappi:** {premium:+.1f}% "
                     f"vs mejor competidor ({kpis.get('total_comparisons', 0)} comparaciones)")
        lines.append(f"- **Ventaja ETA Rappi:** {eta_adv:+.1f} minutos más rápido en promedio")
        lines.append(f"- **Rappi es más barato en:** {kpis.get('comparisons_where_rappi_cheapest', 0)} comparaciones")
        lines.append(f"- **UberEats es más barato en:** {kpis.get('comparisons_where_uber_cheapest', 0)} comparaciones")
        lines.append(f"- **DiDi es más barato en:** {kpis.get('comparisons_where_didi_cheapest', 0)} comparaciones\n")

    # --- Top 5 insights ---
    lines.append("## Top 5 Insights Accionables\n")
    for ins in insights:
        emoji = SEVERITY_EMOJI[ins.severity]
        lines.append(f"### {emoji} #{ins.rank} — {ins.category.upper()} "
                     f"({ins.severity})\n")
        lines.append(f"**Finding:** {ins.finding}\n")
        lines.append(f"**Impacto:** {ins.impact}\n")
        lines.append(f"**Recomendación:** {ins.recommendation}\n")

    # --- Anexos ---
    lines.append("## Anexo: métricas por estrato\n")
    try:
        fees = M.fees_gap_rappi_vs_min(ctx)
        lines.append("### Delivery fees promedio (MXN)\n")
        lines.append(fees.to_markdown(index=False))
        lines.append("")
    except Exception:
        pass

    try:
        eta = M.rappi_eta_advantage(ctx)
        lines.append("\n### ETA mediano por estrato (minutos)\n")
        lines.append(eta.to_markdown(index=False))
        lines.append("")
    except Exception:
        pass

    try:
        cov = M.coverage_by_stratum(ctx)
        lines.append("\n### Cobertura (%)\n")
        cov_pivot = cov.pivot(index="stratum", columns="platform",
                              values="coverage_pct").fillna(0).round(0)
        lines.append(cov_pivot.to_markdown())
        lines.append("")
    except Exception:
        pass

    return "\n".join(lines)


# ===================================================================
# HTML
# ===================================================================
HTML_TEMPLATE = Template("""<!DOCTYPE html>
<html lang="es">
<head>
<meta charset="utf-8">
<title>Informe Competitive Intelligence - Rappi MX</title>
<style>
  body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
         max-width: 900px; margin: 2rem auto; padding: 0 1rem;
         color: #222; line-height: 1.55; }
  h1 { color: #FF4400; border-bottom: 3px solid #FF4400; padding-bottom: .3em; }
  h2 { color: #333; margin-top: 2rem; border-bottom: 1px solid #ddd; padding-bottom: .2em; }
  h3 { margin-top: 1.5rem; }
  .kpi { display: inline-block; margin: .4rem .8rem .4rem 0; padding: .6rem .9rem;
         background: #FFF3EC; border-left: 4px solid #FF4400; border-radius: 4px;
         font-size: .95rem; }
  .insight { border: 1px solid #ddd; border-radius: 8px; padding: 1rem 1.2rem;
             margin: 1rem 0; background: #fafafa; }
  .insight.critical { border-left: 6px solid #c00; }
  .insight.high { border-left: 6px solid #e67e00; }
  .insight.medium { border-left: 6px solid #d4a017; }
  .insight.low { border-left: 6px solid #3a88c4; }
  .insight-head { font-weight: 700; font-size: 1.08rem; color: #333; }
  .field-label { font-weight: 600; color: #FF4400; }
  table { border-collapse: collapse; margin: .8rem 0; font-size: .92rem; }
  th, td { border: 1px solid #ccc; padding: .4rem .6rem; text-align: left; }
  th { background: #f5f5f5; }
  .footer { margin-top: 3rem; color: #888; font-size: .85rem; border-top: 1px solid #eee;
            padding-top: 1rem; }
</style>
</head>
<body>
<h1>Informe de Inteligencia Competitiva — Rappi México</h1>
<p><strong>Run ID:</strong> <code>$run_id</code> &nbsp;|&nbsp;
   <strong>Generado:</strong> $generated_at</p>

<h2>KPIs principales</h2>
$kpi_block

<h2>Top 5 Insights Accionables</h2>
$insights_block

<h2>Anexo: métricas por estrato</h2>
<h3>Delivery fees promedio (MXN)</h3>
$fees_table
<h3>ETA mediano por estrato (minutos)</h3>
$eta_table
<h3>Cobertura (%)</h3>
$coverage_table

<div class="footer">
Generado por Rappi Competitive Intelligence System — data source: scrape run $run_id
</div>
</body>
</html>""")


def render_html(ctx: AnalysisContext) -> str:
    """Reporte ejecutivo en HTML autocontenido (CSS inline, sin dependencias)."""
    kpis = M.headline_kpis(ctx)
    insights = generate_insights(ctx, top_k=5)

    # KPI block
    kpi_items = []
    if kpis:
        kpi_items.append(
            f'<div class="kpi"><strong>Premium precio Rappi:</strong> '
            f'{kpis.get("rappi_price_premium_pct", 0):+.1f}%</div>'
        )
        kpi_items.append(
            f'<div class="kpi"><strong>Ventaja ETA:</strong> '
            f'{kpis.get("rappi_eta_advantage_min", 0):+.1f} min</div>'
        )
        kpi_items.append(
            f'<div class="kpi"><strong>Rappi mejor precio:</strong> '
            f'{kpis.get("comparisons_where_rappi_cheapest", 0)} de '
            f'{kpis.get("total_comparisons", 0)}</div>'
        )
    kpi_block = "\n".join(kpi_items) if kpi_items else "<p>(sin datos)</p>"

    # Insights block
    insight_blocks = []
    for ins in insights:
        emoji = SEVERITY_EMOJI[ins.severity]
        insight_blocks.append(f"""
<div class="insight {ins.severity}">
  <div class="insight-head">{emoji} #{ins.rank} — {ins.category.upper()} ({ins.severity})</div>
  <p><span class="field-label">Finding:</span> {ins.finding}</p>
  <p><span class="field-label">Impacto:</span> {ins.impact}</p>
  <p><span class="field-label">Recomendación:</span> {ins.recommendation}</p>
</div>""")
    insights_block = "\n".join(insight_blocks) if insight_blocks else "<p>Sin insights detectados.</p>"

    # Tablas anexas
    def _df_to_html(df: pd.DataFrame) -> str:
        try:
            return df.round(2).to_html(index=False, border=0)
        except Exception:
            return "<p>(no disponible)</p>"

    fees_html = _df_to_html(M.fees_gap_rappi_vs_min(ctx))
    eta_html = _df_to_html(M.rappi_eta_advantage(ctx))
    try:
        cov = M.coverage_by_stratum(ctx)
        cov_pivot = cov.pivot(index="stratum", columns="platform",
                              values="coverage_pct").fillna(0).round(0).reset_index()
        coverage_html = cov_pivot.to_html(index=False, border=0)
    except Exception:
        coverage_html = "<p>(no disponible)</p>"

    return HTML_TEMPLATE.substitute(
        run_id=ctx.run_id[:8],
        generated_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
        kpi_block=kpi_block,
        insights_block=insights_block,
        fees_table=fees_html,
        eta_table=eta_html,
        coverage_table=coverage_html,
    )
