from __future__ import annotations

import logging
import re
from time import perf_counter
from typing import Any, cast

import psycopg


logger = logging.getLogger(__name__)


class PostgresClient:
    def __init__(
        self,
        host: str,
        port: int,
        dbname: str,
        user: str,
        password: str,
    ):
        self.conninfo = (
            f"host={host} port={port} dbname={dbname} user={user} password={password}"
        )

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self.conninfo)

    def fetch_schema(self) -> dict[str, dict[str, str]]:
        start = perf_counter()
        query = """
            SELECT c.table_name, c.column_name, c.data_type
            FROM information_schema.columns c
            JOIN information_schema.tables t
              ON c.table_name = t.table_name
            WHERE c.table_schema = 'public'
              AND t.table_type = 'BASE TABLE'
              AND t.table_schema = 'public'
            ORDER BY c.table_name, c.ordinal_position;
        """
        schema: dict[str, dict[str, str]] = {}
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(query)
                for table_name, column_name, data_type in cur.fetchall():
                    schema.setdefault(str(table_name), {})[str(column_name)] = str(data_type)
        logger.info(
            "Schema fetched tables=%s duration_ms=%.1f",
            len(schema),
            (perf_counter() - start) * 1000,
        )
        return schema

    def execute_query(self, sql: str) -> dict[str, Any]:
        start = perf_counter()
        guarded_sql = sql.strip().rstrip(";")

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(cast(Any, guarded_sql))
                rows = cur.fetchall()
                description = cur.description or ()
                columns = [desc.name for desc in description]

        logger.info(
            "Query executed rows=%s cols=%s duration_ms=%.1f",
            len(rows),
            len(columns),
            (perf_counter() - start) * 1000,
        )

        return {"columns": columns, "rows": [list(r) for r in rows]}

    def explain_analyze(self, sql: str) -> dict[str, Any]:
        start = perf_counter()
        explain_sql = f"EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) {sql.strip().rstrip(';')}"
        lines: list[str] = []

        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(cast(Any, explain_sql))
                lines = [str(r[0]) for r in cur.fetchall()]

        execution_ms = self._find_metric(lines, r"Execution Time: ([0-9.]+) ms")
        planning_ms = self._find_metric(lines, r"Planning Time: ([0-9.]+) ms")

        logger.info(
            "Explain analyze completed planning_ms=%s execution_ms=%s duration_ms=%.1f",
            planning_ms,
            execution_ms,
            (perf_counter() - start) * 1000,
        )

        return {
            "plan_lines": lines,
            "execution_time_ms": execution_ms,
            "planning_time_ms": planning_ms,
        }

    @staticmethod
    def _find_metric(lines: list[str], pattern: str) -> float | None:
        for line in lines:
            match = re.search(pattern, line)
            if match:
                return float(match.group(1))
        return None
