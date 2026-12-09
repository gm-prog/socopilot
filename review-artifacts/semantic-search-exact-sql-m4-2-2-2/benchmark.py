#!/usr/bin/env python3
"""Stage B benchmark: the legacy (JSONB + Python) path vs the exact SQL path.

What it measures
----------------
All three measurements use the **production code**: the helpers of
``app.api.v1.search`` and the route itself, over a real
``AsyncSession`` on ``postgresql+asyncpg`` against a disposable
PostgreSQL with pgvector.

``route``    the **database retrieval path**: the readiness aggregate,
             the decision of the rollout, and the retrieval helper the
             route then takes.  It is *not* the endpoint and *not* the
             end-to-end latency of a request -- see "What it does not
             measure" below.
``legacy``   the legacy path in isolation: the JSONB column of the tenant
             is read into the process, the cosine similarity is computed
             there, and the metadata of every result is fetched with its
             own statement (the N+1).
``exact``    the exact SQL path in isolation: one statement ranks the
             tenant and returns the metadata with the ranking.

What it does **not** measure
----------------------------
The ``route`` block is the **database retrieval path**, not a request.
The following are **outside** this harness and are **not** measured
here, and no number in this file should be read as a claim about them:

* the embedding call and the latency of the embedding provider
  (``embed_query()``);
* the profile validation that happens **before** the database work;
* the HTTP/ASGI overhead, the authentication and the dependency
  resolution;
* the response serialization and the network.

The **full endpoint / end-to-end latency** of a request is therefore
**not measured** by this harness, and is not estimated anywhere either.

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
import sys
import threading
import time
import uuid
from collections.abc import Sequence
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
#: The matrix of the benchmark: the scales, the scenarios, the limits and
#: the number of measured repetitions.
#:
#: The limits 5, 10 and 50 are measured at the 1 000- and 10 000-row
#: scales; the exact SQL is measured at the 50 000- and 120 000-row
#: scales.  Every block performs ``WARMUP_EXECUTIONS`` warm-ups and at
#: least ``MIN_SAMPLES_FOR_PERCENTILE`` measured executions.
MATRIX = [
    (1_000, ("skewed", "multi", "partial", "ties"), (5, 10, 50), 30),
    (10_000, ("skewed", "multi", "partial", "ties"), (5, 10, 50), 30),
    (50_000, ("skewed",), (10, 50), 30),
    (120_000, ("skewed",), (10,), 30),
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
LEGACY_REPEATS = {1_000: 30, 10_000: 30}

#: The number of measured repetitions of the *route* (the whole
#: request).  The route of the "partial" scenario runs the legacy path
#: internally, so it is expensive there too.
ROUTE_REPEATS = {1_000: 30, 10_000: 30, 50_000: 30, 120_000: 30}

#: The number of **warm-up** executions before every measured block.
#:
#: Eight is the smallest number that is certainly past PostgreSQL's
#: ``custom_plans`` threshold (5): the first five executions of a
#: prepared statement are planned with the parameter values known
#: ("custom" plan), and after that PostgreSQL may switch to the
#: "generic" plan -- the one that does not know the values.  The two
#: plans differ by a factor of eleven on the skewed shape, so a
#: measurement that mixes them measures nothing.  Eight warm-ups plus
#: thirty measured executions are all executed on the **same**
#: connection, so they all use the same prepared statement.
WARMUP_EXECUTIONS = 8

#: The number of measured repetitions of the exact ranking helper.
EXACT_REPEATS = {1_000: 30, 10_000: 30, 50_000: 30, 120_000: 30}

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


#: The smallest number of measured samples a percentile may be published
#: from.  A percentile of a handful of samples is not a percentile, it
#: is a sample: with two measurements the "95th percentile" is an
#: interpolation between two points, and any change in the measurement
#: moves it by half of the whole spread.  Rows with fewer samples than
#: this publish ``None`` for the percentile and say why.
MIN_SAMPLES_FOR_PERCENTILE = 30


def _percentile(ordered: Sequence[float], quantile: float) -> float:
    """The ``quantile`` of an **already sorted** sequence, by linear
    interpolation between the closest ranks.

    This is the "inclusive" linear-interpolation method -- the one
    NumPy's ``numpy.percentile`` uses by default, the one Excel's
    ``PERCENTILE.INC`` uses, and the one NIST describes as method 5
    (the "linear interpolation of the empirical distribution
    function").  The rank of the quantile is

        position = (n - 1) * q

    and the value is the linear interpolation between the two samples
    that surround it.  For ``n = 1`` the single sample is returned; for
    a rank that falls exactly on a sample, that sample is returned.

    The method matters: it is monotone in ``q``, so ``p95 >= p50`` can
    never be violated by the arithmetic -- the violation the previous
    implementation produced was caused by *selecting the wrong index*,
    not by the interpolation.

    The previous implementation was

        ordered[max(0, int(len(ordered) * 0.95) - 1)]

    which is not a percentile at all: with two samples it selected the
    **minimum** (so the published p95 was *below* the p50), and with
    five samples it selected the fourth value instead of the 95th
    percentile of five samples.
    """
    if not ordered:
        raise ValueError("a percentile needs at least one sample")
    if not 0.0 <= quantile <= 1.0:
        raise ValueError(f"the quantile has to be between 0 and 1, not {quantile!r}")

    position = (len(ordered) - 1) * quantile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return float(ordered[lower])
    weight = position - lower
    return float(ordered[lower] + (ordered[upper] - ordered[lower]) * weight)


def _percentiles(samples: list[float]) -> dict:
    """Describe a list of measurements.

    ``p50_ms`` and ``p95_ms`` are the linear-interpolation percentiles
    of the measured samples (see :func:`_percentile`).  The percentile
    is only published when there are at least
    ``MIN_SAMPLES_FOR_PERCENTILE`` measurements; below that it is
    ``None`` and ``percentile_note`` says why.  ``p50_ms`` is published
    whenever there is at least one measurement, because the median of
    a handful of samples is still the median of those samples.
    """
    if not samples:
        raise ValueError("a measurement needs at least one sample")
    ordered = sorted(samples)
    count = len(ordered)
    published = count >= MIN_SAMPLES_FOR_PERCENTILE

    result = {
        "p50_ms": round(_percentile(ordered, 0.50), 3),
        "p95_ms": round(_percentile(ordered, 0.95), 3) if published else None,
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
        "samples": count,
    }
    if not published:
        result["percentile_note"] = (
            f"p95 is not published: {count} measured sample(s) is fewer than the "
            f"{MIN_SAMPLES_FOR_PERCENTILE} a percentile needs; the p50 is the "
            f"median of those {count} samples"
        )
    return result


async def _measure(
    fn,
    engine,
    repeats: int,
    warmup: int = WARMUP_EXECUTIONS,
    label: str = "",
    plan_state=None,
) -> dict:
    """Run ``fn`` and describe the retrieval.

    The shape of the measurement is the shape of the *application*:

    * every execution of the block runs on the **same connection**, so
      the prepared statement is the same statement -- the one the
      application re-uses;
    * the first ``warmup`` executions are **warm-ups**: they are not
      measured.  They serve two purposes.  They put the pages of the
      tenant into the page cache (so the block measures the retrieval
      and not the disk), and they push the prepared statement past
      PostgreSQL's ``custom_plans`` threshold, so the measured
      executions run with the plan the application really uses -- the
      *generic* plan of a prepared statement.  Measuring the first five
      executions would measure the custom plan instead, which is not
      what a request in production sees;
    * ``repeats`` executions are measured.  A percentile needs enough
      samples, so the harness asks for at least
      ``MIN_SAMPLES_FOR_PERCENTILE`` of them.
    """
    for _ in range(warmup):
        await fn()

    # The state of the plan cache is read **after** the warm-ups and
    # **after** the measured executions, so that the delta describes
    # the measured executions and not the whole life of the connection.
    before = await plan_state() if plan_state is not None else None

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

    reported = {
        **_percentiles(samples),
        "statements": statements,
        "rss_growth_bytes": rss_growth,
        "payload_bytes": payload,
        "result": result_shape,
        "warmup_executions": warmup,
        "page_cache": "warm",
    }
    if label:
        reported["shape"] = label
    if plan_state is not None:
        after = await plan_state()
        reported["prepared_plans"] = _plan_state_delta(before, after)
    return reported


def _plan_state_delta(before: dict | None, after: dict) -> dict:
    """The plan state of the executions between two readings.

    The counters of ``pg_prepared_statements`` are cumulative over the
    life of the connection.  The *delta* between the reading before the
    measured block and the reading after it says which plan the
    measured executions actually ran with -- which is the only thing
    the reader needs.
    """
    if before is None:
        return after
    before_by_name = {entry["name"]: entry for entry in before["statements"]}
    entries = []
    generic = 0
    custom = 0
    for entry in after["statements"]:
        old = before_by_name.get(entry["name"], {"generic_plans": 0, "custom_plans": 0})
        entry_generic = entry["generic_plans"] - old["generic_plans"]
        entry_custom = entry["custom_plans"] - old["custom_plans"]
        generic += entry_generic
        custom += entry_custom
        entries.append(
            {
                "name": entry["name"],
                "generic_plans": entry_generic,
                "custom_plans": entry_custom,
                "is_retrieval_statement": True,
            }
        )
    if generic:
        plan_state = "generic"
    elif custom:
        plan_state = "custom"
    else:
        plan_state = "unknown"
    return {
        "plan_state": plan_state,
        "generic_plans": generic,
        "custom_plans": custom,
        "statements": entries,
    }


async def _prepared_plan_state(session) -> dict:
    """The state of the prepared statements of the connection.

    PostgreSQL keeps a plan cache per prepared statement, and the
    counters of ``pg_prepared_statements`` say how often the statement
    was planned with the *custom* plan (the parameter values known) and
    how often with the *generic* plan (the values unknown).  That is
    how the benchmark shows **which** plan the measured executions ran
    with.

    Before the correction of 2026-12-09 the two plans differed by a
    factor of eleven on the skewed shape, because the vector travelled
    as a text parameter that the statement cast to ``vector`` once per
    row under the generic plan.  The vectors are bound as vectors now,
    and the two plans cost the same; the state is recorded anyway, so
    that the reader can see which plan the numbers belong to.

    The query is issued on the same session, and **after** the measured
    block, so it does not change the statement count of the retrieval.
    """
    rows = (
        await session.execute(
            text(
                "SELECT name, generic_plans, custom_plans, statement "
                "FROM pg_prepared_statements"
            )
        )
    ).all()
    entries = []
    for row in rows:
        statement = row.statement or ""
        # ``vector_dims`` is in the ranking statement and in no other
        # statement of the route: the readiness aggregate never looks
        # at the dimension.
        if "vector_dims" not in statement:
            continue
        entries.append(
            {
                "name": row.name,
                "generic_plans": row.generic_plans,
                "custom_plans": row.custom_plans,
                "is_retrieval_statement": True,
            }
        )
    generic = sum(entry["generic_plans"] for entry in entries)
    custom = sum(entry["custom_plans"] for entry in entries)
    if generic:
        # The statement has been planned generically at least once, so
        # the plan the application uses is the generic one.
        plan_state = "generic"
    elif custom:
        plan_state = "custom"
    else:
        plan_state = "unknown"
    return {
        "plan_state": plan_state,
        "generic_plans": generic,
        "custom_plans": custom,
        "statements": entries,
    }


def build_previous_rank_statement(
    tenant_id,
    profile_id,
    query_vector,
    dimensions,
    limit,
):
    """The ranking statement as it was **before** the correction of 2026-12-09.

    The two vectors travelled as *text* parameters that the statement
    cast to ``vector``.  With the custom plan the cast is folded into
    a constant at planning time; with the generic plan it is evaluated
    once per row, and the statement becomes an order of magnitude
    slower.

    The builder lives here so that the probes can compare the two
    forms **in the same session**, on the same connection, with the
    same prepared statement.  The production code is not touched: it is
    the *older* form that the probes build, never the newer one.
    """
    from app.db.models.alert_embedding import AlertEmbedding
    from app.db.models.normalized_alert import NormalizedAlert
    from pgvector.sqlalchemy import Vector
    from sqlalchemy import (
        Boolean,
        String,
        and_,
        bindparam,
        case,
        cast,
        func,
        literal,
        select,
    )

    zero_vector = "[" + ",".join(["0"] * dimensions) + "]"
    query_text = "[" + ",".join(repr(float(v)) for v in query_vector) + "]"
    distance = case(
        (bindparam("query_is_zero", value=False, type_=Boolean), literal(1.0)),
        (
            AlertEmbedding.embedding_v
            == cast(
                bindparam("zero_vector", value=zero_vector, type_=String), Vector()
            ),
            literal(1.0),
        ),
        else_=func.coalesce(
            AlertEmbedding.embedding_v.cosine_distance(
                cast(
                    bindparam("query_vector", value=query_text, type_=String),
                    Vector(),
                )
            ),
            literal(1.0),
        ),
    )
    inner = (
        select(
            AlertEmbedding.alert_id.label("alert_id"),
            NormalizedAlert.title.label("title"),
            distance.label("distance"),
        )
        .select_from(AlertEmbedding)
        .join(
            NormalizedAlert,
            and_(
                NormalizedAlert.id == AlertEmbedding.alert_id,
                NormalizedAlert.tenant_id == AlertEmbedding.tenant_id,
            ),
        )
        .where(
            AlertEmbedding.tenant_id
            == bindparam(
                "tenant_id", value=tenant_id, type_=AlertEmbedding.tenant_id.type
            ),
            AlertEmbedding.model_name
            == bindparam(
                "profile_id", value=profile_id, type_=AlertEmbedding.model_name.type
            ),
            AlertEmbedding.embedding_v.is_not(None),
            func.vector_dims(AlertEmbedding.embedding_v)
            == bindparam("dimensions", value=dimensions),
        )
        .offset(0)
    ).subquery()
    return (
        select(
            inner.c.alert_id,
            inner.c.title,
            (literal(1.0) - inner.c.distance).label("score"),
        )
        .order_by(inner.c.distance, inner.c.alert_id)
        .limit(bindparam("limit", value=limit))
    )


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
    """The **database retrieval path**: the readiness aggregate, the
    decision of the rollout and the retrieval helper the route then
    takes.

    This is *not* the endpoint and *not* the end-to-end latency of a
    request: the embedding call, the profile validation that happens
    before the database work, the HTTP/ASGI/authentication overhead
    and the response serialization are all outside it.
    """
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


def _explain(sync_connection, statement, generic: bool = False) -> dict:
    """Run EXPLAIN on a statement and return the plan.

    The plan is taken on a *synchronous* connection (psycopg2), because
    the compiled statement uses the named parameter style of that driver
    and ``EXPLAIN`` does not accept a prepared statement with
    positional parameters.

    ``generic=False`` runs ``EXPLAIN (ANALYZE, BUFFERS, SETTINGS,
    FORMAT JSON)``: the parameter values are known, so PostgreSQL plans
    the statement with them -- that is the **custom** plan.

    ``generic=True`` runs ``EXPLAIN (GENERIC_PLAN, FORMAT JSON)``:
    PostgreSQL plans the statement *without* knowing the parameter
    values -- that is the **generic** plan, the one a prepared
    statement caches once it has been executed a few times.  The two
    plans differ in shape, and the difference is a factor of eleven on
    the skewed shape (see ``probe_prepared.py``).
    """
    compiled = statement.compile(dialect=sync_connection.dialect)
    if generic:
        sql = "EXPLAIN (GENERIC_PLAN, FORMAT JSON) " + str(compiled)
    else:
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
        "is_generic_plan": "Plan" in plan and "Execution Time" not in plan,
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


def _protocol() -> dict:
    """How the numbers in this file were produced.

    The protocol is part of the result: a number without the protocol
    that produced it is not evidence.
    """
    return {
        "measured_path": (
            "the DATABASE RETRIEVAL PATH: the readiness aggregate, the "
            "rollout decision and the retrieval helper the route then "
            "takes, through the real AsyncSession over "
            "postgresql+asyncpg.  This is NOT the endpoint and NOT the "
            "end-to-end latency of a request: it does not include the "
            "embedding call and the provider's latency, the profile "
            "validation that happens before the database work, the "
            "HTTP/ASGI/authentication/dependency overhead, nor the "
            "response serialization and the network.  The full "
            "endpoint latency is NOT measured by this harness."
        ),
        "helper_path": (
            "the exact ranking helper in isolation: one ranking "
            "statement, no readiness aggregate -- it is published next "
            "to the retrieval path and is never confused with it"
        ),
        "not_measured": (
            "the full endpoint / end-to-end latency of a request: the "
            "embedding call and the provider's latency, the profile "
            "validation before the database work, the HTTP/ASGI/"
            "authentication/dependency overhead, and the response "
            "serialization and the network are all outside this harness"
        ),
        "warmup_executions": WARMUP_EXECUTIONS,
        "measured_executions": MIN_SAMPLES_FOR_PERCENTILE,
        "connection": "one connection per block; every execution of a "
        "block uses the same prepared statement",
        "page_cache": "warm -- the cache is warmed before the block and "
        "every execution of the block is a warm-cache execution",
        "plan_state": (
            "recorded per block from pg_prepared_statements: the "
            "custom plan (the parameter values known) and the generic "
            "plan (the values unknown).  The headline block is the "
            "generic plan, which is the plan a long-lived pooled "
            "connection uses; the custom plan is measured separately, "
            "on a fresh measurement session"
        ),
        "percentile_method": (
            "inclusive linear interpolation (NumPy/Excel PERCENTILE.INC, "
            "NIST method 5); a p95 is published only when there are at "
            f"least {MIN_SAMPLES_FOR_PERCENTILE} measured samples"
        ),
        "statement_count": (
            "the number of statements the measured block issues, "
            "counted by the engine's event hook"
        ),
        "rss_growth": (
            "the largest growth of the resident memory of the process "
            "during a single execution of the block"
        ),
        "statistics": (
            "the statistics of the tables are refreshed with ANALYZE "
            "after the bulk load and before anything is measured; the "
            "stale-statistics case is measured separately by "
            "probe_plan_stats.py and probe_stale_statistics.py"
        ),
    }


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
        "protocol": _protocol(),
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

                    # The **database retrieval path**: the readiness
                    # aggregate, the decision of the rollout and the
                    # retrieval helper the route then takes.  It is NOT
                    # the endpoint and NOT what a client waits for --
                    # the embedding call, the validation before the
                    # database work, the HTTP/ASGI/authentication
                    # overhead and the response serialization are all
                    # outside it.  This is the number that is published.
                    route = await _measure(
                        _route_call(session, tenant_id, vector, profile_id, limit),
                        engine,
                        ROUTE_REPEATS.get(total, repeats),
                        label="database retrieval path (readiness + the chosen path)",
                        plan_state=lambda: _prepared_plan_state(session),
                    )

                    legacy = None
                    if total in LEGACY_SCALES:
                        legacy = await _measure(
                            _legacy_call(
                                session, tenant_id, vector, profile_id, limit
                            ),
                            engine,
                            LEGACY_REPEATS.get(total, repeats),
                            label="legacy helper (JSONB in, Python scoring)",
                        )

                    # The exact ranking helper **in isolation**: one
                    # statement, no readiness aggregate.  It is published
                    # next to the route so that the two are not
                    # conflated -- the route issues one statement more.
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
                        EXACT_REPEATS.get(total, repeats),
                        label="exact ranking helper (one ranking statement)",
                        plan_state=lambda: _prepared_plan_state(session),
                    )

                # ---- the same block with the custom plan ------------------
                # The generic plan is what a long-lived pooled
                # connection uses, and it is the steady state the
                # headline numbers describe.  The custom plan is the
                # plan PostgreSQL builds while it still knows the
                # parameter values; it is measured **separately**, on a
                # fresh connection whose session is told to keep the
                # custom plan, so that the two plan states can be
                # compared with the same number of samples.
                #
                # The setting is a property of the *measurement
                # session*.  It is not a global setting, it does not
                # touch the server, the database or the pool, and
                # production does not use it -- the production
                # statement needs no such setting since the vectors are
                # bound as vectors.
                async with SessionLocal() as custom_session:
                    await custom_session.execute(
                        text("SET plan_cache_mode = force_custom_plan")
                    )
                    route_custom = await _measure(
                        _route_call(
                            custom_session, tenant_id, vector, profile_id, limit
                        ),
                        engine,
                        ROUTE_REPEATS.get(total, repeats),
                        label="database retrieval path, custom plan (measurement session only)",
                        plan_state=lambda: _prepared_plan_state(custom_session),
                    )
                    exact_custom = await _measure(
                        _exact_call(
                            custom_session,
                            tenant_id,
                            vector,
                            profile_id,
                            dimensions,
                            limit,
                        ),
                        engine,
                        EXACT_REPEATS.get(total, repeats),
                        label="exact ranking helper, custom plan (measurement session only)",
                        plan_state=lambda: _prepared_plan_state(custom_session),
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
                        # The *generic* plan of the same statement -- the
                        # one a prepared statement caches once PostgreSQL
                        # stops planning with the parameter values.  The
                        # plan above is the custom one (the values are
                        # known), and the two differ.
                        raw_plans["exact_rank_generic"] = _explain(
                            conn, rank, generic=True
                        )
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
                    "route_custom_plan": route_custom,
                    "exact_custom_plan": exact_custom,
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
