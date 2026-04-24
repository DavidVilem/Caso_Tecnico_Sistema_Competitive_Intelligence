"""Tests de unidad para el Competitive Intelligence System.

Todos los tests usan MockScraper para ser reproducibles sin red.
Corren en <5 segundos.
"""

from __future__ import annotations

import asyncio
import tempfile
from datetime import datetime
from pathlib import Path

import pytest

from src.analysis import metrics as M
from src.analysis.insights import generate_insights
from src.analysis.loader import load_context
from src.config import ScrapingMode
from src.models import (
    Address,
    Platform,
    Product,
    ScrapeResult,
    ScrapeStatus,
    Stratum,
    Vertical,
)
from src.orchestrator.rate_limiter import TokenBucket
from src.orchestrator.runner import ScrapingRunner, load_addresses, load_products
from src.scrapers import MockScraper
from src.storage.db import Database


# -------------------------------------------------------------------
# Fixtures
# -------------------------------------------------------------------
@pytest.fixture
def tmp_db(tmp_path: Path) -> Database:
    return Database(db_path=tmp_path / "test.db")


@pytest.fixture
def sample_address() -> Address:
    return Address(
        id="A01", stratum=Stratum.PREMIUM_CENTRAL,
        alcaldia="Miguel Hidalgo", colonia="Polanco",
        street="Masaryk 201", lat=19.43, lng=-99.19,
    )


@pytest.fixture
def sample_products() -> list[Product]:
    return [
        Product(
            id="BIGMAC", category=Vertical.FAST_FOOD, brand="McDonalds",
            name="Big Mac", description="Big Mac individual",
            search_terms=["Big Mac"], expected_price_mxn_range=(85.0, 115.0),
        ),
        Product(
            id="MCCOMBO", category=Vertical.FAST_FOOD, brand="McDonalds",
            name="Combo", description="Combo mediano",
            search_terms=["Combo Big Mac"], expected_price_mxn_range=(155.0, 195.0),
        ),
    ]


# ===================================================================
# Config / models
# ===================================================================
class TestModels:
    def test_address_coords_validated(self):
        with pytest.raises(ValueError):
            Address(
                id="X", stratum=Stratum.PREMIUM_CENTRAL,
                alcaldia="x", colonia="y", street="z",
                lat=200.0, lng=0.0,   # inválido
            )

    def test_discount_pct_negative_coerced(self):
        from src.models import PriceQuote
        q = PriceQuote(product_id="P", discount_pct=-0.15)
        # -0.15 → 15.0 (se asume que era fraccional)
        assert 0 <= q.discount_pct <= 100

    def test_load_addresses_catalog(self):
        addresses = load_addresses()
        assert len(addresses) == 25
        assert all(isinstance(a, Address) for a in addresses)
        strata = {a.stratum for a in addresses}
        assert len(strata) == 5  # los 5 estratos cubiertos

    def test_load_products_catalog(self):
        products = load_products()
        assert len(products) >= 5
        assert any(p.id == "BIGMAC" for p in products)


# ===================================================================
# Mock scraper
# ===================================================================
class TestMockScraper:
    def test_mock_produces_result(self, sample_address, sample_products):
        scraper = MockScraper(platform=Platform.RAPPI, seed=42)
        result = asyncio.run(scraper.scrape(sample_address, sample_products))
        assert result.platform == Platform.RAPPI
        # Status debe ser MOCK (transparencia)
        assert result.status in (ScrapeStatus.MOCK, ScrapeStatus.NOT_AVAILABLE)

    def test_mock_is_deterministic(self, sample_address, sample_products):
        s1 = MockScraper(platform=Platform.RAPPI, seed=42, simulate_latency=False)
        s2 = MockScraper(platform=Platform.RAPPI, seed=42, simulate_latency=False)
        r1 = asyncio.run(s1.scrape(sample_address, sample_products))
        r2 = asyncio.run(s2.scrape(sample_address, sample_products))
        # Con mismo seed, mismos resultados
        if r1.status == ScrapeStatus.MOCK and r2.status == ScrapeStatus.MOCK:
            assert len(r1.quotes) == len(r2.quotes)
            if r1.quotes:
                assert r1.quotes[0].unit_price_mxn == r2.quotes[0].unit_price_mxn

    def test_rappi_prices_higher_than_didi_on_avg(self, sample_address, sample_products):
        """El modelo inyecta Rappi premium. Verificamos la señal plantada."""
        # Corremos en 10 direcciones para promediar
        from src.orchestrator.runner import load_addresses
        addrs = load_addresses()[:10]
        rappi_prices = []
        didi_prices = []
        for addr in addrs:
            r = asyncio.run(MockScraper(Platform.RAPPI, seed=42,
                                        simulate_latency=False).scrape(addr, sample_products))
            d = asyncio.run(MockScraper(Platform.DIDI, seed=42,
                                        simulate_latency=False).scrape(addr, sample_products))
            if r.quotes:
                rappi_prices.extend(q.unit_price_mxn for q in r.quotes if q.unit_price_mxn)
            if d.quotes:
                didi_prices.extend(q.unit_price_mxn for q in d.quotes if q.unit_price_mxn)

        if rappi_prices and didi_prices:
            assert sum(rappi_prices)/len(rappi_prices) > sum(didi_prices)/len(didi_prices), (
                "Rappi debería tener premium en mock por diseño"
            )


