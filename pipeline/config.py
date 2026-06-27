from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Settings:
    groq_api_key: str
    groq_model: str = "meta-llama/llama-4-scout-17b-16e-instruct"
    groq_fallback_model: str = "llama-3.3-70b-versatile"

    db_host: str = "localhost"
    db_port: int = 5432
    db_name: str = "placement_db"
    db_user: str = "postgres"
    db_password: str = "postgres"

    redis_url: str = "redis://localhost:6379/0"
    enable_exact_cache: bool = True
    exact_cache_ttl_seconds: int = 21600

    enable_semantic_cache: bool = True
    enable_semantic_lookup: bool = True
    cache_similarity_threshold: float = 0.93
    cache_ttl_seconds: int = 3600
    semantic_cache_queue_max_size: int = 2000

    embedding_model: str = "sentence-transformers/paraphrase-MiniLM-L3-v2"
    embedding_device: str = "auto"
    workload_redis_key: str = "workload_query_history"
    workload_max_history_size: int = 1000
    index_reco_top_k: int = 12
    index_reco_min_frequency: int = 2
    index_reco_recent_window_size: int = 200
    index_reco_min_recent_frequency: int = 1

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            groq_api_key=os.getenv("GROQ_API_KEY", ""),
            groq_model=os.getenv("GROQ_MODEL", "meta-llama/llama-4-scout-17b-16e-instruct"),
            groq_fallback_model=os.getenv("GROQ_FALLBACK_MODEL", "llama-3.3-70b-versatile"),
            db_host=os.getenv("POSTGRES_HOST", "localhost"),
            db_port=int(os.getenv("POSTGRES_PORT", "5432")),
            db_name=os.getenv("POSTGRES_DB", "placement_db"),
            db_user=os.getenv("POSTGRES_USER", "postgres"),
            db_password=os.getenv("POSTGRES_PASSWORD", "postgres"),
            redis_url=os.getenv("REDIS_URL", "redis://localhost:6379/0"),

            enable_exact_cache=os.getenv("ENABLE_EXACT_CACHE", "true").lower()
            in {"1", "true", "yes", "y"},
            exact_cache_ttl_seconds=int(os.getenv("EXACT_CACHE_TTL_SECONDS", "21600")),

            enable_semantic_cache=os.getenv("ENABLE_SEMANTIC_CACHE", "true").lower()
            in {"1", "true", "yes", "y"},
            enable_semantic_lookup=os.getenv("ENABLE_SEMANTIC_LOOKUP", "true").lower()
            in {"1", "true", "yes", "y"},
            cache_similarity_threshold=max(0.93, float(os.getenv("CACHE_SIM_THRESHOLD", "0.93"))),
            cache_ttl_seconds=int(os.getenv("CACHE_TTL_SECONDS", "3600")),
            semantic_cache_queue_max_size=int(os.getenv("SEMANTIC_CACHE_QUEUE_MAX_SIZE", "2000")),
            embedding_model=os.getenv(
                "EMBEDDING_MODEL",
                "sentence-transformers/paraphrase-MiniLM-L3-v2",
            ),
            embedding_device=os.getenv("EMBEDDING_DEVICE", "auto"),
            workload_redis_key=os.getenv(
                "WORKLOAD_REDIS_KEY",
                os.getenv("WORKLOAD_HISTORY_PATH", "workload_query_history"),
            ),
            workload_max_history_size=int(os.getenv("WORKLOAD_MAX_HISTORY_SIZE", "1000")),
            index_reco_top_k=int(os.getenv("INDEX_RECO_TOP_K", "5")),
            index_reco_min_frequency=int(os.getenv("INDEX_RECO_MIN_FREQUENCY", "2")),
            index_reco_recent_window_size=int(os.getenv("INDEX_RECO_RECENT_WINDOW_SIZE", "200")),
            index_reco_min_recent_frequency=int(os.getenv("INDEX_RECO_MIN_RECENT_FREQUENCY", "1")),
        )

    def validate(self) -> None:
        if not self.groq_api_key:
            raise RuntimeError("Missing GROQ_API_KEY in environment/.env")
