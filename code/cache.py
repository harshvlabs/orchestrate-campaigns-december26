from copy import deepcopy
from typing import Any


class EvidenceCache:
    def __init__(self) -> None:
        self._entries: dict[str, Any] = {}
        self.hits = 0
        self.misses = 0

    @staticmethod
    def key(kind: str, identifier: str, cutoff: str) -> str:
        return f"{kind}:{identifier}:{cutoff}"

    def get(self, kind: str, identifier: str, cutoff: str) -> Any | None:
        cache_key = self.key(kind, identifier, cutoff)
        if cache_key not in self._entries:
            self.misses += 1
            return None
        self.hits += 1
        return deepcopy(self._entries[cache_key])

    def set(self, kind: str, identifier: str, cutoff: str, value: Any) -> None:
        self._entries[self.key(kind, identifier, cutoff)] = deepcopy(value)

    def stats(self) -> dict:
        return {
            "hits": self.hits,
            "misses": self.misses,
            "entries": len(self._entries),
        }
