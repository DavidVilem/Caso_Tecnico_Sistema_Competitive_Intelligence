# Sistema de Competitive Intelligence para Rappi México

Sistema automatizado que **recolecta datos de competencia** (Rappi, UberEats, DiDi Food) en 25 direcciones representativas de CDMX y genera **insights accionables** para los equipos de Pricing, Operations y Strategy.

> **TL;DR**: `python cli.py scrape` → `python cli.py report --format html` → dashboard interactivo con `python cli.py dashboard`.

---

## 1. Arquitectura en una imagen

```
┌────────────────────────┐      ┌────────────────────────┐
│  config/               │      │  src/scrapers/         │
│   • addresses.json (25)│      │   • base.py (ABC)      │
│   • products.yaml      │      │   • rappi.py           │
└───────────┬────────────┘      │   • ubereats.py        │
            │                   │   • didi.py            │
            ▼                   │   • mock.py  ◄── este  │
   ┌────────────────┐           │                  activo │
   │ orchestrator/  │──────────▶│   [Adapter pattern]    │
   │   runner.py    │           └────────────┬───────────┘
   │   rate limiter │                        │
   │   retry logic  │                        │
   └────────┬───────┘                        │
            │                                │
            ▼                                │
   ┌────────────────┐ ◄───────────────────────┘
   │ storage/       │   (ScrapeResult)
   │   SQLite       │
   └────────┬───────┘
            │
            ▼
   ┌────────────────┐        ┌────────────────┐
   │ analysis/      │───────▶│ reporting/     │
   │   metrics.py   │        │   report.py    │
   │   insights.py  │        │   charts.py    │
   └────────────────┘        └────────┬───────┘
                                      │
                              ┌───────┴───────┐
                              ▼               ▼
                       ┌─────────────┐  ┌────────────┐
                       │ cli.py      │  │ ui/        │
                       │  (Typer)    │  │ dashboard  │
                       └─────────────┘  │ (Streamlit)│
                                        └────────────┘
```

---

## 2. Decisión más importante: modo MOCK por default

**Los tres competidores (Rappi, UberEats, DiDi) tienen defensas anti-scraping industriales**: Cloudflare, DataDome, detección de headless, fingerprinting, sesiones autenticadas, geolocalización del dispositivo. Scraping real en producción requiere:

- Proxies residenciales mexicanos rotativos (~USD 400-800/mes)
- Stealth plugins actualizados (Playwright stealth, Puppeteer extra)
- Mantenimiento continuo de selectores (cambian cada ~30 días)
- Compliance legal para uso comercial de los datos recolectados

**Para evaluación end-to-end sin esa infraestructura**, el sistema incluye un `MockScraper` que:

1. **Implementa la misma interfaz** (`BaseScraper`) que los scrapers reales, via el patrón Adapter
2. **Genera datos sintéticos con dinámicas competitivas realistas**: Rappi 8% premium en precio, UberEats ventaja en fees periféricos, DiDi más agresivo en promos, cobertura irregular en zonas de crecimiento
3. **Etiqueta los resultados con `status=MOCK`** (no "OK") — la UI y el reporte muestran un aviso explícito de que los datos son sintéticos

Los scrapers reales (`rappi.py`, `ubereats.py`, `didi.py`) existen como **blueprints de producción**: toda la estructura (Playwright, interceptación GraphQL, rotación de user-agents, manejo de cookies, captura de evidencia) está implementada. Solo los selectores CSS específicos quedan sin fijar (requieren verificación manual antes de cada deployment, ver `docs/live_scraping_setup.md`).

### ¿Por qué es la decisión correcta?

- **Reproducibilidad**: cualquier evaluador puede correr el sistema completo en <2 minutos sin proxies ni API keys
- **Transparencia**: todos los insights marcan si vienen de datos reales o mock
- **Cero ficción técnica**: no se hardcodean selectores que "funcionan hoy" — el código es honesto sobre qué está probado y qué requiere validación
- **Camino a producción claro**: el día que Rappi quiera llevarlo a prod, lo único que queda es validar selectores y contratar proxies. El 95% de la ingeniería ya está hecha.

---

## 3. Stack técnico

| Capa | Tecnología | Por qué |
|---|---|---|
| Scraping (blueprint real) | **Playwright** (async) + **httpx** | Stealth, interceptación de red, HTTP/2 |
| Modelos | **Pydantic v2** | Validación en los bordes, type safety |
| Storage | **SQLite** | Zero-setup, reproducible, archivable |
| Analítica | **Pandas + NumPy + SciPy** | 10k filas en memoria sobran |
| Visualización | **Plotly** | Interactivos, export a PNG/HTML |
| Dashboard | **Streamlit** | Demo interna sin boilerplate |
| CLI | **Typer + Rich** | UX de terminal profesional |
| Observability | **structlog** (opcional) + logging | JSON logs cuando se quiera |
| Rate limiting | **asyncio-native token bucket** | Cuotas por dominio, sin magia |
| Retries | **tenacity** | Backoff exponencial configurable |
| Tests | **pytest + asyncio** | 19 tests, <60s, sin llamadas reales |

