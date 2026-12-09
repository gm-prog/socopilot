"""The cause of the generic-plan regression, isolated.

The finding of §8 of ``EVIDENCE.md`` is that the statement bound the two
vectors as **text** parameters and cast them to ``vector``, and that the
cast is evaluated **once per row** under the generic plan.

This probe isolates the cause.  It builds **five** forms of the very
same statement, differing only in the way the two vectors reach the
database:

1. both vectors as **text parameters** (the form of before the
   correction);
2. the query vector as a text parameter, the zero vector as a **literal**;
3. the query vector as a **literal**, the zero vector as a text
   parameter;
4. both vectors as **literals**;
5. both vectors as **vector parameters** (the form of after the
   correction).

Every form is executed on its **own connection**, so that every form has
its own prepared statement and its own plan cache, and the executions
are **interleaved**, so that the drift of the machine cannot be
mistaken for a difference between the forms.  Every form is warmed up
first, which also pushes PostgreSQL past the threshold of the custom
plan, so that the measured executions run with the **generic** plan --
the plan a long-lived pooled connection uses.

**What this probe is, and what it is not.** It measures the
**statement** -- not the retrieval path, and not the endpoint -- and it
runs the five forms on **five different connections**. It therefore
**isolates the parameter type**, and it is **not** the before/after
comparison of the application: a same-session comparison of the two
forms of the statement is the job of ``probe_application_plan.py``
(§8.3.1 of ``EVIDENCE.md``), which runs both forms through the **same**
retrieval layer, on **one** connection, interleaved.

The report is written to ``plans/root-cause-probe.json``.

Run it with::

    BENCH_DATABASE_URL=postgresql+asyncpg://... python probe_root_cause.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import pathlib
import sys
import time

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "backend"))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from benchmark import _analyze, _percentiles, _reset, seed
from probe_application_plan import _compile, _rebuild

WARMUP_EXECUTIONS = 8

# The text of the two vectors, in the form of the code of BEFORE the
# correction.
ZERO_TEXT = '"[" + ",".join(["0"] * dimensions) + "]"'
QUERY_TEXT = '"[" + ",".join(repr(float(v)) for v in query_vector) + "]"'

# The two casts of the statement of before the correction.  The zero
# vector is the fourth parameter and the query vector the sixth.
CAST_ZERO_TEXT = "CAST($4::VARCHAR AS VECTOR)"
CAST_QUERY_TEXT = "CAST($6::VARCHAR AS VECTOR)"


async def _prepared_plan_state(session) -> dict:
    """The plan state of the connection, from the catalogue of the server."""
    rows = (
        await session.execute(
            text(
                "SELECT name, generic_plans, custom_plans, statement "
                "FROM pg_prepared_statements "
                "ORDER BY name"
            )
        )
    ).all()
    return {
        "statements": [
            {
                "name": row[0],
                "generic_plans": row[1],
                "custom_plans": row[2],
                "is_retrieval_statement": "vector_dims" in (row[3] or ""),
            }
            for row in rows
        ]
    }


def _plan_state(state: dict) -> str:
    retrieval = [s for s in state["statements"] if s["is_retrieval_statement"]]
    generic = sum(s["generic_plans"] for s in retrieval)
    custom = sum(s["custom_plans"] for s in retrieval)
    if generic == 0 and custom == 0:
        return "unknown"
    return "generic" if generic >= custom else "custom"


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--rows", type=int, default=10_000)
    parser.add_argument("--executions", type=int, default=30)
    parser.add_argument("--limit", type=int, default=10)
    parser.add_argument("--out", default="plans/root-cause-probe.json")
    args = parser.parse_args()

    from app.vector.exact import build_exact_rank_statement

    url = os.environ["BENCH_DATABASE_URL"]
    engine = create_async_engine(url)
    SessionLocal = async_sessionmaker(engine, expire_on_commit=False)

    await _reset(url)
    async with SessionLocal() as session:
        info = await seed(session, total=args.rows, scenario="skewed")
    await _analyze(url)

    tenant = info["tenant_ids"][0]
    vector = info["query_vector"]
    profile = info["profile"]
    dimensions = info["dim"]

    statement = build_exact_rank_statement(tenant, profile, vector, dimensions, args.limit)
    sql, values = _compile(statement)

    zero_literal = "[" + ",".join(["0"] * dimensions) + "]"
    query_literal = "[" + ",".join(repr(float(v)) for v in vector) + "]"

    # The statement of BEFORE the correction: both vectors are text
    # parameters that the statement casts to ``vector``.
    previous_sql = sql.replace("CAST($4 AS VECTOR)", "CAST($4::VARCHAR AS VECTOR)")
    previous_sql = previous_sql.replace("CAST($6 AS VECTOR)", "CAST($6::VARCHAR AS VECTOR)")
    assert "::VARCHAR AS VECTOR" in previous_sql, previous_sql
    previous_sql, previous_values = _rebuild(previous_sql, values, lambda m: m)

    # The five forms.  The substitutions are done on the **unmarked** SQL
    # (the ``$n`` form), and ``_rebuild`` is called afterwards to drop
    # the parameters that the substitution removed and to renumber the
    # ones that are left.
    forms = {
        "both vectors as text parameters (the form of before the correction)": (
            previous_sql,
            previous_values,
        ),
    }

    # 2. the query vector as a text parameter, the zero vector as a literal.
    lit_zero_sql, lit_zero_values = _rebuild(
        previous_sql.replace(
            CAST_ZERO_TEXT, "CAST('" + zero_literal + "' AS VECTOR)"
        ),
        previous_values,
        lambda m: m,
    )
    assert "::VARCHAR AS VECTOR" in lit_zero_sql, lit_zero_sql
    forms["only the query vector as a text parameter"] = (lit_zero_sql, lit_zero_values)

    # 3. the query vector as a literal, the zero vector as a text parameter.
    lit_query_sql, lit_query_values = _rebuild(
        previous_sql.replace(
            CAST_QUERY_TEXT, "CAST('" + query_literal + "' AS VECTOR)"
        ),
        previous_values,
        lambda m: m,
    )
    assert "::VARCHAR AS VECTOR" in lit_query_sql, lit_query_sql
    forms["only the zero vector as a text parameter"] = (lit_query_sql, lit_query_values)

    # 4. both vectors as literals.
    both_literal_sql, both_literal_values = _rebuild(
        previous_sql.replace(
            CAST_ZERO_TEXT, "CAST('" + zero_literal + "' AS VECTOR)"
        ).replace(
            CAST_QUERY_TEXT, "CAST('" + query_literal + "' AS VECTOR)"
        ),
        previous_values,
        lambda m: m,
    )
    assert "::VARCHAR AS VECTOR" not in both_literal_sql, both_literal_sql
    forms["both vectors as literals"] = (both_literal_sql, both_literal_values)

    # 5. both vectors as vector parameters (the form of after the correction).
    forms["both vectors as vector parameters (the production form)"] = (sql, values)

    # One connection per form, and the executions are interleaved.
    sessions = {}
    for label in forms:
        session = SessionLocal()
        await session.execute(text("SET plan_cache_mode = auto"))
        sessions[label] = session

    for label, (form_sql, form_values) in forms.items():
        connection = await sessions[label].connection()
        for _ in range(WARMUP_EXECUTIONS):
            await connection.exec_driver_sql(form_sql, tuple(form_values))

    samples = {label: [] for label in forms}
    for _ in range(args.executions):
        for label, (form_sql, form_values) in forms.items():
            connection = await sessions[label].connection()
            started = time.perf_counter()
            await connection.exec_driver_sql(form_sql, tuple(form_values))
            samples[label].append((time.perf_counter() - started) * 1000.0)

    report = {
        "rows": args.rows,
        "tenant_rows": info.get("tenant_rows"),
        "dimensions": dimensions,
        "limit": args.limit,
        "warmup_executions": WARMUP_EXECUTIONS,
        "measured_executions": args.executions,
        "measurement": (
            "interleaved: one execution of each form per round, one "
            "connection per form, each form warmed up first so that the "
            "measured executions run with the generic plan"
        ),
        "forms": {},
    }

    for label in forms:
        state = await _prepared_plan_state(sessions[label])
        statistics = _percentiles(samples[label])
        statistics["plan_state"] = _plan_state(state)
        statistics["prepared_plans"] = state
        report["forms"][label] = statistics
        print(f"  {label}:")
        print(
            f"      p50 {statistics['p50_ms']} ms   p95 {statistics['p95_ms']} ms   "
            f"min {statistics['min_ms']} ms   max {statistics['max_ms']} ms   "
            f"plan_state={statistics['plan_state']}"
        )

    for session in sessions.values():
        await session.close()
    await engine.dispose()

    path = pathlib.Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, indent=2) + "\n")
    print(f"  the raw report was written to {path}")


if __name__ == "__main__":
    asyncio.run(main())
