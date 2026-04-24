# Guía de activación de scraping en vivo

Este documento describe el protocolo para pasar de `SCRAPING_MODE=MOCK`
a `SCRAPING_MODE=LIVE` en producción. Sigue este orden; saltarse pasos
suele causar días de debug.

---

## Pre-requisitos

1. **Playwright instalado con browsers**:
   ```bash
   pip install playwright
   playwright install chromium
   ```

2. **Proxy MXN** (obligatorio para UberEats, recomendado para los tres):
   - Opciones probadas: Bright Data residencial, ScraperAPI, SmartProxy
   - Agregar `PROXY_URL=http://user:pass@host:port` en `.env`

3. **Entorno con display** o display virtual (Xvfb) si corres en servidor:
   ```bash
   # Linux
   sudo apt install xvfb
   xvfb-run -a python cli.py scrape --mode LIVE
   ```

---

## Fase 1 — Rappi

### 1.1 Identificar selectores
1. Abrir https://www.rappi.com.mx en Chrome DevTools
2. Inspeccionar con "DevTools Protocol" los siguientes elementos:
   - Input de dirección (suele tener `data-testid` estable)
   - Primera sugerencia del autocomplete
   - Botón de confirmar dirección
   - Cards de restaurantes
   - Items del menú (precio, nombre)
   - Botón "Continuar al checkout"
   - Breakdown de fees en pantalla de checkout

### 1.2 Actualizar `src/scrapers/rappi.py`
Buscar los bloques comentados `>>> Placeholders para el flujo real <<<` y
completar con los selectores verificados. Ejemplo:

```python
await self._page.goto(f"{RAPPI_BASE_URL}/mx/")
await self._page.fill('[data-testid="address-input"]', address.street)
await self._page.wait_for_selector('[data-testid="suggestion"]', timeout=5000)
await self._page.click('[data-testid="suggestion"]:first-child')
```

### 1.3 Prueba piloto
```bash
# Solo 3 direcciones, solo Rappi
SCRAPING_MODE=LIVE python cli.py scrape \
  --platforms rappi \
  --addresses A01,A06,A11 \
  --vertical fast_food
```

Verificar:
- [ ] `cli.py runs` muestra el run con éxitos > 0
- [ ] `cli.py report --format html` genera reporte sin errores
- [ ] Los precios en el reporte están en el rango esperado
  (si Big Mac aparece a $5,000 MXN, parseamos mal)
- [ ] Hay screenshots en `screenshots/` para las 3 direcciones

---

## Fase 2 — UberEats

UberEats es el más hostil. Sin proxy residencial MX y stealth plugin,
espera ser bloqueado en los primeros 3-5 requests.

### 2.1 Instalar stealth
```bash
pip install playwright-stealth
```

### 2.2 Parsear `__NEXT_DATA__`
El hydration inicial tiene el store y menú en:
```
<script id="__NEXT_DATA__" type="application/json">{...}</script>
```

El helper `_parse_next_data()` en `ubereats.py` ya está implementado.
Lo que falta es el flujo que navegue y dispare la hidratación correcta.

### 2.3 Setear cookie de dirección
UberEats guarda la dirección en una cookie `uev2.loc`:
```python
await context.add_cookies([{
    "name": "uev2.loc",
    "value": urlencode({"lat": address.lat, "lng": address.lng, ...}),
    "domain": ".ubereats.com",
    "path": "/",
}])
```

### 2.4 Piloto y validación idénticos a 1.3.

---

## Fase 3 — DiDi Food

### 3.1 Validar endpoints web
DiDi deprecó algunos endpoints web en MX a fines de 2024. Primero validar:
```bash
curl -H "User-Agent: Mozilla/5.0 ..." https://food.didiglobal.com/api/v1/stores/nearby
```

Si devuelve 404 o redirect, el camino web no está disponible y hay que
ir por mobile reverse (ver `docs/didi_mobile_reverse.md`).

### 3.2 Si el web funciona
Completar `_fetch_store`, `_fetch_quotes`, `_fetch_checkout` siguiendo
el mismo patrón que Rappi pero usando `httpx` en vez de Playwright
(DiDi Food no requiere JS ejecutado para estos endpoints).

---

## Modo HYBRID — recomendado para producción inicial

Mientras se completan los tres scrapers, el modo híbrido da lo mejor
de ambos mundos:

```bash
SCRAPING_MODE=HYBRID python cli.py scrape
```

Comportamiento:
- Intenta scrapear LIVE cada (address × platform)
- Si falla (BLOCKED/ERROR/TIMEOUT), cae a MOCK para esa celda
- Los resultados MOCK quedan marcados con `status=mock` y
  `error_message` que empieza con "Fallback from ..."

Así el reporte final es mix: datos reales donde hay, sintéticos donde no.
El evaluador (o tu VP de Pricing) ve claramente la diferencia.

---

## Troubleshooting común

### Rappi devuelve página en blanco
- Probable detección de headless. Correr con `HEADLESS_BROWSER=false`
  y observar qué pasa visualmente.

### UberEats siempre bloquea
- Verificar que el proxy es residencial (no datacenter)
- Verificar que es IP MX (algunas funciones regionales se activan por geo)
- Aumentar delays entre acciones (3-5 segundos entre clicks)

### DiDi devuelve datos vacíos
- El token `X-ANONYMOUS-TOKEN` puede requerir regeneración
- Algunos endpoints requieren login explícito

### Precios inconsistentes entre runs
- Confirmar que el `MOCK_SEED` no está activado en `.env` por accidente
- Verificar que las direcciones son las mismas (sí, cambiar un caracter
  en la calle hace que la plataforma retorne un store distinto)
