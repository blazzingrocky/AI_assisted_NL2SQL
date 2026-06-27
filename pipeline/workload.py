from __future__ import annotations

from typing import Any, cast

try:
    import redis
except Exception:
    redis = None


class QueryWorkloadStore:
    def __init__(self, redis_url: str, redis_key: str, max_history_size: int = 1000):
        self.redis_key = redis_key
        self.max_history_size = max_history_size
        self.redis_client = None
        self._memory_queries: list[str] = []

        if redis is not None:
            try:
                self.redis_client = redis.from_url(redis_url, decode_responses=True)
                self.redis_client.ping()
            except Exception:
                self.redis_client = None

    def append(self, sql: str) -> None:
        normalized = str(sql).strip()
        if not normalized:
            return

        if self.redis_client is not None:
            self.redis_client.rpush(self.redis_key, normalized)
            current_len = cast(int, self.redis_client.llen(self.redis_key))
            if current_len > self.max_history_size:
                self.redis_client.ltrim(self.redis_key, current_len - self.max_history_size, -1)
            return

        self._memory_queries.append(normalized)
        if len(self._memory_queries) > self.max_history_size:
            self._memory_queries = self._memory_queries[-self.max_history_size :]

    def all(self) -> list[str]:
        if self.redis_client is not None:
            raw = cast(Any, self.redis_client.lrange(self.redis_key, 0, -1))
            if not isinstance(raw, list):
                return []
            return [str(item) for item in raw if str(item).strip()]

        return list(self._memory_queries)
