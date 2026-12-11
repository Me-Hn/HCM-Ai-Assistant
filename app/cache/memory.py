"""Bounded process-local TTL/LRU cache with batched single-flight misses."""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
import logging
from sys import getsizeof
from threading import Lock
from time import monotonic
from typing import Generic, TypeVar


T = TypeVar("T")
logger = logging.getLogger(__name__)


def digest_key(*parts: object) -> str:
    """Keep prompt text and tenant identifiers out of stored cache keys."""

    encoded = json.dumps(parts, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def _size(value: object, seen: set[int] | None = None) -> int:
    """Estimate resident Python payload size, including nested containers."""

    seen = seen if seen is not None else set()
    if id(value) in seen:
        return 0
    seen.add(id(value))
    size = getsizeof(value)
    if isinstance(value, dict):
        return size + sum(_size(key, seen) + _size(item, seen) for key, item in value.items())
    if isinstance(value, (list, tuple, set, frozenset)):
        return size + sum(_size(item, seen) for item in value)
    if hasattr(value, "__dict__"):
        return size + _size(vars(value), seen)
    return size


@dataclass(frozen=True)
class CacheResult(Generic[T]):
    value: T
    hit: bool


@dataclass
class _Entry(Generic[T]):
    value: T
    expires_at: float
    bytes: int


class MemoryCache(Generic[T]):
    """Store completed values only; limit entries and estimated resident bytes."""

    def __init__(
        self,
        *,
        ttl_seconds: int,
        max_entries: int,
        max_bytes: int,
        name: str = "cache",
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.name = name
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self._clock = clock
        self._entries: OrderedDict[str, _Entry[T]] = OrderedDict()
        self._inflight: dict[tuple[asyncio.AbstractEventLoop, str], asyncio.Future[T]] = {}
        self._lock = Lock()
        self._bytes = 0
        self._hits = 0
        self._misses = 0
        self._coalesced = 0
        self._evictions = 0

    def stats(self) -> dict[str, int]:
        """Return payload-free counters for logging or future metrics export."""

        with self._lock:
            return {
                "entries": len(self._entries), "bytes": self._bytes,
                "hits": self._hits, "misses": self._misses,
                "coalesced": self._coalesced, "evictions": self._evictions,
            }

    def _remove(self, key: str) -> None:
        entry = self._entries.pop(key)
        self._bytes -= entry.bytes
        self._evictions += 1

    def _store(self, key: str, value: T) -> None:
        if not (self.ttl_seconds and self.max_entries and self.max_bytes):
            return
        stored = deepcopy(value)
        size = _size(key) + _size(stored) + 128  # entry and OrderedDict overhead
        if size > self.max_bytes:
            return
        if key in self._entries:
            self._remove(key)
        now = self._clock()
        for old_key, entry in list(self._entries.items()):
            if entry.expires_at <= now:
                self._remove(old_key)
        while self._entries and (
            len(self._entries) >= self.max_entries or self._bytes + size > self.max_bytes
        ):
            self._remove(next(iter(self._entries)))
        self._entries[key] = _Entry(stored, now + self.ttl_seconds, size)
        self._bytes += size

    async def get_many_or_create(
        self,
        keys: Sequence[str],
        create: Callable[[list[str]], Awaitable[list[T]]],
        *,
        cache_if: Callable[[T], bool] = lambda _value: True,
        for_reuse: Callable[[T], T] = lambda value: value,
    ) -> list[CacheResult[T]]:
        """Batch owned misses; wait on identical misses already in progress."""

        if not keys:
            return []
        loop = asyncio.get_running_loop()
        results: dict[str, CacheResult[T]] = {}
        waiting: dict[str, asyncio.Future[T]] = {}
        owned: list[str] = []
        with self._lock:
            for key in dict.fromkeys(keys):
                entry = self._entries.get(key)
                if entry is not None and entry.expires_at <= self._clock():
                    self._remove(key)
                    entry = None
                if entry is not None:
                    self._entries.move_to_end(key)
                    self._hits += 1
                    results[key] = CacheResult(deepcopy(entry.value), True)
                    continue
                self._misses += 1
                flight_key = (loop, key)
                if flight_key in self._inflight:
                    self._coalesced += 1
                    waiting[key] = self._inflight[flight_key]
                else:
                    self._inflight[flight_key] = loop.create_future()
                    owned.append(key)

        if owned:
            try:
                values = await create(owned)
                if len(values) != len(owned):
                    raise ValueError("Cache producer returned the wrong number of values")
                with self._lock:
                    for key, value in zip(owned, values, strict=True):
                        reusable = for_reuse(value)
                        if cache_if(value):
                            self._store(key, reusable)
                        future = self._inflight.pop((loop, key))
                        future.set_result(deepcopy(reusable))
                        results[key] = CacheResult(value, False)
            except BaseException as error:
                with self._lock:
                    for key in owned:
                        future = self._inflight.pop((loop, key), None)
                        if future is not None:
                            future.set_exception(error)
                            future.exception()  # no unhandled-future warning without waiters
                raise

        for key, future in waiting.items():
            results[key] = CacheResult(deepcopy(await asyncio.shield(future)), True)
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug("cache=%s stats=%s", self.name, self.stats())
        return [CacheResult(deepcopy(results[key].value), results[key].hit) for key in keys]

    async def get_or_create(
        self,
        key: str,
        create: Callable[[], Awaitable[T]],
        *,
        cache_if: Callable[[T], bool] = lambda _value: True,
        for_reuse: Callable[[T], T] = lambda value: value,
    ) -> CacheResult[T]:
        async def one(_keys: list[str]) -> list[T]:
            return [await create()]

        return (await self.get_many_or_create(
            [key], one, cache_if=cache_if, for_reuse=for_reuse,
        ))[0]
