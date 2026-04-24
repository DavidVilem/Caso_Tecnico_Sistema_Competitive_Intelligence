"""Rate limiter per-domain para no saturar competidores.

Un token bucket por plataforma. Diseño:
  * rps configurable por .env
  * Async-native (asyncio.Lock)
  * Si la cola está vacía, duerme lo justo para regenerar un token

Por qué token bucket y no solo sleep:
  Los scrapers corren en paralelo. Un simple `await sleep(1/rps)` no
  evita burst si varias tareas llegan al mismo tiempo. Token bucket
  garantiza que el throughput agregado por dominio no exceda `rps`
  aun con concurrencia.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict

logger = logging.getLogger(__name__)


class TokenBucket:
    """Token bucket para un solo dominio."""

    def __init__(self, rps: float, burst: int = 2) -> None:
        self._rps = max(0.01, rps)
        self._capacity = burst
        self._tokens = float(burst)
        self._last_refill = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Bloquea hasta conseguir un token."""
        async with self._lock:
            await self._refill()
            while self._tokens < 1.0:
                # Esperar lo suficiente para generar al menos 1 token
                needed = 1.0 - self._tokens
                sleep_for = needed / self._rps
                await asyncio.sleep(sleep_for)
                await self._refill()
            self._tokens -= 1.0

    async def _refill(self) -> None:
        now = time.monotonic()
        elapsed = now - self._last_refill
        self._tokens = min(self._capacity, self._tokens + elapsed * self._rps)
        self._last_refill = now


class RateLimiter:
    """Colección de token buckets, uno por dominio/plataforma."""

    def __init__(self, default_rps: float = 1.0) -> None:
        self._default_rps = default_rps
        self._buckets: dict[str, TokenBucket] = defaultdict(
            lambda: TokenBucket(rps=self._default_rps)
        )

    async def acquire(self, domain: str) -> None:
        await self._buckets[domain].acquire()
