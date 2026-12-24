"""Whether the app goes on answering while a request does something slow.

An async route runs on the event loop, the one thread every other request
needs, `/healthz` among them. Held long enough, the liveness probe restarts the
container in the middle of whatever was slow.
"""

from __future__ import annotations

import asyncio
import gc
import time

import httpx


def health_during(app, send, *, cookies=None) -> tuple[float, float]:
    """Seconds until `send` finished, and until /healthz, asked just after
    `send` began, answered."""
    async def both():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver",
                                     cookies=cookies) as http:
            began = time.monotonic()

            async def slow():
                await send(http)
                return time.monotonic() - began

            async def health():
                await asyncio.sleep(0.1)
                await http.get("/healthz")
                return time.monotonic() - began

            return tuple(await asyncio.gather(slow(), health()))

    # A full garbage collection late in a suite can stop the loop for longer
    # than this measures, so none runs here.
    enabled = gc.isenabled()
    gc.disable()
    try:
        return asyncio.run(both())
    finally:
        if enabled:
            gc.enable()
