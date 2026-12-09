"""What does the *named* prepared statement plan?

The application talks to PostgreSQL through asyncpg, which prepares
every statement.  After five executions PostgreSQL may switch the
prepared statement to a **generic** plan, and the measurements show
that the execution time then changes by more than an order of
magnitude.  This probe uses ``PREPARE``/``EXECUTE`` directly, so that
the plan of the *named* prepared statement can be read with
``EXPLAIN (ANALYZE) EXECUTE``.

Usage:
    BENCH_DATABASE_URL=postgresql://... \
        python probe_prepared.py --rows 10000 --executions 12
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time

sys.path.insert(0, "/home/user/socopilot/backend")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import asyncpg


def _literal(value) -> str:
    """The SQL literal of a value."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=10_000)
    parser.add_argument("--executions", type=int, default=12)
    args = parser.parse_args()

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from benchmark import _reset, seed

    url = os.environ["BENCH_DATABASE_URL"].replace("+asyncpg", "")
    connection = await asyncpg.connect(url)
    await _reset(url)

    async_engine = create_async_engine(
        os.environ["BENCH_DATABASE_URL"].replace("postgresql://", "postgresql+asyncpg://")
    )
    SessionLocal = async_sessionmaker(async_engine, expire_on_commit=False)
    async with SessionLocal() as session:
        info = await seed(session, total=args.rows, scenario="skewed")
    await async_engine.dispose()

    await connection.execute("ANALYZE alert_embeddings")
    await connection.execute("ANALYZE normalized_alerts")

    tenant = info["tenant_ids"][0]
    profile = info["profile"]
    dimensions = info["dim"]
    vector = "[" + ",".join(repr(float(v)) for v in info["query_vector"]) + "]"
    zero = "[" + ",".join(["0"] * dimensions) + "]"

    statement = """
    SELECT anon_1.alert_id, anon_1.title, $1::FLOAT - anon_1.distance AS score
    FROM (SELECT alert_embeddings.alert_id AS alert_id, normalized_alerts.title AS title,
          CASE WHEN $2::BOOLEAN THEN $3::FLOAT
               WHEN (alert_embeddings.embedding_v = CAST($4::VARCHAR AS VECTOR)) THEN $5::FLOAT
               ELSE coalesce(alert_embeddings.embedding_v <=> CAST($6::VARCHAR AS VECTOR), $7::FLOAT) END AS distance
          FROM alert_embeddings JOIN normalized_alerts
            ON normalized_alerts.id = alert_embeddings.alert_id
           AND normalized_alerts.tenant_id = alert_embeddings.tenant_id
          WHERE alert_embeddings.tenant_id = $8::UUID AND alert_embeddings.model_name = $9::VARCHAR
            AND alert_embeddings.embedding_v IS NOT NULL
            AND vector_dims(alert_embeddings.embedding_v) = $10::INTEGER
          LIMIT ALL OFFSET $11::INTEGER) AS anon_1
    ORDER BY anon_1.distance, anon_1.alert_id LIMIT $12::INTEGER"""

    arguments = (
        1.0, False, 1.0, zero, 1.0, vector, 1.0,
        tenant, profile, dimensions, 0, 50,
    )
    casts = (
        "float", "bool", "float", "varchar", "float", "varchar",
        "float", "uuid", "varchar", "int", "int", "int",
    )
    execute = "EXECUTE stage_b(" + ", ".join(
        f"{_literal(value)}::{cast}" for value, cast in zip(arguments, casts)
    ) + ")"

    await connection.execute(f"PREPARE stage_b AS {statement}")

    def walk(node, depth=0):
        print("  " * depth
              + f"{node['Node Type']} rows={node.get('Actual Rows')} "
                f"loops={node.get('Actual Loops')} "
                f"time={node.get('Actual Total Time')} "
                f"blocks={node.get('Shared Hit Blocks')}")
        for child in node.get("Plans", []):
            walk(child, depth + 1)

    print("--- EXECUTE of the prepared statement ---")
    for index in range(args.executions):
        started = time.perf_counter()
        await connection.fetch(execute)
        print(f"execution {index:>2}: {(time.perf_counter() - started) * 1000:9.2f} ms")

    plan_counts = await connection.fetch(
        "SELECT name, generic_plans, custom_plans FROM pg_prepared_statements"
    )
    print(f"\npg_prepared_statements: {[dict(row) for row in plan_counts]}")

    print("\n--- EXPLAIN (ANALYZE) EXECUTE of the prepared statement ---")
    rows = await connection.fetch(f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {execute}")
    result = json.loads(rows[0]["QUERY PLAN"])[0]
    print(f"execution {result['Execution Time']} ms")
    walk(result["Plan"])

    await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