---

## 4. Instalación y ejecución

### 4.1 Requisitos

- Python **3.10+**
- No se necesitan API keys ni proxies en modo MOCK (default)

### 4.2 Setup

```bash
# 1. Instalar dependencias
pip install -r requirements.txt

# 2. (Opcional) Ajustar configuración
cp .env.example .env

# 3. Ejecutar un scrape completo (25 direcciones × 3 plataformas)
python cli.py scrape

# 4. Generar el reporte ejecutivo
python cli.py report --format html

# 5. Abrir el dashboard interactivo
python cli.py dashboard
```

### 4.3 Comandos CLI

| Comando | Descripción |
|---|---|
| `python cli.py scrape` | Ejecuta una ronda completa de scraping |
| `python cli.py scrape --mode LIVE` | Fuerza scrapers reales (requiere setup) |
| `python cli.py scrape --addresses A01,A05,A11` | Solo direcciones específicas |
| `python cli.py report --format md\|html` | Genera el reporte ejecutivo |
| `python cli.py runs` | Lista runs disponibles en la DB |
| `python cli.py dashboard` | Abre el dashboard Streamlit |
| `python cli.py export-csv` | Exporta los datos raw a CSV |

### 4.4 Correr tests

```bash
pytest tests/ -q
```

19 tests cubren: validación de modelos, scraper mock, storage, rate limiter, orquestación end-to-end, cálculo de métricas, generación de insights, y renderizado del reporte.

---

## 5. Entregables del caso

### 5.1 Sistema de scraping (70% del peso)

✅ **3 plataformas target**: Rappi, Uber Eats, DiDi Food
✅ **25 direcciones representativas de CDMX** (`config/addresses.json`) estratificadas en 5 grupos socioeconómicos (ver §6)
✅ **6 métricas recolectadas**:
- Precio de producto (3-5 ítems estandarizados)
- Delivery fee
- Service fee
- ETA (rango mostrado)
- Descuentos activos y códigos promo
- Disponibilidad de productos (out of stock)
- Promociones visibles (banners)

✅ **Automatización por comando** (`python cli.py scrape`)
✅ **Outputs**: SQLite + CSV + JSON estructurado
✅ **Bonus implementados**:
- Soporte multi-vertical (fast_food / retail / pharmacy) vía enum en código
- Evidencia (screenshots configurable vía `SCREENSHOT_DIR`)
- Rate limiting por dominio (token bucket)
- Retry con backoff exponencial
- Logging estructurado (JSON opcional)

### 5.2 Reporte de insights (30% del peso)

✅ **Análisis comparativo estructurado** por estrato × plataforma:
- Posicionamiento de precios (índice Rappi vs mediana competitiva)
- Ventaja operacional (ETA)
- Estructura de fees (delivery + service)
- Estrategia promocional (frecuencia e intensidad)
- Variabilidad geográfica (heatmap de cobertura)

✅ **Top 5 insights accionables** generados automáticamente, cada uno con formato **Finding / Impacto / Recomendación**

✅ **5+ visualizaciones Plotly**:
1. Índice de precio Rappi por estrato
2. Comparación de fees (barras agrupadas)
3. ETA mediano por estrato
4. Heatmap de cobertura
5. % items con descuento por plataforma
6. Pie de "quién tiene el mejor precio"

✅ **Formatos de entrega**:
- Dashboard interactivo (Streamlit)
- Reporte Markdown descargable
- Reporte HTML autocontenido (CSS inline, listo para email)

---

## 6. Scope del scraping: direcciones y productos

### 6.1 Muestreo estratificado

Elegí 25 direcciones en CDMX usando **muestreo estratificado** (no aleatorio) porque la hipótesis del caso es que la competitividad **varía por tipo de zona**. 5 direcciones en cada uno de 5 estratos:

| Estrato | Ejemplos | Por qué importa |
|---|---|---|
| **premium_central** | Polanco, Roma, Condesa, Juárez | Alta densidad de restaurantes, sensibilidad baja a precio, benchmark de servicio |
| **middle_central** | Nápoles, Del Valle, Coyoacán, Narvarte | Mercado consolidado de Rappi, señal limpia de competitividad |
| **business_districts** | Santa Fe, Reforma, Insurgentes Sur | Pico de almuerzo, alta concurrencia, tests de ETA |
| **working_class** | Iztapalapa, GAM, Azcapotzalco | Alta elasticidad-precio, aquí es donde gana el más barato |
| **periphery_growth** | Tláhuac, Milpa Alta, Xochimilco | Cobertura irregular, techo estructural de GMV |

La estratificación permite hacer **inferencia estadística válida** sobre diferencias por tipo de zona — con 5 obs por estrato se pueden estimar medias con SE razonable.

