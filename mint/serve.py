"""Run the uploaded bot and all web routes on one Railway process and asyncio loop."""
from __future__ import annotations

import asyncio
import logging
import json
import os
import signal
import sqlite3
import sys
from pathlib import Path

from runtime import prepare, ROOT


async def start_legacy_monitor():
    from dotenv import load_dotenv
    load_dotenv(ROOT.parent / ".env", override=False)
    volume = os.environ.get("RAILWAY_VOLUME_MOUNT_PATH", "")
    path = Path(os.environ.get("DATABASE_PATH") or
                (str(Path(volume) / "mint.db") if volume else str(ROOT.parent / "data" / "mint.db"))).resolve()
    if not path.exists():
        return None
    child = await asyncio.create_subprocess_exec(
        sys.executable, str(ROOT.parent / "legacy_monitor.py"),
        env={**os.environ, "TRADING_HALTED": "1"}, stdout=asyncio.subprocess.PIPE)
    try:
        line = await asyncio.wait_for(child.stdout.readline(), timeout=45)
        receipt = json.loads(line)
        if not receipt.get("ready") or receipt.get("database") != str(path) or child.returncode is not None:
            raise RuntimeError("Legacy monitor failed its database readiness handshake")
    except BaseException:
        if child.returncode is None:
            child.terminate()
        await child.wait()
        raise
    return child


async def stop_legacy_monitor(child):
    if child is None:
        return
    if child.returncode is None:
        child.terminate()
    try:
        await asyncio.wait_for(child.wait(), timeout=20)
    except asyncio.TimeoutError:
        child.kill()
        await child.wait()


async def serve() -> None:
    legacy = await start_legacy_monitor()
    try:
        await serve_mint(legacy)
    finally:
        await stop_legacy_monitor(legacy)


async def serve_mint(legacy) -> None:
    prepare(legacy_supervised=legacy is not None and legacy.returncode is None)
    # Import only after environment aliases, volume and encryption key are ready.
    from aiohttp import web
    from bot.config import settings
    from bot.main import main as run_bot
    from web.oauth_app import build_app

    ready = asyncio.Event()
    stopping = asyncio.Event()
    app = build_app()

    async def health(_request: web.Request) -> web.Response:
        healthy = ready.is_set() and not worker.done() and (legacy is None or legacy.returncode is None)
        try:
            with sqlite3.connect(Path(settings.db_path).resolve().as_uri() + "?mode=ro", uri=True) as conn:
                conn.execute("SELECT 1 FROM leads LIMIT 1").fetchone()
        except sqlite3.Error:
            healthy = False
        return web.json_response({"status": "ok" if healthy else "starting", "runtime": "mint",
                                  "bot_ready": ready.is_set(), "broker_configured": settings.broker_ready,
                                  "legacy_monitor": "running" if legacy is not None and legacy.returncode is None else "not_needed",
                                  "live_trading_enabled": settings.live_trading_enabled},
                                 status=200 if healthy else 503)

    app.router.add_get("/api/health", health)
    app.router.add_get("/", lambda _request: web.HTTPFound("/reg-app"))
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    worker = asyncio.create_task(run_bot(ready=ready), name="mint-telegram")
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stopping.set)
    waiter = asyncio.create_task(stopping.wait())
    legacy_waiter = asyncio.create_task(legacy.wait()) if legacy is not None else None
    try:
        await web.TCPSite(runner, host="0.0.0.0", port=int(os.environ.get("PORT", "8080"))).start()
        tasks = {worker, waiter}
        if legacy_waiter is not None:
            tasks.add(legacy_waiter)
        done, _pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        if legacy_waiter in done:
            raise RuntimeError("Legacy monitor exited; refusing to leave Bybit positions unsupervised")
        if worker in done:
            await worker
            if not stopping.is_set():
                raise RuntimeError("Telegram worker exited unexpectedly")
    finally:
        ready.clear()
        waiter.cancel()
        worker.cancel()
        if legacy_waiter is not None:
            legacy_waiter.cancel()
        await asyncio.gather(worker, waiter, return_exceptions=True)
        await runner.cleanup()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(serve())
