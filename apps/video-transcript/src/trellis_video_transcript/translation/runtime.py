"""The one event loop every provider call runs on.

The vendors' async clients keep connections that belong to the loop they were first used on, and are
kept between jobs; batches are sent from several threads at once.
"""

import asyncio
import threading
from collections.abc import Coroutine
from functools import cache


@cache
def _provider_loop() -> asyncio.AbstractEventLoop:
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, name="translation-providers", daemon=True).start()
    return loop


def run_on_provider_loop[T](call: Coroutine[object, object, T]) -> T:
    """Runs ``call`` with the caller's log and trace context and waits for it."""
    return asyncio.run_coroutine_threadsafe(call, _provider_loop()).result()
