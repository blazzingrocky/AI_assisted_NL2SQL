from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlglot import exp, parse_one
from sqlglot.optimizer import optimize

from .llm import LLMRouter, extract_json, extract_sql


class TranslatorAgent:
    def __init__(self, llm: LLMRouter):
        self.llm = llm

    def run(self, raw_query: str) -> dict[str, Any]:
        system_prompt = (
            "You are a multilingual translation and intent normalizer for NL2SQL. "
            "Return strict JSON only."
        )
        user_prompt = (
            "Input may be English, Hindi, Bengali, or mixed. Translate to concise English while preserving domain terms. "
            "Return JSON with keys: detected_language, normalized_english, confidence.\n\n"
            f"Query:\n{raw_query}"
        )
        output = self.llm.chat(system_prompt=system_prompt, user_prompt=user_prompt, max_tokens=250)
        payload = extract_json(output)
        if not payload:
            return {
                "detected_language": "unknown",
                "normalized_english": raw_query,
                "confidence": 0.4,
            }
        return payload


class SQLGenerationAgent:
    def __init__(self, llm: LLMRouter):
        self.llm = llm

    def run(self, normalized_query: str, schema: dict[str, dict[str, str]], dialect: str) -> str:
        schema_text = json.dumps(schema, ensure_ascii=False, indent=2)
        system_prompt = (
            "You are a schema-aware SQL generation agent. Return exactly one SQL SELECT query only. "
            "No markdown, no explanation."
        )
        user_prompt = (
            f"Target dialect: {dialect}\n"
            "Use only schema tables and columns.\n"
            "If query asks for top-N, use ORDER BY and LIMIT.\n"
            "If filters are implied, include WHERE.\n\n"
            f"Schema:\n{schema_text}\n\n"
            f"User request:\n{normalized_query}\n"
        )
        response = self.llm.chat(system_prompt=system_prompt, user_prompt=user_prompt, max_tokens=500)
        sql = extract_sql(response)
        if not sql:
            raise RuntimeError("SQL generation failed")
        return sql


class ValidationAgent:
    def run(self, sql: str, dialect: str, schema: dict[str, dict[str, str]]) -> dict[str, Any]:
        errors: list[str] = []

        try:
            parsed = parse_one(sql, read=dialect)
        except Exception as exc:
            return {
                "is_valid": False,
                "normalized_sql": "",
                "errors": [f"SQL parse error: {exc}"],
            }

        if parsed.key.upper() not in {"SELECT", "WITH"}:
            errors.append("Only SELECT/WITH queries are allowed")

        referenced_tables = {t.name for t in parsed.find_all(exp.Table) if t.name}
        if schema:
            unknown_tables = sorted(t for t in referenced_tables if t not in schema)
            if unknown_tables:
                errors.append(f"Unknown tables in query: {', '.join(unknown_tables)}")

        return {
            "is_valid": len(errors) == 0,
            "normalized_sql": parsed.sql(dialect=dialect, pretty=True),
            "errors": errors,
        }


class OptimizationAgent:
    def run(self, sql: str, dialect: str, schema: dict[str, dict[str, str]]) -> dict[str, Any]:
        parsed = parse_one(sql, read=dialect)
        optimized = parsed
        notes: list[str] = []

        try:
            if schema:
                optimized = optimize(parsed, schema=schema)
                notes.append("Applied SQLGlot optimize with schema context")
            else:
                notes.append("Schema not provided; skipped schema-aware optimize")
        except Exception as exc:
            notes.append(f"Optimizer fallback: {exc}")

        return {
            "optimized_sql": optimized.sql(dialect=dialect, pretty=True),
            "notes": notes,
        }


class SQLRepairAgent:
    def __init__(self, llm: LLMRouter):
        self.llm = llm

    def run(self, sql: str, dialect: str, schema: dict[str, dict[str, str]], errors: list[str]) -> str:
        system_prompt = "You fix SQL syntax/schema issues. Return SQL only."
        user_prompt = (
            f"Dialect: {dialect}\n"
            f"Schema: {json.dumps(schema, ensure_ascii=False)}\n"
            f"Validation errors: {errors}\n"
            f"SQL to fix:\n{sql}"
        )
        response = self.llm.chat(system_prompt=system_prompt, user_prompt=user_prompt, max_tokens=450)
        repaired = extract_sql(response)
        if not repaired:
            raise RuntimeError("SQL repair agent failed")
        return repaired


