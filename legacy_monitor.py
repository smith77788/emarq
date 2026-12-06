"""Keep existing Bybit positions supervised during the owner's MINT source cutover.

No Telegram polling, web server, copy worker or session launcher runs here.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
from pathlib import Path


async def main() -> None:
    # Set before importing configuration; pending entries may not become new orders.
    os.environ["TRADING_HALTED"] = "1"
    import config
    from database import db
    from services import autotrader
    from services.market_data import market

    await db.init_db()
    await db.mark_stale_sessions()
    stopping = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stopping.set)
    autotrader.monitor.start()
    print(json.dumps({"ready": True, "database": str(Path(config.DATABASE_PATH).resolve())}), flush=True)
    try:
        waiter = asyncio.create_task(stopping.wait())
        done, _ = await asyncio.wait({waiter, autotrader.monitor._task}, return_when=asyncio.FIRST_COMPLETED)
        if autotrader.monitor._task in done:
            await autotrader.monitor._task
            raise RuntimeError("Legacy position monitor stopped unexpectedly")
    finally:
        await autotrader.monitor.stop()
        await market.close()
        await db.close_db()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
