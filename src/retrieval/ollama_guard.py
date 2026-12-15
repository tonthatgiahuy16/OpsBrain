"""Bounded concurrency guard for local Ollama LLM inference calls."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import AsyncIterator
from weakref import WeakKeyDictionary

from src.config import get_settings

_LOOP_SEMAPHORES: WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    WeakKeyDictionary()
)


def _get_loop_semaphore() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    sem = _LOOP_SEMAPHORES.get(loop)
    if sem is None:
        limit = max(1, int(get_settings().OLLAMA_MAX_CONCURRENT_REQUESTS))
        sem = asyncio.Semaphore(limit)
        _LOOP_SEMAPHORES[loop] = sem
    return sem


@asynccontextmanager
async def ollama_inference_slot() -> AsyncIterator[None]:
    """Limit concurrent local Ollama LLM calls per API process."""
    sem = _get_loop_semaphore()
    async with sem:
        yield
