from copy import deepcopy
from threading import RLock
from typing import Any


class EvidenceCache:
    def __init__(self) -> None:
        self._entries: dict[str, Any] = {}
        self.hits = 0
        self.misses = 0
        self._lock = RLock()

    @staticmethod
    def key(kind: str, identifier: str, cutoff: str) -> str:
        return f"{kind}:{identifier}:{cutoff}"

    def get(self, kind: str, identifier: str, cutoff: str) -> Any | None:
        cache_key = self.key(kind, identifier, cutoff)
        with self._lock:
            if cache_key not in self._entries:
                self.misses += 1
                return None
            self.hits += 1
            return deepcopy(self._entries[cache_key])

    def set(self, kind: str, identifier: str, cutoff: str, value: Any) -> None:
        with self._lock:
            self._entries[self.key(kind, identifier, cutoff)] = deepcopy(value)

    def stats(self) -> dict:
        with self._lock:
            return {
                "hits": self.hits,
                "misses": self.misses,
                "entries": len(self._entries),
            }


class OutputCache:
    def __init__(self) -> None:
        self._entries: dict[int, dict] = {}
        self._lock = RLock()

    def set(self, row_index: int, value: dict) -> None:
        with self._lock:
            self._entries[row_index] = value

    def ordered(self) -> list[dict]:
        with self._lock:
            return [
                deepcopy(self._entries[row_index])
                for row_index in sorted(self._entries)
            ]

    def counts(self) -> dict:
        with self._lock:
            return {
                "entries": len(self._entries),
            }
