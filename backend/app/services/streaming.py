import asyncio
import threading
from typing import AsyncIterator, Callable, Iterator

_SENTINEL = object()


async def iterate_blocking(factory: Callable[[threading.Event], Iterator[str]]) -> AsyncIterator[str]:
    """Runs a blocking generator in a dedicated thread and yields its items.

    ``factory`` receives a stop event that is set when the consumer goes away
    (client disconnect / cancellation) so long-running streams such as
    ``docker logs -f`` terminate instead of leaking a thread and SSH channel.
    """
    loop = asyncio.get_running_loop()
    items: asyncio.Queue = asyncio.Queue()
    stop = threading.Event()

    def put(item: object) -> None:
        try:
            loop.call_soon_threadsafe(items.put_nowait, item)
        except RuntimeError:  # event loop closed
            stop.set()

    def worker() -> None:
        try:
            for item in factory(stop):
                if stop.is_set():
                    break
                put(item)
        except BaseException as e:  # noqa: BLE001 - forwarded to the consumer
            put(e)
        finally:
            put(_SENTINEL)

    threading.Thread(target=worker, daemon=True).start()
    try:
        while True:
            item = await items.get()
            if item is _SENTINEL:
                break
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        stop.set()
