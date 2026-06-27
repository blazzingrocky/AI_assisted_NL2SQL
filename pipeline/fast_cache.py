from __future__ import annotations

import hashlib
import json
from typing import Any

try:
    import redis
except Exception:
    redis = None


class ExactQueryCache:
    def __init__(
        self,
        redis_url: str,
        ttl_seconds: int,
    ):
        self.ttl_seconds = ttl_seconds
        if redis is None:
            raise RuntimeError("Redis client library is not available")

        self.redis_client = redis.from_url(redis_url, decode_responses=True)
        self.redis_client.ping()

    @staticmethod
    def _build_key(dialect: str, query_text: str) -> str:
        normalized = f"{dialect.strip().lower()}::{query_text.strip()}"
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def get(self, dialect: str, query_text: str) -> dict[str, Any] | None:
        key = self._build_key(dialect=dialect, query_text=query_text)
        raw = self.redis_client.get(f"exact_cache:{key}")
        if not raw:
            return None
        try:
            value = json.loads(raw)
            if not isinstance(value, dict):
                return None
            return value
        except json.JSONDecodeError:
            return None

    def put(self, dialect: str, query_text: str, result: dict[str, Any]) -> None:
        key = self._build_key(dialect=dialect, query_text=query_text)
        self.redis_client.setex(
            f"exact_cache:{key}",
            self.ttl_seconds,
            json.dumps(result, ensure_ascii=False),
        )
