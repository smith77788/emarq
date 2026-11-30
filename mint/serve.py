"""Run the uploaded bot and all web routes on one Railway process and asyncio loop."""
from __future__ import annotations

import asyncio
import logging
import os
import signal
import sqlite3
from pathlib import Path

from runtime import prepare


async def serve() -> None:
    prepare()
    # Import only after environment aliases, volume and encryption key are ready.
    from aiohttp import web
    from bot.config import settings
    from bot.main import main as run_bot
    from web.oauth_app import build_app

    ready = asyncio.Event()
    stopping = asyncio.Event()
    app = build_app()

    async def health(_request: web.Request) -> web.Response:
        healthy = ready.is_set() and not worker.done()
        try:
            with sqlite3.connect(Path(settings.db_path).resolve().as_uri() + "?mode=ro", uri=True) as conn:
                conn.execute("SELECT 1 FROM leads LIMIT 1").fetchone()
        except sqlite3.Error:
            healthy = False
        return web.json_response({"status": "ok" if healthy else "starting", "runtime": "mint",
                                  "bot_ready": ready.is_set(), "broker_configured": settings.broker_ready,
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
    try:
        await web.TCPSite(runner, host="0.0.0.0", port=int(os.environ.get("PORT", "8080"))).start()
        done, _pending = await asyncio.wait({worker, waiter}, return_when=asyncio.FIRST_COMPLETED)
        if worker in done:
            await worker
            if not stopping.is_set():
                raise RuntimeError("Telegram worker exited unexpectedly")
    finally:
        ready.clear()
        waiter.cancel()
        worker.cancel()
        await asyncio.gather(worker, waiter, return_exceptions=True)
        await runner.cleanup()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(serve())
