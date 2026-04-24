"""CLI principal del sistema.

Uso:
    python cli.py scrape [--mode MOCK|LIVE|HYBRID] [--addresses A01,A02,...]
    python cli.py report [--run-id XXX] [--format md|html] [--output PATH]
    python cli.py runs                    # lista runs disponibles
    python cli.py dashboard               # abre Streamlit
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from src.analysis.loader import load_context
from src.config import ScrapingMode, settings
from src.models import Vertical
from src.orchestrator.runner import run_scraping
from src.reporting.report import render_html, render_markdown
from src.storage.db import Database

logger = logging.getLogger(__name__)
console = Console()

app = typer.Typer(
    help="Rappi Competitive Intelligence — scraping + insights",
    no_args_is_help=True,
)


@app.command()
def scrape(
    mode: str = typer.Option(None, help="MOCK | LIVE | HYBRID (default: .env)"),
    addresses: str = typer.Option(None, help="IDs de direcciones separadas por coma (ej: A01,A02)"),
    vertical: str = typer.Option("fast_food", help="fast_food | retail | pharmacy"),
):
    """Ejecuta una ronda de scraping contra las 3 plataformas."""
    mode_enum = ScrapingMode(mode.upper()) if mode else None
    addr_list = [a.strip() for a in addresses.split(",")] if addresses else None
    vert_list = [Vertical(vertical)]

    console.print(f"[bold cyan]▶ Scraping iniciado[/]  mode={mode_enum or settings.mode}")

    manifest = asyncio.run(run_scraping(
        mode=mode_enum,
        addresses_subset=addr_list,
        verticals=vert_list,
    ))

    # Resumen visual
    table = Table(title=f"Run {manifest.run_id[:8]}", show_header=True)
    table.add_column("Métrica", style="cyan")
    table.add_column("Valor", justify="right")
    table.add_row("Direcciones", str(manifest.addresses_scraped))
    table.add_row("Resultados totales", str(manifest.total_results))
    table.add_row("Éxitos", f"[green]{manifest.successes}[/]")
    table.add_row("Fallos", f"[yellow]{manifest.failures}[/]")
    table.add_row("Bloqueos", f"[red]{manifest.blocked}[/]")
    console.print(table)

    console.print(f"\n[green]✓ Datos guardados en {settings.db_path}[/]")
    console.print(f"[dim]Siguiente: [/][bold]python cli.py report --run-id {manifest.run_id}[/]")


@app.command()
def report(
    run_id: str = typer.Option(None, help="Run ID (default: último)"),
    fmt: str = typer.Option("md", "--format", help="md | html"),
    output: Path = typer.Option(None, help="Path de salida (default: auto)"),
):
    """Genera el reporte ejecutivo de insights competitivos."""
    ctx = load_context(run_id=run_id)

    if fmt == "md":
        content = render_markdown(ctx)
        default_path = settings.data_dir / "processed" / f"report_{ctx.run_id[:8]}.md"
    elif fmt == "html":
        content = render_html(ctx)
        default_path = settings.data_dir / "processed" / f"report_{ctx.run_id[:8]}.html"
    else:
        raise typer.BadParameter(f"format debe ser md o html, no '{fmt}'")

    output = output or default_path
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")

    console.print(f"[green]✓ Reporte generado:[/] {output}")


@app.command()
def runs():
    """Lista los runs disponibles en la base de datos."""
    db = Database()
    data = db.list_runs(limit=20)
    if not data:
        console.print("[yellow]Sin runs todavía. Ejecuta: python cli.py scrape[/]")
        return

    table = Table(title="Runs disponibles")
    table.add_column("Run ID", style="cyan")
    table.add_column("Inicio")
    table.add_column("Modo")
    table.add_column("Resultados", justify="right")
    table.add_column("Éxitos", justify="right", style="green")
    table.add_column("Fallos", justify="right", style="yellow")
    table.add_column("Bloqueos", justify="right", style="red")
    for r in data:
        table.add_row(
            r["run_id"][:8],
            (r["started_at"] or "")[:19],
            r["mode"],
            str(r["total_results"] or 0),
            str(r["successes"] or 0),
            str(r["failures"] or 0),
            str(r["blocked"] or 0),
        )
    console.print(table)


@app.command()
def dashboard():
    """Lanza el dashboard Streamlit (ver ui/dashboard.py)."""
    import subprocess
    root = Path(__file__).parent
    dash = root / "ui" / "dashboard.py"
    console.print(f"[cyan]▶ Lanzando dashboard en http://localhost:8501 ...[/]")
    subprocess.run(["streamlit", "run", str(dash)])


@app.command()
def export_csv(
    run_id: str = typer.Option(None, help="Run ID (default: último)"),
    output: Path = typer.Option(None, help="Path del CSV"),
):
    """Exporta los datos raw del run a CSV."""
    ctx = load_context(run_id=run_id)
    output = output or (settings.data_dir / "raw" / f"scrape_results_{ctx.run_id[:8]}.csv")
    output.parent.mkdir(parents=True, exist_ok=True)
    ctx.results.to_csv(output, index=False)
    console.print(f"[green]✓ CSV exportado:[/] {output} ({len(ctx.results)} filas)")


if __name__ == "__main__":
    app()
