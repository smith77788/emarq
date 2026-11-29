"""Fire-and-forget background tasks that cannot be garbage-collected mid-run.

asyncio keeps only weak references to tasks, so `asyncio.create_task(coro)` without a stored
reference may be collected before it finishes (audit P1-7). `spawn` keeps a strong reference
until the task is done and logs any exception instead of losing it in "Task exception was
never retrieved".
"""
from __future__ import annotations

import asyncio
import logging
from typing import Coroutine

log = logging.getLogger(__name__)

_tasks: set[asyncio.Task] = set()


def _done(task: asyncio.Task) -> None:
    _tasks.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        log.error("background task %s failed", task.get_name(), exc_info=exc)


def spawn(coro: Coroutine, name: str | None = None) -> asyncio.Task:
    task = asyncio.get_running_loop().create_task(coro, name=name)
    _tasks.add(task)
    task.add_done_callback(_done)
    return task


def pending() -> int:
    """Number of spawned tasks still running (exposed for tests and health checks)."""
    return len(_tasks)