# ===================================================================
# Storage
# ===================================================================
class TestStorage:
    def test_save_and_read_result(self, tmp_db: Database):
        from src.models import PriceQuote, RunManifest, CheckoutEstimate
        run = RunManifest(run_id="run-1", started_at=datetime.utcnow(), mode="MOCK")
        tmp_db.save_run(run)

        result = ScrapeResult(
            run_id="run-1", scraped_at=datetime.utcnow(),
            platform=Platform.RAPPI, address_id="A01", vertical=Vertical.FAST_FOOD,
            status=ScrapeStatus.MOCK,
            quotes=[PriceQuote(product_id="BIGMAC", unit_price_mxn=95.0)],
            checkout=CheckoutEstimate(delivery_fee_mxn=20.0, eta_min_minutes=25),
        )
        tmp_db.save_result(result)

        df = tmp_db.get_results_df(run_id="run-1")
        assert len(df) == 1
        assert df.iloc[0]["unit_price_mxn"] == 95.0

    def test_count_by_status(self, tmp_db: Database):
        from src.models import RunManifest
        run = RunManifest(run_id="r-status", started_at=datetime.utcnow(), mode="MOCK")
        tmp_db.save_run(run)
        for status in [ScrapeStatus.MOCK, ScrapeStatus.MOCK, ScrapeStatus.BLOCKED]:
            tmp_db.save_result(ScrapeResult(
                run_id="r-status", scraped_at=datetime.utcnow(),
                platform=Platform.RAPPI, address_id="A01",
                vertical=Vertical.FAST_FOOD, status=status,
            ))
        counts = tmp_db.count_by_status("r-status")
        assert counts.get("mock") == 2
        assert counts.get("blocked") == 1


# ===================================================================
# Rate limiter
# ===================================================================
class TestRateLimiter:
    def test_token_bucket_respects_rate(self):
        async def _test():
            bucket = TokenBucket(rps=10.0, burst=1)
            import time
            start = time.monotonic()
            for _ in range(3):
                await bucket.acquire()
            elapsed = time.monotonic() - start
            # 3 tokens @ 10 rps con burst=1 → al menos 2 ciclos de espera
            assert elapsed >= 0.15
        asyncio.run(_test())


# ===================================================================
# Orchestrator end-to-end
# ===================================================================
class TestOrchestrator:
    def test_mock_run_e2e(self, tmp_path):
        """Corre un run con modo MOCK en un subset de direcciones."""
        # Cargamos solo 3 direcciones para velocidad
        all_addrs = load_addresses()
        subset = all_addrs[:3]

        runner = ScrapingRunner(
            mode=ScrapingMode.MOCK,
            platforms=[Platform.RAPPI, Platform.UBEREATS, Platform.DIDI],
            db=Database(db_path=tmp_path / "test.db"),
        )
        manifest = asyncio.run(runner.run(addresses=subset))

        assert manifest.total_results == 9  # 3 addrs × 3 plats
        assert manifest.successes >= 5     # algunos pueden caer en NOT_AVAILABLE

    def test_full_catalog_run(self, tmp_path):
        """Run completo con el catálogo real (25 direcciones)."""
        runner = ScrapingRunner(
            mode=ScrapingMode.MOCK,
            db=Database(db_path=tmp_path / "full.db"),
        )
        manifest = asyncio.run(runner.run())
        assert manifest.total_results == 75  # 25 × 3
        # Las 75 filas pueden ser: MOCK, NOT_AVAILABLE (fuera cobertura),
        # BLOCKED o ERROR. No_available cuenta aparte.
        assert manifest.successes + manifest.failures + manifest.blocked <= 75


