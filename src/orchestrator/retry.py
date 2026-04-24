"""Retry con backoff exponencial para operaciones de scraping."""

from __future__ import annotations

import logging
from typing import Callable, TypeVar

from tenacity import (
    AsyncRetrying,
    RetryError,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from src.scrapers.base import BlockedError, NotAvailableError, ScraperError

logger = logging.getLogger(__name__)

T = TypeVar("T")

# Errores que NO deben reintentarse
NON_RETRYABLE = (NotAvailableError,)


async def with_retry(
    func: Callable[..., T],
    *args,
    max_attempts: int = 3,
    min_wait: float = 1.0,
    max_wait: float = 10.0,
    **kwargs,
) -> T:
    """Ejecuta una coroutine con retry exponencial.

    No reintenta `NotAvailableError` (no hay nada que ganar reintentando
    una dirección fuera de cobertura). Sí reintenta `BlockedError` y
    errores transitorios genéricos.
    """
    try:
        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(max_attempts),
            wait=wait_exponential(multiplier=min_wait, max=max_wait),
            retry=retry_if_exception_type((BlockedError, ScraperError, TimeoutError)),
            reraise=True,
        ):
            with attempt:
                return await func(*args, **kwargs)
    except RetryError as e:
        raise e.last_attempt.exception() from e

    raise RuntimeError("unreachable")
