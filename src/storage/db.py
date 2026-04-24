"""Capa de persistencia: SQLite.

Expone `Database` con métodos de alto nivel para:
  * Inicializar el esquema
  * Persistir ScrapeResult (y su cadena de price_quotes, promotions)
  * Consultar por run_id / platform / address

Usamos SQLite porque:
  1. Zero setup para el evaluador (solo `pip install` y corre)
  2. Reproducible: la base es un archivo que se puede adjuntar al repo
  3. Suficiente: con 25 direcciones × 3 plataformas × N productos
     nunca pasamos de ~10k filas
  4. Fácil de migrar después a Postgres (mismo SQL con pocos cambios)
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Iterator

from src.config import settings
from src.models import (
    PriceQuote,
    RunManifest,
    ScrapeResult,
    ScrapeStatus,
)

logger = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).parent / "schema.sql"


class Database:
    """Wrapper fino sobre sqlite3 con contract de tipos fuerte."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.path = Path(db_path) if db_path else settings.db_path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    # ------------------------------------------------------------------
    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        """Conexión con FK activado y row_factory para dict-like access."""
        conn = sqlite3.connect(self.path, detect_types=sqlite3.PARSE_DECLTYPES)
        conn.execute("PRAGMA foreign_keys = ON")
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        ddl = SCHEMA_PATH.read_text(encoding="utf-8")
        with self._conn() as c:
            c.executescript(ddl)
        logger.debug("Schema inicializado en %s", self.path)

    # ==================================================================
    # Escritura
    # ==================================================================
    def save_run(self, manifest: RunManifest) -> None:
        """Inserta o actualiza el manifest del run."""
        with self._conn() as c:
            c.execute(
                """
                INSERT INTO runs (run_id, started_at, finished_at, mode,
                                  addresses_scraped, total_results,
                                  successes, failures, blocked, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    finished_at = excluded.finished_at,
                    addresses_scraped = excluded.addresses_scraped,
                    total_results = excluded.total_results,
                    successes = excluded.successes,
                    failures = excluded.failures,
                    blocked = excluded.blocked,
                    notes = excluded.notes
                """,
                (
                    manifest.run_id,
                    manifest.started_at.isoformat(),
                    manifest.finished_at.isoformat() if manifest.finished_at else None,
                    manifest.mode,
                    manifest.addresses_scraped,
                    manifest.total_results,
                    manifest.successes,
                    manifest.failures,
                    manifest.blocked,
                    manifest.notes,
                ),
            )

    def save_result(self, r: ScrapeResult) -> int:
        """Persiste un ScrapeResult completo (cascada a quotes + promos)."""
        with self._conn() as c:
            cur = c.execute(
                """
                INSERT INTO scrape_results (
                    run_id, scraped_at, platform, address_id, vertical,
                    status, error_message, store_id, store_name,
                    delivery_fee_mxn, service_fee_mxn, small_order_fee_mxn,
                    total_fees_mxn, eta_min_minutes, eta_max_minutes,
                    promo_code_applied, screenshot_path, html_snapshot_path,
                    user_agent, proxy_used, retries, duration_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    r.run_id,
                    r.scraped_at.isoformat(),
                    r.platform.value,
                    r.address_id,
                    r.vertical.value,
                    r.status.value,
                    r.error_message,
                    r.store_id,
                    r.store_name,
                    r.checkout.delivery_fee_mxn if r.checkout else None,
                    r.checkout.service_fee_mxn if r.checkout else None,
                    r.checkout.small_order_fee_mxn if r.checkout else None,
                    r.checkout.total_fees_mxn if r.checkout else None,
                    r.checkout.eta_min_minutes if r.checkout else None,
                    r.checkout.eta_max_minutes if r.checkout else None,
                    r.checkout.promo_code_applied if r.checkout else None,
                    r.screenshot_path,
                    r.html_snapshot_path,
                    r.user_agent,
                    int(r.proxy_used),
                    r.retries,
                    r.duration_ms,
                ),
            )
            result_id = cur.lastrowid

            for q in r.quotes:
                c.execute(
                    """
                    INSERT INTO price_quotes (
                        scrape_result_id, product_id, product_name_on_platform,
                        unit_price_mxn, discount_price_mxn, discount_pct,
                        currency, available
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result_id, q.product_id, q.product_name_on_platform,
                        q.unit_price_mxn, q.discount_price_mxn, q.discount_pct,
                        q.currency, int(q.available),
                    ),
                )

            for promo in r.promotions:
                c.execute(
                    "INSERT INTO promotions (scrape_result_id, description) VALUES (?, ?)",
                    (result_id, promo),
                )

            return result_id

    # ==================================================================
    # Lectura
    # ==================================================================
    def get_latest_run_id(self) -> str | None:
        with self._conn() as c:
            row = c.execute(
                "SELECT run_id FROM runs ORDER BY started_at DESC LIMIT 1"
            ).fetchone()
            return row["run_id"] if row else None

    def list_runs(self, limit: int = 20) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM runs ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_results_df(self, run_id: str | None = None):
        """Devuelve un DataFrame con todos los resultados (joined con quotes).
        Esta es la vista que consume la capa de análisis.
        """
        import pandas as pd

        query = """
        SELECT
            sr.id AS result_id,
            sr.run_id,
            sr.scraped_at,
            sr.platform,
            sr.address_id,
            sr.vertical,
            sr.status,
            sr.store_id,
            sr.store_name,
            sr.delivery_fee_mxn,
            sr.service_fee_mxn,
            sr.total_fees_mxn,
            sr.eta_min_minutes,
            sr.eta_max_minutes,
            sr.promo_code_applied,
            sr.duration_ms,
            pq.product_id,
            pq.product_name_on_platform,
            pq.unit_price_mxn,
            pq.discount_price_mxn,
            pq.discount_pct,
            pq.available
        FROM scrape_results sr
        LEFT JOIN price_quotes pq ON pq.scrape_result_id = sr.id
        """
        params: tuple = ()
        if run_id:
            query += " WHERE sr.run_id = ?"
            params = (run_id,)
        query += " ORDER BY sr.scraped_at, sr.platform, sr.address_id"

        with self._conn() as c:
            return pd.read_sql_query(query, c, params=params)

    def get_promotions(self, run_id: str | None = None):
        """DataFrame de promociones con su contexto (plataforma, dirección)."""
        import pandas as pd

        query = """
        SELECT sr.run_id, sr.platform, sr.address_id, p.description
        FROM promotions p
        JOIN scrape_results sr ON sr.id = p.scrape_result_id
        """
        params: tuple = ()
        if run_id:
            query += " WHERE sr.run_id = ?"
            params = (run_id,)

        with self._conn() as c:
            return pd.read_sql_query(query, c, params=params)

    def count_by_status(self, run_id: str) -> dict[str, int]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT status, COUNT(*) AS n FROM scrape_results WHERE run_id=? GROUP BY status",
                (run_id,),
            ).fetchall()
            return {r["status"]: r["n"] for r in rows}
