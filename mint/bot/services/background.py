"""Fire-and-forget asyncio tasks that are not lost.

The event loop keeps only a weak reference to a task. A task started with a bare
``asyncio.create_task(...)`` and not stored anywhere can be garbage-collected while it is still
waiting, and then it silently stops: a scheduler loop that never ticks again, a warm-up message that
never goes out. Python's documentation warns about exactly this. ``spawn`` keeps a strong reference
until the task finishes and logs an exception that nobody awaits, instead of the
"Task exception was never retrieved" line that appears only when (and if) the task is collected.
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

logger = logging.getLogger(__name__)

_tasks: set[asyncio.Task] = set()


def _done(task: asyncio.Task) -> None:
    _tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("background task %s failed: %s: %s", task.get_name(), type(exc).__name__, exc,
                     exc_info=exc)


def spawn(coro: Coroutine[Any, Any, Any], *, name: str | None = None) -> asyncio.Task:
    """Start ``coro`` in the background and keep it alive until it finishes."""
    task = asyncio.create_task(coro, name=name)
    _tasks.add(task)
    task.add_done_callback(_done)
    return task


def running() -> int:
    """How many spawned tasks are still alive (for diagnostics and tests)."""
    return len(_tasks)
