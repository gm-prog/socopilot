"""Custom plan or generic plan? What does the driver actually send?

The application talks to PostgreSQL through asyncpg, which prepares
every statement and re-uses the prepared statement.  PostgreSQL then
plans such a statement **generically** after a few executions, and the
generic plan can be a different -- and much worse -- plan than the
custom one the driver would get with literal parameters.

This probe runs the exact ranking statement over asyncpg, prints the
duration of every execution, and then shows the plan PostgreSQL has
chosen for the prepared statement (``EXPLAIN (GENERIC_PLAN)``,
PostgreSQL 16).

Usage:
    BENCH_DATABASE_URL=postgresql://... \
    BENCH_DATABASE_URL_SYNC=postgresql+psycopg2://... \
        python probe_generic_plan.py --rows 10000 --executions 14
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


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=10_000)
    parser.add_argument("--executions", type=int, default=14)
    args = parser.parse_args()

    from benchmark import _reset, seed

    url = os.environ["BENCH_DATABASE_URL"].replace("+asyncpg", "")

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    engine = await asyncpg.connect(url)
    await _reset(url)
    async_engine = create_async_engine(
        os.environ["BENCH_DATABASE_URL"].replace("postgresql://", "postgresql+asyncpg://")
    )
    SessionLocal = async_sessionmaker(async_engine, expire_on_commit=False)
    async with SessionLocal() as session:
        info = await seed(session, total=args.rows, scenario="skewed")
    await async_engine.dispose()
    # Fresh statistics: the same state the production table is in.
    await engine.execute("ANALYZE alert_embeddings")
    await engine.execute("ANALYZE normalized_alerts")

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

    args_tuple = (
        1.0, False, 1.0, zero, 1.0, vector, 1.0,
        tenant, profile, dimensions, 0, 50,
    )

    print(f"rows {args.rows}, tenant rows {info['counts'][0]}, dim {dimensions}")
    print()
    for index in range(args.executions):
        started = time.perf_counter()
        await engine.fetch(statement, *args_tuple)
        print(f"execution {index:>2}: {(time.perf_counter() - started) * 1000:9.2f} ms")

    print("\n--- the plan PostgreSQL holds for the prepared statement ---")
    plan = await engine.fetch(f"EXPLAIN (GENERIC_PLAN, FORMAT JSON) {statement}", *args_tuple)
    node = json.loads(plan[0]["QUERY PLAN"])[0]["Plan"]

    def walk(current, depth=0):
        print("  " * depth
              + f"{current['Node Type']} rows={current.get('Plan Rows')} "
                f"cost={current.get('Total Cost')}")
        for child in current.get("Plans", []):
            walk(child, depth + 1)

    walk(node)

    for mode in ("force_generic_plan", "force_custom_plan"):
        print(f"\n--- the plan with plan_cache_mode = {mode} ---")
        await engine.execute(f"SET plan_cache_mode = {mode}")
        started = time.perf_counter()
        plan = await engine.fetch(
            f"EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) {statement}", *args_tuple
        )
        result = json.loads(plan[0]["QUERY PLAN"])[0]
        print(f"execution {result['Execution Time']} ms, wall {time.perf_counter() - started:.2f} s")

        def walk_measured(current, depth=0):
            print("  " * depth
                  + f"{current['Node Type']} rows={current.get('Actual Rows')} "
                    f"loops={current.get('Actual Loops')} "
                    f"time={current.get('Actual Total Time')} "
                    f"blocks={current.get('Shared Hit Blocks')}")
            for child in current.get("Plans", []):
                walk_measured(child, depth + 1)

        walk_measured(result["Plan"])

    await engine.close()


if __name__ == "__main__":
    asyncio.run(main())
