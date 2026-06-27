from __future__ import annotations

import logging
from time import perf_counter
from typing import Any

from .agents import (
    IndexRecommendationAgent,
    OptimizationAgent,
    SQLGenerationAgent,
    SQLRepairAgent,
    TranslatorAgent,
    ValidationAgent,
)
from .config import Settings
from .db import PostgresClient
from .fast_cache import ExactQueryCache
from .llm import LLMRouter
from .semantic_cache import SemanticCache
from .serialization import make_json_safe
from .workload import QueryWorkloadStore


logger = logging.getLogger(__name__)


class MultiAgentNL2SQLSystem:
    def __init__(self, settings: Settings):
        settings.validate()
        self.settings = settings

        self.db = PostgresClient(
            host=settings.db_host,
            port=settings.db_port,
            dbname=settings.db_name,
            user=settings.db_user,
            password=settings.db_password,
        )

        self.llm = LLMRouter(
            api_key=settings.groq_api_key,
            model=settings.groq_model,
            fallback_model=settings.groq_fallback_model,
        )

        self.exact_cache = None
        if settings.enable_exact_cache:
            try:
                self.exact_cache = ExactQueryCache(
                    redis_url=settings.redis_url,
                    ttl_seconds=settings.exact_cache_ttl_seconds,
                )
                logger.info("Exact cache enabled backend=redis")
            except Exception as exc:
                logger.warning("Exact cache disabled: Redis unavailable (%s)", exc)

        self.cache = None
        if settings.enable_semantic_cache:
            try:
                self.cache = SemanticCache(
                    embedding_model_name=settings.embedding_model,
                    embedding_device=settings.embedding_device,
                    redis_url=settings.redis_url,
                    similarity_threshold=settings.cache_similarity_threshold,
                    ttl_seconds=settings.cache_ttl_seconds,
                    queue_max_size=settings.semantic_cache_queue_max_size,
                )
                logger.info("Semantic cache enabled lookup=%s backend=redis", settings.enable_semantic_lookup)
            except Exception as exc:
                logger.warning("Semantic cache disabled: Redis unavailable (%s)", exc)
        else:
            logger.info("Semantic cache disabled by configuration")

        self.translator_agent = TranslatorAgent(self.llm)
        self.generator_agent = SQLGenerationAgent(self.llm)
        self.validator_agent = ValidationAgent()
        self.optimizer_agent = OptimizationAgent()
        self.repair_agent = SQLRepairAgent(self.llm)
        self.index_agent = IndexRecommendationAgent()
        self.workload_store = QueryWorkloadStore(
            redis_url=settings.redis_url,
            redis_key=settings.workload_redis_key,
            max_history_size=settings.workload_max_history_size,
        )

    def run(
        self,
        raw_query: str,
        dialect: str = "postgres",
        semantic_lookup_enabled: bool | None = None,
    ) -> dict[str, Any]:
        run_start = perf_counter()
        logger.info("Pipeline started dialect=%s", dialect)
        schema = self.db.fetch_schema()
        effective_semantic_lookup = (
            self.settings.enable_semantic_lookup
            if semantic_lookup_enabled is None
            else semantic_lookup_enabled
        )

        if self.exact_cache is not None:
            exact_hit = self.exact_cache.get(dialect=dialect, query_text=raw_query)
            if exact_hit is not None:
                logger.info("Exact cache hit")
                cached_result = dict(exact_hit)
                cached_result["cache"] = {
                    "hit": True,
                    "type": "exact",
                    "score": 1.0,
                    "normalized_query": raw_query,
                }
                return cached_result

        stage_start = perf_counter()
        translation = self.translator_agent.run(raw_query)
        logger.info("Translator completed duration_ms=%.1f", (perf_counter() - stage_start) * 1000)
        normalized_query = str(translation.get("normalized_english", raw_query)).strip() or raw_query
        nearest_similarity_score: float | None = None
        nearest_cached_query: str | None = None
        semantic_model_ready: bool | None = None

        if self.cache is not None and effective_semantic_lookup:
            semantic_model_ready = self.cache.wait_until_model_ready(timeout_seconds=30.0)
            if semantic_model_ready:
                nearest = self.cache.nearest_similarity(normalized_query)
                if nearest is not None:
                    nearest_similarity_score = float(nearest.get("score", 0.0))
                    nearest_cached_query = str(nearest.get("normalized_query", "") or "") or None
            else:
                logger.info("Semantic lookup requested but embedding model is not ready")

        if self.cache is not None and effective_semantic_lookup and semantic_model_ready:
            cache_hit = self.cache.lookup(normalized_query)
            if cache_hit is not None:
                logger.info("Semantic cache hit score=%.4f", cache_hit["score"])
                cached_result = dict(cache_hit["result"])
                cached_result["cache"] = {
                    "hit": True,
                    "type": "semantic",
                    "score": cache_hit["score"],
                    "normalized_query": cache_hit.get("normalized_query", normalized_query),
                    "ner_match": cache_hit.get("ner_match", False),
                    "named_entities": cache_hit.get("named_entities", []),
                    "nearest_similarity": nearest_similarity_score,
                    "nearest_cached_query": nearest_cached_query,
                    "semantic_model_ready": semantic_model_ready,
                }
                return cached_result
        elif self.cache is not None:
            logger.info("Semantic cache lookup disabled by configuration")

        stage_start = perf_counter()
        generated_sql = self.generator_agent.run(
            normalized_query=normalized_query,
            schema=schema,
            dialect=dialect,
        )
        logger.info("SQL generation completed duration_ms=%.1f", (perf_counter() - stage_start) * 1000)

        stage_start = perf_counter()
        validation = self.validator_agent.run(
            sql=generated_sql,
            dialect=dialect,
            schema=schema,
        )
        logger.info("Validation completed valid=%s duration_ms=%.1f", validation["is_valid"], (perf_counter() - stage_start) * 1000)

        final_sql = generated_sql
        if not validation["is_valid"]:
            logger.warning("Validation failed, attempting repair")
            repaired_sql = self.repair_agent.run(
                sql=generated_sql,
                dialect=dialect,
                schema=schema,
                errors=validation["errors"],
            )
            validation = self.validator_agent.run(
                sql=repaired_sql,
                dialect=dialect,
                schema=schema,
            )
            final_sql = repaired_sql

        if not validation["is_valid"]:
            raise RuntimeError(f"SQL validation failed: {validation['errors']}")

        optimized = self.optimizer_agent.run(
            sql=final_sql,
            dialect=dialect,
            schema=schema,
        )
        optimized_sql = optimized["optimized_sql"]

        def _execute_pipeline_sqls(base_sql: str, opt_sql: str) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
            explain_before_local = self.db.explain_analyze(base_sql)
            explain_after_local = self.db.explain_analyze(opt_sql)
            query_result_local = self.db.execute_query(opt_sql)
            return explain_before_local, explain_after_local, query_result_local

        try:
            explain_before, explain_after, query_result = _execute_pipeline_sqls(
                base_sql=final_sql,
                opt_sql=optimized_sql,
            )
        except Exception as db_exc:
            logger.warning("DB execution failed; attempting SQL repair from database error: %s", db_exc)

            repaired_sql = self.repair_agent.run(
                sql=optimized_sql,
                dialect=dialect,
                schema=schema,
                errors=[f"Database error: {db_exc}"],
            )
            repaired_validation = self.validator_agent.run(
                sql=repaired_sql,
                dialect=dialect,
                schema=schema,
            )
            if not repaired_validation["is_valid"]:
                raise RuntimeError(
                    f"SQL validation failed after DB-error repair: {repaired_validation['errors']}"
                ) from db_exc

            final_sql = repaired_sql
            optimized = self.optimizer_agent.run(
                sql=final_sql,
                dialect=dialect,
                schema=schema,
            )
            optimized_sql = optimized["optimized_sql"]

            explain_before, explain_after, query_result = _execute_pipeline_sqls(
                base_sql=final_sql,
                opt_sql=optimized_sql,
            )

        self.workload_store.append(optimized_sql)
        workload_queries = self.workload_store.all()
        index_hints = self.index_agent.run(
            workload_sqls=workload_queries,
            dialect=dialect,
            top_k=self.settings.index_reco_top_k,
            recent_window_size=self.settings.index_reco_recent_window_size,
        )
        stale_index_hints = self.index_agent.stale_index_candidates(
            workload_sqls=workload_queries,
            dialect=dialect,
            recent_window_size=self.settings.index_reco_recent_window_size,
            min_recent_frequency=self.settings.index_reco_min_recent_frequency,
            min_total_frequency=self.settings.index_reco_min_frequency,
        )

        result = {
            "input_query": raw_query,
            "translation": translation,
            "schema_tables": list(schema.keys()),
            "generated_sql": final_sql,
            "optimized_sql": optimized_sql,
            "optimizer_notes": optimized["notes"],
            "performance": {
                "before": explain_before,
                "after": explain_after,
            },
            "index_recommendations": index_hints,
            "index_maintenance_recommendations": stale_index_hints,
            "workload_stats": {
                "total_queries_seen": len(workload_queries),
                "index_reco_top_k": self.settings.index_reco_top_k,
                "index_reco_min_frequency": self.settings.index_reco_min_frequency,
                "index_reco_recent_window_size": self.settings.index_reco_recent_window_size,
                "index_reco_min_recent_frequency": self.settings.index_reco_min_recent_frequency,
            },
            "result": query_result,
            "cache": {
                "hit": False,
                "type": "miss",
                "score": 0.0,
                "normalized_query": normalized_query,
                "semantic_lookup_enabled": effective_semantic_lookup,
                "nearest_similarity": nearest_similarity_score,
                "nearest_cached_query": nearest_cached_query,
                "semantic_model_ready": semantic_model_ready,
            },
        }

        result = make_json_safe(result)

        if self.exact_cache is not None:
            self.exact_cache.put(dialect=dialect, query_text=raw_query, result=result)

        if self.cache is not None:
            if effective_semantic_lookup:
                self.cache.put(normalized_query=normalized_query, result=result, blocking=True)
            else:
                self.cache.enqueue_put(normalized_query=normalized_query, result=result)
        logger.info("Pipeline completed total_duration_ms=%.1f", (perf_counter() - run_start) * 1000)
        return result
