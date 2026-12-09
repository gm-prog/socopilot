"""The ``OFFSET`` fence and the plan of a prepared statement.

The application talks to PostgreSQL through asyncpg, which prepares
every statement.  After five executions PostgreSQL switches the
prepared statement to another plan, and with the current form of the
exact ranking that plan is an order of magnitude slower.

This probe compares the three forms of the inner sub-select in the
mode the application really uses (``plan_cache_mode = auto``, i.e. the
plan the prepared statement caches by itself):

* ``OFFSET $11``  -- the fence as a bound parameter (today's form);
* ``OFFSET 0``    -- the fence as a literal;
* no fence at all.

For each form it prints the duration of every execution of the
prepared statement and the plan PostgreSQL ends up with.

Usage:
    BENCH_DATABASE_URL=postgresql://... \
        python probe_offset_fence.py --rows 10000 --executions 10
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


def _body(offset: str, last: str) -> str:
    """The exact ranking, with the inner fence written as asked."""
    fence = f"LIMIT ALL OFFSET {offset}" if offset else ""
    return f"""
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
          {fence}) AS anon_1
    ORDER BY anon_1.distance, anon_1.alert_id LIMIT {last}::INTEGER"""


def _walk(node, depth: int = 0) -> None:
    print("  " * depth
          + f"{node['Node Type']} rows={node.get('Actual Rows')} "
            f"loops={node.get('Actual Loops')} "
            f"time={node.get('Actual Total Time')}")
    for child in node.get("Plans", []):
        _walk(child, depth + 1)


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=10_000)
    parser.add_argument("--executions", type=int, default=10)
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

    arguments = (
        1.0, False, 1.0, zero, 1.0, vector, 1.0,
        tenant, profile, dimensions, 0, 50,
    )
    casts = ("float", "bool", "float", "varchar", "float", "varchar",
             "float", "uuid", "varchar", "int", "int", "int")

    def literal(value, cast) -> str:
        if isinstance(value, bool):
            return ("true" if value else "false") + f"::{cast}"
        if isinstance(value, float):
            return repr(value) + f"::{cast}"
        if isinstance(value, int):
            return f"{value}::{cast}"
        return "'" + str(value).replace("'", "''") + f"'::{cast}"

    print(f"rows {args.rows}, tenant rows {info['counts'][0]}, dim {dimensions}\n")

    variants = [
        ("OFFSET $11 (a bound parameter)", _body("$11::INTEGER", "$12"), arguments),
        ("OFFSET 0  (a literal)         ", _body("0", "$11"),
         arguments[:10] + arguments[11:]),
        ("no fence at all              ", _body("", "$11"),
         arguments[:10] + arguments[11:]),
    ]

    for index, (label, statement, values) in enumerate(variants):
        name = f"stage_b_{index}"
        await connection.execute(f"PREPARE {name} AS {statement}")
        execute = f"EXECUTE {name}(" + ", ".join(
            literal(value, cast) for value, cast in zip(values, casts)
        ) + ")"

        durations = []
        for index in range(args.executions):
            started = time.perf_counter()
            await connection.fetch(execute)
            durations.append((time.perf_counter() - started) * 1000)

        plans = await connection.fetch(
            "SELECT generic_plans, custom_plans FROM pg_prepared_statements "
            f"WHERE name = '{name}'"
        )
        rows = await connection.fetch(
            f"EXPLAIN (ANALYZE, FORMAT JSON) {execute}"
        )
        result = json.loads(rows[0]["QUERY PLAN"])[0]
        counts = dict(plans[0]) if plans else {}

        print(f"--- {label} ---")
        print("  executions: "
              + "  ".join(f"{value:8.1f}" for value in durations))
        print(f"  plan cache: {counts}")
        print(f"  execution of the cached plan: {result['Execution Time']:.1f} ms")
        _walk(result["Plan"], 1)
        print()

    await connection.close()


if __name__ == "__main__":
    asyncio.run(main())