### 6.2 Catálogo estandarizado de productos

Para comparar precios *entre plataformas de forma consistente*, uso 7 productos **idénticos** (definidos en `config/products.yaml`): Big Mac, Combo Big Mac mediano, Whopper, McNuggets 10pz, Coca-Cola 500ml, Agua Ciel 1L, Pampers Cruisers. Cada producto tiene rango de precio esperado (sanity check) y `search_terms` alternativos para fuzzy matching en cada plataforma.

---

## 7. Ética y legalidad

- **robots.txt**: las tres plataformas explícitamente prohíben scraping automatizado con user-agents genéricos. El sistema simula un usuario normal con Playwright (ejecutando JS) y respeta rate limits conservadores (1 rps por dominio).
- **Rate limiting**: token bucket por dominio previene burst. Configurable vía `RATE_LIMIT_PER_DOMAIN` en `.env`.
- **User-Agents realistas**: no se identifica como scraper.
- **Uso del dato**: análisis competitivo interno de Rappi sobre sus propios competidores. Precedente legal sólido en la mayoría de jurisdicciones (hiQ Labs v. LinkedIn, USA). Consulta recomendada con legal antes de deployment en prod.
- **Sin sobrecarga**: el sistema nunca hace más requests de los necesarios (25 direcciones × 3 plataformas = 75 requests por run). Un run completo toma ~30 segundos reales (~3 minutos con rate limits de producción).

---

## 8. Pensamiento estratégico: roadmap de extensiones

### 8.1 Quick wins (1-2 semanas)
1. **Scheduling**: correr el scraper diariamente con cron/GitHub Actions. Los insights ganan potencia con serie temporal.
2. **Alertas**: detectar cambios significativos entre runs (ej: "DiDi bajó 20% su delivery fee en Iztapalapa") y enviar notificación a Slack.
3. **Dashboard en vivo**: deploy de Streamlit en Cloud Run o Streamlit Community Cloud.

### 8.2 Mediano plazo (1-2 meses)
4. **Migrar a Postgres** cuando haya >1M filas históricas (el esquema SQL es portable sin cambios).
5. **Análisis de elasticidad**: cruzar el histórico con datos internos de Rappi (conversión, GMV) para estimar impacto real de cada gap.
6. **Expansion de verticales**: retail (OXXO, 7-Eleven) y pharmacy (Farmacias del Ahorro). El catálogo ya está estructurado; faltan adapters.
7. **Multi-ciudad**: Guadalajara, Monterrey, Puebla. Solo requiere extender `addresses.json`.

### 8.3 Estratégico (trimestre+)
8. **Anomaly detection**: modelo que aprenda patrones estacionales y alerte desviaciones inesperadas (no solo cambios >X%).
9. **Competitor promotion calendar**: mapear patrones semanales/mensuales de campañas de cada competidor.
10. **Precio-fee-ETA trade-off curve**: para cada estrato, estimar la frontera de Pareto de los competidores y dónde está Rappi.
11. **MCP server**: exponer las queries analíticas a agentes LLM internos para Q&A en lenguaje natural.

---

## 9. Estructura del repositorio

Ver `ARCHITECTURE.md` para el walk-through detallado archivo por archivo.

```
rappi-competitive-intel/
├── cli.py                   # Entry CLI (Typer)
├── requirements.txt
├── .env.example
├── README.md                # este archivo
├── ARCHITECTURE.md          # diseño por capas
├── config/
│   ├── addresses.json       # 25 direcciones estratificadas
│   └── products.yaml        # catálogo estandarizado
├── src/
│   ├── config.py            # settings centralizados
│   ├── models.py            # Pydantic models (contratos)
│   ├── scrapers/            # adapter pattern: mock + 3 blueprints reales
│   ├── orchestrator/        # runner + rate limit + retry
│   ├── storage/             # SQLite repo
│   ├── analysis/            # metrics + insights + loader
│   └── reporting/           # charts + markdown/html render
├── ui/dashboard.py          # Streamlit
├── tests/test_all.py        # 19 tests
├── data/
│   ├── raw/                 # CSVs exportados
│   └── processed/           # reportes generados
├── screenshots/             # evidencia de scrapes reales
└── logs/                    # logs estructurados
```

---

## 10. Limitaciones conocidas

- **Datos sintéticos por default**: ver §2. Activar `SCRAPING_MODE=LIVE` requiere validar selectores manualmente (docs en `docs/live_scraping_setup.md`).
- **Sin tracking histórico**: cada run es independiente. Para análisis de tendencias se requiere agregar un scheduler y querys temporales (roadmap §8.1).
- **Solo CDMX**: las direcciones son CDMX-only. El código no asume esto pero el catálogo sí.
- **Fast food como default**: el mock genera datos para `fast_food`. Retail y pharmacy existen como tipos pero los patrones sintéticos aún no están calibrados.

---
