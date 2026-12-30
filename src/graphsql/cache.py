"""Small synchronous bounded LRU used for immutable query plans."""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from threading import RLock

from .types import QueryLimits, QueryPlan


@dataclass(
    frozen=True,
    slots=True,
)
class CacheStats:
    """
    A snapshot of cache usage and capacity.
    """

    size: int
    max_size: int
    hits: int
    misses: int
    evictions: int


class BoundedLRU[K, V]:
    """
    A thread-safe cache that evicts the least recently used entry.
    """

    def __init__(
        self,
        max_size: int = 1000,
    ) -> None:
        """
        Set the cache capacity and initialize the counters.
        """

        if max_size < 1:
            raise ValueError("max_size must be greater than 0")

        self._max_size = max_size
        self._storage: OrderedDict[K, V] = OrderedDict()
        self._lock = RLock()
        self._hits = 0
        self._misses = 0
        self._evictions = 0

    def get(
        self,
        key: K,
    ) -> V | None:
        """
        Look up a key and mark a hit as the most recent access.
        """

        with self._lock:
            try:
                value = self._storage.pop(key)
            except KeyError:
                self._misses += 1
                return None
            self._storage[key] = value
            self._hits += 1
            return value

    def set(
        self,
        key: K,
        value: V,
    ) -> None:
        """
        Store a value and evict the oldest entry if the cache is full.
        """

        with self._lock:
            self._storage.pop(key, None)
            self._storage[key] = value
            if len(self._storage) > self._max_size:
                self._storage.popitem(last=False)
                self._evictions += 1

    def clear(self) -> None:
        """
        Remove all entries and reset the counters.
        """

        with self._lock:
            self._storage.clear()
            self._hits = 0
            self._misses = 0
            self._evictions = 0

    def __len__(self) -> int:
        """
        Return the number of cached entries.
        """

        with self._lock:
            return len(self._storage)

    def stats(self) -> CacheStats:
        """
        Read the cache counters while holding the lock.
        """

        with self._lock:
            return CacheStats(
                size=len(self._storage),
                max_size=self._max_size,
                hits=self._hits,
                misses=self._misses,
                evictions=self._evictions,
            )


@dataclass(
    frozen=True,
    slots=True,
)
class PlanCacheKey:
    """
    Identify a plan by selection, schema, registry revision and limits.
    """

    fingerprint: str
    registry_identity: object
    schema_identity: object
    root_type: object
    registry_revision: int
    limits: QueryLimits
    pagination_items_field: str


class PlanCache(BoundedLRU[PlanCacheKey, QueryPlan]):
    """
    A bounded cache of immutable query plans.
    """
