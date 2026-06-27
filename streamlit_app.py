from __future__ import annotations

import json
import threading
import time

import pandas as pd
import streamlit as st
from dotenv import load_dotenv

from pipeline.config import Settings
from pipeline.logging_config import configure_logging
from pipeline.orchestrator import MultiAgentNL2SQLSystem

load_dotenv()
configure_logging()

st.set_page_config(page_title="Multilingual NL2SQL", page_icon="DB", layout="wide")
st.title("AI-Assisted Multilingual NL2SQL")
st.caption("Multi-agent pipeline with translation, SQL generation, validation, optimization, cache, and performance analysis")

with st.sidebar:
    st.subheader("Pipeline Settings")
    dialect = st.selectbox("SQL Dialect", ["postgres", "sqlite", "mysql"], index=0)
    semantic_lookup_enabled = st.checkbox(
        "Semantic lookup",
        value=True,
        help="When ON: lookup and cache write wait for embedding generation. When OFF: semantic cache write is queued in background.",
    )
    show_plan = st.checkbox("Show EXPLAIN ANALYZE plan text", value=False)

query_text = st.text_area(
    "Enter raw multilingual query",
    value="Amake sobh baccha der naam dekhao aur woh log kaha kaam kar raha hain woh bhi dikhana",
    height=120,
)

if st.button("Generate and Run SQL", type="primary"):
    try:
        settings = Settings.from_env()
        settings.enable_semantic_lookup = semantic_lookup_enabled
        system = MultiAgentNL2SQLSystem(settings=settings)
        run_outcome: dict[str, object] = {"result": None, "error": None}

        def _run_pipeline() -> None:
            try:
                run_outcome["result"] = system.run(
                    raw_query=query_text,
                    dialect=dialect,
                )
            except Exception as run_exc:
                run_outcome["error"] = run_exc

        worker = threading.Thread(target=_run_pipeline, daemon=True)

        if semantic_lookup_enabled:
            progress = st.progress(0, text="Starting pipeline...")
            status = st.empty()
            worker.start()
            start_time = time.time()
            while worker.is_alive():
                elapsed = time.time() - start_time
                # Blocking semantic embedding generation waits up to ~90s in backend.
                pct = min(95, int((elapsed / 90.0) * 95))
                progress.progress(pct, text="Generating semantic embeddings...")
                status.caption(f"Embedding generation in progress ({elapsed:.1f}s)")
                time.sleep(0.2)
            worker.join()
            progress.progress(100, text="Embedding generation completed")
            status.caption("Embedding generation finished")
        else:
            with st.spinner("Running multi-agent pipeline..."):
                worker.start()
                worker.join()

        if run_outcome["error"] is not None:
            raise run_outcome["error"]  # type: ignore[misc]
        result = run_outcome["result"]
        if not isinstance(result, dict):
            raise RuntimeError("Pipeline returned an invalid result payload")

        cache = result.get("cache", {})
        if cache.get("hit", False):
            st.success(f"Cache hit (similarity={cache.get('score', 0.0):.3f})")
        else:
            st.info("Cache miss: full pipeline executed")

        if semantic_lookup_enabled:
            nearest_similarity = cache.get("nearest_similarity")
            nearest_cached_query = cache.get("nearest_cached_query")
            cache_type = str(cache.get("type", ""))
            semantic_model_ready = cache.get("semantic_model_ready")
            if cache_type == "exact":
                st.caption("Nearest semantic cache similarity skipped because exact cache hit returned immediately.")
            elif isinstance(nearest_similarity, (int, float)):
                st.caption(
                    "Nearest semantic cache similarity "
                    f"(translated query vs nearest cached query): {float(nearest_similarity):.3f}"
                )
                if isinstance(nearest_cached_query, str) and nearest_cached_query.strip():
                    st.caption(f"Nearest cached translated query: {nearest_cached_query}")
            elif semantic_model_ready is False:
                st.caption("Nearest semantic cache similarity unavailable because embedding model is still loading.")
            else:
                st.caption("Nearest semantic cache similarity: unavailable (cache empty or embedding model not ready)")

        st.subheader("Translation")
        st.json(result.get("translation", {}))

        left, right = st.columns(2)
        with left:
            st.subheader("Generated SQL")
            st.code(result.get("generated_sql", ""), language="sql")
        with right:
            st.subheader("Optimized SQL")
            st.code(result.get("optimized_sql", ""), language="sql")

        st.subheader("Performance")
        perf = result.get("performance", {})
        before = perf.get("before", {})
        after = perf.get("after", {})
        metrics = pd.DataFrame(
            [
                {
                    "version": "before_opt",
                    "planning_ms": before.get("planning_time_ms"),
                    "execution_ms": before.get("execution_time_ms"),
                },
                {
                    "version": "after_opt",
                    "planning_ms": after.get("planning_time_ms"),
                    "execution_ms": after.get("execution_time_ms"),
                },
            ]
        )
        st.dataframe(metrics, use_container_width=True)

        if show_plan:
            st.text("Before Optimization Plan")
            st.code("\n".join(before.get("plan_lines", [])))
            st.text("After Optimization Plan")
            st.code("\n".join(after.get("plan_lines", [])))

        st.subheader("Index Recommendations")
        workload_stats = result.get("workload_stats", {})
        total_seen = workload_stats.get("total_queries_seen", 0)
        top_k = workload_stats.get("index_reco_top_k", 12)
        recent_window = workload_stats.get("index_reco_recent_window_size", 200)
        st.caption(
            "Workload-based recommendations from "
            f"{total_seen} cached queries "
            f"(top-k: {top_k}, recent window: last {recent_window})"
        )
        recs = result.get("index_recommendations", [])
        if recs:
            for rec in recs:
                st.code(rec, language="sql")
        else:
            st.write("No index recommendations for this query pattern.")

        stale_recs = result.get("index_maintenance_recommendations", [])
        if stale_recs:
            st.subheader("Index Maintenance Suggestions")
            st.caption("Indexes with low recent usage can be reviewed and dropped.")
            for rec in stale_recs:
                st.code(rec, language="sql")

        st.subheader("Query Result")
        data = result.get("result", {})
        columns = data.get("columns", [])
        rows = data.get("rows", [])
        if columns:
            df = pd.DataFrame(rows, columns=columns)
            st.dataframe(df, use_container_width=True)
        else:
            st.write("No rows returned.")

        with st.expander("Raw JSON Output"):
            st.code(json.dumps(result, ensure_ascii=False, indent=2), language="json")

    except Exception as exc:
        st.error(f"Pipeline error: {exc}")
