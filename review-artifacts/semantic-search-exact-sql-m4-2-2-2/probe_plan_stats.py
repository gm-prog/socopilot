#!/usr/bin/env python3
"""The plan of the exact ranking, before and after ``ANALYZE``.

The benchmark hit a pathological plan at the 120 000-row scale: the
exact ranking ran for more than twelve minutes, while the very same
statement, run with fresh statistics, takes 1.3 seconds.  The query had
been planned **before** autovacuum had refreshed the statistics of the
freshly seeded table.

This probe reproduces it: it seeds a table, asks for the plan of the
exact ranking *immediately* (the statistics are still the ones of the
empty table), then runs ``ANALYZE`` and asks again.

Usage:
    BENCH_DATABASE_URL=postgresql+asyncpg://... \
    BENCH_DATABASE_URL_SYNC=postgresql+psycopg2://... \
        python probe_plan_stats.py --rows 120000
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import sys
import time

sys.path.insert(0, "/home/user/socopilot/backend")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import psycopg2
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

STATEMENT = """
SELECT anon_1.alert_id, anon_1.title, %s::FLOAT - anon_1.distance AS score
FROM (SELECT alert_embeddings.alert_id AS alert_id, normalized_alerts.title AS title,
      CASE WHEN %s::BOOLEAN THEN %s::FLOAT
           WHEN (alert_embeddings.embedding_v = CAST(%s::VARCHAR AS VECTOR)) THEN %s::FLOAT
           ELSE coalesce(alert_embeddings.embedding_v <=> CAST(%s::VARCHAR AS VECTOR), %s::FLOAT) END AS distance
      FROM alert_embeddings JOIN normalized_alerts
        ON normalized_alerts.id = alert_embeddings.alert_id
       AND normalized_alerts.tenant_id = alert_embeddings.tenant_id
      WHERE alert_embeddings.tenant_id = %s::UUID AND alert_embeddings.model_name = %s::VARCHAR
        AND alert_embeddings.embedding_v IS NOT NULL
        AND vector_dims(alert_embeddings.embedding_v) = %s::INTEGER
      LIMIT ALL OFFSET %s::INTEGER) AS anon_1
ORDER BY anon_1.distance, anon_1.alert_id LIMIT %s::INTEGER"""


def _params(rng, tenant, profile, dimensions):
    vector = "[" + ",".join(repr(rng.gauss(0, 1)) for _ in range(dimensions)) + "]"
    zero = "[" + ",".join(["0"] * dimensions) + "]"
    return (
        1.0,
        False,
        1.0,
        zero,
        1.0,
        vector,
        1.0,
        tenant,
        profile,
        dimensions,
        0,
        10,
    )


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=120_000)
    parser.add_argument("--timeout", default="120s")
    args = parser.parse_args()

    from benchmark import _reset, seed

    url = os.environ["BENCH_DATABASE_URL"]
    sync_url = os.environ["BENCH_DATABASE_URL_SYNC"]
    engine = create_async_engine(url)
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

    await _reset(url)
    async with SessionLocal() as session:
        info = await seed(session, total=args.rows, scenario="skewed")

    tenant = str(info["tenant_ids"][0])
    profile = info["profile"]
    dimensions = info["dim"]
    print(f"seeded {args.rows} rows, tenant rows {info['counts'][0]}, dim {dimensions}")

    sync = create_engine(sync_url)
    with sync.connect() as conn:
        cur = conn.connection.cursor()

        def plan_only(label):
            cur.execute("SELECT reltuples::bigint FROM pg_class WHERE relname='alert_embeddings'")
            reltuples = cur.fetchone()[0]
            cur.execute(
                "EXPLAIN (FORMAT JSON, COSTS) " + STATEMENT,
                _params(random.Random(7), tenant, profile, dimensions),
            )
            plan = cur.fetchone()[0][0]["Plan"]
            print(f"\n--- {label} (reltuples {reltuples}) ---")

            def walk(node, depth=0):
                print("  " * depth
                      + f"{node['Node Type']} rows={node.get('Plan Rows')} "
                        f"cost={node.get('Total Cost')}")
                for child in node.get("Plans", []):
                    walk(child, depth + 1)
            walk(plan)

        def timed(label):
            cur.execute("SELECT reltuples::bigint FROM pg_class WHERE relname='alert_embeddings'")
            reltuples = cur.fetchone()[0]
            cur.execute(f"SET statement_timeout = '{args.timeout}'")
            started = time.perf_counter()
            try:
                cur.execute(
                    "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + STATEMENT,
                    _params(random.Random(7), tenant, profile, dimensions),
                )
                result = cur.fetchone()[0][0]
            except (psycopg2.Error, psycopg2.OperationalError) as exc:
                cur.execute("ROLLBACK")
                print(f"\n{label}: DID NOT FINISH within {args.timeout} "
                      f"({type(exc).__name__}), reltuples {reltuples}")
                return
            print(f"\n{label}: {time.perf_counter() - started:.1f}s, "
                  f"execution {result['Execution Time']} ms, reltuples {reltuples}")

            def walk(node, depth=0):
                print("  " * depth
                      + f"{node['Node Type']} rows={node.get('Actual Rows')} "
                        f"loops={node.get('Actual Loops')} "
                        f"time={node.get('Actual Total Time')}")
                for child in node.get("Plans", []):
                    walk(child, depth + 1)
            walk(result["Plan"])

        plan_only("the plan with the statistics of the empty table")
        timed("WITHOUT ANALYZE")

        cur.execute("ANALYZE alert_embeddings")
        cur.execute("ANALYZE normalized_alerts")
        plan_only("the plan after ANALYZE")
        timed("AFTER ANALYZE")

    sync.dispose()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
