#!/usr/bin/env python3
"""Stage B benchmark: the legacy (JSONB + Python) path vs the exact SQL path.

What it measures
----------------
All three measurements use the **production code**: the helpers of
``app.api.v1.search`` and the route itself, over a real
``AsyncSession`` on ``postgresql+asyncpg`` against a disposable
PostgreSQL with pgvector.

``route``    the whole request: the readiness aggregate, the decision of
             the rollout, and the retrieval path the route then takes.
             This is what a client waits for.
``legacy``   the legacy path in isolation: the JSONB column of the tenant
             is read into the process, the cosine similarity is computed
             there, and the metadata of every result is fetched with its
             own statement (the N+1).
``exact``    the exact SQL path in isolation: one statement ranks the
             tenant and returns the metadata with the ranking.

For every scale and every scenario it records

* the wall-clock time of the retrieval (p50/p95 over repetitions),
* the number of statements (the round trips) -- the no-N+1 evidence,
* the size of the payload that travelled to the process,
* the peak memory of the process during the retrieval,
* the **parity** of the two paths: the same order and the same scores.

The ``EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON)`` plans of the
statements are stored next to the numbers.

Scenarios
---------
``skewed``     90 % of the rows belong to one tenant (the realistic shape)
``multi``      three profiles and three dimensions share the tenant
``partial``    a fifth of the current-profile rows has no typed vector yet
               (the rollout state: the legacy path has to serve it)
``ties``       many rows with identical vectors, plus zero-norm vectors

Usage
-----
    DATABASE_URL=... alembic upgrade head
    BENCH_DATABASE_URL=postgresql+asyncpg://... \
    BENCH_DATABASE_URL_SYNC=postgresql+psycopg2://... \
        python benchmark.py --out results.json --plans plans/
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import random
import statistics
import sys
import threading
import time
import uuid
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[2] / "backend"
sys.path.insert(0, str(BACKEND))
os.environ.setdefault("SECRET_KEY", "stageb-benchmark-secret-key-0123456789")
os.environ.setdefault("APP_ENV", "test")

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from starlette.responses import Response

#: The profiles of the benchmark.  The identity is the one the embedding
#: service produces: ``provider:model:dimensions:prefix_policy:max_chars``.
PROFILE_A = "ollama:nomic-embed-text:v1.5:768:nomic-task-prefix-v1:8000"
PROFILE_B = "ollama:test-model:384:none:8000"
PROFILE_C = "ollama:test-model:1536:none:8000"

#: The matrix of the benchmark.
#:
#: Each entry is ``(scale, scenarios, limits, repeats)``.  The legacy
#: path reads the whole vector column of the tenant into the process and
#: scores it there, so its cost grows *linearly* with the number of
#: rows: at the 10 000-row scale a single legacy call already needs
#: seconds and half a gigabyte.  The matrix therefore runs the full
#: scenario set on the small and medium scales, and the realistic shape
#: alone on the large ones -- with fewer repetitions, because the legacy
#: path is the expensive one.
#:
#: The limits differ per scale too: the exact path issues a constant
#: number of statements, so the limit only changes the size of the
#: payload -- but the legacy path issues one statement *per result*, so
#: a large limit costs the legacy path 50 round trips.
MATRIX = [
    (1_000, ("skewed", "multi", "partial", "ties"), (5, 10, 50), 7),
    (10_000, ("skewed", "multi", "partial", "ties"), (5, 10, 50), 5),
    (50_000, ("skewed",), (10, 50), 2),
    (120_000, ("skewed",), (10,), 2),
]

#: The scales at which the **legacy** path is measured.  It reads the
#: whole vector column of the tenant into the process and scores it
#: there: at the 10 000-row scale the tenant holds 9 000 rows of 768
#: dimensions and the process grows by 553 MB per call, and the growth
#: is linear in the number of rows.  At the 50 000-row scale the same
#: measurement would need about 2.8 GB -- more than the sandbox has --
#: so the legacy path is *not* measured there.  The omission is
#: recorded in the result (with the reason) instead of being left
#: silent or reported as a failure.
LEGACY_SCALES = (1_000, 10_000)

#: Why the legacy path was not measured at a scale.
LEGACY_SKIPPED_REASON = (
    "the legacy path reads the whole vector column of the tenant into the "
    "process; at this scale that needs about 2.8 GB of resident memory, "
    "more than the sandbox has"
)

#: The number of measured repetitions of the legacy path per scale.
#: The legacy path is the expensive one: it reads the whole vector
#: column of the tenant into the process and scores it there, so a
#: single call at 10 000 rows takes seconds.
LEGACY_REPEATS = {1_000: 7, 10_000: 5}

#: The number of measured repetitions of the *route* (the whole
#: request).  The route of the "partial" scenario runs the legacy path
#: internally, so it is expensive there too.
ROUTE_REPEATS = {1_000: 7, 10_000: 5, 50_000: 2, 120_000: 2}

#: The number of rows whose vector is *close* to the query vector.  They
#: are the ones the two paths have to agree on, and they are what makes
#: the top-K of the benchmark meaningful instead of random.
ANCHOR_ROWS = 200


# ---------------------------------------------------------------------------
# the vectors
# ---------------------------------------------------------------------------


def _unit(rng: random.Random, dim: int) -> list[float]:
    return [rng.gauss(0.0, 1.0) for _ in range(dim)]


def _normalise(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0.0:
        return [0.0] * len(vector)
    return [v / norm for v in vector]


def _anchor_vectors(rng: random.Random, query: list[float], count: int) -> list[list[float]]:
    """Vectors whose cosine similarity to the query spans (0, 1]."""
    dim = len(query)
    anchors = []
    for index in range(count):
        # The similarity of the anchor to the query decreases with the
        # index, so the top-K is well defined and the two paths have to
        # agree on its order.
        target = 1.0 - (index / count) * 0.95
        noise = _normalise(_unit(rng, dim))
        # A vector of the form a*q + b*n has the cosine similarity
        # a/sqrt(a^2+b^2) with q.
        b = math.sqrt(1.0 - target * target)
        vector = [target * q + b * n for q, n in zip(query, noise, strict=True)]
        anchors.append(_normalise(vector))
    return anchors


def _vector_texts(vectors: list[list[float]]) -> list[str]:
    """The pgvector text form of every vector."""
    return ["[" + ",".join(repr(float(v)) for v in vec) + "]" for vec in vectors]


# ---------------------------------------------------------------------------
# seeding
# ---------------------------------------------------------------------------


async def seed(async_session, *, total: int, scenario: str, dim: int = 768):
    """Create the tenants, alerts and embeddings of one scenario.

    The bulk of the rows is generated by PostgreSQL itself (a random
    vector per row), so the seeding does not dominate the runtime of the
    benchmark; only the anchor vectors travel from Python.
    """
    rng = random.Random(20261209 + total + len(scenario))
    query_vector = _normalise(_unit(rng, dim))
    anchors = _anchor_vectors(rng, query_vector, ANCHOR_ROWS)

    tenant_ids = [uuid.uuid4() for _ in range(4)]
    counts = [max(1, int(total * w)) for w in (0.9, 0.1 / 3, 0.1 / 3, 0.1 / 3)]

    # -- the ids and the anchor vectors travel into the database ---------
    async with async_session.begin():
        for tid in tenant_ids:
            await async_session.execute(
                text("INSERT INTO tenants (id, name) VALUES (:id, :name)"),
                {"id": tid, "name": f"bench-{tid.hex[:8]}"},
            )
        await async_session.execute(
            text("CREATE TEMP TABLE _bench_rows (ord int primary key, id uuid)")
        )
        await async_session.execute(
            text("CREATE TEMP TABLE _bench_anchors (ord int primary key, v vector)")
        )
        await async_session.execute(
            text(
                "INSERT INTO _bench_rows (ord, id) "
                "SELECT generate_series(0, :n - 1), gen_random_uuid()"
            ),
            {"n": total},
        )
        await async_session.execute(
            text(
                "INSERT INTO _bench_anchors (ord, v) "
                "SELECT CAST(t.ordn - 1 AS int), CAST(t.value AS vector) "
                "FROM jsonb_array_elements_text(CAST(:payload AS jsonb)) "
                "WITH ORDINALITY AS t(value, ordn)"
            ),
            {"payload": json.dumps(_vector_texts(anchors))},
        )

    # -- the alerts -------------------------------------------------------
    await async_session.execute(
        text(
            """
            INSERT INTO normalized_alerts (
                id, tenant_id, fingerprint, time_bucket, source, title,
                severity, status, detected_at, normalized_payload,
                lifecycle_state, tags
            )
            SELECT r.id,
                   t.tenant_id,
                   'fp-' || substr(md5(r.id::text), 1, 24),
                   'b' || (r.ord % 24),
                   'firewall',
                   'Bench alert ' || r.ord,
                   'medium',
                   'NORMALIZED',
                   now(),
                   '{}'::jsonb,
                   'new',
                   '[]'::jsonb
            FROM _bench_rows r
            JOIN (
                SELECT 0 AS ord, CAST(:t0 AS uuid) AS tenant_id
                UNION ALL SELECT 1, CAST(:t1 AS uuid)
                UNION ALL SELECT 2, CAST(:t2 AS uuid)
                UNION ALL SELECT 3, CAST(:t3 AS uuid)
            ) t ON (
                (r.ord < :c0 AND t.ord = 0)
                OR (r.ord >= :c0 AND r.ord < :c1 AND t.ord = 1)
                OR (r.ord >= :c1 AND r.ord < :c2 AND t.ord = 2)
                OR (r.ord >= :c2 AND t.ord = 3)
            )
            """
        ),
        {
            "t0": tenant_ids[0],
            "t1": tenant_ids[1],
            "t2": tenant_ids[2],
            "t3": tenant_ids[3],
            "c0": counts[0],
            "c1": counts[0] + counts[1],
            "c2": counts[0] + counts[1] + counts[2],
        },
    )

    # -- the profile and the dimension of every row ----------------------
    if scenario == "multi":
        # Three profiles, three dimensions, one tenant.  The query only
        # sees the rows of its own profile; the rows of the other two
        # profiles belong to another vector space and are excluded by
        # both paths.
        model_expr = """
            CASE (a.ord % 3)
                WHEN 0 THEN :pa
                WHEN 1 THEN :pb
                ELSE :pc
            END
        """
        model_params = {"pa": PROFILE_A, "pb": PROFILE_B, "pc": PROFILE_C}
        dim_expr = """
            CASE (r.ord % 3)
                WHEN 0 THEN 768
                WHEN 1 THEN 384
                ELSE 1536
            END
        """
    else:
        model_expr = ":pa"
        model_params = {"pa": PROFILE_A}
        dim_expr = ":dim"

    # -- the vector of every row -----------------------------------------
    random_vector = (
        "CAST(ARRAY(SELECT random() - 0.5 FROM generate_series(1, "
        + dim_expr
        + ")) AS vector)"
    )
    anchor_vector = (
        "(SELECT v FROM _bench_anchors anc WHERE anc.ord = (r.ord / 25) % :na)"
    )
    if scenario == "ties":
        # Every 25th row is an anchor (an identical vector -> an identical
        # distance) and every 100th row is a zero vector.
        vector_expr = f"""
            CASE
                WHEN r.ord % 100 = 99 THEN CAST(:zero AS vector)
                WHEN r.ord % 25 = 24 THEN {anchor_vector}
                ELSE {random_vector}
            END
        """
    elif scenario == "partial":
        # Every fifth row is an anchor, and it has no typed vector yet:
        # the tenant is partially converted, so the route serves it with
        # the complete legacy path.
        vector_expr = f"""
            CASE
                WHEN r.ord % 5 = 4 THEN {anchor_vector}
                ELSE {random_vector}
            END
        """
    elif scenario == "multi":
        # Only the rows of the *query's* profile carry an anchor: the
        # anchor vectors have 768 dimensions, and a row of another
        # profile must carry a vector of that profile's dimension.
        vector_expr = f"""
            CASE
                WHEN r.ord % 25 = 24 AND (r.ord % 3) = 0 THEN {anchor_vector}
                ELSE {random_vector}
            END
        """
    else:
        vector_expr = f"""
            CASE
                WHEN r.ord % 25 = 24 THEN {anchor_vector}
                ELSE {random_vector}
            END
        """

    typed_expr = "a.v"
    if scenario == "partial":
        # A fifth of the rows has no typed vector yet: the tenant is
        # partially converted and the legacy path has to serve it.
        typed_expr = "CASE WHEN a.ord % 5 = 4 THEN NULL ELSE a.v END"

    await async_session.execute(
        text(
            f"""
            INSERT INTO alert_embeddings (
                id, tenant_id, alert_id, model_name, vector, embedding_v
            )
            SELECT gen_random_uuid(),
                   a.tenant_id,
                   a.id,
                   {model_expr},
                   CAST(a.v AS text)::jsonb,
                   {typed_expr}
            FROM (
                SELECT n.id, n.tenant_id, r.ord, {vector_expr} AS v
                FROM normalized_alerts n
                JOIN _bench_rows r ON r.id = n.id
            ) a
            """
        ),
        {
            **model_params,
            "na": ANCHOR_ROWS,
            "dim": dim,
            "zero": _vector_texts([[0.0] * dim])[0],
        },
    )
    await async_session.commit()

    # The helper tables live in the session's connection; they are
    # dropped so that the next scenario can create them again.
    await async_session.execute(text("DROP TABLE IF EXISTS _bench_rows"))
    await async_session.execute(text("DROP TABLE IF EXISTS _bench_anchors"))
    await async_session.commit()

    return {
        "tenant_ids": tenant_ids,
        "counts": counts,
        "query_vector": query_vector,
        "profile": PROFILE_A,
        "dim": dim,
    }


# ---------------------------------------------------------------------------
# measurement
# ---------------------------------------------------------------------------


class RssSampler:
    """Samples the resident memory of the process during a block of code.

    ``tracemalloc`` would measure the *Python* heap, but the legacy path
    holds its vectors in Python objects, the exact path does not -- so
    the interesting number is what the operating system sees.  The
    sampler reads ``/proc/self/statm`` in a background thread and keeps
    the maximum.

    The value it reports is the **growth** over the baseline taken
    before the block, which is what "the memory the retrieval needed"
    means: the peak of the whole process would carry the history of
    everything that ran before it.
    """

    def __init__(self, interval: float = 0.005):
        self.interval = interval
        self.baseline = 0
        self.peak = 0
        self._stop = None
        self._thread = None

    @staticmethod
    def _rss() -> int:
        with open("/proc/self/statm", "r", encoding="ascii") as handle:
            pages = int(handle.read().split()[1])
        return pages * os.sysconf("SC_PAGE_SIZE")

    def _run(self) -> None:
        while not self._stop.is_set():
            self.peak = max(self.peak, self._rss())
            self._stop.wait(self.interval)

    def __enter__(self):
        self.baseline = self._rss()
        self.peak = self.baseline
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=2.0)
        self.peak = max(self.peak, self._rss())
        return False

    @property
    def growth(self) -> int:
        return max(0, self.peak - self.baseline)


class Counter:
    """Counts the statements a block of code sends to the database."""

    def __init__(self, engine):
        self.statements = []
        self.engine = engine
        self._before = None

    def __enter__(self):
        event.listen(
            self.engine.sync_engine,
            "before_cursor_execute",
            self._before_listener,
        )
        return self

    def __exit__(self, *exc):
        event.remove(
            self.engine.sync_engine,
            "before_cursor_execute",
            self._before_listener,
        )
        return False

    def _before_listener(self, conn, cursor, statement, parameters, context, executemany):
        self.statements.append(statement)

    @property
    def count(self) -> int:
        return len(self.statements)


def _percentiles(samples: list[float]) -> dict:
    ordered = sorted(samples)
    return {
        "p50_ms": round(statistics.median(ordered), 3),
        "p95_ms": round(ordered[max(0, int(len(ordered) * 0.95) - 1)], 3),
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
    }


async def _measure(fn, engine, repeats: int, warmup: int = 1) -> dict:
    """Run ``fn`` ``repeats`` times and describe the retrieval.

    The first runs are *warm-ups*: they are not measured.  Without them
    the first measurement of a scale would carry the cold cache of the
    database and of the operating system, and the numbers would not be
    comparable with the others.
    """
    for _ in range(warmup):
        await fn()

    samples = []
    rss_growth = 0
    statements = 0
    payload = 0
    result_shape = None
    for _ in range(repeats):
        counter = Counter(engine)
        with counter, RssSampler() as sampler:
            started = time.perf_counter()
            result = await fn()
            elapsed = (time.perf_counter() - started) * 1000.0
        samples.append(elapsed)
        rss_growth = max(rss_growth, sampler.growth)
        statements = counter.count
        payload = result["payload_bytes"]
        result_shape = result["shape"]
    return {
        **_percentiles(samples),
        "statements": statements,
        "rss_growth_bytes": rss_growth,
        "payload_bytes": payload,
        "result": result_shape,
    }


def _shape(outcome) -> dict:
    """The observable result of a retrieval."""
    results = outcome.results
    return {
        "status": outcome.status,
        "count": len(results),
        "ids": [str(r.alert_id) for r in results],
        "scores": [r.score for r in results],
        "titles": [r.title for r in results],
    }


def _payload_bytes(outcome) -> int:
    """How many bytes of result travelled to the process."""
    return sum(
        len(str(r.alert_id)) + 8 + len(r.title or "") for r in outcome.results
    )


def _legacy_call(session, tenant_id, vector, profile_id, limit):
    from app.api.v1.search import _legacy_search

    async def _run():
        outcome = await _legacy_search(
            db=session,
            tenant_uuid=tenant_id,
            vector=vector,
            query_profile_id=profile_id,
            limit=limit,
            response=Response(),
        )
        return {"payload_bytes": _payload_bytes(outcome), "shape": _shape(outcome)}

    return _run


def _exact_call(session, tenant_id, vector, profile_id, dimensions, limit):
    from app.api.v1.search import _exact_sql_search

    async def _run():
        outcome = await _exact_sql_search(
            db=session,
            tenant_uuid=tenant_id,
            vector=vector,
            query_profile_id=profile_id,
            dimensions=dimensions,
            limit=limit,
            response=Response(),
        )
        return {"payload_bytes": _payload_bytes(outcome), "shape": _shape(outcome)}

    return _run


def _route_call(session, tenant_id, vector, profile_id, limit):
    """The whole request: the readiness aggregate, the decision of the
    rollout and the retrieval path the route then takes."""
    from app.api.v1.search import _exact_sql_search, _legacy_search
    from app.vector.exact import (
        build_readiness_statement,
        rows_to_readiness,
        select_path,
    )

    async def _run():
        readiness = rows_to_readiness(
            (await session.execute(build_readiness_statement(tenant_id, profile_id))).one()
        )
        path = select_path(readiness)
        if path.value == "sql_exact":
            outcome = await _exact_sql_search(
                db=session,
                tenant_uuid=tenant_id,
                vector=vector,
                query_profile_id=profile_id,
                dimensions=len(vector),
                limit=limit,
                response=Response(),
            )
        else:
            outcome = await _legacy_search(
                db=session,
                tenant_uuid=tenant_id,
                vector=vector,
                query_profile_id=profile_id,
                limit=limit,
                response=Response(),
            )
        return {
            "payload_bytes": _payload_bytes(outcome),
            "shape": {**_shape(outcome), "path": path.value},
        }

    return _run


def _parity(legacy: dict, exact: dict) -> dict:
    """How far the two paths agree."""
    legacy_ids = legacy["ids"]
    exact_ids = exact["ids"]
    legacy_scores = legacy["scores"]
    exact_scores = exact["scores"]
    common = min(len(legacy_ids), len(exact_ids))
    order_equal = legacy_ids[:common] == exact_ids[:common]
    score_diffs = [
        abs(a - b) for a, b in zip(legacy_scores[:common], exact_scores[:common])
    ]
    rounded_equal = [
        round(a, 4) == round(b, 4)
        for a, b in zip(legacy_scores[:common], exact_scores[:common])
    ]
    # The first position at which the two orders differ.
    first_difference = None
    for index, (a, b) in enumerate(zip(legacy_ids, exact_ids)):
        if a != b:
            first_difference = index
            break
    return {
        "same_order": order_equal,
        "first_order_difference": first_difference,
        "max_score_difference": max(score_diffs) if score_diffs else 0.0,
        "rounded_scores_equal": all(rounded_equal) if rounded_equal else True,
        "rounded_score_mismatches": sum(1 for ok in rounded_equal if not ok),
        "compared": common,
    }


def _explain(sync_connection, statement) -> dict:
    """Run EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON) on a statement.

    The plan is taken on a *synchronous* connection (psycopg2), because
    the compiled statement uses the named parameter style of that driver
    and ``EXPLAIN`` does not accept a prepared statement with
    positional parameters.
    """
    compiled = statement.compile(dialect=sync_connection.dialect)
    sql = "EXPLAIN (ANALYZE, BUFFERS, SETTINGS, FORMAT JSON) " + str(compiled)
    raw = sync_connection.exec_driver_sql(sql, dict(compiled.params))
    plan = raw.scalar()
    return plan[0]


def _plan_summary(plan: dict) -> dict:
    """The numbers of the plan that matter for the comparison."""
    root = plan["Plan"]
    totals = {
        "execution_ms": round(plan.get("Execution Time", 0.0), 3),
        "planning_ms": round(plan.get("Planning Time", 0.0), 3),
        "shared_hit_blocks": 0,
        "shared_read_blocks": 0,
        "rows": 0,
        "node_types": [],
    }

    def walk(node):
        totals["shared_hit_blocks"] += node.get("Shared Hit Blocks", 0)
        totals["shared_read_blocks"] += node.get("Shared Read Blocks", 0)
        totals["rows"] += node.get("Actual Rows", 0)
        totals["node_types"].append(node.get("Node Type"))
        for child in node.get("Plans", []):
            walk(child)

    walk(root)
    return totals


# ---------------------------------------------------------------------------
# the benchmark
# ---------------------------------------------------------------------------


async def run(out_path: Path, plans_dir: Path | None) -> None:
    from app.vector.exact import build_exact_rank_statement, build_readiness_statement
    from sqlalchemy import create_engine

    async_url = os.environ["BENCH_DATABASE_URL"]
    sync_url = os.environ.get("BENCH_DATABASE_URL_SYNC")

    engine = create_async_engine(async_url)
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
    sync_engine = create_engine(sync_url) if sync_url else None

    results = {
        "environment": await _environment(async_url),
        "scenarios": [],
    }

    for total, scenarios, limits, repeats in MATRIX:
        for scenario in scenarios:
            print(f"=== seeding {scenario} @ {total} rows ===", flush=True)
            await _reset(async_url)
            async with SessionLocal() as session:
                info = await seed(session, total=total, scenario=scenario)
            # The statistics of the table are refreshed before anything
            # is measured.  The benchmark bulk-loads the table; the
            # planner would otherwise plan the first query with the
            # statistics of the *empty* table and choose a plan that
            # takes more than two minutes where the same statement
            # takes 1.3 seconds with fresh statistics (see
            # `probe_plan_stats.py`).  This is a property of the
            # benchmark's bulk load, not of the retrieval: in production
            # the rows arrive in small batches and autovacuum keeps the
            # statistics fresh.
            await _analyze(async_url)

            tenant_id = info["tenant_ids"][0]
            vector = info["query_vector"]
            profile_id = info["profile"]
            dimensions = info["dim"]

            entry = {
                "scale": total,
                "scenario": scenario,
                "tenant_rows": info["counts"][0],
                "tenant_skew": {
                    "counts": info["counts"],
                    "share_of_first_tenant": round(
                        info["counts"][0] / sum(info["counts"]), 4
                    ),
                },
                "measurements": [],
            }

            for limit in limits:
                print(f"    limit={limit}", flush=True)
                async with SessionLocal() as session:
                    # The freshly seeded rows are not in the page cache
                    # yet.  The readiness aggregate touches every page of
                    # the heap, so it is the statement that pays for the
                    # cold cache -- and it would pay for it inside the
                    # first measured block, which would then measure the
                    # disk and not the retrieval.  The cache is therefore
                    # warmed **before** the measurement starts, and the
                    # warm-up is stated here so that no reader mistakes
                    # the numbers for a cold-cache measurement.
                    await _warm_cache(session, tenant_id, profile_id)
                    route = await _measure(
                        _route_call(session, tenant_id, vector, profile_id, limit),
                        engine,
                        ROUTE_REPEATS.get(total, repeats),
                    )
                    legacy = None
                    if total in LEGACY_SCALES:
                        legacy = await _measure(
                            _legacy_call(
                                session, tenant_id, vector, profile_id, limit
                            ),
                            engine,
                            LEGACY_REPEATS.get(total, repeats),
                        )
                    exact = await _measure(
                        _exact_call(
                            session,
                            tenant_id,
                            vector,
                            profile_id,
                            dimensions,
                            limit,
                        ),
                        engine,
                        repeats,
                    )

                # The plans of the statements of both paths.
                readiness = build_readiness_statement(tenant_id, profile_id)
                rank = build_exact_rank_statement(
                    tenant_id, profile_id, vector, dimensions, limit
                )
                plans = {}
                raw_plans = {}
                if sync_engine is not None:
                    with sync_engine.connect() as conn:
                        raw_plans["readiness"] = _explain(conn, readiness)
                        raw_plans["exact_rank"] = _explain(conn, rank)
                    plans = {k: _plan_summary(v) for k, v in raw_plans.items()}
                    if plans_dir is not None:
                        plans_dir.mkdir(parents=True, exist_ok=True)
                        (plans_dir / f"{scenario}-{total}-{limit}.json").write_text(
                            json.dumps(raw_plans, indent=2)
                        )

                measurement = {
                    "limit": limit,
                    "route": route,
                    "legacy": legacy,
                    "exact": exact,
                    "plans": plans,
                }
                if legacy is None:
                    # The legacy path was not measured at this scale.
                    # The omission is stated, never silent.
                    measurement["legacy_not_measured"] = LEGACY_SKIPPED_REASON
                else:
                    # The parity of the two *paths* (the legacy scoring
                    # and the exact SQL ranking).
                    measurement["parity"] = _parity(
                        legacy["result"], exact["result"]
                    )
                    # The parity of the *route* with the path it chose.
                    # For a fully converted tenant the route serves the
                    # exact SQL answer; for a partially converted one it
                    # serves the complete legacy answer.  Both have to
                    # be identical to the answer of the chosen path --
                    # this is what proves that the route never mixes
                    # the two.
                    measurement["route_matches_chosen_path"] = _parity(
                        route["result"],
                        (
                            exact["result"]
                            if route["result"].get("path") == "sql_exact"
                            else legacy["result"]
                        ),
                    )
                    measurement["speedup_wall_p50"] = (
                        round(legacy["p50_ms"] / exact["p50_ms"], 2)
                        if exact["p50_ms"]
                        else None
                    )
                    measurement["speedup_rss_growth"] = (
                        round(
                            legacy["rss_growth_bytes"]
                            / exact["rss_growth_bytes"],
                            1,
                        )
                        if exact["rss_growth_bytes"]
                        else None
                    )
                entry["measurements"].append(measurement)

            results["scenarios"].append(entry)
            # The result is written after every scale, so an
            # interrupted run keeps what it has already measured.
            out_path.write_text(json.dumps(results, indent=2))

    out_path.write_text(json.dumps(results, indent=2))
    print(f"\nwrote {out_path}")
    await engine.dispose()
    if sync_engine is not None:
        sync_engine.dispose()


async def _analyze(async_url: str) -> None:
    """Refresh the statistics of the seeded tables.

    The benchmark bulk-loads the table; the planner would otherwise
    plan the first query with the statistics of the **empty** table.
    The consequence is not subtle: at the 120 000-row scale the exact
    ranking did not finish within two minutes with the stale
    statistics, and took 1.3 seconds after ``ANALYZE`` -- the very
    same statement.  See ``probe_plan_stats.py``.

    In production the rows arrive in small batches and autovacuum
    keeps the statistics fresh, so this is a property of the bulk load
    of the benchmark and not of the retrieval.
    """
    engine = create_async_engine(async_url)
    async with engine.begin() as conn:
        await conn.execute(text("ANALYZE alert_embeddings"))
        await conn.execute(text("ANALYZE normalized_alerts"))
    await engine.dispose()


async def _warm_cache(session, tenant_id, profile_id) -> None:
    """Put the rows of the tenant into the page cache.

    The readiness aggregate is a sequential scan over the whole heap of
    the tenant's embeddings, so running it once moves every page of the
    table into the cache.  Without this the *first* measured block of a
    freshly seeded scale would measure the disk instead of the
    retrieval: at the 10 000-row scale the cold read of the 250 MB heap
    adds about six seconds to the first measurement and none to the
    ones after it.

    The warm-up is part of the method, not a hidden correction: it is
    called before every measurement block and it is described in the
    evidence document.
    """
    from app.vector.exact import build_readiness_statement

    await session.execute(build_readiness_statement(tenant_id, profile_id))


async def _reset(async_url: str) -> None:
    """Empty the tables of the disposable database.

    The schema is *not* recreated: the database was migrated with
    Alembic (see the header of this file), and the benchmark must run
    against the very schema the CI runs against.
    """
    engine = create_async_engine(async_url)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "TRUNCATE TABLE alert_embeddings, normalized_alerts, tenants "
                "RESTART IDENTITY CASCADE"
            )
        )
    await engine.dispose()


async def _environment(async_url: str) -> dict:
    engine = create_async_engine(async_url)
    async with engine.connect() as conn:
        server = (await conn.execute(text("SELECT version()"))).scalar()
        pgvector = (
            await conn.execute(
                text("SELECT extversion FROM pg_extension WHERE extname='vector'")
            )
        ).scalar()
        settings = await conn.execute(
            text(
                "SELECT name, setting FROM pg_settings WHERE name IN "
                "('shared_buffers','work_mem','effective_cache_size','max_connections',"
                "'jit','max_parallel_workers_per_gather')"
            )
        )
    import asyncpg
    import sqlalchemy

    env = {
        "postgresql": server,
        "pgvector": pgvector,
        "sqlalchemy": sqlalchemy.__version__,
        "asyncpg": asyncpg.__version__,
        "settings": {row[0]: row[1] for row in settings},
    }
    await engine.dispose()
    return env


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="benchmark-results.json")
    parser.add_argument("--plans", default=None)
    parser.add_argument(
        "--scale",
        type=int,
        action="append",
        default=None,
        help="only run this scale (repeatable)",
    )
    args = parser.parse_args()
    if args.scale:
        global MATRIX
        MATRIX = [row for row in MATRIX if row[0] in set(args.scale)]
        if not MATRIX:
            print("no scale of the matrix matches --scale", file=sys.stderr)
            raise SystemExit(2)
    asyncio.run(run(Path(args.out), Path(args.plans) if args.plans else None))


if __name__ == "__main__":
    main()
