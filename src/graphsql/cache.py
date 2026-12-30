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
    Снимок статистики кеша.
    """

    size: int
    max_size: int
    hits: int
    misses: int
    evictions: int


class BoundedLRU[K, V]:
    """
    Ограниченный потокобезопасный кеш с вытеснением по давности.
    """

    def __init__(
        self,
        max_size: int = 1000,
    ) -> None:
        """
        Задать вместимость и обнулить счётчики.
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
        Найти запись и обновить порядок обращений.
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
        Сохранить значение и при необходимости вытеснить старое.
        """

        with self._lock:
            self._storage.pop(key, None)
            self._storage[key] = value
            if len(self._storage) > self._max_size:
                self._storage.popitem(last=False)
                self._evictions += 1

    def clear(self) -> None:
        """
        Удалить записи и обнулить статистику.
        """

        with self._lock:
            self._storage.clear()
            self._hits = 0
            self._misses = 0
            self._evictions = 0

    def __len__(self) -> int:
        """
        Подсчитать записи в кеше.
        """

        with self._lock:
            return len(self._storage)

    def stats(self) -> CacheStats:
        """
        Снять статистику под блокировкой.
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
    Ключ плана с учётом схемы и ограничений.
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
    Кеш неизменяемых планов запросов.
    """
