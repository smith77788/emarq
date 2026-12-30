"""Background tasks in the MINT bot must not be lost to garbage collection, and their errors must be logged.

A bare ``asyncio.create_task(...)`` is only weakly referenced by the event loop; if nobody stores it,
the scheduler or warm-up it runs can be collected mid-flight and silently stop. ruff RUF006 now blocks
new bare calls; this test checks the helper the bot uses instead.
"""
import os
import subprocess
import sys
from pathlib import Path


def test_spawn_keeps_tasks_alive_and_logs_failures(tmp_path):
    script = r'''
import asyncio, gc, logging, weakref
from bot.services import background

records = []
class H(logging.Handler):
    def emit(self, r):
        records.append(r)
logging.getLogger("bot.services.background").addHandler(H())

async def main():
    done = asyncio.Event()

    async def slow():
        await asyncio.sleep(0.05)
        done.set()

    ref = weakref.ref(background.spawn(slow(), name="scheduler"))
    gc.collect()                                   # nothing but the helper holds the task now
    assert ref() is not None, "task was collected while still running"
    assert background.running() == 1
    await asyncio.wait_for(done.wait(), 2)
    await asyncio.sleep(0)
    assert background.running() == 0               # finished tasks are released

    async def boom():
        raise RuntimeError("scheduler crashed")
    background.spawn(boom(), name="push_dispatch")
    await asyncio.sleep(0.01)
    msgs = [r.getMessage() for r in records]
    assert any("push_dispatch" in m and "RuntimeError: scheduler crashed" in m for m in msgs), msgs

    async def forever():
        await asyncio.sleep(3600)
    t = background.spawn(forever(), name="cancelled")
    t.cancel()
    await asyncio.sleep(0.01)
    assert background.running() == 0
    assert len(records) == 1                        # a cancelled task is not an error
    print("OK")

asyncio.run(main())
'''
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "mint")}
    r = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env, text=True,
                       capture_output=True, timeout=60)
    assert r.returncode == 0 and "OK" in r.stdout, r.stdout + r.stderr


def test_mint_has_no_bare_create_task():
    root = Path(__file__).resolve().parents[1] / "mint"
    offenders = []
    for path in root.rglob("*.py"):
        if path.name == "background.py" or "tests" in path.parts:
            continue
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            code = line.split("#", 1)[0]
            if "asyncio.create_task(" in code and "=" not in code.split("asyncio.create_task(")[0]:
                offenders.append(f"{path.relative_to(root)}:{n}")
    assert not offenders, "use bot.services.background.spawn: " + ", ".join(offenders)
