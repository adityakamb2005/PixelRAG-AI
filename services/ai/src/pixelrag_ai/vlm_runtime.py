"""Bound resolver work for the synchronous hosted-provider bridge.

CPython's default per-loop executor is joined by Runner.close(), potentially long
after an HTTP deadline. A small shared resolver pool outlives individual loops;
only four native DNS calls may exist, including calls whose awaiter timed out.
Capacity is released by actual completion, not cancellation of the awaiter.
"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import socket
import threading

_DNS_CAPACITY = 4
_resolver = ThreadPoolExecutor(max_workers=_DNS_CAPACITY, thread_name_prefix="pixelrag-vlm-dns")
_slots = threading.BoundedSemaphore(_DNS_CAPACITY)


async def _getaddrinfo(host, port, *, family=0, type=0, proto=0, flags=0):
    slots = _slots
    if not slots.acquire(blocking=False):
        raise socket.gaierror(socket.EAI_AGAIN, "Hosted-provider resolver capacity is unavailable.")
    try:
        future = _resolver.submit(socket.getaddrinfo, host, port, family, type, proto, flags)
    except BaseException:
        slots.release()
        raise
    future.add_done_callback(lambda _: slots.release())
    return await asyncio.wrap_future(future)


def provider_loop() -> asyncio.AbstractEventLoop:
    loop = asyncio.new_event_loop()
    # HTTPX/AnyIO calls the loop's public resolver API. Supplying the resolver on
    # this owned loop avoids changing the process policy or another caller's loop.
    loop.getaddrinfo = _getaddrinfo
    asyncio.set_event_loop(loop)
    return loop
