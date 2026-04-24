-- =====================================================================
-- Rappi Competitive Intelligence — esquema SQLite
--
-- Diseño: normalizado 3NF con una tabla por entidad. No optimizamos para
-- lectura masiva (no hay millones de filas) pero sí para integridad
-- referencial y query ergonómica.
-- =====================================================================

-- Manifiesto de cada ejecución de scraping
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    mode TEXT NOT NULL CHECK(mode IN ('LIVE', 'MOCK', 'HYBRID')),
    addresses_scraped INTEGER DEFAULT 0,
    total_results INTEGER DEFAULT 0,
    successes INTEGER DEFAULT 0,
    failures INTEGER DEFAULT 0,
    blocked INTEGER DEFAULT 0,
    notes TEXT
);

-- Resultados de scrape individuales
-- Cada fila = una plataforma × una dirección × un momento
CREATE TABLE IF NOT EXISTS scrape_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    scraped_at TEXT NOT NULL,
    platform TEXT NOT NULL CHECK(platform IN ('rappi', 'ubereats', 'didi')),
    address_id TEXT NOT NULL,
    vertical TEXT NOT NULL,
    status TEXT NOT NULL,
    error_message TEXT,
    store_id TEXT,
    store_name TEXT,
    delivery_fee_mxn REAL,
    service_fee_mxn REAL,
    small_order_fee_mxn REAL,
    total_fees_mxn REAL,
    eta_min_minutes INTEGER,
    eta_max_minutes INTEGER,
    promo_code_applied TEXT,
    screenshot_path TEXT,
    html_snapshot_path TEXT,
    user_agent TEXT,
    proxy_used INTEGER DEFAULT 0,
    retries INTEGER DEFAULT 0,
    duration_ms INTEGER,
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

-- Cotizaciones individuales de producto (1-a-muchos con scrape_results)
CREATE TABLE IF NOT EXISTS price_quotes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scrape_result_id INTEGER NOT NULL,
    product_id TEXT NOT NULL,
    product_name_on_platform TEXT,
    unit_price_mxn REAL,
    discount_price_mxn REAL,
    discount_pct REAL,
    currency TEXT DEFAULT 'MXN',
    available INTEGER DEFAULT 1,
    FOREIGN KEY (scrape_result_id) REFERENCES scrape_results(id) ON DELETE CASCADE
);

-- Promociones observadas por scrape
CREATE TABLE IF NOT EXISTS promotions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    scrape_result_id INTEGER NOT NULL,
    description TEXT NOT NULL,
    FOREIGN KEY (scrape_result_id) REFERENCES scrape_results(id) ON DELETE CASCADE
);

-- Índices para las consultas más frecuentes del análisis
CREATE INDEX IF NOT EXISTS idx_scrape_run ON scrape_results(run_id);
CREATE INDEX IF NOT EXISTS idx_scrape_platform_addr ON scrape_results(platform, address_id);
CREATE INDEX IF NOT EXISTS idx_scrape_status ON scrape_results(status);
CREATE INDEX IF NOT EXISTS idx_quotes_product ON price_quotes(product_id);
CREATE INDEX IF NOT EXISTS idx_quotes_result ON price_quotes(scrape_result_id);
