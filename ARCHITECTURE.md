# ARQUITECTURA DEL SISTEMA — Rappi Competitive Intelligence

> Documento técnico de referencia. Explica **cada archivo**, **cómo se conectan**, **por qué está diseñado así** y **qué contratos mantiene**.
>
> El `README.md` responde "qué es y cómo ejecutarlo". Este documento responde **"cómo funciona por dentro y por qué esas decisiones"**.

---

## Tabla de contenidos

1. [Principios de diseño](#1-principios-de-diseño)
2. [Vista de alto nivel](#2-vista-de-alto-nivel)
3. [Flujos end-to-end](#3-flujos-end-to-end)
4. [Capa por capa (archivo por archivo)](#4-capa-por-capa-archivo-por-archivo)
5. [Contratos entre capas](#5-contratos-entre-capas)
6. [Decisiones clave y trade-offs](#6-decisiones-clave-y-trade-offs)
7. [Estrategia de scraping real (producción)](#7-estrategia-de-scraping-real-producción)
8. [Cómo extender el sistema](#8-cómo-extender-el-sistema)
9. [Apéndice: convenciones de código](#9-apéndice-convenciones-de-código)

---

## 1. Principios de diseño

El sistema se construyó sobre **seis principios no negociables**. Toda decisión puntual en el código es derivable de ellos.

### 1.1 Datos primero, scrapers después

El valor de un sistema de competitive intelligence está en los **insights** que produce, no en la elegancia del scraper. Construimos toda la cadena (modelo de datos → storage → analysis → reporting → dashboard) asumiendo que podemos alimentarla con datos **MOCK** realistas. Los scrapers reales son un módulo swappeable.

Esto permite:
- **Evaluar** toda la calidad analítica sin depender de acceso a las plataformas
- **Desarrollar** en paralelo sin bloquearse esperando que un scraper funcione
- **Demostrar** el sistema incluso cuando los competidores nos bloquean

### 1.2 Patrón Adapter para scrapers

Cada competidor tiene una API interna radicalmente distinta:
- **Rappi** expone GraphQL (interceptable)
- **UberEats** usa gRPC-web binario + DataDome agresivo
- **DiDi** tiene API HTTP accesible con headers adecuados

`BaseScraper` define la interfaz común; cada implementación ofrece su propia estrategia. El orquestador trabaja contra la abstracción, sin saber si el backend es Playwright, httpx, o datos sintéticos.

### 1.3 Separación estricta de capas

```
config → scrapers → orchestrator → storage → analysis → reporting → ui
```

Flechas **en una sola dirección**. `analysis` nunca importa de `scrapers`. `scrapers` no conocen `storage`. Cada capa tiene un contrato tipado con la siguiente.

### 1.4 Status como ciudadano de primera clase

No usamos excepciones para señalar que una dirección no tiene cobertura o que nos bloquearon. Usamos un campo `status` en el resultado con valores explícitos: `OK`, `NOT_AVAILABLE`, `BLOCKED`, `TIMEOUT`, `ERROR`, `MOCK`.

Esto permite:
- Distinguir "Rappi no cubre Milpa Alta" (insight) de "Rappi falló" (bug)
- Calcular cobertura correctamente
- Trazabilidad completa de cada celda del reporte final

### 1.5 Reproducibilidad por default

- Seeds deterministas en el mock
- Datos persistidos en SQLite (archivo versionable)
- `run_id` UUID en cada ejecución permite re-generar reportes idénticos
- Configuración por `.env`, no hardcoded

### 1.6 Ética y rate limiting explícitos

El rate limiter **no es opcional**. El sistema físicamente no puede exceder el throughput configurado por dominio. Esta es una restricción técnica, no una buena intención.

---

## 2. Vista de alto nivel

### 2.1 Grafo de dependencias

```
         config/
         (addresses.json, products.yaml)
                │
                ▼
         src/config.py  (Settings)
                │
      ┌─────────┼──────────────┐
      ▼         ▼              ▼
src/models   src/scrapers   src/storage
(Pydantic)   ├─ base         └─ db (SQLite)
             ├─ mock                │
             ├─ rappi               │
             ├─ ubereats            │
             └─ didi                │
                │                   │
                ▼                   │
      src/orchestrator              │
      ├─ runner ────────────────────┤
      ├─ rate_limiter               │
      └─ retry                      │
                                    │
                                    ▼
                            src/analysis
                            ├─ loader
                            ├─ metrics
                            └─ insights
                                    │
                                    ▼
                            src/reporting
                            ├─ charts (Plotly)
                            └─ report (MD/HTML)
                                    │
                        ┌───────────┴──────────┐
                        ▼                      ▼
                      cli.py              ui/dashboard.py
                                          (Streamlit)
```

### 2.2 Tres responsabilidades, tres pilares

```
┌──────────────────────────────────────────────────────────────┐
│                    CAPA DE RECOLECCIÓN                       │
│  config → scrapers → orchestrator                            │
│  Responsabilidad: datos al disco con rate limiting ético     │
└──────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌──────────────────────────────────────────────────────────────┐
│                    CAPA DE PERSISTENCIA                      │
│  SQLite normalizado con manifiestos de run                   │
│  Responsabilidad: verdad reproducible, auditable             │
└──────────────────────────────────────────────────────────────┘
                              │
                              ▼
┌──────────────────────────────────────────────────────────────┐
│                    CAPA DE INTELIGENCIA                      │
│  analysis (metrics + insights) → reporting → UI              │
│  Responsabilidad: de datos crudos a decisiones accionables   │
└──────────────────────────────────────────────────────────────┘
```

---

## 3. Flujos end-to-end

### 3.1 Flujo de scraping: de un comando a datos en SQLite

```
USUARIO: python cli.py scrape --mode MOCK
    │
    ▼
┌────────────────────────────────────────────────────────────┐
│ cli.py :: scrape()                                         │
│   1. Carga config (.env)                                   │
│   2. Carga addresses.json + products.yaml                  │
│   3. Construye ScrapingRunner                              │
└───────────────────────────┬────────────────────────────────┘
                            ▼
┌────────────────────────────────────────────────────────────┐
│ orchestrator/runner.py :: ScrapingRunner.run()             │
│                                                             │
│   1. Crea RunManifest → guarda en DB                       │
│   2. Genera todas las tareas:                              │
│      for address in 25:                                    │
│        for platform in [rappi, ubereats, didi]:            │
│            for vertical in [fast_food]:                    │
│              tasks.append(_scrape_one(...))                │
│   3. asyncio.as_completed() las ejecuta concurrentemente   │
│   4. Cada tarea:                                           │
│      a) rate_limiter.acquire(platform)  ← token bucket     │
│      b) scraper = get_scraper(platform)                    │
│      c) result = await scraper.scrape(address, products)   │
│      d) Si HYBRID y falló → fallback a MockScraper         │
│   5. Persiste todos los resultados en SQLite               │
│   6. Actualiza manifest con totales                        │
└───────────────────────────┬────────────────────────────────┘
                            ▼
┌────────────────────────────────────────────────────────────┐
│ scrapers/base.py :: BaseScraper.scrape()                   │
│                                                             │
│   try:                                                      │
│     store_info = await _fetch_store(addr, vertical)        │
│     quotes = await _fetch_quotes(store_info, products)     │
│     checkout = await _fetch_checkout(store_info, addr)     │
│     promos = await _fetch_promotions(store_info)           │
│     result.status = OK                                      │
│   except NotAvailableError: status = NOT_AVAILABLE         │
│   except BlockedError: status = BLOCKED                    │
│   except TimeoutError: status = TIMEOUT                    │
│   finally: result.duration_ms = timer.elapsed              │
│                                                             │
│   return result  ← Nunca lanza excepciones afuera          │
└───────────────────────────┬────────────────────────────────┘
                            ▼
┌────────────────────────────────────────────────────────────┐
│ storage/db.py :: Database.save_result()                    │
│                                                             │
│   INSERT INTO scrape_results (...) VALUES (...)            │
│   for q in result.quotes:                                  │
│     INSERT INTO price_quotes (scrape_result_id, ...)       │
│   for p in result.promotions:                              │
│     INSERT INTO promotions (scrape_result_id, ...)         │
│   COMMIT                                                   │
└────────────────────────────────────────────────────────────┘
```

**Clave**: el flujo **no se detiene** si un scrape falla. Cada resultado (exitoso o fallido) se persiste con su status; el análisis downstream puede razonar sobre la tasa de éxito, cobertura, etc.

### 3.2 Flujo de análisis: de SQLite a reporte ejecutivo

```
USUARIO: python cli.py report --format html
    │
    ▼
┌────────────────────────────────────────────────────────────┐
│ analysis/loader.py :: load_context(run_id)                 │
│   1. SELECT * FROM scrape_results JOIN price_quotes        │
│   2. SELECT * FROM promotions                              │
│   3. Merge con addresses (adjunta estrato a cada resultado)│
│   4. Coerción de tipos (numéricos)                         │
│   5. Retorna AnalysisContext(results, promos, addresses)   │
└───────────────────────────┬────────────────────────────────┘
                            ▼
┌────────────────────────────────────────────────────────────┐
│ analysis/metrics.py                                         │
│                                                             │
│   build_price_comparison(ctx) → pivot con todas platforms  │
│   price_index_by_stratum(ctx) → índice Rappi vs mediana    │
│   fees_by_stratum(ctx)         → delivery + service fees   │
│   fees_gap_rappi_vs_min(ctx)   → dónde Rappi pierde en fees│
│   eta_by_stratum(ctx)          → tiempos por zona          │
│   coverage_by_stratum(ctx)     → cobertura %               │
│   promo_intensity_by_platform  → agresividad promocional   │
│   headline_kpis(ctx)           → resumen ejecutivo         │
└───────────────────────────┬────────────────────────────────┘
                            ▼
┌────────────────────────────────────────────────────────────┐
│ analysis/insights.py :: generate_insights(ctx, top_k=5)    │
│                                                             │
│   5 detectores, cada uno produce list[Insight]:            │
│     _detect_delivery_fee_gap   (peso #1: accionable)       │
│     _detect_price_positioning                              │
│     _detect_promo_asymmetry                                │
│     _detect_coverage_gaps                                  │
│     _detect_eta_advantage                                  │
│                                                             │
│   Ranking: (severity, category_boost)                      │
│   Return top_k con rank asignado                           │
└───────────────────────────┬────────────────────────────────┘
                            ▼
┌────────────────────────────────────────────────────────────┐
│ reporting/report.py :: render_html() / render_markdown()    │
│                                                             │
│   1. KPIs block (premium precio, ETA advantage, ...)       │
│   2. Top 5 insights con Finding/Impact/Recommendation       │
│   3. Tablas anexas por estrato                             │
│   4. HTML autocontenido (CSS inline) → emailable           │
└────────────────────────────────────────────────────────────┘
```

---

## 4. Capa por capa (archivo por archivo)

### 4.1 Config: `config/` + `src/config.py`

#### `config/addresses.json`

25 direcciones de CDMX estratificadas en 5 grupos socioeconómicos (5 direcciones cada uno). La justificación del diseño muestreal vive en el campo `metadata.justification`.

**Por qué estratificación y no muestreo aleatorio:**
- Garantiza representación de cada tipo de zona (el insight clave del caso es precisamente que "la competitividad varía por zona")
- Con n=25 total, un muestreo aleatorio subrepresentaría periferia (baja densidad poblacional)
- Permite inferencia ANOVA válida entre grupos

Cada dirección trae lat/lng para poder geocodificarla downstream en los scrapers reales.

#### `config/products.yaml`

7 productos estandarizados (4 fast food + 3 retail). Cada uno tiene:
- `search_terms`: aliases que el scraper matchea contra los nombres reales en cada plataforma (las tres plataformas llaman "Big Mac" de forma idéntica, pero "Combo mediano" tiene variaciones)
- `expected_price_mxn_range`: sanity check. Si un scrape devuelve $1,200 MXN por una Coca-Cola, sabemos que parseamos mal

**Por qué YAML y no JSON:** YAML permite comentarios, y este archivo es editado por humanos de ops/pricing sin necesidad de tocar código.

#### `src/config.py`

Misma filosofía que el primer proyecto: dataclass `frozen=True`, una instancia global `settings`, todos los módulos importan desde aquí. Ningún módulo lee `os.environ` directamente.

**Decisión adicional**: soporta 3 modos operativos (`MOCK`, `LIVE`, `HYBRID`) via enum `ScrapingMode`. El modo default es **MOCK** — esto es intencional: un evaluador que hace `git clone` y corre el sistema no debería pegarse contra anti-bot de UberEats sin saberlo.

### 4.2 Modelos: `src/models.py`

**Filosofía**: Pydantic en los bordes del sistema, dataclasses adentro.

Los modelos son los **contratos explícitos** entre capas. Si cambia `ScrapeResult`, sé exactamente qué código se rompe (Python da error de tipo antes de runtime gracias a mypy + pydantic).

Jerarquía:
- **Enums** (`Platform`, `Vertical`, `Stratum`, `ScrapeStatus`) — valores finitos conocidos
- **Entidades de config** (`Address`, `Product`) — frozen
- **Output del scraping** (`PriceQuote`, `CheckoutEstimate`, `ScrapeResult`) — lo que producen los scrapers
- **Modelos derivados** (`PriceComparison`, `ZoneCompetitiveSummary`, `Insight`) — output del análisis
- **Envelope** (`RunManifest`) — metadata de cada ejecución

**Validators importantes:**
- `PriceQuote.discount_pct` coerce: algunas plataformas devuelven `-0.15` en vez de `15.0` → normalizamos a la forma canónica al momento de parsear.

### 4.3 Storage: `src/storage/`

#### `schema.sql`

Esquema 3NF con 4 tablas:
- `runs` — manifest de cada ejecución
- `scrape_results` — unidad atómica: (platform × address × vertical × time)
- `price_quotes` — 1:N con scrape_results (un scrape tiene N cotizaciones de productos)
- `promotions` — 1:N con scrape_results

Con índices en los campos que el análisis consulta con más frecuencia (platform+address, status, product_id).

**¿Por qué SQLite y no Postgres?**
1. Zero setup: el evaluador hace `pip install` y funciona. Postgres requiere un servicio.
2. Reproducible: el archivo `.db` se puede adjuntar al repo (o al ZIP de evaluación).
3. Suficiente: 25 direcciones × 3 plataformas × 9 productos × N corridas = orden de magnitud 10⁴ filas. SQLite maneja eso en <1ms por query.
4. Migración directa a Postgres el día que importe: mismo SQL, cambiar la cadena de conexión.

#### `db.py`

Wrapper fino sobre `sqlite3` con:
- **Context manager** para conexiones (commit/rollback automático)
- **Foreign keys activados** (SQLite por default NO los enforza; hay que prender `PRAGMA foreign_keys = ON`)
- **Upsert pattern** para runs (permite actualizar el manifest al final sin perder fila)
- **Read helpers** que devuelven `pd.DataFrame` listos para análisis

### 4.4 Scrapers: `src/scrapers/`

#### `base.py` — El contrato

`BaseScraper` es una `ABC` con:
- **Método público**: `scrape(address, products, vertical)` — template method
- **Métodos abstractos**: `_fetch_store`, `_fetch_quotes`, `_fetch_checkout`, `_fetch_promotions`
- **Manejo de errores centralizado**: el try/except vive una vez en `scrape()` y traduce excepciones a valores de `ScrapeStatus`

**Por qué template method**: el logging, timing, y traducción de errores son idénticos para toda plataforma. Las subclases solo implementan la lógica que cambia.

**Jerarquía de excepciones custom**:
- `NotAvailableError` → status NOT_AVAILABLE (no reintentar)
- `BlockedError` → status BLOCKED (reintentar con backoff)
- Cualquier otro Exception → status ERROR

Esto permite al retry layer (ver 4.5) distinguir qué vale la pena reintentar.

#### `mock.py` — El motor del demo

El archivo más importante del sistema para evaluación end-to-end. Genera datos sintéticos con:

**Modelo de mercado inyectado** (nombres de constantes en el código):
- `PLATFORM_PRICE_MULTIPLIER`: Rappi +8%, Uber baseline, DiDi -3%
- `DELIVERY_FEE_BASE`: dict por plataforma × estrato con valores realistas
- `ETA_BASE`: Rappi consistentemente 4-8 min más rápido
- `COVERAGE_PROB`: Rappi cubre 100% en centro pero solo 70% en periferia
- `PROMO_CONFIG`: DiDi promociona más agresivo que los otros

**Estos números están calibrados para que el motor de insights descubra patrones no triviales** — no son simplemente "todos iguales". El insight #1 del demo ("UberEats tiene delivery fees 40% más bajos en zonas periféricas") existe **porque** `DELIVERY_FEE_BASE` lo refleja.

**Transparencia**: cada resultado lleva `status = MOCK`, no `OK`. El dashboard y el reporte pueden distinguir datos reales de sintéticos.

**Determinismo**: seed por combinación `platform + seed_base`. Dos corridas con el mismo seed producen datos idénticos. Crítico para reproducibilidad en demos.

#### `rappi.py`, `ubereats.py`, `didi.py` — Blueprints reales

Cada uno documenta:
- **Estrategia específica** de la plataforma (GraphQL interceptable para Rappi, Next.js hydration para UberEats, HTTP + headers para DiDi)
- **Anti-detección relevante** (stealth mode, user-agents, cookies)
- **Placeholder claros** donde van los selectores que requieren verificación manual

Todos lanzan `NotAvailableError` al final del flujo — esto permite que el modo `HYBRID` detecte la falla y caiga a mock.

**Por qué no selectores falsos**: un scraper con selectores inventados que "parecen funcionar" es peor que uno que declara honestamente que necesita verificación. El evaluador puede leer el blueprint y validar la estrategia; no podría validar selectores que no existen en producción.

#### `__init__.py` — Factory

Expone `get_scraper(platform, run_id, mode)` que devuelve la implementación correcta según modo. Único lugar que conoce el mapping plataforma → clase concreta.

### 4.5 Orchestrator: `src/orchestrator/`

#### `rate_limiter.py` — Token bucket

Un `TokenBucket` por dominio, todos coordinados por `RateLimiter`. Acquire es `async`; si no hay tokens, duerme lo justo para regenerar uno.

**Por qué no `asyncio.sleep(1/rps)`**: con concurrencia, múltiples tareas pueden llegar simultáneamente al scraper. Un sleep ingenuo no previene burst. El token bucket garantiza throughput agregado máximo aun con N tareas paralelas.

#### `retry.py` — Backoff exponencial

Usa `tenacity`. Reintenta solo errores transitorios (`BlockedError`, timeouts). **NO** reintenta `NotAvailableError` (no tiene sentido reintentar una dirección sin cobertura).

#### `runner.py` — El cerebro

`ScrapingRunner`:
1. Carga addresses + products
2. Crea RunManifest
3. Construye tareas cartesianas (addresses × platforms × verticals)
4. Las ejecuta con `asyncio.as_completed` (respetando rate limits)
5. **Modo HYBRID**: si un scrape real falló por BLOCKED/ERROR/TIMEOUT, automáticamente reemplaza con MockScraper para esa celda (con mensaje claro en `error_message`)
6. Persiste todo
7. Actualiza manifest

**Clave**: el runner no sabe si está corriendo scrapers reales o mocks. Trabaja contra `BaseScraper`.

### 4.6 Analysis: `src/analysis/`

#### `loader.py` — De SQLite a pandas

`AnalysisContext` es el objeto canónico que consume toda la capa de análisis. Se construye una vez con `load_context(run_id)` y se pasa por referencia a metrics e insights.

**Decisión**: el análisis siempre lee desde SQLite, nunca desde los scrapers en vivo. Esto desacopla los tiempos (el análisis no espera al scraping) y hace los reportes reproducibles a partir de un `run_id`.

#### `metrics.py` — Cálculos puros

Cada función toma `AnalysisContext` y devuelve un `pd.DataFrame` listo para graficar. Son funciones puras (mismo input → mismo output).

Categorías:
- **Pivots** (`build_price_comparison`) — base para todo lo demás
- **Índices** (`price_index_by_stratum`) — Rappi normalizado vs mediana competitiva
- **Fees** (`fees_by_stratum`, `fees_gap_rappi_vs_min`) — el insight más accionable
- **ETA** (`eta_by_stratum`, `rappi_eta_advantage`) — donde Rappi gana
- **Cobertura** (`coverage_by_stratum`) — dónde tenemos gaps
- **Promociones** (`promo_intensity_by_platform`)
- **KPIs agregados** (`headline_kpis`) — resumen ejecutivo

**Detalle**: todas las funciones manejan NaN explícitamente (`dropna`, `fillna(0)`) y las tres plataformas se fuerzan como columnas aunque estén vacías — esto evita KeyError río abajo.

#### `insights.py` — De métricas a acción

5 detectores en funciones separadas. Cada uno:
1. Computa una métrica específica usando `metrics.py`
2. Aplica un umbral de accionabilidad (ej: "delivery fee gap > 15%")
3. Si supera el umbral, produce un `Insight` con Finding/Impact/Recommendation redactados

**Ranking**:
```python
SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3}
CATEGORY_BOOST = {"fees": 0, "coverage": 1, "pricing": 2, "promotions": 3, "eta": 4}
```

Severity primero, categoría como desempate. Fees y coverage priorizados porque son los más accionables a corto plazo.

### 4.7 Reporting: `src/reporting/`

#### `charts.py` — Plotly

6 funciones, cada una devuelve una `Figure`. Paleta fija: Rappi naranja, UberEats verde, DiDi amarillo.

- Bar chart para fees / ETA
- Heatmap para cobertura (rojo→verde según %)
- Pie chart para "cheapest platform share"
- Barras con línea overlay para promo intensity

#### `report.py` — MD y HTML autocontenidos

`render_markdown(ctx)` y `render_html(ctx)` son duales: el mismo insight rendereado en dos formatos.

**HTML autocontenido**: CSS inline, sin imágenes externas. Se puede mandar por email o abrir offline sin dependencias.

**Por qué string.Template y no Jinja2**: las llaves del CSS (`{ }`) chocan con los placeholders de Jinja. `string.Template` usa `$variable` en vez de `{variable}` → zero conflicto, y es stdlib (no agrega dependencia).

### 4.8 UI: `ui/dashboard.py`

Streamlit multi-sección:
- **Sidebar**: selector de run, info del modo, botones de acción
- **KPIs**: 4 cards con premium precio, ETA advantage, cobertura, total scraped
- **Charts**: los 6 charts intercalados con narrativa
- **Top 5 Insights**: cards expandibles con severity color coding
- **Tabla raw**: vista detallada de scrape_results con filtros
- **Descarga**: botones para exportar MD/HTML/CSV

### 4.9 CLI: `cli.py`

Typer + Rich. Comandos:
- `scrape` — ejecuta scraping
- `report --format md|html` — genera reporte
- `runs` — lista runs previos
- `dashboard` — levanta Streamlit
- `export-csv` — dump raw

### 4.10 Tests: `tests/test_all.py`

19 tests, todos con mock y fixtures temporales (sin red, sin API reales):

| Clase | Qué cubre |
|---|---|
| `TestRateLimiter` | Token bucket respeta rps |
| `TestModels` | Validación pydantic, coerción de campos |
| `TestStorage` | Schema SQLite, FK cascade, save/load round-trip |
| `TestMockScraper` | Determinismo por seed, cobertura variable por estrato |
| `TestOrchestrator` | Runs end-to-end en MOCK |
| `TestMetrics` | Pivots, price index, gap computation |
| `TestInsights` | Generación + ranking de top-k |
| `TestReporting` | Render MD/HTML sin errores |

---

## 5. Contratos entre capas

### 5.1 `Scraper → Storage`
`scrape()` retorna un `ScrapeResult` con:
- `status ∈ {OK, NOT_AVAILABLE, BLOCKED, TIMEOUT, ERROR, MOCK}` obligatorio
- `quotes: list[PriceQuote]` (puede ser vacía)
- `checkout: CheckoutEstimate | None`
- `promotions: list[str]`

El storage no valida — confía en que Pydantic ya validó en el scraper.

### 5.2 `Storage → Analysis`
`Database.get_results_df(run_id)` retorna un `DataFrame` con columnas documentadas. El merge con addresses para adjuntar estrato ocurre en `loader.py`.

### 5.3 `Analysis → Reporting`
Cada función en `metrics.py` devuelve un `DataFrame` con columnas estables. Si esas columnas cambian, los tests rompen y se actualizan juntos los charts.

### 5.4 `Insights contract`
```python
class Insight:
    rank: int                 # asignado por el engine
    severity: "critical" | "high" | "medium" | "low"
    category: "pricing" | "fees" | "eta" | "promotions" | "coverage"
    finding: str              # qué se descubrió (1-2 frases)
    impact: str               # por qué importa (negocio)
    recommendation: str       # acción concreta
    supporting_data: dict     # números para profundizar
```

Los tres campos de texto son los que el reporte muestra literalmente. El `supporting_data` alimenta los gráficos y tooltips.

---

## 6. Decisiones clave y trade-offs

### 6.1 Modo MOCK como default
**Trade-off**: un evaluador podría pensar "esto es solo un mock". Lo contrarrestamos con (a) blueprints reales extensamente documentados para cada plataforma, (b) el motor de insights descubre patrones reales sobre el mock, (c) modo HYBRID permite scraping incremental a medida que se validan selectores.

### 6.2 SQLite vs Postgres
**Trade-off**: SQLite no soporta concurrencia real de escritura. Como el runner escribe secuencialmente al final del run, no es un problema. Si algún día hacemos streaming de resultados, migramos.

### 6.3 Async everywhere
**Trade-off**: complicación cognitiva adicional. La justifica: 25 direcciones × 3 plataformas = 75 scrapes. Secuenciales a 1 rps tomarían 75 segundos. Concurrentes con rate limiting toman ~25s.

### 6.4 No cachear respuestas HTTP
**Trade-off**: podríamos ahorrar requests cacheando páginas estáticas. En práctica los precios cambian y cachear crea "datos fantasma". Preferimos reconstruir fresco cada run.

### 6.5 Rate limit global por dominio
**Trade-off**: más conservador que rate limit por IP/sesión. Gana en ética (no sobrecargamos servidores) y simplicidad.

### 6.6 Insights con thresholds hardcoded
**Trade-off**: no son dinámicos. Por ejemplo "gap >15%" está en el código. Justificación: son parámetros de negocio, no técnicos; se ajustan con revisión de código, no con un .env.

### 6.7 Sin ML
**Trade-off**: podríamos usar clustering para descubrir patrones de pricing, o time series para tendencias. Decidimos que sin suficiente historia (el caso pide una corrida), ML agrega complejidad sin valor. Plausible en v2.

---

## 7. Estrategia de scraping real (producción)

Plan de activación gradual si se decide pasar de MOCK a LIVE:

**Fase 1 — Rappi (semanas 1-2)**
- Playwright con stealth plugin
- Interceptar GraphQL responses
- Validar selectores con 3 direcciones piloto
- Comparar output con el mock → detectar gaps

**Fase 2 — UberEats (semanas 3-4)**
- Proxy residencial MXN obligatorio (DataDome detecta datacenter IPs)
- User-agent de Safari (menos detectado que Chrome headless)
- Parsear `__NEXT_DATA__` del HTML inicial
- Backup plan: API móvil reverse-engineered via MITM

**Fase 3 — DiDi Food (semanas 5-6)**
- Menos hostil, probar httpx puro antes de Playwright
- Validar qué endpoints web están activos en MX
- Mobile API reverse como plan B

**Costos estimados producción**:
- Proxy residencial (Bright Data): ~USD 300-500/mes
- Storage + compute AWS: ~USD 50/mes
- Mantenimiento: ~4h/semana de un ingeniero (~USD 800/mes)
- Total: ~USD 1,500/mes para scraping diario de 25 direcciones

---

## 8. Cómo extender el sistema

### 8.1 Agregar un nuevo competidor (ej: Cornershop)

1. Crear `src/scrapers/cornershop.py` extendiendo `BaseScraper`
2. Agregar `CORNERSHOP = "cornershop"` a `Platform` enum en `models.py`
3. Agregar al check constraint de SQLite schema
4. Registrar en `LIVE_IMPLEMENTATIONS` en `src/scrapers/__init__.py`
5. Agregar constantes de mercado a `mock.py` (multiplicadores de precio, fees, ETA)
6. Test en `TestMockScraper` para la nueva plataforma

### 8.2 Agregar un vertical (ej: pharmacy)

1. Agregar `PHARMACY` ya existe en `Vertical` enum ✓
2. Agregar productos farmacéuticos a `products.yaml` con `category: pharmacy`
3. Actualizar `mock.py` para retornar el store name adecuado (Farmacias del Ahorro, Guadalajara, etc.)
4. Correr: `python cli.py scrape --vertical pharmacy`

### 8.3 Agregar un nuevo tipo de insight

1. Agregar función `_detect_xyz(ctx)` en `insights.py`
2. Agregarla a la tupla de detectores en `generate_insights()`
3. Si introduce nueva categoría, agregarla a `CATEGORY_BOOST`
4. Test en `TestInsights`

### 8.4 Historia temporal

Para análisis longitudinal:
- Cada `run_id` queda con su timestamp
- `Database.list_runs()` devuelve el historial
- Agregar query `SELECT ... FROM scrape_results WHERE scraped_at BETWEEN ...`
- Charts de tendencia (line charts con `run_id` como eje X)

---

## 9. Apéndice: convenciones de código

- **Python 3.10+** (usa `from __future__ import annotations`, `X | None`)
- **Type hints** en todas las funciones públicas
- **Docstrings Google style** con `Args:` y `Returns:`
- **Imports**: stdlib → third-party → local
- **Logging** con `logging.getLogger(__name__)`, nunca `print`
- **Pydantic** en bordes del sistema, dataclasses adentro
- **Async** en cualquier operación I/O
- **Tests** deben correr en <60s totales, sin red, sin credenciales

---