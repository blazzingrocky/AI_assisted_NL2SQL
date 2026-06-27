from __future__ import annotations

import json
from importlib import import_module
import logging
import re
import threading
import time
from typing import Any, cast

import numpy as np

try:
    import redis
except Exception:
    redis = None


logger = logging.getLogger(__name__)


class SemanticCache:
    def __init__(
        self,
        embedding_model_name: str,
        embedding_device: str,
        redis_url: str,
        similarity_threshold: float,
        ttl_seconds: int,
        queue_max_size: int = 2000,
    ):
        self.embedding_model_name = embedding_model_name
        self.embedding_device = embedding_device
        self.model: Any | None = None
        self.model_ready = threading.Event()
        # Keep semantic matching strict for safety against false positives.
        self.similarity_threshold = similarity_threshold if similarity_threshold > 0.92 else 0.93
        self.ttl_seconds = ttl_seconds
        self.queue_max_size = max(1, queue_max_size)
        self.embedding_block_timeout_seconds = 90.0
        self.entries_key = "semantic_cache_entries"
        self.queue_key = "semantic_cache_enqueue"
        self._shutdown = False

        if redis is None:
            raise RuntimeError("Redis client library is not available")
        self.redis_client = redis.from_url(redis_url, decode_responses=True)
        self.redis_client.ping()

        self._model_loader = threading.Thread(
            target=self._load_model_async,
            name="semantic-cache-model-loader",
            daemon=True,
        )
        self._model_loader.start()

        self._worker = threading.Thread(target=self._worker_loop, name="semantic-cache-worker", daemon=True)
        self._worker.start()
        logger.info(
            "Semantic cache initialized async_model_load=true model=%s device=%s threshold=%.2f backend=%s queue_max_size=%s",
            self.embedding_model_name,
            self.embedding_device,
            self.similarity_threshold,
            "redis",
            self.queue_max_size,
        )

    def _resolve_embedding_device(self) -> str:
        configured = str(self.embedding_device or "auto").strip().lower()
        if configured and configured != "auto":
            return configured

        try:
            torch = import_module("torch")
            cuda = getattr(torch, "cuda", None)
            if cuda is not None and bool(cuda.is_available()):
                return "cuda"
            backends = getattr(torch, "backends", None)
            mps = getattr(backends, "mps", None) if backends is not None else None
            if mps is not None and bool(mps.is_available()):
                return "mps"
        except Exception:
            pass
        return "cpu"

    def _load_model_async(self) -> None:
        try:
            resolved_device = self._resolve_embedding_device()
            logger.info(
                "Semantic cache model loading started model=%s device=%s",
                self.embedding_model_name,
                resolved_device,
            )
            sentence_transformers_module = import_module("sentence_transformers")
            sentence_transformer_cls = getattr(sentence_transformers_module, "SentenceTransformer")
            self.model = sentence_transformer_cls(self.embedding_model_name, device=resolved_device)
            self.model_ready.set()
            logger.info(
                "Semantic cache model loading completed model=%s device=%s",
                self.embedding_model_name,
                resolved_device,
            )
        except Exception as exc:
            logger.exception("Semantic cache model loading failed: %s", exc)

    def _embed(self, text: str) -> np.ndarray | None:
        if not self.model_ready.is_set() or self.model is None:
            return None
        return self.model.encode([text], convert_to_numpy=True, normalize_embeddings=True)[0]

    def wait_until_model_ready(self, timeout_seconds: float | None = None) -> bool:
        if self.model_ready.is_set():
            return True
        timeout = self.embedding_block_timeout_seconds if timeout_seconds is None else max(0.0, timeout_seconds)
        return self.model_ready.wait(timeout=timeout)

    def _store_entry(self, entry: dict[str, Any]) -> None:
        self.redis_client.rpush(self.entries_key, json.dumps(entry, ensure_ascii=False))

    def _dequeue_redis(self) -> dict[str, Any] | None:
        try:
            blpop = cast(Any, getattr(self.redis_client, "blpop"))
            payload = cast(Any, blpop(self.queue_key, timeout=1))
            if not payload:
                return None
            if isinstance(payload, (list, tuple)) and len(payload) == 2:
                raw = payload[1]
            else:
                raw = payload
            return cast(dict[str, Any], json.loads(str(raw)))
        except Exception as exc:
            logger.debug("Semantic cache redis dequeue failed: %s", exc)
            return None

    def _process_job(self, job: dict[str, Any]) -> bool:
        normalized_query = str(job.get("normalized_query", "")).strip()
        result = job.get("result", {})
        if not normalized_query or not isinstance(result, dict):
            return False

        emb = self._embed(normalized_query)
        if emb is None:
            return False
        named_entities = self._extract_named_entities(normalized_query)
        translation = result.get("translation", {}) if isinstance(result, dict) else {}
        detected_language = translation.get("detected_language") if isinstance(translation, dict) else None
        entry = {
            "normalized_query": normalized_query,
            "embedding": emb.tolist(),
            "result": result,
            "expires_at": time.time() + self.ttl_seconds,
            "metadata": {
                "named_entities": named_entities,
                "embedding_model": self.embedding_model_name,
                "embedding_dim": int(emb.shape[0]),
                "detected_language": detected_language,
                "created_at": time.time(),
            },
        }
        self._store_entry(entry)
        logger.info(
            "Semantic cache entry stored normalized_query_len=%s embedding_dim=%s backend=%s",
            len(normalized_query),
            int(emb.shape[0]),
            "redis" if self.redis_client is not None else "local",
        )
        return True

    def _worker_loop(self) -> None:
        while not self._shutdown:
            job: dict[str, Any] | None = self._dequeue_redis()
            if job is None:
                continue
            try:
                processed = self._process_job(job)
                if not processed:
                    self.redis_client.rpush(self.queue_key, json.dumps(job, ensure_ascii=False))
                    time.sleep(0.05)
                    continue
            except Exception as exc:
                logger.exception("Semantic cache background embedding job failed: %s", exc)

    @staticmethod
    def _extract_named_entities(text: str) -> list[str]:
        if not text:
            return []

        entities: set[str] = set()

        for quoted in re.findall(r"[\"']([^\"']{2,80})[\"']", text):
            cleaned = quoted.strip().lower()
            if cleaned:
                entities.add(cleaned)

        for match in re.finditer(r"\b(?:[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)\b", text):
            cleaned = match.group(0).strip().lower()
            if cleaned:
                entities.add(cleaned)

        for match in re.finditer(r"\b[A-Z]{2,}\b", text):
            cleaned = match.group(0).strip().lower()
            if cleaned:
                entities.add(cleaned)

        for match in re.finditer(r"\b[A-Za-z]*\d+[A-Za-z0-9_-]*\b", text):
            cleaned = match.group(0).strip().lower()
            if cleaned:
                entities.add(cleaned)

        return sorted(entities)

    def lookup(self, query_text: str) -> dict[str, Any] | None:
        q_emb = self._embed(query_text)
        if q_emb is None:
            logger.debug("Semantic cache lookup skipped: embedding model not ready yet")
            return None
        q_entities = self._extract_named_entities(query_text)
        q_entity_set = set(q_entities)
        now = time.time()

        candidates: list[dict[str, Any]] = []
        lrange = cast(Any, getattr(self.redis_client, "lrange"))
        raw_entries = cast(Any, lrange(self.entries_key, 0, -1))
        if not isinstance(raw_entries, list):
            raw_entries = []
        for item in raw_entries:
            try:
                candidates.append(json.loads(item))
            except json.JSONDecodeError:
                continue

        best_match: dict[str, Any] | None = None
        best_score = -1.0

        for entry in candidates:
            expires_at = float(entry.get("expires_at", 0))
            if expires_at < now:
                continue

            metadata = entry.get("metadata", {})
            if not isinstance(metadata, dict):
                metadata = {}
            entry_entities = metadata.get("named_entities", [])
            if not isinstance(entry_entities, list):
                entry_entities = []
            if not entry_entities:
                entry_entities = self._extract_named_entities(str(entry.get("normalized_query", "")))

            if q_entity_set != set(str(entity).strip().lower() for entity in entry_entities if str(entity).strip()):
                continue

            emb = np.asarray(entry.get("embedding", []), dtype=np.float32)
            if emb.size == 0:
                continue

            score = float(np.dot(q_emb, emb))
            if score > best_score:
                best_score = score
                best_match = entry

        if best_match is None or best_score < self.similarity_threshold:
            return None

        return {
            "score": best_score,
            "result": best_match.get("result"),
            "normalized_query": best_match.get("normalized_query"),
            "ner_match": True,
            "named_entities": q_entities,
        }

    def nearest_similarity(self, query_text: str) -> dict[str, Any] | None:
        q_emb = self._embed(query_text)
        if q_emb is None:
            return None

        now = time.time()
        best_match: dict[str, Any] | None = None
        best_score = -1.0

        lrange = cast(Any, getattr(self.redis_client, "lrange"))
        raw_entries = cast(Any, lrange(self.entries_key, 0, -1))
        if not isinstance(raw_entries, list):
            raw_entries = []

        for item in raw_entries:
            try:
                entry = json.loads(item)
            except json.JSONDecodeError:
                continue

            if not isinstance(entry, dict):
                continue

            expires_at = float(entry.get("expires_at", 0))
            if expires_at < now:
                continue

            emb = np.asarray(entry.get("embedding", []), dtype=np.float32)
            if emb.size == 0:
                continue

            score = float(np.dot(q_emb, emb))
            if score > best_score:
                best_score = score
                best_match = entry

        if best_match is None:
            return None

        return {
            "score": best_score,
            "normalized_query": best_match.get("normalized_query"),
        }

    def enqueue_put(self, normalized_query: str, result: dict[str, Any]) -> None:
        job = {
            "normalized_query": normalized_query,
            "result": result,
            "enqueued_at": time.time(),
        }

        if self.redis_client is not None:
            try:
                self.redis_client.rpush(self.queue_key, json.dumps(job, ensure_ascii=False))
                qlen = cast(int, self.redis_client.llen(self.queue_key))
                if qlen > self.queue_max_size:
                    overflow = qlen - self.queue_max_size
                    if overflow > 0:
                        self.redis_client.ltrim(self.queue_key, overflow, -1)
                logger.info("Semantic cache job enqueued backend=redis queue_len=%s", qlen)
                return
            except Exception as exc:
                logger.debug("Semantic cache redis enqueue failed: %s", exc)

    def put(self, normalized_query: str, result: dict[str, Any], blocking: bool = False) -> None:
        job = {
            "normalized_query": normalized_query,
            "result": result,
            "enqueued_at": time.time(),
        }

        if not blocking:
            self.enqueue_put(normalized_query=normalized_query, result=result)
            return

        if not self.model_ready.is_set():
            logger.info("Semantic cache blocking put waiting for embedding model readiness")
            ready = self.model_ready.wait(timeout=self.embedding_block_timeout_seconds)
            if not ready:
                logger.warning(
                    "Semantic cache blocking put timed out after %.1fs, queuing background job",
                    self.embedding_block_timeout_seconds,
                )
                self.enqueue_put(normalized_query=normalized_query, result=result)
                return

        if self._process_job(job):
            return

        logger.info("Semantic cache blocking put could not store immediately, queuing background job")
        self.enqueue_put(normalized_query=normalized_query, result=result)