class IndexRecommendationAgent:
    @dataclass(frozen=True)
    class Candidate:
        table: str
        columns: tuple[str, ...]
        kind: str

    @staticmethod
    def _is_literal(node: exp.Expression | None) -> bool:
        if node is None:
            return False
        return isinstance(node, exp.Literal)

    @staticmethod
    def _append_unique(items: list[str], value: str) -> None:
        if value not in items:
            items.append(value)

    def _extract_query_usage(self, parsed: exp.Expression) -> dict[str, dict[str, list[str]]]:
        usage: dict[str, dict[str, list[str]]] = {}

        def ensure(table: str) -> dict[str, list[str]]:
            if table not in usage:
                usage[table] = {
                    "eq": [],
                    "range": [],
                    "join": [],
                    "order": [],
                    "group": [],
                }
            return usage[table]

        for condition in parsed.find_all(exp.EQ):
            left = condition.left
            right = condition.right
            if isinstance(left, exp.Column) and isinstance(right, exp.Column):
                if left.table and left.name:
                    self._append_unique(ensure(left.table)["join"], left.name)
                if right.table and right.name:
                    self._append_unique(ensure(right.table)["join"], right.name)
                continue
            if isinstance(left, exp.Column) and left.table and left.name and self._is_literal(right):
                self._append_unique(ensure(left.table)["eq"], left.name)
            if isinstance(right, exp.Column) and right.table and right.name and self._is_literal(left):
                self._append_unique(ensure(right.table)["eq"], right.name)

        for cond_type in (exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Between):
            for condition in parsed.find_all(cond_type):
                col = condition.this if hasattr(condition, "this") else None
                if isinstance(col, exp.Column) and col.table and col.name:
                    self._append_unique(ensure(col.table)["range"], col.name)

        for condition in parsed.find_all(exp.In):
            col = condition.this
            if isinstance(col, exp.Column) and col.table and col.name:
                self._append_unique(ensure(col.table)["eq"], col.name)

        for order in parsed.find_all(exp.Ordered):
            this = order.this
            if isinstance(this, exp.Column) and this.table and this.name:
                self._append_unique(ensure(this.table)["order"], this.name)

        for group in parsed.find_all(exp.Group):
            for item in group.expressions:
                if isinstance(item, exp.Column) and item.table and item.name:
                    self._append_unique(ensure(item.table)["group"], item.name)

        return usage

    def _build_candidates_for_table(self, table: str, data: dict[str, list[str]]) -> set["IndexRecommendationAgent.Candidate"]:
        eq_cols = data["eq"]
        join_cols = data["join"]
        range_cols = data["range"]
        order_cols = data["order"]
        group_cols = data["group"]

        candidates: set[IndexRecommendationAgent.Candidate] = set()

        def add(columns: list[str], kind: str) -> None:
            normalized = tuple(col for col in columns if col)
            if not normalized:
                return
            # Skip trivial PK-only index suggestions.
            if len(normalized) == 1 and normalized[0] == "id":
                return
            candidates.add(self.Candidate(table=table, columns=normalized, kind=kind))

        if len(eq_cols) >= 2:
            add(eq_cols[:3], "eq_composite")

        for col in range_cols:
            prefix = eq_cols[:2] if eq_cols else []
            add(prefix + [col], "eq_range")

        for col in order_cols:
            prefix = eq_cols[:2] if eq_cols else []
            add(prefix + [col], "eq_order")

        for col in group_cols:
            prefix = eq_cols[:2] if eq_cols else []
            add(prefix + [col], "eq_group")

        for col in join_cols:
            add([col], "join_single")

        for col in range_cols:
            add([col], "range_single")

        for col in order_cols:
            add([col], "order_single")

        return candidates

    @staticmethod
    def _candidate_to_sql(candidate: "IndexRecommendationAgent.Candidate") -> str:
        cols = ", ".join(candidate.columns)
        suffix = "_".join(candidate.columns)
        idx_name = f"idx_{candidate.table}_{suffix}"[:60]
        return f"CREATE INDEX IF NOT EXISTS {idx_name} ON {candidate.table} ({cols});"

    @staticmethod
    def _is_prefix(shorter: tuple[str, ...], longer: tuple[str, ...]) -> bool:
        return len(shorter) < len(longer) and longer[: len(shorter)] == shorter

    def stale_index_candidates(
        self,
        workload_sqls: list[str],
        dialect: str,
        recent_window_size: int = 200,
        min_recent_frequency: int = 1,
        min_total_frequency: int = 3,
    ) -> list[str]:
        total_counter: Counter[IndexRecommendationAgent.Candidate] = Counter()
        recent_counter: Counter[IndexRecommendationAgent.Candidate] = Counter()
        recent_slice = workload_sqls[-max(1, recent_window_size) :]

        for sql in workload_sqls:
            try:
                parsed = parse_one(sql, read=dialect)
                usage = self._extract_query_usage(parsed)
            except Exception:
                continue
            per_query: set[IndexRecommendationAgent.Candidate] = set()
            for table, data in usage.items():
                per_query.update(self._build_candidates_for_table(table=table, data=data))
            for cand in per_query:
                total_counter[cand] += 1

        for sql in recent_slice:
            try:
                parsed = parse_one(sql, read=dialect)
                usage = self._extract_query_usage(parsed)
            except Exception:
                continue
            per_query: set[IndexRecommendationAgent.Candidate] = set()
            for table, data in usage.items():
                per_query.update(self._build_candidates_for_table(table=table, data=data))
            for cand in per_query:
                recent_counter[cand] += 1

        stale = [
            cand
            for cand, total_count in total_counter.items()
            if total_count >= max(1, min_total_frequency)
            and recent_counter.get(cand, 0) < max(1, min_recent_frequency)
        ]
        stale.sort(key=lambda c: (c.table, c.columns))

        statements: list[str] = []
        for cand in stale:
            suffix = "_".join(cand.columns)
            idx_name = f"idx_{cand.table}_{suffix}"[:60]
            statements.append(f"DROP INDEX IF EXISTS {idx_name};")
        return statements

    def run(
        self,
        workload_sqls: list[str],
        dialect: str,
        top_k: int = 12,
        recent_window_size: int = 200,
    ) -> list[str]:
        total_counter: Counter[IndexRecommendationAgent.Candidate] = Counter()
        recent_counter: Counter[IndexRecommendationAgent.Candidate] = Counter()
        recent_slice = workload_sqls[-max(1, recent_window_size) :]
        top_k = max(1, top_k)
        kind_bonus = {
            "eq_range": 2.0,
            "eq_order": 1.8,
            "eq_group": 1.6,
            "eq_composite": 1.5,
            "join_single": 1.2,
            "range_single": 1.0,
            "order_single": 0.8,
        }

        for sql in workload_sqls:
            try:
                parsed = parse_one(sql, read=dialect)
                usage = self._extract_query_usage(parsed)
            except Exception:
                continue
            per_query: set[IndexRecommendationAgent.Candidate] = set()
            for table, data in usage.items():
                per_query.update(self._build_candidates_for_table(table=table, data=data))
            for candidate in per_query:
                total_counter[candidate] += 1

        for sql in recent_slice:
            try:
                parsed = parse_one(sql, read=dialect)
                usage = self._extract_query_usage(parsed)
            except Exception:
                continue
            per_query: set[IndexRecommendationAgent.Candidate] = set()
            for table, data in usage.items():
                per_query.update(self._build_candidates_for_table(table=table, data=data))
            for candidate in per_query:
                recent_counter[candidate] += 1

        scored: list[tuple[IndexRecommendationAgent.Candidate, float, int, int]] = []
        for candidate, total_count in total_counter.items():
            recent_count = recent_counter.get(candidate, 0)
            score = recent_count * 3.0 + total_count * 1.0 + kind_bonus.get(candidate.kind, 0.0)
            scored.append((candidate, score, recent_count, total_count))

        scored.sort(key=lambda item: (-item[1], -item[2], -item[3], item[0].table, item[0].columns))

        # Keep stronger composite indexes while avoiding noisy prefix duplicates.
        pruned: list[tuple[IndexRecommendationAgent.Candidate, float, int, int]] = []
        for item in scored:
            candidate, score, _, _ = item
            redundant = False
            for kept_candidate, kept_score, _, _ in pruned:
                if kept_candidate.table != candidate.table:
                    continue
                if self._is_prefix(candidate.columns, kept_candidate.columns) and kept_score >= (score * 0.75):
                    redundant = True
                    break
            if not redundant:
                pruned.append(item)

        # Prevent over-indexing a table from a small workload.
        per_table_counts: dict[str, int] = {}
        selected: list[IndexRecommendationAgent.Candidate] = []
        for candidate, _, _, _ in pruned:
            table_count = per_table_counts.get(candidate.table, 0)
            if table_count >= 5:
                continue
            selected.append(candidate)
            per_table_counts[candidate.table] = table_count + 1
            if len(selected) >= top_k:
                break

        return [self._candidate_to_sql(candidate) for candidate in selected]