# ===================================================================
# Metrics & insights (end-to-end desde datos en DB)
# ===================================================================
@pytest.fixture(scope="module")
def populated_db(tmp_path_factory):
    """Corre un scraping completo en MOCK y devuelve el Database.

    `scope=module` → solo se ejecuta una vez, no por test. Evita que
    los 7 tests downstream regeneren la DB cada uno.
    """
    tmp_path = tmp_path_factory.mktemp("populated_db")
    db_path = tmp_path / "populated.db"
    db = Database(db_path=db_path)
    runner = ScrapingRunner(mode=ScrapingMode.MOCK, db=db)
    asyncio.run(runner.run())
    return db


def _load_ctx_from_db(db: Database):
    """Construye un AnalysisContext sin depender del settings.db_path global."""
    from src.analysis.loader import AnalysisContext
    from src.orchestrator.runner import load_addresses as _la
    import pandas as pd

    run_id = db.get_latest_run_id()
    results = db.get_results_df(run_id=run_id)
    promos = db.get_promotions(run_id=run_id)
    addrs = pd.DataFrame([a.model_dump() for a in _la()])

    for col in ["unit_price_mxn", "discount_price_mxn", "discount_pct",
                "delivery_fee_mxn", "service_fee_mxn", "total_fees_mxn",
                "eta_min_minutes", "eta_max_minutes"]:
        if col in results.columns:
            results[col] = pd.to_numeric(results[col], errors="coerce")

    results = results.merge(
        addrs[["id", "stratum", "alcaldia", "colonia"]],
        left_on="address_id", right_on="id", how="left",
    )
    return AnalysisContext(run_id=run_id, results=results,
                           promotions=promos, addresses=addrs)


class TestMetrics:
    def test_price_index_computed(self, populated_db):
        ctx = _load_ctx_from_db(populated_db)
        pi = M.price_index_by_stratum(ctx)
        assert not pi.empty
        assert "avg_price_index" in pi.columns
        # Por diseño del mock, Rappi debería ser >100 (premium)
        assert pi["avg_price_index"].mean() > 100

    def test_fees_gap_surfaces_periphery(self, populated_db):
        """El mock inyecta ventaja de UberEats en working_class / periphery.

        Con seed=42 Rappi tiene 0 cobertura en periferia para este run, así
        que la señal aparece más claramente en working_class. Verificamos
        que al menos un estrato de baja sofisticación tiene gap positivo.
        """
        ctx = _load_ctx_from_db(populated_db)
        gap = M.fees_gap_rappi_vs_min(ctx)
        low_income = gap[gap["stratum"].isin(["working_class", "periphery_growth"])]
        assert not low_income.empty
        # Al menos un estrato de clase popular debe tener rappi_gap_pct > 0
        # (en los que hay datos válidos)
        valid = low_income.dropna(subset=["rappi_gap_pct"])
        assert len(valid) >= 1
        assert (valid["rappi_gap_pct"] > 0).any(), (
            "Debería haber gap positivo en zonas de baja sofisticación"
        )

    def test_headline_kpis_complete(self, populated_db):
        ctx = _load_ctx_from_db(populated_db)
        kpis = M.headline_kpis(ctx)
        assert kpis
        assert "rappi_price_premium_pct" in kpis
        assert "rappi_eta_advantage_min" in kpis


class TestInsights:
    def test_generates_insights(self, populated_db):
        ctx = _load_ctx_from_db(populated_db)
        insights = generate_insights(ctx, top_k=5)
        assert len(insights) >= 1
        assert all(i.finding and i.impact and i.recommendation for i in insights)

    def test_fee_gap_insight_detected(self, populated_db):
        ctx = _load_ctx_from_db(populated_db)
        insights = generate_insights(ctx, top_k=5)
        fee_insights = [i for i in insights if i.category == "fees"]
        assert len(fee_insights) >= 1


class TestReporting:
    def test_markdown_render(self, populated_db):
        ctx = _load_ctx_from_db(populated_db)
        from src.reporting.report import render_markdown
        md = render_markdown(ctx)
        assert "# Informe" in md
        assert "Top 5 Insights" in md

    def test_html_render(self, populated_db):
        ctx = _load_ctx_from_db(populated_db)
        from src.reporting.report import render_html
        html = render_html(ctx)
        assert "<html" in html
        assert "Rappi" in html
